"""Phase 2 ~ Phase 4 高德全栈 LBS、AI 空间工具链、Loca 2.0 作品地图与离线包综合验收测试。"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
from pydantic import SecretStr
from sqlalchemy import select

from app.core.auth import create_access_token
from app.core.config import Settings, get_settings
from app.integrations.amap_web_service import AmapServiceError, AmapWebService
from app.models.amap_cache import AmapApiCache
from app.models.enums import IPType, MembershipTier
from app.models.itinerary import Itinerary, ItineraryDay, ItineraryStop
from app.services.amap_agent_tools import AMAP_OPENAI_TOOLS, AmapAgentToolkit
from app.services.amap_cache import AmapCacheStore, build_amap_cache_key
from app.services.companion_service import CompanionService
from tests.factories import create_landmark, create_member


# =====================================================================
# 1. AmapApiCache 读写、命中复用与 TTL 过期
# =====================================================================


def test_amap_cache_store_read_write_hit_and_ttl_expiry(db_session):
    store = AmapCacheStore(db_session)
    cache_key = build_amap_cache_key("v3/weather/weatherInfo", city="杭州", extensions="all")

    calls = 0

    def fetcher():
        nonlocal calls
        calls += 1
        return {"city": "杭州市", "live": {"weather": "晴", "temperature": "22"}}

    # 首次未命中，调用 fetcher 并落库
    payload1, hit1 = store.get_or_fetch_with_status(
        cache_key, "v3/weather/weatherInfo", fetcher, ttl_seconds=3600
    )
    assert hit1 is False
    assert calls == 1
    assert payload1["city"] == "杭州市"

    # 二次命中缓存，不再调用 fetcher
    payload2, hit2 = store.get_or_fetch_with_status(
        cache_key, "v3/weather/weatherInfo", fetcher, ttl_seconds=3600
    )
    assert hit2 is True
    assert calls == 1
    assert payload2 == payload1

    # 人为将 expires_at 调为过去时间，验证 TTL 过期后失效并重新拉取
    row = db_session.scalar(select(AmapApiCache).where(AmapApiCache.cache_key == cache_key))
    assert row is not None
    row.expires_at = datetime.now(UTC) - timedelta(seconds=10)
    db_session.commit()

    assert store.get(cache_key) is None
    payload3, hit3 = store.get_or_fetch_with_status(
        cache_key, "v3/weather/weatherInfo", fetcher, ttl_seconds=3600
    )
    assert hit3 is False
    assert calls == 2
    assert payload3["city"] == "杭州市"


# =====================================================================
# 2. AmapWebService 新增方法 mock 响应解析与异常降级
# =====================================================================


def test_amap_web_service_phase2_methods_and_degradation():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/v3/distance"):
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "results": [
                        {"origin_id": "1", "dest_id": "1", "distance": "1250", "duration": "320"},
                        {"origin_id": "2", "dest_id": "1", "distance": "3400", "duration": "780"},
                    ],
                },
            )
        if path.endswith("/v5/direction/driving"):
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
        if path.endswith("/v5/direction/transit/integrated"):
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "route": {
                        "transits": [
                            {
                                "distance": "6800",
                                "cost": {"duration": "1500", "transit_fee": "4.0"},
                                "segments": [
                                    {"walking": {"distance": "240", "polyline": "116.39,39.90;116.395,39.905"}},
                                    {
                                        "bus": {
                                            "buslines": [
                                                {"name": "地铁1号线(古城-四惠东)", "polyline": "116.395,39.905;116.42,39.91"}
                                            ]
                                        }
                                    },
                                ],
                            }
                        ]
                    },
                },
            )
        if path.endswith("/v3/geocode/regeo"):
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
                                "distance": "45",
                                "location": "116.397029,39.917839",
                            }
                        ],
                    },
                },
            )
        if path.endswith("/v3/assistant/inputtips"):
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
        if path.endswith("/v3/weather/weatherInfo"):
            ext = request.url.params.get("extensions")
            if ext == "all":
                return httpx.Response(
                    200,
                    json={
                        "status": "1",
                        "forecasts": [
                            {
                                "city": "北京市",
                                "adcode": "110000",
                                "province": "北京",
                                "reporttime": "2026-12-11 11:00:00",
                                "casts": [
                                    {
                                        "date": "2026-12-11",
                                        "dayweather": "晴",
                                        "nightweather": "多云",
                                        "daytemp": "8",
                                        "nighttemp": "-2",
                                    }
                                ],
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "lives": [{"city": "北京市", "weather": "晴", "temperature": "6"}],
                },
            )
        if path.endswith("/v3/staticmap"):
            return httpx.Response(
                200,
                content=b"\x89PNG\r\n\x1a\nFAKE_PNG",
                headers={"content-type": "image/png"},
            )
        if path.endswith("/v5/place/around"):
            # 模拟 v5 权限不足，触发降级到 v3/place/around
            return httpx.Response(200, json={"status": "0", "info": "INSUFFICIENT_PRIVILEGES"})
        if path.endswith("/v3/place/around"):
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "pois": [
                        {
                            "id": "POI_V3_1",
                            "name": "角楼咖啡",
                            "address": "景山前街",
                            "location": "116.398,39.921",
                            "biz_ext": {"rating": "4.8", "cost": "48"},
                        }
                    ],
                },
            )
        return httpx.Response(404, json={"status": "0"})

    client = AmapWebService("demo-key", transport=httpx.MockTransport(handler))

    matrix = client.distance_matrix(["116.39,39.90", "116.41,39.92"], "116.40,39.91", mode=1)
    assert len(matrix) == 2
    assert matrix[0]["distance_meters"] == 1250

    driving = client.driving_route("116.39,39.90", "116.40,39.91")
    assert driving is not None
    assert driving["distance_meters"] == 5200
    assert driving["taxi_cost"] == 24
    assert len(driving["polyline"]) == 2

    transit = client.transit_route("116.39,39.90", "116.42,39.91", city1="北京")
    assert transit is not None
    assert transit["distance_meters"] == 6800
    assert transit["transit_fee"] == 4.0
    assert "地铁1号线" in transit["segments_summary"]

    regeo = client.reverse_geocode(116.397029, 39.917839)
    assert regeo is not None
    assert regeo["province"] == "北京市"
    assert regeo["city"] == "北京市"
    assert regeo["adcode"] == "110101"
    assert regeo["nearest_poi"]["name"] == "故宫博物院"

    tips = client.input_tips("故宫", city="北京")
    assert len(tips) == 1
    assert tips[0]["name"] == "故宫博物院"

    weather = client.weather_info("北京", extensions="all")
    assert weather is not None
    assert weather["live"]["weather"] == "晴"
    assert len(weather["forecasts"]) == 1

    img = client.static_map_image("mid,0xC83E2B,1:116.397,39.917")
    assert img.startswith(b"\x89PNG")

    # v5 失败后应优雅降级至 v3 并成功返回
    around = client.search_around("116.397,39.917", keywords="咖啡")
    assert len(around) == 1
    assert around[0].poi_id == "POI_V3_1"
    assert around[0].name == "角楼咖啡"

    # 无 Key 异常降级：路径方法安全返回 None
    no_key_client = AmapWebService("")
    assert no_key_client.driving_route("116.39,39.90", "116.40,39.91") is None
    assert no_key_client.transit_route("116.39,39.90", "116.40,39.91", "北京") is None

    # static_map_image 收到高德 JSON 错误时应抛出 AmapServiceError
    err_client = AmapWebService(
        "demo-key",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={"status": "0", "info": "INVALID_USER_KEY"},
                headers={"content-type": "application/json"},
            )
        ),
    )
    try:
        err_client.static_map_image("mid,0xC83E2B,1:116.397,39.917")
    except AmapServiceError as exc:
        assert "INVALID_USER_KEY" in str(exc)
    else:
        raise AssertionError("Expected AmapServiceError on JSON error response")


# =====================================================================
# 3. /api/v1/lbs/* 统一 REST API 与缓存复用行为
# =====================================================================


def test_lbs_api_endpoints_and_cache_reuse(client, app, db_session, monkeypatch, tmp_path):
    member = create_member(db_session, tier=MembershipTier.PREMIUM)
    lm1 = create_landmark(db_session, landmark_name="西湖断桥", ip_type=IPType.LITERATURE)
    lm1.location.country_code = "CN"
    lm1.location.city_name = "杭州市"
    lm1.location.latitude = 30.2587
    lm1.location.longitude = 120.1516
    lm1.location.gcj02_latitude = 30.2563
    lm1.location.gcj02_longitude = 120.1561

    lm2 = create_landmark(db_session, landmark_name="雷峰塔", ip_type=IPType.LITERATURE)
    lm2.location.country_code = "CN"
    lm2.location.city_name = "杭州市"
    lm2.location.latitude = 30.2312
    lm2.location.longitude = 120.1485
    lm2.location.gcj02_latitude = 30.2288
    lm2.location.gcj02_longitude = 120.1530

    itinerary = Itinerary(
        user_id=member.id,
        title="杭州诗意二日游",
        destination_city="杭州",
        start_date=date(2026, 12, 12),
        end_date=date(2026, 12, 12),
        daily_hours=8,
        input_snapshot={},
        candidate_landmark_ids=[lm1.id, lm2.id],
        used_landmark_ids=[lm1.id, lm2.id],
        generator_version="test-v1",
    )
    db_session.add(itinerary)
    db_session.flush()
    day = ItineraryDay(
        itinerary_id=itinerary.id,
        day_number=1,
        itinerary_date=date(2026, 12, 12),
        summary="西湖环线",
    )
    db_session.add(day)
    db_session.flush()
    db_session.add_all(
        [
            ItineraryStop(itinerary_day_id=day.id, landmark_id=lm1.id, stop_order=1, time_slot="09:00", planned_minutes=60, selection_reason="核心取景地"),
            ItineraryStop(itinerary_day_id=day.id, landmark_id=lm2.id, stop_order=2, time_slot="11:00", planned_minutes=90, selection_reason="经典地标"),
        ]
    )
    db_session.commit()

    demo_settings = Settings(amap_web_service_api_key=SecretStr("demo-lbs-key"))
    app.dependency_overrides[get_settings] = lambda: demo_settings
    monkeypatch.setattr(
        "app.api.lbs.KeyResolutionService.effective_settings",
        lambda self, m, s: demo_settings,
    )
    token = create_access_token(member.id, demo_settings)
    headers = {"Authorization": f"Bearer {token}"}

    upstream_counts = {"tips": 0, "regeo": 0, "weather": 0, "around": 0, "static": 0}

    def fake_tips(self, keywords: str, city: str | None = None):
        upstream_counts["tips"] += 1
        return [{"poi_id": "P1", "name": "断桥残雪", "address": "北山街", "district": "西湖区", "location": "120.156,30.256", "adcode": "330106"}]

    def fake_regeo(self, lng: float, lat: float):
        upstream_counts["regeo"] += 1
        return {"formatted_address": "浙江省杭州市西湖区", "province": "浙江省", "city": "杭州市", "district": "西湖区", "adcode": "330106", "nearest_poi": None}

    def fake_weather(self, city: str, extensions: str = "all"):
        upstream_counts["weather"] += 1
        return {
            "city": "杭州市",
            "adcode": "330100",
            "province": "浙江",
            "reporttime": "2026-12-11 11:00:00",
            "live": {"weather": "多云", "temperature": "12"},
            "forecasts": [{"date": "2026-12-12", "dayweather": "晴", "nightweather": "晴", "daytemp": "15", "nighttemp": "5"}],
        }

    def fake_around(self, location_gcj02: str, **_kwargs):
        upstream_counts["around"] += 1
        from app.integrations.amap_web_service import AmapPoi

        return (AmapPoi(poi_id="F1", name="楼外楼", address="孤山路30号", location="120.149,30.252", reference_cost=160, rating=4.7),)

    def fake_static(self, markers, paths=None, size="750*420", scale=2):
        upstream_counts["static"] += 1
        return b"\x89PNG\r\n\x1a\nSTATIC_MAP"

    monkeypatch.setattr(AmapWebService, "input_tips", fake_tips)
    monkeypatch.setattr(AmapWebService, "reverse_geocode", fake_regeo)
    monkeypatch.setattr(AmapWebService, "weather_info", fake_weather)
    monkeypatch.setattr(AmapWebService, "search_around", fake_around)
    monkeypatch.setattr(AmapWebService, "static_map_image", fake_static)
    monkeypatch.setattr("app.services.static_map_service.DEFAULT_STATIC_MAP_DIR", tmp_path / "static_maps")

    # inputtips 少于 2 字跳过外部查询
    short_tip = client.get("/api/v1/lbs/inputtips?keywords=西", headers=headers)
    assert short_tip.status_code == 200
    assert short_tip.json()["skipped"] is True

    # inputtips 两次请求验证缓存命中
    t1 = client.get("/api/v1/lbs/inputtips?keywords=断桥&city=杭州", headers=headers)
    t2 = client.get("/api/v1/lbs/inputtips?keywords=断桥&city=杭州", headers=headers)
    assert t1.status_code == 200 and t1.json()["cache_hit"] is False
    assert t2.status_code == 200 and t2.json()["cache_hit"] is True
    assert upstream_counts["tips"] == 1

    # regeo 两次请求验证缓存命中
    r1 = client.get("/api/v1/lbs/regeo?lng=120.1561&lat=30.2563&coord_type=gcj02", headers=headers)
    r2 = client.get("/api/v1/lbs/regeo?lng=120.1561&lat=30.2563&coord_type=gcj02", headers=headers)
    assert r1.status_code == 200 and r1.json()["cache_hit"] is False
    assert r2.status_code == 200 and r2.json()["cache_hit"] is True
    assert upstream_counts["regeo"] == 1

    # weather 两次请求验证缓存命中
    w1 = client.get("/api/v1/lbs/weather?city=杭州", headers=headers)
    w2 = client.get("/api/v1/lbs/weather?city=杭州", headers=headers)
    assert w1.status_code == 200 and w1.json()["cache_hit"] is False
    assert w2.status_code == 200 and w2.json()["cache_hit"] is True
    assert upstream_counts["weather"] == 1

    # nearby 两次请求验证缓存命中
    n1 = client.get("/api/v1/lbs/nearby?lng=120.1561&lat=30.2563&category=food", headers=headers)
    n2 = client.get("/api/v1/lbs/nearby?lng=120.1561&lat=30.2563&category=food", headers=headers)
    assert n1.status_code == 200 and n1.json()["cache_hit"] is False
    assert n2.status_code == 200 and n2.json()["cache_hit"] is True
    assert n2.json()["items"][0]["name"] == "楼外楼"
    assert upstream_counts["around"] == 1

    # share-qr 返回高德多点导航 URI 与 SVG 二维码
    qr_res = client.get(f"/api/v1/lbs/itineraries/{itinerary.id}/share-qr", headers=headers)
    assert qr_res.status_code == 200
    qr_body = qr_res.json()
    assert qr_body["navigation_url"].startswith("https://uri.amap.com/navigation?")
    assert "coordinate=gaode" in qr_body["navigation_url"]
    assert "<svg" in qr_body["qr_svg"]
    assert len(qr_body["days"]) == 1 and qr_body["days"][0]["stop_count"] == 2

    # static-maps 生成并按哈希复用磁盘静态图
    sm1 = client.get(f"/api/v1/lbs/itineraries/{itinerary.id}/static-maps", headers=headers)
    sm2 = client.get(f"/api/v1/lbs/itineraries/{itinerary.id}/static-maps", headers=headers)
    assert sm1.status_code == 200
    url1 = sm1.json()["days"][0]["static_map_url"]
    assert url1 is not None and url1.startswith("/static-maps/")
    assert sm2.json()["days"][0]["static_map_url"] == url1
    assert upstream_counts["static"] == 1


# =====================================================================
# 4. AmapAgentToolkit Schema 校验与执行/降级
# =====================================================================


def test_amap_agent_toolkit_schema_and_execution():
    tool_names = [item["function"]["name"] for item in AMAP_OPENAI_TOOLS]
    assert set(tool_names) == {
        "amap_geocode",
        "amap_regeo",
        "amap_search_poi",
        "amap_search_around",
        "amap_route_distance",
        "amap_weather",
        "amap_district",
    }
    for tool in AMAP_OPENAI_TOOLS:
        assert tool["type"] == "function"
        fn = tool["function"]
        assert fn["description"]
        assert fn["parameters"]["type"] == "object"
        assert "properties" in fn["parameters"]

    # 无 Key 安全降级（不抛异常）
    degraded_toolkit = AmapAgentToolkit("")
    degraded = degraded_toolkit.execute_tool("amap_weather", {"city": "北京"})
    assert degraded["ok"] is False
    assert degraded["degraded"] is True
    assert "AMAP_WEB_SERVICE_API_KEY" in degraded["error"]

    # 未知工具与非法 JSON 参数安全降级
    assert degraded_toolkit.execute_tool("unknown_tool", {})["degraded"] is True
    assert degraded_toolkit.execute_tool("amap_weather", "{bad-json")["degraded"] is True

    # Mock 执行验证
    def mock_handler(request: httpx.Request) -> httpx.Response:
        if "weatherInfo" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "forecasts": [{"city": "杭州市", "adcode": "330100", "casts": [{"date": "2026-12-11", "dayweather": "晴"}]}],
                },
            )
        if "geocode/geo" in request.url.path:
            return httpx.Response(
                200,
                json={"status": "1", "geocodes": [{"formatted_address": "浙江省杭州市西湖区", "location": "120.156,30.256", "adcode": "330106"}]},
            )
        return httpx.Response(200, json={"status": "1"})

    ok_toolkit = AmapAgentToolkit("demo-key", transport=httpx.MockTransport(mock_handler))
    res_weather = ok_toolkit.execute_tool("amap_weather", {"city": "杭州"})
    assert res_weather["ok"] is True
    assert res_weather["degraded"] is False

    res_geo = ok_toolkit.execute_tool("amap_geocode", json.dumps({"address": "西湖断桥", "city": "杭州"}))
    assert res_geo["ok"] is True
    assert res_geo["data"]["items"][0]["location"] == "120.156,30.256"


# =====================================================================
# 5. works/detail.html 注入 work-loca-map 且无密钥泄露、无 OSM 硬编码
# =====================================================================


def test_work_detail_injects_loca_map_without_secret_or_osm(client, app, db_session):
    lm1 = create_landmark(
        db_session,
        work_title="长安十二时辰",
        landmark_name="大雁塔",
        ip_type=IPType.SCREEN,
    )
    work = lm1.ip_work
    lm1.location.country_code = "CN"
    lm1.location.city_name = "西安市"
    lm1.location.latitude = 34.2194
    lm1.location.longitude = 108.9593
    lm1.location.gcj02_latitude = 34.2179
    lm1.location.gcj02_longitude = 108.9642

    lm2 = create_landmark(
        db_session,
        work_title="长安十二时辰",
        landmark_name="曲江池遗址公园",
        ip_type=IPType.SCREEN,
        ip_work=work,
    )
    lm2.location.country_code = "CN"
    lm2.location.city_name = "西安市"
    lm2.location.latitude = 34.2051
    lm2.location.longitude = 108.9831
    lm2.location.gcj02_latitude = 34.2036
    lm2.location.gcj02_longitude = 108.9880
    db_session.commit()

    secret_marker = "SUPER_SECRET_JSCODE_DO_NOT_LEAK"
    app.dependency_overrides[get_settings] = lambda: Settings(
        amap_js_api_key=SecretStr("public-js-key-demo"),
        amap_js_security_code=SecretStr(secret_marker),
    )

    resp = client.get(f"/works/{work.id}")
    assert resp.status_code == 200
    html = resp.text

    # 必须注入 work-loca-map 与 2 个巡礼点位，绝不能泄露安全密钥、绝不能含 OSM
    assert 'id="work-loca-map"' in html
    assert 'id="work-map-points"' in html
    assert 'id="map-runtime-config"' in html
    assert "work-loca-map.js" in html
    assert "大雁塔" in html and "曲江池遗址公园" in html
    assert secret_marker not in html
    assert "amap_js_security_code" not in html
    assert "openstreetmap.org" not in html.lower()
    assert "openstreetmap contributors" not in html.lower()


# =====================================================================
# 6. CompanionService.build_offline_pack 返回 static_map_url 与 weather_hint
# =====================================================================


def test_companion_offline_pack_includes_static_map_url_and_weather_hint(db_session, monkeypatch, tmp_path):
    member = create_member(db_session, tier=MembershipTier.PREMIUM)
    lm1 = create_landmark(db_session, landmark_name="平江路", ip_type=IPType.LITERATURE)
    lm1.location.country_code = "CN"
    lm1.location.city_name = "苏州市"
    lm1.location.latitude = 31.3145
    lm1.location.longitude = 120.6341
    lm1.location.gcj02_latitude = 31.3125
    lm1.location.gcj02_longitude = 120.6383

    itinerary = Itinerary(
        user_id=member.id,
        title="苏州一日漫步",
        destination_city="苏州",
        start_date=date(2026, 12, 13),
        end_date=date(2026, 12, 13),
        daily_hours=8,
        input_snapshot={},
        candidate_landmark_ids=[lm1.id],
        used_landmark_ids=[lm1.id],
        generator_version="test-v1",
    )
    db_session.add(itinerary)
    db_session.flush()
    day = ItineraryDay(
        itinerary_id=itinerary.id,
        day_number=1,
        itinerary_date=date(2026, 12, 13),
        summary="姑苏古城",
    )
    db_session.add(day)
    db_session.flush()
    db_session.add(
        ItineraryStop(itinerary_day_id=day.id, landmark_id=lm1.id, stop_order=1, time_slot="10:00", planned_minutes=90, selection_reason="核心取景地")
    )
    db_session.commit()

    monkeypatch.setattr("app.services.static_map_service.DEFAULT_STATIC_MAP_DIR", Path(tmp_path) / "static_maps")
    monkeypatch.setattr(
        AmapWebService,
        "static_map_image",
        lambda self, markers, paths=None, size="750*420", scale=2: b"\x89PNG\r\n\x1a\nOFFLINE_MAP",
    )
    monkeypatch.setattr(
        AmapWebService,
        "weather_info",
        lambda self, city, extensions="all": {
            "city": "苏州市",
            "live": {"weather": "小雨", "temperature": "11"},
            "forecasts": [{"date": "2026-12-13", "dayweather": "小雨", "nightweather": "阴", "daytemp": "13", "nighttemp": "7"}],
        },
    )

    svc = CompanionService(
        db_session,
        Settings(amap_web_service_api_key=SecretStr("demo-companion-key")),
    )
    pack = svc.build_offline_pack(member.id, itinerary.id)
    assert len(pack["days"]) == 1
    day_pack = pack["days"][0]
    assert day_pack["static_map_url"] is not None
    assert day_pack["static_map_url"].startswith("/static-maps/")
    assert day_pack["weather_hint"] is not None
    assert "小雨" in day_pack["weather_hint"]
