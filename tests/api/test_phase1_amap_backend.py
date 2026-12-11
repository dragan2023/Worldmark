from __future__ import annotations

import json

import httpx
from pydantic import SecretStr

from app.api.amap_proxy import _build_target_url
from app.core.config import Settings, get_settings
from app.integrations.amap_web_service import AmapWebService
from app.services.amap_nav import build_amap_navigation_url
from app.services.geocoding import GeocodingService
from app.services.landmark_catalog import CatalogFilters
from app.services.map_config import build_map_config
from app.services.map_data import MapDataService
from tests.factories import create_landmark


def test_amap_proxy_requires_security_code(client, app):
    settings = Settings(amap_js_security_code=None)
    app.dependency_overrides[get_settings] = lambda: settings

    res = client.get("/_AMapService/v4/map/styles?key=demo")
    assert res.status_code == 503


def test_amap_proxy_target_url_mapping_and_ssrf_guard():
    assert _build_target_url("v4/map/styles") == "https://webapi.amap.com/v4/map/styles"
    assert _build_target_url("v3/vectormap") == "https://fmap01.amap.com/v3/vectormap"
    assert _build_target_url("v3/geocode/geo") == "https://restapi.amap.com/v3/geocode/geo"

    for bad in ("../etc/passwd", "http://evil.com/x", "foo@bar"):
        try:
            _build_target_url(bad)
        except Exception as exc:  # noqa: BLE001
            assert getattr(exc, "status_code", None) == 400
        else:
            raise AssertionError(f"Expected 400 for {bad}")


def test_build_map_config_never_exposes_security_code():
    settings = Settings(
        amap_js_api_key=SecretStr("js-key-demo"),
        amap_js_security_code=SecretStr("super-secret-jscode"),
        tianditu_tk=SecretStr("tdt-demo"),
    )
    cfg = build_map_config(settings)
    assert cfg["has_amap"] is True
    assert cfg["has_tianditu"] is True
    assert cfg["amap_service_host"] == "/_AMapService"
    assert "amap_js_security_code" not in cfg
    assert "super-secret-jscode" not in json.dumps(cfg)


def test_geocoding_with_gcj02_preserves_amap_raw_gcj02():
    def amap_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "1", "geocodes": [{"location": "116.397428,39.90923"}]})

    service = GeocodingService("test-key", amap_transport=httpx.MockTransport(amap_handler))
    pair = service.geocode_with_gcj02("CN", "天安门", "北京市")
    assert pair is not None
    (wgs_lat, wgs_lng), (gcj_lat, gcj_lng) = pair
    assert gcj_lat == 39.90923
    assert gcj_lng == 116.397428
    assert abs(wgs_lat - gcj_lat) > 0.0001
    assert abs(wgs_lng - gcj_lng) > 0.0001


def test_amap_web_service_polyline_and_safe_fallback():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {
                    "paths": [
                        {
                            "distance": "1250",
                            "cost": {"duration": "900"},
                            "steps": [
                                {"polyline": "116.39,39.90;116.395,39.905"},
                                {"polyline": "116.395,39.905;116.40,39.91"},
                            ],
                        }
                    ]
                },
            },
        )

    ws = AmapWebService("key", transport=httpx.MockTransport(handler))
    res = ws.walking_polyline("116.39,39.90", "116.40,39.91")
    assert res is not None
    assert res["distance_meters"] == 1250
    assert res["duration_seconds"] == 900
    assert res["polyline"] == [[116.39, 39.9], [116.395, 39.905], [116.4, 39.91]]

    no_key = AmapWebService(None)
    assert no_key.walking_polyline("116.39,39.90", "116.40,39.91") is None
    assert no_key.driving_polyline("116.39,39.90", "116.40,39.91") is None


def test_map_data_and_navigation_url_dual_coords(db_session):
    landmark = create_landmark(db_session)
    landmark.location.country_code = "CN"
    landmark.location.latitude = 39.9087
    landmark.location.longitude = 116.3975
    landmark.location.gcj02_latitude = None
    landmark.location.gcj02_longitude = None
    db_session.commit()

    markers = MapDataService(db_session).list_markers(CatalogFilters())
    assert len(markers) == 1
    marker = markers[0]
    assert marker.country_code == "CN"
    assert marker.gcj02_latitude is not None
    assert marker.gcj02_longitude is not None
    assert marker.gcj02_latitude != marker.latitude

    nav = build_amap_navigation_url(39.9087, 116.3975, "故宫", country_code="CN")
    assert nav is not None
    assert nav.startswith("https://uri.amap.com/navigation?to=")
    assert "coordinate=gaode" in nav
