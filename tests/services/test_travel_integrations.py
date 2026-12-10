import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from app.integrations.amap_web_service import AmapConfigurationError, AmapWebService
from app.integrations.meituan_travel_mcp import MeituanMcpError, MeituanMcpUnavailable, MeituanTravelMcp


def test_amap_web_service_parses_poi_without_exposing_key():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/place/text"
        assert request.url.params["keywords"] == "应县木塔"
        assert request.url.params["city"] == "朔州"
        assert request.url.params["citylimit"] == "true"
        assert request.url.params["offset"] == "10"
        assert request.url.params["extensions"] == "base"
        return httpx.Response(200, json={"status": "1", "pois": [{"id": "poi-1", "name": "应县木塔", "address": "山西省朔州市", "location": "113.1,39.5"}]})

    client = AmapWebService("test-key", transport=httpx.MockTransport(handler))
    pois = client.search_poi("应县木塔", "朔州")

    assert pois[0].poi_id == "poi-1"
    assert pois[0].location == "113.1,39.5"


def test_amap_web_service_parses_poi_reference_cost_when_details_are_requested():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["extensions"] == "all"
        return httpx.Response(200, json={"status": "1", "pois": [{"id": "poi-1", "name": "酒店", "address": "地址", "biz_ext": {"cost": "258", "rating": "4.6"}}]})

    poi = AmapWebService("test-key", transport=httpx.MockTransport(handler)).search_poi("酒店", "开封", include_details=True)[0]
    assert poi.reference_cost == 258
    assert poi.rating == 4.6


def test_amap_web_service_uses_cost_field_for_walking_duration():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v5/direction/walking"
        assert request.url.params["show_fields"] == "cost"
        return httpx.Response(200, json={"status": "1", "route": {"paths": [{"distance": "860", "cost": {"duration": "720"}}]}})

    result = AmapWebService("test-key", transport=httpx.MockTransport(handler)).walking_distance("116.1,39.1", "116.2,39.2")
    assert result == {"distance_meters": 860, "duration_seconds": 720}


def test_amap_web_service_rejects_empty_poi_keywords():
    with pytest.raises(ValueError, match="keywords"):
        AmapWebService("test-key").search_poi("  ")


def test_amap_web_service_requires_key():
    with pytest.raises(AmapConfigurationError):
        AmapWebService(None).geocode("山西省朔州市")


def test_meituan_adapter_uses_official_skill_raw_json_contract(monkeypatch):
    adapter = MeituanTravelMcp("test-token", executable=None)
    monkeypatch.setattr(adapter, "_executable", None)
    monkeypatch.setattr("app.integrations.meituan_travel_mcp.find_cached_entrypoint", lambda version: None)
    with pytest.raises(MeituanMcpUnavailable, match="npx"):
        adapter.query("北京", "酒店")

    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, '{"content":"北京行程建议"}', "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = MeituanTravelMcp("test-token", executable="npx", prefer_local=False).query("北京", "北京两日游", origin_query="我想去北京两日游")

    command, kwargs = calls[0]
    assert command == [
        # 固定版本，禁止 @latest 漂移（升级需人工验证后修改常量）
        "npx", "--yes", "@meituan-travel/ht-ai@0.0.6", "query", "--query", "北京两日游",
        "--origin-query", "我想去北京两日游", "--channel", "meituan-developer", "--city", "北京", "-o", "json",
    ]
    assert kwargs["env"]["MEITUAN_HT_TOKEN"] == "test-token"
    assert kwargs["env"]["MEITUAN_RAW_JSON"] == "1"
    assert result.content == "北京行程建议"
    assert result.raw_json == {"content": "北京行程建议"}


def test_meituan_adapter_hides_raw_npm_output(monkeypatch):
    """npm 环境失败要归并为可读提示：不回显几十行日志与本机路径。"""
    adapter = MeituanTravelMcp("test-token", executable="npx", prefer_local=False)
    npm_log = (
        "npm error code EPERM\n"
        "npm error syscall open\n"
        "npm error path C:\\Users\\Administrator\\AppData\\Local\\npm-cache\\_cacache\\tmp\\x\n"
        "npm error FetchError: Invalid response body while trying to fetch "
        "https://registry.npmjs.org/@meituan-travel%2fht-ai: EPERM: operation not permitted\n"
        "npm error A complete log of this run can be found in: C:\\Users\\Administrator\\npm-cache\\_logs\n"
    )
    monkeypatch.setattr(
        subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", npm_log),
    )

    with pytest.raises(MeituanMcpUnavailable) as excinfo:
        adapter.query("北京", "两日游")

    message = str(excinfo.value)
    assert "npm error" not in message
    assert "C:\\Users" not in message
    assert "基础规划" in message


def test_meituan_adapter_classifies_vendor_auth_timeout_and_bad_json(monkeypatch):
    adapter = MeituanTravelMcp("test-token", executable="npx", timeout_seconds=1, prefer_local=False)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 3, "", "auth failed"))
    with pytest.raises(MeituanMcpUnavailable, match="Token"):
        adapter.query("北京", "两日游")

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "not-json", ""))
    with pytest.raises(MeituanMcpError, match="JSON"):
        adapter.query("北京", "两日游")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(MeituanMcpError, match="超时"):
        adapter.query("北京", "两日游")


def test_meituan_failure_keeps_only_vendor_error_code_and_message(monkeypatch):
    """厂商返回 JSON 错误时只保留 code/message，不回显查询词与整段结构。"""
    adapter = MeituanTravelMcp("test-token", executable="npx", prefer_local=False)
    output = (
        "🔍 查询中: 北京 - 我计划从石家庄出发，去滹沱河 2 天旅行\n"
        '{ "status": "error", "error": { "code": "E_API_ERROR", "message": "Bad Request" } }\n'
    )
    monkeypatch.setattr(
        subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", output),
    )

    with pytest.raises(MeituanMcpError) as excinfo:
        adapter.query("北京", "两日游")

    message = str(excinfo.value)
    assert "E_API_ERROR" in message and "Bad Request" in message
    assert "我计划从石家庄出发" not in message
    assert "🔍" not in message


def test_meituan_vendor_error_with_exit_code_zero_is_not_treated_as_plan(monkeypatch):
    """退出码 0 但 JSON 里 status=error：不能把错误体当成行程内容。"""
    adapter = MeituanTravelMcp("test-token", executable="npx", prefer_local=False)
    payload = '{"status":"error","error":{"code":"E_API_ERROR","message":"Bad Request"}}'
    monkeypatch.setattr(
        subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, payload, ""),
    )

    with pytest.raises(MeituanMcpError, match="E_API_ERROR"):
        adapter.query("北京", "两日游")


def test_meituan_cli_bypasses_local_proxy_for_vendor_host(monkeypatch):
    """接口域名必须绕过本机代理，否则网关会回 400；npm 自身的代理保持不动。"""
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:60196")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    captured = {}

    def fake_run(command, **kwargs):
        captured.update(kwargs["env"])
        return subprocess.CompletedProcess(command, 0, '{"content":"ok"}', "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    MeituanTravelMcp("test-token", executable="npx", prefer_local=False).query("北京", "两日游")

    entries = captured["NO_PROXY"].split(",")
    assert "mcp-open-cater.meituan.com" in entries
    assert "127.0.0.1" in entries
    # 代理变量保留，避免 npm 拉包失败
    assert captured["HTTPS_PROXY"] == "http://127.0.0.1:60196"


def _fake_installed_skill(tmp_path: Path, version: str = "0.0.6") -> Path:
    package = tmp_path / "npm-cache" / "_npx" / "abc" / "node_modules" / "@meituan-travel" / "ht-ai"
    (package / "dist").mkdir(parents=True, exist_ok=True)
    (package / "dist" / "index.js").write_text("// stub", encoding="utf-8")
    (package / "package.json").write_text(
        f'{{"name":"@meituan-travel/ht-ai","version":"{version}"}}', encoding="utf-8"
    )
    return package / "dist" / "index.js"


def test_meituan_prefers_installed_skill_and_never_calls_npx(monkeypatch, tmp_path):
    """装了同版本 Skill 就直接 node 跑：npm 缓存坏了也不影响。"""
    entry = _fake_installed_skill(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.chdir(tmp_path)
    # 只认 tmp 里的假包，避免开发机真实的 .vendor / npm 缓存干扰断言
    monkeypatch.setattr(
        "app.integrations.meituan_travel_mcp.skill_roots",
        lambda: [tmp_path / "npm-cache" / "_npx"],
    )
    monkeypatch.setattr(shutil, "which", lambda name: "C:/node/node.exe" if name == "node" else None)

    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[0].lower().endswith("npx"):
            raise AssertionError("不应调用 npx")
        return subprocess.CompletedProcess(command, 0, '{"content":"周边行程建议"}', "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MeituanTravelMcp("test-token", executable="npx").query("北京", "两日游")

    assert result.content == "周边行程建议"
    assert len(calls) == 1
    assert calls[0][1] == str(entry)
    assert calls[0][2] == "query"


def test_meituan_uses_npx_when_no_installed_skill(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(shutil, "which", lambda name: "C:/node/node.exe" if name == "node" else None)
    monkeypatch.setattr("app.integrations.meituan_travel_mcp.skill_roots", lambda: [])

    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, '{"content":"npx 结果"}', "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MeituanTravelMcp("test-token", executable="npx").query("北京", "两日游")

    assert result.content == "npx 结果"
    assert calls[0][0] == "npx"
    assert calls[0][1] == "--yes"
