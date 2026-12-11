"""高德 Web 服务 API 持久化缓存守卫：降低重复调用，保护个人认证 5,000 次/月 POI 配额。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.amap_cache import AmapApiCache

TTL_NEARBY_POI = 7 * 24 * 3600       # 周边 POI：7 天
TTL_WEATHER = 3 * 3600               # 天气：3 小时
TTL_ROUTE_DISTANCE = 30 * 24 * 3600  # 路径规划 / 测距：30 天
TTL_DISTRICT = 30 * 24 * 3600        # 行政区划：30 天
TTL_REGEO = 30 * 24 * 3600           # 逆地理编码：30 天
TTL_INPUT_TIPS = 7 * 24 * 3600       # 输入提示：7 天

DEFAULT_ENDPOINT_TTLS: dict[str, int] = {
    "v3/place/around": TTL_NEARBY_POI,
    "v5/place/around": TTL_NEARBY_POI,
    "v3/place/text": TTL_NEARBY_POI,
    "v3/weather/weatherInfo": TTL_WEATHER,
    "v3/distance": TTL_ROUTE_DISTANCE,
    "v5/direction/walking": TTL_ROUTE_DISTANCE,
    "v5/direction/driving": TTL_ROUTE_DISTANCE,
    "v5/direction/bicycling": TTL_ROUTE_DISTANCE,
    "v5/direction/transit/integrated": TTL_ROUTE_DISTANCE,
    "v3/config/district": TTL_DISTRICT,
    "v3/geocode/regeo": TTL_REGEO,
    "v3/assistant/inputtips": TTL_INPUT_TIPS,
}


def build_amap_cache_key(endpoint: str, **params: Any) -> str:
    """根据接口名与参数生成稳定且不超过 128 字符的缓存键。"""
    normalized = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(f"{endpoint}|{normalized}".encode("utf-8")).hexdigest()[:40]
    prefix = endpoint.strip("/").replace("/", "_")[:60]
    return f"{prefix}:{digest}"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class AmapCacheStore:
    """基于数据库表 `amap_api_cache` 的高德 API 响应持久化缓存。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    @staticmethod
    def default_ttl(endpoint: str) -> int:
        return DEFAULT_ENDPOINT_TTLS.get(endpoint.strip("/"), TTL_NEARBY_POI)

    def get(self, cache_key: str) -> Any | None:
        row = self._db.scalar(
            select(AmapApiCache).where(AmapApiCache.cache_key == cache_key)
        )
        if row is None:
            return None
        now = datetime.now(UTC)
        if _as_utc(row.expires_at) <= now:
            return None
        try:
            return json.loads(row.payload_json)
        except (TypeError, ValueError):
            return None

    def set(
        self,
        cache_key: str,
        endpoint: str,
        payload: Any,
        ttl_seconds: int | None = None,
    ) -> None:
        ttl = ttl_seconds if ttl_seconds is not None and ttl_seconds > 0 else self.default_ttl(endpoint)
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
        serialized = json.dumps(payload, ensure_ascii=False)
        normalized_endpoint = endpoint[:64]

        row = self._db.scalar(
            select(AmapApiCache).where(AmapApiCache.cache_key == cache_key)
        )
        if row is None:
            row = AmapApiCache(
                cache_key=cache_key[:128],
                endpoint=normalized_endpoint,
                payload_json=serialized,
                expires_at=expires_at,
            )
            self._db.add(row)
        else:
            row.endpoint = normalized_endpoint
            row.payload_json = serialized
            row.expires_at = expires_at

        try:
            self._db.commit()
        except IntegrityError:
            self._db.rollback()
            existing = self._db.scalar(
                select(AmapApiCache).where(AmapApiCache.cache_key == cache_key)
            )
            if existing is not None:
                existing.endpoint = normalized_endpoint
                existing.payload_json = serialized
                existing.expires_at = expires_at
                self._db.commit()

    def get_or_fetch(
        self,
        cache_key: str,
        endpoint: str,
        fetcher: Callable[[], Any],
        ttl_seconds: int | None = None,
    ) -> Any:
        cached = self.get(cache_key)
        if cached is not None:
            return cached
        fresh = fetcher()
        if fresh is not None:
            self.set(cache_key, endpoint, fresh, ttl_seconds=ttl_seconds)
        return fresh

    def get_or_fetch_with_status(
        self,
        cache_key: str,
        endpoint: str,
        fetcher: Callable[[], Any],
        ttl_seconds: int | None = None,
    ) -> tuple[Any, bool]:
        """返回 `(payload, cache_hit)`，便于接口响应透出缓存命中状态。"""
        cached = self.get(cache_key)
        if cached is not None:
            return cached, True
        fresh = fetcher()
        if fresh is not None:
            self.set(cache_key, endpoint, fresh, ttl_seconds=ttl_seconds)
        return fresh, False
