import httpx
import pytest

from app.integrations.amap_web_service import AmapWebService
from app.services.mock_itinerary_generator import PlannedStop
from app.services.route_optimizer import RouteOptimizer, haversine_meters


def _stop(landmark_id: int, minutes: int = 60) -> PlannedStop:
    return PlannedStop(landmark_id=landmark_id, time_slot="09:00", planned_minutes=minutes, selection_reason="r")


def test_haversine_orders_stops_by_nearest_neighbour():
    coords = {1: (39.0, 113.0), 2: (39.01, 113.01), 3: (40.0, 116.0)}
    optimized = RouteOptimizer(None).optimize_day((_stop(1), _stop(3), _stop(2)), coords)
    assert [stop.landmark_id for stop in optimized] == [1, 2, 3]


def test_keeps_first_stop_fixed():
    coords = {1: (39.0, 113.0), 2: (39.01, 113.01), 3: (40.0, 116.0)}
    optimized = RouteOptimizer(None).optimize_day((_stop(1), _stop(2), _stop(3)), coords)
    assert optimized[0].landmark_id == 1


def test_uses_lodging_anchor_as_the_first_stop_when_available():
    coords = {1: (39.0, 113.0), 2: (39.01, 113.01), 3: (40.0, 116.0)}
    optimized = RouteOptimizer(None).optimize_day((_stop(3), _stop(1), _stop(2)), coords, start_coord=(39.001, 113.001))
    assert [stop.landmark_id for stop in optimized] == [1, 2, 3]


def test_reassigns_time_slots_in_new_order():
    coords = {1: (0.0, 0.0), 2: (0.001, 0.001), 3: (0.002, 0.002)}
    stops = (_stop(1, 60), _stop(2, 90), _stop(3, 30))
    optimized = RouteOptimizer(None).optimize_day(stops, coords)
    assert [stop.time_slot for stop in optimized] == ["09:00", "10:00", "11:30"]


def test_amap_walking_uses_gcj02_lng_lat_format():
    """库内坐标是 WGS-84，高德接口要 GCJ-02：必须转换且保持 lng,lat 顺序。"""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v5/direction/walking"
        seen.append((request.url.params["origin"], request.url.params["destination"]))
        return httpx.Response(200, json={"status": "1", "route": {"paths": [{"distance": "200", "cost": {"duration": "180"}}]}})

    amap = AmapWebService("key", transport=httpx.MockTransport(handler))
    optimizer = RouteOptimizer(amap)
    coords = {1: (39.0, 113.0), 2: (39.01, 113.01), 3: (40.0, 116.0)}
    optimizer.optimize_day((_stop(1), _stop(2), _stop(3)), coords)

    assert seen
    origin_lng, origin_lat = (float(part) for part in seen[0][0].split(","))
    assert abs(origin_lng - 113.0) < 0.01 and abs(origin_lat - 39.0) < 0.01
    assert (origin_lng, origin_lat) != (113.0, 39.0)  # 已偏移，未直接透传 WGS-84


def test_falls_back_to_haversine_when_amap_fails():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"status": "0"})

    amap = AmapWebService("key", transport=httpx.MockTransport(handler))
    optimizer = RouteOptimizer(amap)
    coords = {1: (39.0, 113.0), 2: (39.01, 113.01), 3: (40.0, 116.0)}
    optimized = optimizer.optimize_day((_stop(1), _stop(3), _stop(2)), coords)
    assert [stop.landmark_id for stop in optimized] == [1, 2, 3]


def test_haversine_meters_sanity():
    beijing = (39.9042, 116.4074)
    shanghai = (31.2304, 121.4737)
    distance = haversine_meters(beijing, shanghai)
    assert 1_000_000 < distance < 1_200_000


def test_reassign_time_slots_includes_inter_stop_travel_time():
    """相距约 8 公里的两站之间必须留出通勤时间，不能无缝瞬移。"""
    coords = {1: (39.9042, 116.4074), 2: (39.9760, 116.4074)}
    stops = (_stop(1, 90), _stop(2, 60))
    optimized = RouteOptimizer(None).optimize_day(stops, coords)
    assert optimized[0].time_slot == "09:00"
    # 第一站 09:00-10:30，相距约 8km 需 30~40 分钟通勤，第二站应晚于 10:50
    h, m = (int(part) for part in optimized[1].time_slot.split(":"))
    assert h * 60 + m >= 10 * 60 + 50


def test_route_optimizer_provider_haversine_respects_config(db_session):
    from app.core.config import Settings
    from app.services.itinerary_planner import ItineraryPlannerService

    service = ItineraryPlannerService(
        db_session,
        Settings(amap_web_service_api_key="fake-amap-key", route_optimizer_provider="haversine"),
    )
    assert service._build_optimizer()._amap is None

    auto_service = ItineraryPlannerService(
        db_session,
        Settings(amap_web_service_api_key="fake-amap-key", route_optimizer_provider="auto"),
    )
    assert auto_service._build_optimizer()._amap is not None
