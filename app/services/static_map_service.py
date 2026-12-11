"""高德静态路线图生成与磁盘内容哈希缓存服务。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.integrations.amap_web_service import (
    AmapConfigurationError,
    AmapServiceError,
    AmapWebService,
)
from app.models.itinerary import ItineraryDay
from app.services.amap_nav import resolve_gcj02_coords

DEFAULT_STATIC_MAP_DIR = Path("uploads/static_maps")


class StaticMapService:
    """根据行程某天站点生成带编号标记与折线的静态路线图，按内容哈希落盘复用。"""

    def __init__(
        self,
        amap: AmapWebService | None = None,
        *,
        output_dir: Path | str | None = None,
    ) -> None:
        self._amap = amap
        self._output_dir = Path(output_dir) if output_dir is not None else DEFAULT_STATIC_MAP_DIR

    @staticmethod
    def _marker_label(index: int) -> str:
        if 1 <= index <= 9:
            return str(index)
        if 10 <= index <= 35:
            return chr(ord("A") + index - 10)
        return str(index % 10)

    def extract_day_points(self, day: ItineraryDay) -> list[tuple[float, float, str]]:
        """提取行程某天各有效站点的 `(gcj02_lng, gcj02_lat, name)` 列表。"""
        points: list[tuple[float, float, str]] = []
        for stop in sorted(day.stops, key=lambda item: item.stop_order):
            lm = stop.landmark
            loc = lm.location if lm else None
            if loc is None:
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
            points.append((lng, lat, lm.name if lm else ""))
        return points

    @staticmethod
    def _content_hash(points: list[tuple[float, float, str]], size: str, scale: int) -> str:
        coords_payload = [[round(lng, 6), round(lat, 6)] for lng, lat, _ in points]
        raw = json.dumps({"points": coords_payload, "size": size, "scale": scale}, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def get_or_create_day_map(
        self,
        day: ItineraryDay,
        *,
        size: str = "750*420",
        scale: int = 2,
    ) -> str | None:
        """生成或复用某天静态路线图，返回 `/static-maps/{hash}.png`；无坐标、无 Key 或失败安全返回 None。"""
        points = self.extract_day_points(day)
        if not points:
            return None

        content_hash = self._content_hash(points, size, scale)
        filename = f"{content_hash}.png"
        target_path = self._output_dir / filename
        public_url = f"/static-maps/{filename}"

        if target_path.is_file() and target_path.stat().st_size > 0:
            return public_url

        if self._amap is None:
            return None

        markers = [
            f"mid,0x1f6f50,{self._marker_label(idx)}:{lng:.6f},{lat:.6f}"
            for idx, (lng, lat, _) in enumerate(points, start=1)
        ]
        paths: str | None = None
        if len(points) >= 2:
            coord_seq = ";".join(f"{lng:.6f},{lat:.6f}" for lng, lat, _ in points)
            paths = f"6,0x1f6f50,0.85,,:{coord_seq}"

        try:
            image_bytes = self._amap.static_map_image(markers=markers, paths=paths, size=size, scale=scale)
        except (AmapConfigurationError, AmapServiceError):
            return None

        if not image_bytes:
            return None

        try:
            self._output_dir.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(image_bytes)
        except OSError:
            return None
        return public_url
