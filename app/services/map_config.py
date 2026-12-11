"""统一构造前端地图模板上下文配置（严禁包含任何服务端安全密钥）。"""

from __future__ import annotations

from app.core.config import Settings


def build_map_config(settings: Settings) -> dict[str, object]:
    """返回传给前端模板的地图配置字典，绝不包含 amap_js_security_code。"""
    amap_js_key = (
        settings.amap_js_api_key.get_secret_value().strip()
        if settings.amap_js_api_key
        else ""
    )
    tianditu_tk = (
        settings.tianditu_tk.get_secret_value().strip()
        if settings.tianditu_tk
        else ""
    )
    map_tile_url = (settings.map_tile_url or "").strip() or None
    has_amap = bool(amap_js_key)
    has_tianditu = bool(tianditu_tk)

    return {
        "amap_js_key": amap_js_key or None,
        "amap_service_host": "/_AMapService",
        "amap_custom_style": settings.amap_custom_map_style_id,
        "amap_enable_oversea": settings.amap_enable_oversea,
        "tianditu_tk": tianditu_tk or None,
        "has_amap": has_amap,
        "has_tianditu": has_tianditu,
        "map_tile_url": map_tile_url,
    }
