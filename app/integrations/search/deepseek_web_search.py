"""Client for DeepSeek's Search & Fetch API.

``POST /v1/tools/search`` 返回排序后的网页引用，``POST /v1/tools/fetch``
把网页转成 Markdown 正文。两者与聊天接口共用同一个 ``DEEPSEEK_API_KEY``，
因此一个密钥同时覆盖「生成」与「联网检索」两条链路。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import httpx

from app.integrations.search.base import (
    SearchConfigurationError,
    SearchProviderError,
    SearchReference,
    SearchResult,
)

# 接口硬限制：query 为 1～128 个 Unicode 字符。
_MAX_QUERY_CHARS = 128

# DeepSeek 搜索/抓取接口的错误码说明（见官方「网页搜索与抓取」文档）。
_STATUS_MESSAGES = {
    400: "DeepSeek 检索请求参数不合法。",
    401: "DeepSeek API Key 缺失或无效，请到「个人密钥」页检查。",
    402: "DeepSeek 账户余额不足，检索已停止。",
    403: "DeepSeek 拒绝抓取该网页。",
    404: "DeepSeek 未能取到该网页正文。",
    408: "DeepSeek 检索请求超时，请稍后重试。",
    413: "DeepSeek 检索请求体过大。",
    429: "DeepSeek 检索请求过于频繁（超出 QPS 限制），请稍后重试。",
    500: "DeepSeek 检索服务内部错误，请稍后重试。",
    504: "DeepSeek 检索上游超时，请稍后重试。",
}


def _status_message(status_code: int) -> str:
    return _STATUS_MESSAGES.get(status_code, f"DeepSeek 检索请求失败（HTTP {status_code}）。")


@dataclass(frozen=True)
class FetchedPage:
    """One page converted to Markdown by ``/v1/tools/fetch``."""

    title: str
    content: str


class DeepSeekWebSearchProvider:
    """Retrieve ranked web references and page content from DeepSeek."""

    name = "deepseek_web_search"
    default_base_url = "https://api.deepseek.com"

    def __init__(
        self,
        api_key: str | None,
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
        trust_env: bool = False,
    ) -> None:
        self._api_key = api_key
        self._base_url = (base_url or self.default_base_url).rstrip("/")
        self._transport = transport
        self._trust_env = trust_env

    def search(self, query: str, count: int = 8) -> SearchResult:
        if not self._api_key:
            raise SearchConfigurationError("DEEPSEEK_API_KEY is not configured.")
        payload = {
            "query": " ".join(query.split())[:_MAX_QUERY_CHARS],
            "count": max(1, min(count, 50)),
            # 只要 summary（600～800 字，给模型阅读）；正文按需另行 fetch。
            "need_content": False,
        }
        body = self._post("/v1/tools/search", payload)
        results = body.get("results") or []
        return SearchResult(
            request_id=None,
            references=tuple(self._parse_reference(item) for item in results),
        )

    def fetch(self, url: str) -> FetchedPage:
        if not self._api_key:
            raise SearchConfigurationError("DEEPSEEK_API_KEY is not configured.")
        body = self._post("/v1/tools/fetch", {"url": url})
        return FetchedPage(
            title=str(body.get("title") or ""),
            content=str(body.get("content") or ""),
        )

    def _post(self, path: str, payload: Mapping[str, object]) -> Mapping[str, object]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=20.0, transport=self._transport, trust_env=self._trust_env) as client:
                response = client.post(self._base_url + path, headers=headers, json=dict(payload))
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise SearchProviderError(_status_message(exc.response.status_code)) from exc
        except httpx.HTTPError as exc:
            raise SearchProviderError(
                "无法连接 DeepSeek 检索服务，请检查网络或代理设置。"
            ) from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise SearchProviderError("DeepSeek 返回了无法解析的响应。") from exc
        if not isinstance(body, Mapping):
            raise SearchProviderError("DeepSeek 返回了无法解析的响应。")
        return body

    @staticmethod
    def _parse_reference(item: Mapping[str, object]) -> SearchReference:
        title = str(item.get("title") or "Untitled source")
        url = str(item.get("url") or "")
        text = str(item.get("summary") or item.get("snippet") or "")
        return SearchReference(title=title, url=url, snippet=text or None)
