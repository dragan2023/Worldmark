"""为已有 WGS-84 坐标但缺失 GCJ-02 坐标的地点幂等回填 GCJ-02 经纬度。

运行方式（项目根目录）：
    python -m app.scripts.backfill_gcj02_coordinates

说明：
- 仅本地数学计算，零外部 API 消耗；
- 中国境内（CN/HK/TW/MO）通过 wgs84_to_gcj02 计算 GCJ-02 坐标；
- 境外直接写入原 WGS-84 坐标。
"""

from __future__ import annotations

import sys

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.location import Location
from app.services.geocoding import _AMAP_COUNTRY_CODES, wgs84_to_gcj02


def backfill_gcj02(db: Session) -> int:
    """幂等回填 locations 表缺失的 gcj02_latitude / gcj02_longitude，返回更新条数。"""
    locations = db.scalars(
        select(Location)
        .where(
            Location.latitude.is_not(None),
            Location.longitude.is_not(None),
            or_(Location.gcj02_latitude.is_(None), Location.gcj02_longitude.is_(None)),
        )
        .order_by(Location.id)
    ).all()

    if not locations:
        return 0

    updated = 0
    for location in locations:
        lat = float(location.latitude)  # type: ignore[arg-type]
        lng = float(location.longitude)  # type: ignore[arg-type]
        country = (location.country_code or "").upper()
        if country in _AMAP_COUNTRY_CODES:
            gcj_lng, gcj_lat = wgs84_to_gcj02(lng, lat)
        else:
            gcj_lng, gcj_lat = lng, lat
        location.gcj02_latitude = round(gcj_lat, 6)
        location.gcj02_longitude = round(gcj_lng, 6)
        updated += 1

    db.commit()
    return updated


def main() -> int:
    with SessionLocal() as db:
        updated = backfill_gcj02(db)
    print(f"GCJ-02 坐标回填完成：共更新 {updated} 条记录。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
