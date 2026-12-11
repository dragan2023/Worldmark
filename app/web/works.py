from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.landmark import Landmark
from app.models.location import Location
from app.services.amap_nav import resolve_gcj02_coords
from app.services.landmark_catalog import (
    CatalogFilters,
    CatalogNotFound,
    LandmarkCatalogService,
    published_landmark_statement,
)
from app.services.map_config import build_map_config
from app.web.catalog import _with_thumbnails

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))

IP_TYPE_LABELS = {
    "literature": "文学",
    "game": "游戏",
    "screen": "影视",
    "anime": "动漫",
    "history": "史韵",
    "music": "音律",
    "folklore": "非遗",
}
IP_TYPE_MODULES = {
    "literature": "literature",
    "game": "games",
    "screen": "screen",
    "anime": "anime",
    "history": "history",
    "music": "music",
    "folklore": "folklore",
}


def _build_work_map_points(db: Session, work_id: int) -> list[dict[str, object]]:
    landmarks = db.scalars(
        published_landmark_statement(CatalogFilters())
        .where(
            Landmark.ip_work_id == work_id,
            Location.latitude.is_not(None),
            Location.longitude.is_not(None),
        )
        .options(selectinload(Landmark.location))
        .order_by(Landmark.id.asc())
    ).all()

    points: list[dict[str, object]] = []
    for lm in landmarks:
        loc = lm.location
        if not loc or loc.latitude is None or loc.longitude is None:
            continue
        gcj_lat, gcj_lng = resolve_gcj02_coords(
            loc.latitude,
            loc.longitude,
            gcj02_lat=loc.gcj02_latitude,
            gcj02_lng=loc.gcj02_longitude,
            country_code=loc.country_code,
        )
        points.append(
            {
                "id": lm.id,
                "name": lm.name,
                "city_name": loc.city_name or loc.province_name or "",
                "country_code": loc.country_code,
                "lat": loc.latitude,
                "lng": loc.longitude,
                "gcj02_lat": gcj_lat,
                "gcj02_lng": gcj_lng,
                "detail_url": f"/landmarks/{lm.id}",
            }
        )
    return points


@router.get("/works/{work_id}", response_class=HTMLResponse, include_in_schema=False)
def work_detail(
    work_id: int,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    try:
        work = LandmarkCatalogService(db).get_work(work_id)
    except CatalogNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    map_config = build_map_config(settings)
    tile_url = map_config.get("map_tile_url")
    if isinstance(tile_url, str) and "openstreetmap" in tile_url.lower():
        map_config["map_tile_url"] = None
    work_map_points = _build_work_map_points(db, work_id)
    has_map_provider = bool(
        map_config["has_amap"] or map_config["has_tianditu"] or map_config["map_tile_url"]
    )
    return templates.TemplateResponse(
        request,
        "works/detail.html",
        {
            "request": request,
            "title": f"{work.title}｜IP 地标旅游",
            "work": work,
            "items": _with_thumbnails(work.landmarks),
            "ip_type_label": IP_TYPE_LABELS.get(work.ip_type.value, work.ip_type.value),
            "catalog_url": f"/{IP_TYPE_MODULES.get(work.ip_type.value, 'literature')}",
            "map_config": map_config,
            "work_map_points": work_map_points,
            "has_map_provider": has_map_provider,
            "has_work_map": len(work_map_points) >= 2 and has_map_provider,
        },
    )
