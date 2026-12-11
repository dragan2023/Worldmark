from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.core.auth import CurrentMember, require_page_role
from app.models.enums import UserRole
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.integrations.amap_web_service import AmapWebService
from app.services.amap_nav import build_amap_navigation_url, resolve_gcj02_coords
from app.services.geocoding import _AMAP_COUNTRY_CODES
from app.services.itinerary_planner import ItineraryNotFound, ItineraryPlannerService
from app.services.landmark_catalog import CatalogNotFound, LandmarkCatalogService
from app.services.map_config import build_map_config

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))

# 简单内存缓存：避免同一对站点重复请求高德路径规划接口
_SEGMENT_POLYLINE_CACHE: dict[tuple[str, str], dict] = {}
_MAX_POLYLINE_CACHE_SIZE = 512


def _user_id(member: CurrentMember) -> int:
    """已认证会员 id；页面守卫已保证登录且角色不低于 level1。"""
    assert member.user_id is not None  # 由 require_page_role 保证
    return member.user_id


def _attach_display_fields(itinerary) -> None:
    """给行程站点挂上展示字段：地点不可用时给占位，模板不直接依赖 ORM 关系。"""
    for day in itinerary.days:
        for stop in day.stops:
            landmark = stop.landmark
            if landmark is None:
                stop.display_name = "地点已不可用"
                stop.display_address = ""
                stop.display_transit = "该地点已下架或删除，保留你的安排与备注。"
                stop.is_available = False
                continue
            is_public = (
                landmark.published_at is not None
                and landmark.ip_work is not None
                and getattr(landmark.ip_work.status, "value", landmark.ip_work.status) == "published"
            )
            stop.display_name = landmark.name
            stop.display_address = landmark.location.normalized_address if landmark.location else ""
            stop.display_transit = landmark.transit_text or "暂无交通文字说明。"
            stop.is_available = is_public
            if not is_public:
                stop.display_transit = "该地点当前未公开，内容可能仍在重新审核；出发前请以官方信息确认。"


def _edit_payload(itinerary) -> dict:
    return {
        "id": itinerary.id,
        "version": itinerary.version,
        "title": itinerary.title,
        "days": [
            {
                "day_number": day.day_number,
                "summary": day.summary,
                "stops": [
                    {
                        "landmark_id": stop.landmark_id,
                        "time_slot": stop.time_slot,
                        "planned_minutes": stop.planned_minutes,
                        "selection_reason": stop.selection_reason,
                        "user_note": stop.user_note,
                        "name": getattr(stop, "display_name", None) or f"地标 {stop.landmark_id}",
                    }
                    for stop in sorted(day.stops, key=lambda value: value.stop_order)
                ],
            }
            for day in sorted(itinerary.days, key=lambda value: value.day_number)
        ],
    }


def _fetch_segment_route(
    origin_stop: dict,
    dest_stop: dict,
    amap_service: AmapWebService | None,
) -> dict:
    """获取同日相邻站点之间的路段信息；境外、无 Key 或请求失败时安全降级为空折线。"""
    default_segment = {
        "mode": "walk",
        "distance_meters": None,
        "duration_seconds": None,
        "polyline": [],
    }
    if amap_service is None:
        return default_segment
    origin_cc = (origin_stop.get("country_code") or "").upper()
    dest_cc = (dest_stop.get("country_code") or "").upper()
    if origin_cc not in _AMAP_COUNTRY_CODES or dest_cc not in _AMAP_COUNTRY_CODES:
        return default_segment
    origin_lng, origin_lat = origin_stop.get("gcj02_lng"), origin_stop.get("gcj02_lat")
    dest_lng, dest_lat = dest_stop.get("gcj02_lng"), dest_stop.get("gcj02_lat")
    if None in (origin_lng, origin_lat, dest_lng, dest_lat):
        return default_segment

    origin_str = f"{origin_lng:.6f},{origin_lat:.6f}"
    dest_str = f"{dest_lng:.6f},{dest_lat:.6f}"
    cache_key = (origin_str, dest_str)
    if cache_key in _SEGMENT_POLYLINE_CACHE:
        return _SEGMENT_POLYLINE_CACHE[cache_key]

    mode = "walk"
    route_data = amap_service.walking_polyline(origin_str, dest_str)
    if route_data is None or (route_data.get("distance_meters") or 0) > 3000:
        driving_data = amap_service.driving_polyline(origin_str, dest_str)
        if driving_data is not None:
            route_data = driving_data
            mode = "drive"

    if route_data is None:
        return default_segment

    segment = {
        "mode": mode,
        "distance_meters": route_data.get("distance_meters"),
        "duration_seconds": route_data.get("duration_seconds"),
        "polyline": route_data.get("polyline") or [],
    }
    if len(_SEGMENT_POLYLINE_CACHE) >= _MAX_POLYLINE_CACHE_SIZE:
        _SEGMENT_POLYLINE_CACHE.clear()
    _SEGMENT_POLYLINE_CACHE[cache_key] = segment
    return segment


def _map_data(itinerary, amap_service: AmapWebService | None = None) -> dict:
    """Build per-day geocoded stop data for the itinerary route map."""
    days = []
    for day in sorted(itinerary.days, key=lambda value: value.day_number):
        stops = []
        for stop in sorted(day.stops, key=lambda value: value.stop_order):
            landmark = stop.landmark
            # 地点被软删时 relation 为空：跳过坐标，但保留该站在页面上的占位
            if landmark is None or landmark.location is None:
                continue
            location = landmark.location
            if location.latitude is None or location.longitude is None:
                continue
            gcj_lat, gcj_lng = resolve_gcj02_coords(
                location.latitude,
                location.longitude,
                gcj02_lat=location.gcj02_latitude,
                gcj02_lng=location.gcj02_longitude,
                country_code=location.country_code,
            )
            stops.append(
                {
                    "order": stop.stop_order,
                    "name": landmark.name,
                    "country_code": location.country_code,
                    "lat": location.latitude,
                    "lng": location.longitude,
                    "gcj02_lat": gcj_lat,
                    "gcj02_lng": gcj_lng,
                    "amap_nav_url": build_amap_navigation_url(
                        location.latitude,
                        location.longitude,
                        landmark.name,
                        gcj02_lat=gcj_lat,
                        gcj02_lng=gcj_lng,
                        country_code=location.country_code,
                    ),
                    "detail_url": f"/landmarks/{stop.landmark_id}",
                }
            )
        segments = [
            _fetch_segment_route(stops[i], stops[i + 1], amap_service)
            for i in range(len(stops) - 1)
        ]
        days.append({"day_number": day.day_number, "stops": stops, "segments": segments})
    return {"days": days}


@router.get("/itineraries", response_class=HTMLResponse, include_in_schema=False)
def itinerary_index(
    request: Request,
    member: CurrentMember = Depends(require_page_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    items = ItineraryPlannerService(db).list_owned(_user_id(member))
    return templates.TemplateResponse(request, "itineraries/index.html", {"request": request, "title": "我的个性化行程", "items": items})


@router.get("/itineraries/new", response_class=HTMLResponse, include_in_schema=False)
def itinerary_form(
    request: Request,
    landmark_id: int | None = None,
    _: CurrentMember = Depends(require_page_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """新建行程页；`landmark_id` 只用于预选公开地标，展示文案仍以服务端数据为准。"""
    preselect = None
    if landmark_id is not None:
        try:
            entry = LandmarkCatalogService(db).get_detail(landmark_id)
        except CatalogNotFound:
            entry = None
        if entry is not None:
            preselect = {
                "id": entry.id,
                "name": entry.name,
                "city": entry.city_name or entry.province_name or "国内",
            }
    return templates.TemplateResponse(
        request,
        "itineraries/form.html",
        {"request": request, "title": "生成行程", "preselect": preselect},
    )


@router.get("/itineraries/{itinerary_id}", response_class=HTMLResponse, include_in_schema=False)
def itinerary_detail(
    itinerary_id: int,
    request: Request,
    member: CurrentMember = Depends(require_page_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    try:
        itinerary = ItineraryPlannerService(db).get_owned(_user_id(member), itinerary_id)
    except ItineraryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _attach_display_fields(itinerary)
    amap_ws_key = (
        settings.amap_web_service_api_key.get_secret_value().strip()
        if settings.amap_web_service_api_key
        else ""
    )
    amap_service = AmapWebService(amap_ws_key) if amap_ws_key else None
    map_data = _map_data(itinerary, amap_service=amap_service)
    map_config = build_map_config(settings)
    has_map_provider = bool(
        map_config["has_amap"] or map_config["has_tianditu"] or map_config["map_tile_url"]
    )
    return templates.TemplateResponse(
        request,
        "itineraries/detail.html",
        {
            "request": request,
            "title": itinerary.title,
            "itinerary": itinerary,
            "map_tile_url": map_config["map_tile_url"],
            "map_config": map_config,
            "has_map_provider": has_map_provider,
            "map_data": map_data,
            "has_map_data": any(day["stops"] for day in map_data["days"]),
            "edit_data": _edit_payload(itinerary),
        },
    )
