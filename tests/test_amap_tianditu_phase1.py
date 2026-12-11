"""Phase 1（P0）高德 JS API 2.0 + 国家天地图双合规地图与导航全链路验收测试。"""

from __future__ import annotations

import json
import re

import httpx
from pydantic import SecretStr

from app.api.amap_proxy import _build_target_url
from app.core.auth import create_access_token
from app.core.config import Settings, get_settings
from app.integrations.amap_web_service import AmapWebService
from app.models.enums import IPType, MembershipTier
from app.scripts.backfill_gcj02_coordinates import backfill_gcj02
from app.services.amap_nav import build_amap_navigation_url
from app.services.companion_service import CompanionService
from app.services.geocoding import GeocodingService
from tests.factories import create_landmark, create_member


# =====================================================================
# 测试 1：locations 双坐标读写、GeocodingService.geocode_with_gcj02 与幂等回填
# =====================================================================


def test_location_dual_coords_geocoding_and_idempotent_backfill(db_session):
    cn_lm = create_landmark(db_session, landmark_name="故宫博物院", ip_type=IPType.LITERATURE)
    cn_lm.location.country_code = "CN"
    cn_lm.location.latitude = 39.9163
    cn_lm.location.longitude = 116.3972
    cn_lm.location.gcj02_latitude = None
    cn_lm.location.gcj02_longitude = None
    cn_lm.location.adcode = "110101"
    cn_lm.location.amap_poi_id = "B000A8UIN8"

    jp_lm = create_landmark(db_session, landmark_name="浅草寺", ip_type=IPType.LITERATURE)
    jp_lm.location.country_code = "JP"
    jp_lm.location.latitude = 35.7148
    jp_lm.location.longitude = 139.7967
    jp_lm.location.gcj02_latitude = None
    jp_lm.location.gcj02_longitude = None
    db_session.commit()

    assert cn_lm.location.adcode == "110101"
    assert cn_lm.location.amap_poi_id == "B000A8UIN8"

    # 首次回填应更新 2 条记录：境内计算偏移 GCJ-02，境外保持与 WGS-84 一致
    updated_first = backfill_gcj02(db_session)
    assert updated_first == 2

    db_session.refresh(cn_lm.location)
    db_session.refresh(jp_lm.location)
    assert cn_lm.location.gcj02_latitude is not None
    assert cn_lm.location.gcj02_longitude is not None
    assert cn_lm.location.gcj02_latitude != cn_lm.location.latitude
    assert cn_lm.location.gcj02_longitude != cn_lm.location.longitude
    assert jp_lm.location.gcj02_latitude == round(35.7148, 6)
    assert jp_lm.location.gcj02_longitude == round(139.7967, 6)

    # 二次运行必须幂等（更新 0 条）
    updated_second = backfill_gcj02(db_session)
    assert updated_second == 0

    # GeocodingService.geocode_with_gcj02 境内外行为
    def amap_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "1", "geocodes": [{"location": "116.397428,39.90923"}]})

    def nominatim_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"lat": "35.7148", "lon": "139.7967"}])

    geocoder = GeocodingService(
        "demo-amap-key",
        amap_transport=httpx.MockTransport(amap_handler),
        nominatim_transport=httpx.MockTransport(nominatim_handler),
    )

    cn_pair = geocoder.geocode_with_gcj02("CN", "天安门", "北京市")
    assert cn_pair is not None
    (wgs_lat, wgs_lng), (gcj_lat, gcj_lng) = cn_pair
    assert gcj_lat == 39.90923
    assert gcj_lng == 116.397428
    assert abs(wgs_lat - gcj_lat) > 0.0001

    jp_pair = geocoder.geocode_with_gcj02("JP", "Senso-ji", "Tokyo")
    assert jp_pair is not None
    (jp_wgs_lat, jp_wgs_lng), (jp_gcj_lat, jp_gcj_lng) = jp_pair
    assert (jp_wgs_lat, jp_wgs_lng) == (jp_gcj_lat, jp_gcj_lng) == (35.7148, 139.7967)


# =====================================================================
# 测试 2：/_AMapService 安全代理路由（503 / jscode 注入 / 白名单 / 防 SSRF）
# =====================================================================


def test_amap_proxy_security_and_forwarding(client, app, monkeypatch):
    # 未配置 AMAP_JS_SECURITY_CODE 时返回 503
    app.dependency_overrides[get_settings] = lambda: Settings(amap_js_security_code=None)
    missing = client.get("/_AMapService/v4/map/styles?key=demo")
    assert missing.status_code == 503

    # 非法路径 / SSRF 防护返回 400
    for bad_path in ("../etc/passwd", "http://evil.com/x", "foo@bar", "a\\b"):
        try:
            _build_target_url(bad_path)
        except Exception as exc:  # noqa: BLE001
            assert getattr(exc, "status_code", None) == 400
        else:
            raise AssertionError(f"Expected 400 for {bad_path}")

    # 配置后正确注入真实 jscode 并转发至高德白名单主机
    captured: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def request(self, method, url, params=None, headers=None, content=None):
            captured.append({"method": method, "url": url, "params": dict(params or {})})
            return httpx.Response(200, json={"ok": True, "url": url}, headers={"content-type": "application/json"})

    monkeypatch.setattr("app.api.amap_proxy.httpx.AsyncClient", FakeAsyncClient)
    app.dependency_overrides[get_settings] = lambda: Settings(
        amap_js_security_code=SecretStr("real-secret-jscode"),
    )

    res_styles = client.get("/_AMapService/v4/map/styles?key=jskey&jscode=spoofed")
    assert res_styles.status_code == 200
    assert captured[-1]["url"] == "https://webapi.amap.com/v4/map/styles"
    assert captured[-1]["params"]["jscode"] == "real-secret-jscode"
    assert captured[-1]["params"]["key"] == "jskey"

    res_vec = client.get("/_AMapService/v3/vectormap?key=jskey")
    assert res_vec.status_code == 200
    assert captured[-1]["url"] == "https://fmap01.amap.com/v3/vectormap"
    assert captured[-1]["params"]["jscode"] == "real-secret-jscode"

    res_rest = client.get("/_AMapService/v3/geocode/geo?address=beijing")
    assert res_rest.status_code == 200
    assert captured[-1]["url"] == "https://restapi.amap.com/v3/geocode/geo"
    assert captured[-1]["params"]["jscode"] == "real-secret-jscode"


# =====================================================================
# 测试 3：/maps/literature 页面与 /api/v1/maps/landmarks 接口
# =====================================================================


def test_literature_map_page_and_landmarks_api(client, app, db_session):
    lm = create_landmark(db_session, landmark_name="鲁迅故里", ip_type=IPType.LITERATURE)
    lm.location.country_code = "CN"
    lm.location.latitude = 29.9958
    lm.location.longitude = 120.5861
    lm.location.gcj02_latitude = None
    lm.location.gcj02_longitude = None
    db_session.commit()

    # /api/v1/maps/landmarks 返回双坐标与 country_code
    api_res = client.get("/api/v1/maps/landmarks?ip_type=literature")
    assert api_res.status_code == 200
    items = api_res.json()["items"]
    assert len(items) == 1
    assert items[0]["country_code"] == "CN"
    assert items[0]["gcj02_latitude"] is not None
    assert items[0]["gcj02_longitude"] is not None
    assert items[0]["gcj02_latitude"] != items[0]["latitude"]

    member = create_member(db_session, MembershipTier.LITE)

    # 1) 全空配置返回 503
    empty_settings = Settings(amap_js_api_key=None, tianditu_tk=None, map_tile_url=None)
    app.dependency_overrides[get_settings] = lambda: empty_settings
    client.cookies.set("ip_landmark_access_token", create_access_token(member.id, empty_settings))
    res_empty = client.get("/maps/literature")
    assert res_empty.status_code == 503

    # 2) 仅配 amap_js_api_key 返回 200，且绝不泄露 security_code 或包含 OSM 版权强依赖
    amap_settings = Settings(
        amap_js_api_key=SecretStr("amap-js-key-only"),
        amap_js_security_code=SecretStr("top-secret-never-leak"),
        tianditu_tk=None,
        map_tile_url=None,
    )
    app.dependency_overrides[get_settings] = lambda: amap_settings
    client.cookies.set("ip_landmark_access_token", create_access_token(member.id, amap_settings))
    res_amap = client.get("/maps/literature")
    assert res_amap.status_code == 200
    assert 'id="map-runtime-config"' in res_amap.text
    assert "amap_js_security_code" not in res_amap.text
    assert "top-secret-never-leak" not in res_amap.text
    assert "OpenStreetMap contributors" not in res_amap.text
    assert "openstreetmap.org" not in res_amap.text

    match = re.search(r'<script type="application/json" id="map-runtime-config">(.*?)</script>', res_amap.text, re.S)
    assert match is not None
    parsed_cfg = json.loads(match.group(1))
    assert parsed_cfg["has_amap"] is True
    assert parsed_cfg["has_tianditu"] is False
    assert "amap_js_security_code" not in parsed_cfg

    # 3) 仅配 tianditu_tk 返回 200
    tdt_settings = Settings(
        amap_js_api_key=None,
        amap_js_security_code=None,
        tianditu_tk=SecretStr("tianditu-tk-only"),
        map_tile_url=None,
    )
    app.dependency_overrides[get_settings] = lambda: tdt_settings
    client.cookies.set("ip_landmark_access_token", create_access_token(member.id, tdt_settings))
    res_tdt = client.get("/maps/literature")
    assert res_tdt.status_code == 200
    assert 'id="map-runtime-config"' in res_tdt.text
    assert "OpenStreetMap contributors" not in res_tdt.text


# =====================================================================
# 测试 4：build_amap_navigation_url 与 companion_service.build_offline_pack
# =====================================================================


def test_navigation_url_and_offline_pack(client, db_session):
    # 显式传入 GCJ-02 坐标时优先使用 GCJ-02 且 coordinate=gaode
    url_gcj = build_amap_navigation_url(
        39.9087,
        116.3975,
        "故宫",
        gcj02_lat=39.9101,
        gcj02_lng=116.4038,
        country_code="CN",
    )
    assert url_gcj is not None
    assert url_gcj.startswith("https://uri.amap.com/navigation?to=116.403800,39.910100,")
    assert "coordinate=gaode" in url_gcj
    assert "callnative=1" in url_gcj

    # 仅提供 WGS-84 坐标时也会自动转换为 GCJ-02 并生成 coordinate=gaode
    url_wgs_fallback = build_amap_navigation_url(39.9087, 116.3975, "天安门", country_code="CN")
    assert url_wgs_fallback is not None
    assert "coordinate=gaode" in url_wgs_fallback
    assert "116.397500,39.908700" not in url_wgs_fallback

    # companion_service.build_offline_pack 产出正确导航链接
    member = create_member(db_session, MembershipTier.FREE)
    member.role = "level1"
    lm = create_landmark(db_session, landmark_name="岳阳楼", ip_type=IPType.LITERATURE)
    lm.location.country_code = "CN"
    lm.location.latitude = 29.3819
    lm.location.longitude = 113.1249
    lm.location.gcj02_latitude = 29.3792
    lm.location.gcj02_longitude = 113.1301
    db_session.commit()

    headers = {"Authorization": f"Bearer {create_access_token(member.id)}"}
    created = client.post(
        "/api/v1/itineraries",
        json={
            "title": "洞庭诗旅",
            "origin_city": "长沙",
            "start_date": "2026-12-20",
            "end_date": "2026-12-21",
            "must_visit_landmark_ids": [lm.id],
        },
        headers=headers,
    )
    assert created.status_code == 200
    itinerary_id = created.json()["id"]

    pack = CompanionService(db_session).build_offline_pack(member.id, itinerary_id)
    nav_url = pack["days"][0]["stops"][0]["amap_navigation_url"]
    assert nav_url.startswith("https://uri.amap.com/navigation?to=113.130100,29.379200,")
    assert "coordinate=gaode" in nav_url
    assert "callnative=1" in nav_url


# =====================================================================
# 测试 5：AmapWebService.walking_polyline / driving_polyline
# =====================================================================


def test_amap_web_service_walking_and_driving_polyline():
    def handler(request: httpx.Request) -> httpx.Response:
        if "direction/walking" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "route": {
                        "paths": [
                            {
                                "distance": "820",
                                "cost": {"duration": "615"},
                                "steps": [
                                    {"polyline": "116.39,39.90;116.395,39.905"},
                                    {"polyline": "116.395,39.905;116.40,39.91"},
                                ],
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {
                    "paths": [
                        {
                            "distance": "5400",
                            "cost": {"duration": "720"},
                            "steps": [
                                {"polyline": "116.30,39.90;116.35,39.92;116.40,39.95"},
                            ],
                        }
                    ]
                },
            },
        )

    ws = AmapWebService("demo-key", transport=httpx.MockTransport(handler))

    walk = ws.walking_polyline("116.39,39.90", "116.40,39.91")
    assert walk == {
        "distance_meters": 820,
        "duration_seconds": 615,
        "polyline": [[116.39, 39.9], [116.395, 39.905], [116.4, 39.91]],
    }

    drive = ws.driving_polyline("116.30,39.90", "116.40,39.95")
    assert drive == {
        "distance_meters": 5400,
        "duration_seconds": 720,
        "polyline": [[116.3, 39.9], [116.35, 39.92], [116.4, 39.95]],
    }
