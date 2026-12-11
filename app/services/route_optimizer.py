"""Reorder a day's stops by nearest-neighbour walking distance.

The optimizer solves a greedy "traveling salesman" pass over each day's stops:
it keeps the first stop fixed (so a required landmark remains the day's
opening stop) and repeatedly appends the closest remaining stop. Distance is
taken from the Amap walking service when available and falls back to a local
haversine estimate so the pipeline stays deterministic and network-free in
tests and when no Amap key is configured.
"""

from dataclasses import replace
from math import asin, cos, radians, sin, sqrt

from app.integrations.amap_web_service import AmapWebService
from app.services.geocoding import wgs84_to_gcj02
from app.services.mock_itinerary_generator import PlannedStop

EARTH_RADIUS_METERS = 6371000.0


def haversine_meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in meters between two ``(lat, lng)`` points."""
    lat1, lon1 = radians(a[0]), radians(a[1])
    lat2, lon2 = radians(b[0]), radians(b[1])
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_METERS * asin(sqrt(h))


class RouteOptimizer:
    def __init__(self, amap: AmapWebService | None = None) -> None:
        self._amap = amap
        self._cache: dict[tuple[int, int], float] = {}
        self._duration_cache: dict[tuple[int, int], int] = {}

    def optimize_day(
        self,
        stops: tuple[PlannedStop, ...],
        coords: dict[int, tuple[float, float]],
        start_coord: tuple[float, float] | None = None,
    ) -> tuple[PlannedStop, ...]:
        if len(stops) <= 1:
            return stops
        remaining = list(stops)
        if start_coord is None:
            ordered = [remaining.pop(0)]
        else:
            first_index = self._closest_to_coordinate(remaining, coords, start_coord)
            ordered = [remaining.pop(first_index)] if first_index is not None else [remaining.pop(0)]
        while remaining:
            current = ordered[-1]
            current_coord = coords.get(current.landmark_id)
            if current_coord is None:
                ordered.extend(remaining)
                break
            self._prefetch_distances(current.landmark_id, current_coord, remaining, coords)
            nearest_index: int | None = None
            nearest_distance: float | None = None
            for index, candidate in enumerate(remaining):
                candidate_coord = coords.get(candidate.landmark_id)
                if candidate_coord is None:
                    continue
                distance = self._distance(current.landmark_id, candidate.landmark_id, current_coord, candidate_coord)
                if nearest_distance is None or distance < nearest_distance:
                    nearest_distance = distance
                    nearest_index = index
            if nearest_index is None:
                ordered.extend(remaining)
                break
            ordered.append(remaining.pop(nearest_index))
        return self._reassign_time_slots(tuple(ordered), coords)

    @staticmethod
    def _closest_to_coordinate(
        stops: list[PlannedStop], coords: dict[int, tuple[float, float]], start_coord: tuple[float, float]
    ) -> int | None:
        candidates = [(index, coords.get(stop.landmark_id)) for index, stop in enumerate(stops)]
        available = [(index, coord) for index, coord in candidates if coord is not None]
        if not available:
            return None
        return min(available, key=lambda pair: haversine_meters(start_coord, pair[1]))[0]

    def _distance(
        self,
        a_id: int,
        b_id: int,
        a_coord: tuple[float, float],
        b_coord: tuple[float, float],
    ) -> float:
        key = (min(a_id, b_id), max(a_id, b_id))
        if key not in self._cache:
            distance, duration_minutes = self._measure_leg(a_coord, b_coord)
            self._cache[key] = distance
            self._duration_cache[key] = duration_minutes
        return self._cache[key]

    def _travel_minutes(
        self,
        a_id: int,
        b_id: int,
        coords: dict[int, tuple[float, float]],
    ) -> int:
        a_coord = coords.get(a_id)
        b_coord = coords.get(b_id)
        if a_coord is None or b_coord is None:
            return 15
        key = (min(a_id, b_id), max(a_id, b_id))
        if key not in self._duration_cache:
            self._distance(a_id, b_id, a_coord, b_coord)
        return self._duration_cache[key]

    def _prefetch_distances(
        self,
        current_id: int,
        current_coord: tuple[float, float],
        candidates: list[PlannedStop],
        coords: dict[int, tuple[float, float]],
    ) -> None:
        """有 amap 客户端时，批量调用 distance_matrix 预热当前站到未缓存候选站的距离。"""
        if self._amap is None or not hasattr(self._amap, "distance_matrix"):
            return
        pending: list[tuple[int, tuple[float, float]]] = []
        for candidate in candidates:
            cand_coord = coords.get(candidate.landmark_id)
            if cand_coord is None:
                continue
            key = (min(current_id, candidate.landmark_id), max(current_id, candidate.landmark_id))
            if key not in self._cache:
                pending.append((candidate.landmark_id, cand_coord))
        if len(pending) < 2:
            return
        try:
            dest_lng, dest_lat = wgs84_to_gcj02(current_coord[1], current_coord[0])
            dest_gcj02 = f"{dest_lng:.6f},{dest_lat:.6f}"
            origins_gcj02: list[str] = []
            for _, coord in pending:
                lng, lat = wgs84_to_gcj02(coord[1], coord[0])
                origins_gcj02.append(f"{lng:.6f},{lat:.6f}")
            matrix = self._amap.distance_matrix(origins_gcj02, dest_gcj02, mode=1)
        except Exception:
            return
        for row in matrix or []:
            origin_idx = int(row.get("origin_id") or 0) - 1
            if origin_idx < 0 or origin_idx >= len(pending):
                continue
            cand_id, _ = pending[origin_idx]
            distance = float(row.get("distance_meters") or 0)
            if distance <= 0:
                continue
            raw_seconds = float(row.get("duration_seconds") or 0)
            key = (min(current_id, cand_id), max(current_id, cand_id))
            self._cache[key] = distance
            if distance > 2000 and raw_seconds > 0:
                # >2km 结合车行耗时 + 5 分钟上下车缓冲
                self._duration_cache[key] = self._round_travel_minutes(raw_seconds / 60.0 + 5.0, distance)
            else:
                self._duration_cache[key] = self._estimate_travel_minutes(distance)

    def _measure_leg(self, a: tuple[float, float], b: tuple[float, float]) -> tuple[float, int]:
        if self._amap is not None:
            try:
                # 库内坐标是 WGS-84，高德接口要求 GCJ-02，必须显式转换。
                a_lng, a_lat = wgs84_to_gcj02(a[1], a[0])
                b_lng, b_lat = wgs84_to_gcj02(b[1], b[0])
                origin_str = f"{a_lng:.6f},{a_lat:.6f}"
                dest_str = f"{b_lng:.6f},{b_lat:.6f}"
                result = self._amap.walking_distance(origin_str, dest_str)
                if result and result.get("distance_meters"):
                    distance = float(result["distance_meters"])
                    raw_seconds = result.get("duration_seconds")
                    # 2 公里内按步行时长；超过 2 公里优先结合驾车/城市交通估算
                    if distance <= 2000 and raw_seconds:
                        minutes = self._round_travel_minutes(float(raw_seconds) / 60.0, distance)
                    else:
                        minutes = self._estimate_urban_transit_minutes(origin_str, dest_str, distance)
                    return distance, minutes
            except Exception:
                pass
        distance = haversine_meters(a, b)
        return distance, self._estimate_travel_minutes(distance)

    def _estimate_urban_transit_minutes(
        self, origin_gcj02: str, dest_gcj02: str, distance_meters: float
    ) -> int:
        if self._amap is not None and hasattr(self._amap, "driving_route"):
            try:
                drive = self._amap.driving_route(origin_gcj02, dest_gcj02)
                if drive and drive.get("duration_seconds"):
                    return self._round_travel_minutes(
                        float(drive["duration_seconds"]) / 60.0 + 5.0,
                        distance_meters,
                    )
            except Exception:
                pass
        return self._estimate_travel_minutes(distance_meters)

    @staticmethod
    def _round_travel_minutes(raw_minutes: float, distance_meters: float) -> int:
        """极近站点（<250m，如相邻院落）不强加缓冲；其余按 5 分钟步长向上取整。"""
        if distance_meters < 250:
            return 0
        rounded = int(((raw_minutes + 4.999) // 5) * 5)
        return max(5, rounded)

    @classmethod
    def _estimate_travel_minutes(cls, distance_meters: float) -> int:
        """根据两站距离估算通勤分钟数（步长 5 分钟）。"""
        if distance_meters < 250:
            return 0
        if distance_meters <= 2000:
            # 步行：按 1.3 倍路网系数、约 75 米/分钟估算
            raw_minutes = (distance_meters * 1.3) / 75.0
            return cls._round_travel_minutes(raw_minutes, distance_meters)
        # 2 公里以上：按城市交通约 25 km/h（417 米/分钟）+ 10 分钟候车/停车衔接
        raw_minutes = (distance_meters * 1.25) / 417.0 + 10.0
        return cls._round_travel_minutes(raw_minutes, distance_meters)

    def _reassign_time_slots(
        self,
        stops: tuple[PlannedStop, ...],
        coords: dict[int, tuple[float, float]],
    ) -> tuple[PlannedStop, ...]:
        cursor_minutes = 9 * 60
        result: list[PlannedStop] = []
        previous_id: int | None = None
        for stop in stops:
            if previous_id is not None:
                cursor_minutes += self._travel_minutes(previous_id, stop.landmark_id, coords)
            hours, minutes = divmod(cursor_minutes, 60)
            result.append(replace(stop, time_slot=f"{hours:02d}:{minutes:02d}"))
            cursor_minutes += stop.planned_minutes
            previous_id = stop.landmark_id
        return tuple(result)
