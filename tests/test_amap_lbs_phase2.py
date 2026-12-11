"""Phase 2 后端 LBS 深度引擎与持久化缓存守卫单元测试。"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import httpx
from pydantic import SecretStr

from app.core.auth import create_access_token
from app.core.config import Settings, get_settings
from app.integrations.amap_web_service import AmapWebService
from app.models.amap_cache import AmapApiCache
from app.models.enums import IPType, MembershipTier
from app.models.itinerary import Itinerary, ItineraryDay, ItineraryStop
from app.services.amap_cache import (
    TTL_DISTRICT,
    TTL_NEARBY_POI,
    TTL_ROUTE_DISTANCE,
    TTL_WEATHER,
    AmapCacheStore,
)
from app.services.companion_service import CompanionService
from app.services.itinerary_exports import ItineraryExportService
from app.services.mock_itinerary_generator import PlannedStop
from app.services.qr_svg import render_qr_svg
from app.services.route_optimizer import RouteOptimizer
from app.services.static_map_service import StaticMapService
from tests.factories import create_landmark, create_member


def test_amap_cache_store_ttl_and_get_or_fetch(db_session):
    store = AmapCacheStore(db_session)
    assert store.default_ttl("v5/place/around") == TTL_NEARBY_POI
    assert store.default_ttl("v3/weather/weatherInfo") == TTL_WEATHER
    assert store.default_ttl("v3/distance") == TTL_ROUTE_DISTANCE
    assert store.default_ttl("v3/config/district") == TTL_DISTRICT

    calls = 0

    def fetcher():
        nonlocal calls
        calls += 1
        return {"city": "北京", "temp": "22"}

    first = store.get_or_fetch("weather:bj", "v3/weather/weatherInfo", fetcher)
    second = store.get_or_fetch("weather:bj", "v3/weather/weatherInfo", fetcher)
    assert first == {"city": "北京", "temp": "22"}
    assert second == first
    assert calls == 1

    # 模拟过期后重新拉取
    row = db_session.query(AmapApiCache).filter_by(cache_key="weather:bj").one()
    row.expires_at = datetime.now(UTC) - timedelta(seconds=10)
    db_session.commit()

    assert store.get("weather:bj") is None
    third = store.get_or_fetch("weather:bj", "v3/weather/weatherInfo", fetcher)
    assert third == first
    assert calls == 2


def test_amap_web_service_phase2_methods():
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen_paths.append(path)
        if path == "/v3/distance":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "results": [
                        {"origin_id": "1", "dest_id": "1", "distance": "1500", "duration": "320"},
                        {"origin_id": "2", "dest_id": "1", "distance": "4200", "duration": "680"},
                    ],
                },
            )
        if path == "/v5/direction/driving":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "route": {
                        "taxi_cost": "24",
                        "paths": [
                            {
                                "distance": "5200",
                                "cost": {"duration": "900", "tolls": "0"},
                                "steps": [{"polyline": "116.39,39.90;116.40,39.91"}],
                            }
                        ],
                    },
                },
            )
        if path == "/v5/direction/transit/integrated":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "route": {
                        "transits": [
                            {
                                "distance": "6400",
                                "cost": {"duration": "1500", "transit_fee": "4"},
                                "segments": [
                                    {"walking": {"distance": "320", "polyline": "116.39,39.90;116.392,39.901"}},
                                    {
                                        "bus": {
                                            "buslines": [
                                                {
                                                    "name": "地铁1号线(古城-环球度假区)",
                                                    "polyline": "116.392,39.901;116.41,39.91",
                                                }
                                            ]
                                        }
                                    },
                                ],
                            }
                        ]
                    },
                },
            )
        if path == "/v5/direction/bicycling":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "route": {
                        "paths": [
                            {
                                "distance": "2300",
                                "duration": "540",
                                "steps": [{"polyline": "116.39,39.90;116.395,39.905"}],
                            }
                        ]
                    },
                },
            )
        if path == "/v3/geocode/regeo":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "regeocode": {
                        "formatted_address": "北京市东城区景山前街4号",
                        "addressComponent": {
                            "province": "北京市",
                            "city": [],
                            "district": "东城区",
                            "adcode": "110101",
                            "township": "东华门街道",
                        },
                        "pois": [
                            {
                                "id": "B000A8UIN8",
                                "name": "故宫博物院",
                                "address": "景山前街4号",
                                "distance": "35",
                                "location": "116.397029,39.917839",
                            }
                        ],
                    },
                },
            )
        if path == "/v3/assistant/inputtips":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "tips": [
                        {
                            "id": "B000A8UIN8",
                            "name": "故宫博物院",
                            "address": "景山前街4号",
                            "district": "北京市东城区",
                            "location": "116.397029,39.917839",
                            "adcode": "110101",
                        }
                    ],
                },
            )
        if path == "/v3/weather/weatherInfo":
            ext = request.url.params.get("extensions")
            if ext == "all":
                return httpx.Response(
                    200,
                    json={
                        "status": "1",
                        "forecasts": [
                            {
                                "city": "东城区",
                                "adcode": "110101",
                                "province": "北京",
                                "reporttime": "2026-12-11 11:00:00",
                                "casts": [{"date": "2026-12-11", "dayweather": "晴", "daytemp": "8", "nighttemp": "-2"}],
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "lives": [{"city": "东城区", "adcode": "110101", "province": "北京", "weather": "晴", "temperature": "6"}],
                },
            )
        if path == "/v3/staticmap":
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nfake-png", headers={"content-type": "image/png"})
        if path == "/v3/config/district":
            return httpx.Response(
                200,
                json={"status": "1", "districts": [{"adcode": "110000", "name": "北京市", "level": "province"}]},
            )
        if path == "/v5/place/around":
            # 模拟 v5 无权限，触发优雅降级 v3
            return httpx.Response(200, json={"status": "0", "info": "USERKEY_PLAT_NOMATCH"})
        if path == "/v3/place/around":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "pois": [
                        {
                            "id": "POI001",
                            "name": "四季民福烤鸭店",
                            "address": "南池子大街11号",
                            "location": "116.401,39.915",
                            "biz_ext": {"cost": "168", "rating": "4.8"},
                        }
                    ],
                },
            )
        return httpx.Response(404)

    client = AmapWebService("demo-key", transport=httpx.MockTransport(handler))

    matrix = client.distance_matrix(["116.39,39.90", "116.41,39.92"], "116.40,39.91")
    assert len(matrix) == 2
    assert matrix[0]["distance_meters"] == 1500

    drive = client.driving_route("116.39,39.90", "116.40,39.91")
    assert drive is not None and drive["taxi_cost"] == 24 and len(drive["polyline"]) == 2

    transit = client.transit_route("116.39,39.90", "116.41,39.91", "北京")
    assert transit is not None and transit["transit_fee"] == 4.0 and "地铁1号线" in transit["segments_summary"]

    bike = client.bicycling_route("116.39,39.90", "116.395,39.905")
    assert bike is not None and bike["distance_meters"] == 2300

    regeo = client.reverse_geocode(116.397029, 39.917839)
    assert regeo is not None and regeo["adcode"] == "110101" and regeo["nearest_poi"]["name"] == "故宫博物院"

    tips = client.input_tips("故宫", city="北京")
    assert len(tips) == 1 and tips[0]["name"] == "故宫博物院"

    weather = client.weather_info("110101")
    assert weather is not None and weather["live"]["weather"] == "晴" and len(weather["forecasts"]) == 1

    png = client.static_map_image(["mid,0x1f6f50,1:116.397,39.917"])
    assert png.startswith(b"\x89PNG")

    districts = client.district_info("北京")
    assert len(districts) == 1 and districts[0]["adcode"] == "110000"

    around = client.search_around("116.397,39.917", keywords="美食")
    assert len(around) == 1 and around[0].name == "四季民福烤鸭店" and around[0].reference_cost == 168
    assert "/v5/place/around" in seen_paths and "/v3/place/around" in seen_paths


def test_route_optimizer_prefetch_distance_matrix():
    class FakeAmap:
        def __init__(self):
            self.matrix_calls = 0
            self.walking_calls = 0

        def distance_matrix(self, origins_gcj02, destination_gcj02, *, mode=1):
            self.matrix_calls += 1
            return [
                {"origin_id": 1, "dest_id": 1, "distance_meters": 5200, "duration_seconds": 720},
                {"origin_id": 2, "dest_id": 1, "distance_meters": 900, "duration_seconds": 180},
            ]

        def walking_distance(self, origin, destination):
            self.walking_calls += 1
            return {"distance_meters": 1000, "duration_seconds": 720}

    fake = FakeAmap()
    optimizer = RouteOptimizer(amap=fake)
    stops = (
        PlannedStop(landmark_id=1, time_slot="09:00", planned_minutes=90, selection_reason="起点"),
        PlannedStop(landmark_id=2, time_slot="11:00", planned_minutes=60, selection_reason="远点"),
        PlannedStop(landmark_id=3, time_slot="13:00", planned_minutes=60, selection_reason="近点"),
    )
    coords = {
        1: (39.9163, 116.3972),
        2: (39.9600, 116.4500),
        3: (39.9200, 116.4010),
    }
    ordered = optimizer.optimize_day(stops, coords)
    assert [s.landmark_id for s in ordered] == [1, 3, 2]
    assert fake.matrix_calls == 1
    assert fake.walking_calls == 1


def test_static_map_service_disk_cache_and_export(db_session, tmp_path):
    user = create_member(db_session, tier=MembershipTier.PREMIUM)
    lm1 = create_landmark(db_session, landmark_name="景山公园", ip_type=IPType.LITERATURE)
    lm1.location.latitude, lm1.location.longitude = 39.924, 116.396
    lm2 = create_landmark(db_session, landmark_name="北海公园", ip_type=IPType.LITERATURE)
    lm2.location.latitude, lm2.location.longitude = 39.925, 116.388

    itinerary = Itinerary(
        user_id=user.id,
        title="北京中轴线巡礼",
        destination_city="北京",
        start_date=date(2026, 12, 11),
        end_date=date(2026, 12, 11),
        daily_hours=8,
        input_snapshot={},
        candidate_landmark_ids=[],
        used_landmark_ids=[],
        generator_version="test-v1",
    )
    db_session.add(itinerary)
    db_session.flush()
    day = ItineraryDay(itinerary_id=itinerary.id, day_number=1, itinerary_date=date(2026, 12, 11), summary="第一天")
    db_session.add(day)
    db_session.flush()
    db_session.add(ItineraryStop(itinerary_day_id=day.id, landmark_id=lm1.id, stop_order=1, time_slot="09:00", planned_minutes=90, selection_reason="核心"))
    db_session.add(ItineraryStop(itinerary_day_id=day.id, landmark_id=lm2.id, stop_order=2, time_slot="11:00", planned_minutes=90, selection_reason="延伸"))
    db_session.commit()
    db_session.refresh(day)

    api_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal api_calls
        api_calls += 1
        return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nmock-static-map", headers={"content-type": "image/png"})

    amap = AmapWebService("demo-key", transport=httpx.MockTransport(handler))
    static_svc = StaticMapService(amap, output_dir=tmp_path)

    url1 = static_svc.get_or_create_day_map(day)
    url2 = static_svc.get_or_create_day_map(day)
    assert url1 is not None and url1.startswith("/static-maps/") and url1.endswith(".png")
    assert url2 == url1
    assert api_calls == 1

    # 无 Key 且未落盘时安全返回 None
    no_key_svc = StaticMapService(None, output_dir=tmp_path / "empty")
    assert no_key_svc.get_or_create_day_map(day) is None

    # 离线包返回 static_map_url 与 weather_hint 字段
    pack = CompanionService(db_session, settings=Settings(amap_web_service_api_key=None)).build_offline_pack(user.id, itinerary.id)
    assert "static_map_url" in pack["days"][0]
    assert "weather_hint" in pack["days"][0]

    # 导出 HTML 不报错
    html_file = ItineraryExportService(db_session).export_html(itinerary)
    assert b"<!doctype html>" in html_file.content


def test_lbs_api_endpoints_and_qr_svg(client, db_session, monkeypatch):
    user = create_member(db_session, tier=MembershipTier.PREMIUM)
    token = create_access_token(user.id, get_settings())
    headers = {"Authorization": f"Bearer {token}"}

    lm = create_landmark(db_session, landmark_name="故宫博物院", ip_type=IPType.LITERATURE)
    lm.location.latitude, lm.location.longitude = 39.9163, 116.3972
    itinerary = Itinerary(
        user_id=user.id,
        title="北京巡礼测试",
        destination_city="北京",
        start_date=date(2026, 12, 11),
        end_date=date(2026, 12, 11),
        daily_hours=8,
        input_snapshot={},
        candidate_landmark_ids=[],
        used_landmark_ids=[],
        generator_version="test-v1",
    )
    db_session.add(itinerary)
    db_session.flush()
    day = ItineraryDay(itinerary_id=itinerary.id, day_number=1, itinerary_date=date(2026, 12, 11), summary="Day1")
    db_session.add(day)
    db_session.flush()
    db_session.add(ItineraryStop(itinerary_day_id=day.id, landmark_id=lm.id, stop_order=1, time_slot="09:00", planned_minutes=90, selection_reason="核心"))
    db_session.commit()

    # 1. inputtips < 2 字直接跳过不调用高德
    resp_short = client.get("/api/v1/lbs/inputtips?keywords=故", headers=headers)
    assert resp_short.status_code == 200
    assert resp_short.json()["skipped"] is True

    # 2. 注入模拟高德密钥并拦截外部调用验证缓存命中
    from app.api import lbs as lbs_api

    upstream_calls = 0

    class MockAmap:
        def input_tips(self, keywords, city=None):
            nonlocal upstream_calls
            upstream_calls += 1
            return [{"poi_id": "1", "name": "故宫博物院", "address": "景山前街4号", "district": "东城区", "location": "116.397,39.917", "adcode": "110101"}]

        def reverse_geocode(self, lng, lat):
            nonlocal upstream_calls
            upstream_calls += 1
            return {"formatted_address": "北京市东城区", "province": "北京市", "city": "北京市", "district": "东城区", "adcode": "110101", "township": "", "nearest_poi": None}

        def weather_info(self, city, extensions="all"):
            nonlocal upstream_calls
            upstream_calls += 1
            return {"city": city, "adcode": "110101", "province": "北京", "reporttime": "2026-12-11", "live": {"weather": "晴", "temperature": "8"}, "forecasts": []}

        def search_around(self, location_gcj02, keywords=None, types=None, radius=1500, page_size=10):
            nonlocal upstream_calls
            upstream_calls += 1
            return ()

    monkeypatch.setattr(lbs_api, "_resolve_amap_client", lambda db, member, settings: MockAmap())

    r1 = client.get("/api/v1/lbs/inputtips?keywords=故宫&city=北京", headers=headers)
    r2 = client.get("/api/v1/lbs/inputtips?keywords=故宫&city=北京", headers=headers)
    assert r1.status_code == 200 and r1.json()["cache_hit"] is False
    assert r2.status_code == 200 and r2.json()["cache_hit"] is True

    regeo = client.get("/api/v1/lbs/regeo?lng=116.3972&lat=39.9163&coord_type=wgs84", headers=headers)
    assert regeo.status_code == 200 and regeo.json()["adcode"] == "110101"

    weather = client.get("/api/v1/lbs/weather?city=北京", headers=headers)
    assert weather.status_code == 200 and weather.json()["live"]["weather"] == "晴"

    nearby = client.get("/api/v1/lbs/nearby?lng=116.3972&lat=39.9163&category=food", headers=headers)
    assert nearby.status_code == 200 and nearby.json()["category"] == "food"
    assert upstream_calls == 4

    # 3. static-maps 与 share-qr
    monkeypatch.setattr(
        "app.api.lbs.KeyResolutionService.effective_settings",
        lambda self, member, s: Settings(amap_web_service_api_key=SecretStr("")),
    )
    sm_resp = client.get(f"/api/v1/lbs/itineraries/{itinerary.id}/static-maps", headers=headers)
    assert sm_resp.status_code == 200
    assert sm_resp.json()["days"][0]["day_number"] == 1

    qr_resp = client.get(f"/api/v1/lbs/itineraries/{itinerary.id}/share-qr", headers=headers)
    assert qr_resp.status_code == 200
    qr_data = qr_resp.json()
    assert qr_data["navigation_url"].startswith("https://uri.amap.com/navigation")
    assert qr_data["qr_svg"].startswith("<svg")
    assert "<rect" in render_qr_svg("https://uri.amap.com/navigation?to=116.397,39.917,test")
