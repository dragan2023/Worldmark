"""高德地图 URI 导航链接构造工具。"""

from __future__ import annotations

from urllib.parse import quote

from app.services.geocoding import _AMAP_COUNTRY_CODES, wgs84_to_gcj02


def resolve_gcj02_coords(
    lat: float | None,
    lng: float | None,
    *,
    gcj02_lat: float | None = None,
    gcj02_lng: float | None = None,
    country_code: str = "CN",
) -> tuple[float | None, float | None]:
    """返回 (gcj02_lat, gcj02_lng)；若未落库则按国家代码实时兜底计算。"""
    if gcj02_lat is not None and gcj02_lng is not None:
        return round(float(gcj02_lat), 6), round(float(gcj02_lng), 6)
    if lat is None or lng is None:
        return None, None
    country = (country_code or "").upper()
    if country in _AMAP_COUNTRY_CODES:
        calc_lng, calc_lat = wgs84_to_gcj02(float(lng), float(lat))
        return round(calc_lat, 6), round(calc_lng, 6)
    return round(float(lat), 6), round(float(lng), 6)


def build_amap_navigation_url(
    lat: float | None,
    lng: float | None,
    name: str,
    *,
    gcj02_lat: float | None = None,
    gcj02_lng: float | None = None,
    country_code: str = "CN",
    mode: str = "walk",
) -> str | None:
    """构造高德 URI 导航链接，境内优先使用 GCJ-02 坐标避免偏移。"""
    target_lat, target_lng = resolve_gcj02_coords(
        lat,
        lng,
        gcj02_lat=gcj02_lat,
        gcj02_lng=gcj02_lng,
        country_code=country_code,
    )
    if target_lat is None or target_lng is None:
        return None
    encoded_name = quote(name or "")
    return (
        f"https://uri.amap.com/navigation"
        f"?to={target_lng:.6f},{target_lat:.6f},{encoded_name}"
        f"&mode={mode}&coordinate=gaode&callnative=1"
    )
