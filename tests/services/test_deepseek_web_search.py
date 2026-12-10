import json

import httpx
import pytest

from app.core.config import Settings
from app.integrations.search.base import (
    SearchConfigurationError,
    SearchProviderError,
    SearchReference,
    SearchResult,
)
from app.integrations.search.deepseek_web_search import DeepSeekWebSearchProvider
from app.services.search_discovery import SearchDiscoveryService


def test_deepseek_provider_uses_tools_search_payload():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["payload"] = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(200, json={
            "results": [{
                "rerank_score": 2.1,
                "title": "官方来源",
                "url": "https://example.org",
                "snippet": "短摘要",
                "summary": "长摘要（模型阅读）",
                "content": "",
                "site_name": "Example",
                "date": None,
                "authority": 3,
            }],
        })

    provider = DeepSeekWebSearchProvider("test-key", transport=httpx.MockTransport(handler))
    result = provider.search('"示例游戏" 取景地 官方')

    assert captured["url"] == "https://api.deepseek.com/v1/tools/search"
    assert captured["payload"] == {
        "query": '"示例游戏" 取景地 官方',
        "count": 8,
        "need_content": False,
    }
    assert result.references[0].url == "https://example.org"
    # 优先把 summary 交给模型；缺失时才退回 snippet
    assert result.references[0].snippet == "长摘要（模型阅读）"


def test_deepseek_provider_truncates_query_to_api_limit():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"results": []})

    DeepSeekWebSearchProvider("k", transport=httpx.MockTransport(handler)).search("字" * 300)

    assert len(captured["payload"]["query"]) == 128


def test_deepseek_provider_requires_local_key():
    with pytest.raises(SearchConfigurationError):
        DeepSeekWebSearchProvider(None).search("test")


def test_deepseek_fetch_returns_markdown():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/v1/tools/fetch")
        assert json.loads(request.content) == {"url": "https://example.org/a"}
        return httpx.Response(200, json={"title": "标题", "content": "# 正文"})

    page = DeepSeekWebSearchProvider("k", transport=httpx.MockTransport(handler)).fetch("https://example.org/a")

    assert (page.title, page.content) == ("标题", "# 正文")


def test_deepseek_provider_reports_upstream_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    with pytest.raises(SearchProviderError):
        DeepSeekWebSearchProvider("k", transport=httpx.MockTransport(handler)).search("x")


def test_discovery_records_references_without_daily_quota(db_session):
    class FakeProvider:
        name = "fake"

        def __init__(self) -> None:
            self._call_number = 0

        def search(self, query: str) -> SearchResult:
            self._call_number += 1
            return SearchResult(f"request-{self._call_number}", (SearchReference("官方来源", "https://example.org", "摘要"),))

    service = SearchDiscoveryService(db_session, settings=Settings(), provider=FakeProvider())
    search_run = service.discover("{作品名称} 官方", "示例作品 官方")
    second = service.discover("{作品名称} 官方", "第二个查询")

    assert search_run.result_count == 1
    assert search_run.references[0].url == "https://example.org"
    assert second.id != search_run.id


def test_search_status_errors_are_readable():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    with pytest.raises(SearchProviderError, match="Key"):
        DeepSeekWebSearchProvider("k", transport=httpx.MockTransport(handler)).search("x")


def test_settings_search_and_planner_resolution():
    # 默认全部回落主 LLM 配置
    base = Settings(deepseek_api_key="sk-main", deepseek_base_url="https://api.deepseek.com", deepseek_model="deepseek-flash")
    assert base.effective_planner_model == "deepseek-flash"
    assert base.effective_search_api_key.get_secret_value() == "sk-main"
    assert base.effective_search_base_url == "https://api.deepseek.com"

    # 配置独立检索密钥与分级规划模型时，主 LLM 可切第三方服务商而不影响 DeepSeek 官方检索
    split = Settings(
        deepseek_api_key="sk-third-party",
        deepseek_base_url="https://api.siliconflow.cn/v1",
        deepseek_model="Qwen/Qwen2.5-72B-Instruct",
        deepseek_planner_model="deepseek-v4-pro",
        deepseek_search_api_key="sk-ds-search",
    )
    assert split.effective_planner_model == "deepseek-v4-pro"
    assert split.effective_search_api_key.get_secret_value() == "sk-ds-search"
    assert split.effective_search_base_url == "https://api.deepseek.com"

    # 显式指定自定义检索网关地址
    custom = Settings(
        deepseek_api_key="sk-main",
        deepseek_search_api_key="sk-ds-search",
        deepseek_search_base_url="https://search-gateway.internal",
    )
    assert custom.effective_search_base_url == "https://search-gateway.internal"


def test_enrichment_and_price_completion_forward_search_base_url_and_trust_env():
    from app.services.travel_enrichment import TravelEnrichmentService
    from app.services.travel_price_completion import TravelPriceCompletionService

    enrichment = TravelEnrichmentService(
        None,
        search_api_key="sk-search",
        search_base_url="https://proxy.example.com/",
        trust_env=True,
    )
    assert enrichment._search is not None
    assert enrichment._search._base_url == "https://proxy.example.com"
    assert enrichment._search._trust_env is True

    completion = TravelPriceCompletionService(
        None,
        search_api_key="sk-search",
        search_base_url="https://proxy.example.com/",
        trust_env=True,
    )
    assert completion._search is not None
    assert completion._search._base_url == "https://proxy.example.com"
    assert completion._search._trust_env is True
