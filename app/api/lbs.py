"""统一 LBS REST API：输入提示、逆地理编码、天气预报、周边服务、行程静态路线图与扫码分享。"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.auth import CurrentMember, get_current_member, require_member
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.integrations.amap_web_service import (
    AmapConfigurationError,
    AmapServiceError,
    AmapWebService,
)
from app.models.itinerary import Itinerary, ItineraryDay, ItineraryStop
from app.models.landmark import Landmark
from app.services.amap_cache import (
    TTL_INPUT_TIPS,
    TTL_NEARBY_POI,
    TTL_REGEO,
    TTL_WEATHER,
    AmapCacheStore,
    build_amap_cache_key,
)
from app.services.amap_nav import build_amap_navigation_url, resolve_gcj02_coords
from app.services.geocoding import wgs84_to_gcj02
from app.services.key_resolution import KeyResolutionService
from app.services.qr_svg import render_qr_svg
from app.services.static_map_service import StaticMapService

router = APIRouter(prefix="/api/v1/lbs", tags=["lbs"])

_NEARBY_CATEGORY_MAP: dict[str, tuple[str, str]] = {
    "food": ("050000", "美食"),
    "hotel": ("100000", "酒店"),
    "subway": ("150500", "地铁站"),
    "parking": ("150900", "停车场"),
}


def _resolve_amap_client(
    db: Session,
    member: CurrentMember,
    base_settings: Settings,
) -> AmapWebService:
    effective = (
        KeyResolutionService(db).effective_settings(member, base_settings)
        if member.user_id is not None
        else base_settings
    )
    key = (
        effective.amap_web_service_api_key.get_secret_value().strip()
        if effective.amap_web_service_api_key
        else ""
    )
    if not key:
        raise HTTPException(status_code=503, detail="AMAP_WEB_SERVICE_API_KEY is not configured.")
    return AmapWebService(key)


@router.get("/inputtips")
def lbs_input_tips(
    keywords: str = Query(..., min_length=1, max_length=100),
    city: str | None = Query(default=None, max_length=64),
    member: CurrentMember = Depends(get_current_member),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    normalized = keywords.strip()
    if len(normalized) < 2:
        return {"keywords": normalized, "city": city, "items": [], "cache_hit": False, "skipped": True}

    cache_key = build_amap_cache_key("v3/assistant/inputtips", keywords=normalized, city=(city or "").strip())
    cache = AmapCacheStore(db)
    cached = cache.get(cache_key)
    if cached is not None:
        return {"keywords": normalized, "city": city, "items": cached, "cache_hit": True}

    amap = _resolve_amap_client(db, member, settings)
    try:
        items = amap.input_tips(normalized, city=city)
    except (AmapConfigurationError, AmapServiceError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    cache.set(cache_key, "v3/assistant/inputtips", items, ttl_seconds=TTL_INPUT_TIPS)
    return {"keywords": normalized, "city": city, "items": items, "cache_hit": False}


@router.get("/regeo")
def lbs_reverse_geocode(
    lng: float = Query(..., ge=-180, le=180),
    lat: float = Query(..., ge=-90, le=90),
    coord_type: str = Query(default="gcj02", pattern="^(gcj02|wgs84)$"),
    member: CurrentMember = Depends(get_current_member),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    gcj_lng, gcj_lat = wgs84_to_gcj02(lng, lat) if coord_type == "wgs84" else (lng, lat)
    rounded_lng, rounded_lat = round(gcj_lng, 5), round(gcj_lat, 5)
    cache_key = build_amap_cache_key("v3/geocode/regeo", lng=rounded_lng, lat=rounded_lat)
    cache = AmapCacheStore(db)
    cached = cache.get(cache_key)
    if cached is not None:
        return {**cached, "gcj02_lng": gcj_lng, "gcj02_lat": gcj_lat, "cache_hit": True}

    amap = _resolve_amap_client(db, member, settings)
    try:
        data = amap.reverse_geocode(gcj_lng, gcj_lat)
    except (AmapConfigurationError, AmapServiceError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if data is None:
        raise HTTPException(status_code=404, detail="未解析到该坐标的地理信息。")
    cache.set(cache_key, "v3/geocode/regeo", data, ttl_seconds=TTL_REGEO)
    return {**data, "gcj02_lng": gcj_lng, "gcj02_lat": gcj_lat, "cache_hit": False}


@router.get("/weather")
def lbs_weather(
    city: str = Query(..., min_length=1, max_length=64),
    member: CurrentMember = Depends(get_current_member),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    normalized = city.strip()
    cache_key = build_amap_cache_key("v3/weather/weatherInfo", city=normalized, extensions="all")
    cache = AmapCacheStore(db)
    cached = cache.get(cache_key)
    if cached is not None:
        return {**cached, "cache_hit": True}

    amap = _resolve_amap_client(db, member, settings)
    try:
        data = amap.weather_info(normalized, extensions="all")
    except (AmapConfigurationError, AmapServiceError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if data is None:
        raise HTTPException(status_code=404, detail="未查询到该城市的天气信息。")
    cache.set(cache_key, "v3/weather/weatherInfo", data, ttl_seconds=TTL_WEATHER)
    return {**data, "cache_hit": False}


@router.get("/nearby")
def lbs_nearby(
    lng: float = Query(..., ge=-180, le=180),
    lat: float = Query(..., ge=-90, le=90),
    category: str = Query(default="food", pattern="^(food|hotel|subway|parking)$"),
    coord_type: str = Query(default="gcj02", pattern="^(gcj02|wgs84)$"),
    radius: int = Query(default=1500, ge=100, le=10000),
    page_size: int = Query(default=10, ge=1, le=20),
    member: CurrentMember = Depends(get_current_member),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    gcj_lng, gcj_lat = wgs84_to_gcj02(lng, lat) if coord_type == "wgs84" else (lng, lat)
    rounded_loc = f"{round(gcj_lng, 4):.4f},{round(gcj_lat, 4):.4f}"
    types_code, keyword = _NEARBY_CATEGORY_MAP[category]
    cache_key = build_amap_cache_key(
        "v5/place/around",
        location=rounded_loc,
        category=category,
        radius=radius,
        page_size=page_size,
    )
    cache = AmapCacheStore(db)
    cached = cache.get(cache_key)
    if cached is not None:
        return {"category": category, "items": cached, "cache_hit": True}

    amap = _resolve_amap_client(db, member, settings)
    try:
        pois = amap.search_around(
            f"{gcj_lng:.6f},{gcj_lat:.6f}",
            keywords=keyword,
            types=types_code,
            radius=radius,
            page_size=page_size,
        )
    except (AmapConfigurationError, AmapServiceError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    items = [
        {
            "poi_id": poi.poi_id,
            "name": poi.name,
            "address": poi.address,
            "location": poi.location,
            "reference_cost": poi.reference_cost,
            "rating": poi.rating,
        }
        for poi in pois
    ]
    cache.set(cache_key, "v5/place/around", items, ttl_seconds=TTL_NEARBY_POI)
    return {"category": category, "items": items, "cache_hit": False}


def _load_user_itinerary(db: Session, user_id: int, itinerary_id: int) -> Itinerary:
    itinerary = db.scalar(
        select(Itinerary)
        .where(Itinerary.id == itinerary_id, Itinerary.user_id == user_id)
        .options(
            selectinload(Itinerary.days)
            .selectinload(ItineraryDay.stops)
            .selectinload(ItineraryStop.landmark)
            .selectinload(Landmark.location)
        )
    )
    if itinerary is None:
        raise HTTPException(status_code=404, detail="行程不存在或无权访问。")
    return itinerary


@router.get("/itineraries/{itinerary_id}/static-maps")
def lbs_itinerary_static_maps(
    itinerary_id: int,
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    itinerary = _load_user_itinerary(db, member.user_id, itinerary_id)
    effective = KeyResolutionService(db).effective_settings(member, settings)
    key = (
        effective.amap_web_service_api_key.get_secret_value().strip()
        if effective.amap_web_service_api_key
        else ""
    )
    service = StaticMapService(AmapWebService(key) if key else None)
    days = []
    for day in sorted(itinerary.days, key=lambda item: item.day_number):
        days.append(
            {
                "day_number": day.day_number,
                "date": day.itinerary_date.isoformat(),
                "static_map_url": service.get_or_create_day_map(day),
            }
        )
    return {"itinerary_id": itinerary.id, "title": itinerary.title, "days": days}


def _build_multi_stop_nav_url(points: list[tuple[float, float, str]]) -> str | None:
    if not points:
        return None
    if len(points) == 1:
        lng, lat, name = points[0]
        return build_amap_navigation_url(lat, lng, name, gcj02_lat=lat, gcj02_lng=lng, country_code="CN")
    first_lng, first_lat, first_name = points[0]
    last_lng, last_lat, last_name = points[-1]
    from_part = f"{first_lng:.6f},{first_lat:.6f},{quote(first_name)}"
    to_part = f"{last_lng:.6f},{last_lat:.6f},{quote(last_name)}"
    via_items = [
        f"{lng:.6f},{lat:.6f},{quote(name)}"
        for lng, lat, name in points[1:-1][:10]
    ]
    via_query = f"&via={';'.join(via_items)}" if via_items else ""
    return (
        f"https://uri.amap.com/navigation"
        f"?from={from_part}{via_query}&to={to_part}&mode=car&coordinate=gaode&callnative=1"
    )


@router.get("/itineraries/{itinerary_id}/share-qr")
def lbs_itinerary_share_qr(
    itinerary_id: int,
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    itinerary = _load_user_itinerary(db, member.user_id, itinerary_id)
    all_points: list[tuple[float, float, str]] = []
    day_cards: list[dict[str, object]] = []

    for day in sorted(itinerary.days, key=lambda item: item.day_number):
        day_points: list[tuple[float, float, str]] = []
        stop_cards: list[dict[str, object]] = []
        for stop in sorted(day.stops, key=lambda item: item.stop_order):
            lm = stop.landmark
            loc = lm.location if lm else None
            if lm is None or loc is None:
                continue
            lat, lng = resolve_gcj02_coords(
                loc.latitude,
                loc.longitude,
                gcj02_lat=loc.gcj02_latitude,
                gcj02_lng=loc.gcj02_longitude,
                country_code=loc.country_code or "CN",
            )
            if lat is None or lng is None:
                continue
            day_points.append((lng, lat, lm.name))
            all_points.append((lng, lat, lm.name))
            stop_cards.append(
                {
                    "stop_order": stop.stop_order,
                    "name": lm.name,
                    "gcj02_lng": lng,
                    "gcj02_lat": lat,
                    "amap_navigation_url": build_amap_navigation_url(
                        lat, lng, lm.name, gcj02_lat=lat, gcj02_lng=lng, country_code="CN"
                    ),
                }
            )
        day_nav_url = _build_multi_stop_nav_url(day_points)
        day_cards.append(
            {
                "day_number": day.day_number,
                "date": day.itinerary_date.isoformat(),
                "stop_count": len(stop_cards),
                "navigation_url": day_nav_url,
                "qr_svg": render_qr_svg(day_nav_url, pixel_size=180) if day_nav_url else None,
                "stops": stop_cards,
            }
        )

    primary_url = _build_multi_stop_nav_url(all_points)
    return {
        "itinerary_id": itinerary.id,
        "title": itinerary.title,
        "destination_city": itinerary.destination_city,
        "navigation_url": primary_url,
        "qr_svg": render_qr_svg(primary_url, pixel_size=220) if primary_url else None,
        "days": day_cards,
    }
