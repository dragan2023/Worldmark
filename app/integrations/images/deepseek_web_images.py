"""基于 DeepSeek 网页检索与抓取（/v1/tools/search + /v1/tools/fetch）的合规地标找图引擎。

定位：作为 Wikimedia Commons 的补充通道，解决国内冷门古建、县域景点、新近影视/游戏
取景地在海外开源图库中缺图的痛点，同时严格执行：
1. 商用版权图库黑名单强拦截（视觉中国、东方 IC、全景网、Getty 等绝不抓取）；
2. 权威域优先排序（政府/文旅局官网 *.gov.cn、开源图库、百科、博物馆官网优先）；
3. 过滤非实景图（logo/icon/avatar/qrcode/svg/gif 等）；
4. 保留出处链接与分级版权说明，最终仍由管理员审核把关。
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urljoin, urlparse

from app.integrations.images.base import ImageCandidate, ImageSearchResult
from app.integrations.search.base import SearchConfigurationError, SearchProviderError
from app.integrations.search.deepseek_web_search import DeepSeekWebSearchProvider

logger = logging.getLogger("app.integrations.images.deepseek_web")

# 高侵权风险商用图库黑名单（页面域名与图片 CDN 域名均拦截）
BLOCKED_IMAGE_DOMAINS: tuple[str, ...] = (
    "vcg.com",
    "cfp.cn",
    "dfic.cn",
    "icphoto.cn",
    "quanjing.com",
    "699pic.com",
    "58pic.com",
    "nipic.com",
    "veer.com",
    "hellorf.com",
    "stock.tuchong.com",
    "gettyimages.com",
    "shutterstock.com",
    "istockphoto.com",
    "alamy.com",
    "depositphotos.com",
    "dreamstime.com",
    "123rf.com",
    "fotolia.com",
)

# 开源免授权图库白名单
OPEN_LICENSE_DOMAINS: tuple[str, ...] = (
    "wikimedia.org",
    "wikipedia.org",
    "unsplash.com",
    "pexels.com",
    "pixabay.com",
)

# 明显非实景图的 URL 关键词或后缀
_NON_PHOTO_URL_TOKENS = (
    "logo",
    "favicon",
    "avatar",
    "icon",
    "qrcode",
    "qr_code",
    "erweima",
    "banner",
    "watermark",
    "sprite",
    "emoji",
    "loading",
    "placeholder",
    "/ads/",
    "/ad/",
)
_BLOCKED_EXTENSIONS = (".svg", ".gif", ".ico", ".bmp", ".tiff")
_MD_IMAGE_PATTERN = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+|//[^)\s]+|/[^)\s]+)(?:\s+\"[^\"]*\")?\)")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def is_blocked_domain(url: str) -> bool:
    host = _host(url)
    if not host:
        return True
    return any(host == domain or host.endswith(f".{domain}") for domain in BLOCKED_IMAGE_DOMAINS)


def _source_priority(url: str) -> int:
    """数值越小优先级越高。"""
    host = _host(url)
    if any(host == d or host.endswith(f".{d}") for d in OPEN_LICENSE_DOMAINS):
        return 0
    if host.endswith(".gov.cn") or ".gov." in host:
        return 1
    if "museum" in host or "baike." in host or "wiki" in host:
        return 2
    return 3


def _license_label(page_url: str, image_url: str) -> str:
    combined_hosts = (_host(page_url), _host(image_url))
    if any(
        h == d or h.endswith(f".{d}")
        for h in combined_hosts
        for d in OPEN_LICENSE_DOMAINS
    ):
        return "开源许可（来源见链接）"
    if any(h.endswith(".gov.cn") or ".gov." in h for h in combined_hosts):
        return "官方公开资料（来源见链接，审核确认）"
    return "网络公开资料（版权待审核确认）"


def _is_usable_image_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if is_blocked_domain(url):
        return False
    lower_path = parsed.path.lower()
    if any(lower_path.endswith(ext) for ext in _BLOCKED_EXTENSIONS):
        return False
    lower_full = url.lower()
    if any(token in lower_full for token in _NON_PHOTO_URL_TOKENS):
        return False
    return True


def extract_markdown_images(markdown: str, page_url: str, page_title: str) -> list[ImageCandidate]:
    """从 DeepSeek /v1/tools/fetch 返回的 Markdown 正文中抽取合规图片候选。"""
    results: list[ImageCandidate] = []
    seen: set[str] = set()
    for match in _MD_IMAGE_PATTERN.finditer(markdown or ""):
        alt = match.group(1).strip()
        raw_url = match.group(2).strip()
        full_url = f"https:{raw_url}" if raw_url.startswith("//") else urljoin(page_url, raw_url)
        if full_url in seen or not _is_usable_image_url(full_url):
            continue
        seen.add(full_url)
        results.append(
            ImageCandidate(
                image_url=full_url,
                title=alt or page_title or "地标实景图",
                source_page_url=page_url,
                license=_license_label(page_url, full_url),
                artist=_host(page_url) or None,
            )
        )
    return results


class DeepSeekWebImageProvider:
    """利用 DeepSeek /v1/tools/search + /v1/tools/fetch 召回合规地标实景图。"""

    name = "deepseek_web_images"

    def __init__(
        self,
        api_key: str | None,
        base_url: str | None = None,
        *,
        trust_env: bool = False,
        search_provider: DeepSeekWebSearchProvider | None = None,
        max_pages_to_fetch: int = 3,
    ) -> None:
        self._search = search_provider or (
            DeepSeekWebSearchProvider(api_key, base_url, trust_env=trust_env) if api_key else None
        )
        self._max_pages = max(1, min(max_pages_to_fetch, 6))

    def search(self, query: str, count: int = 6) -> ImageSearchResult:
        if self._search is None:
            return ImageSearchResult(request_id=None, candidates=())
        try:
            search_result = self._search.search(f"{query} 实景 照片 旅游", count=8)
        except (SearchConfigurationError, SearchProviderError) as exc:
            logger.warning("deepseek_web_images search_failed query=%s reason=%s", query[:40], str(exc)[:120])
            return ImageSearchResult(request_id=None, candidates=())

        safe_refs = [ref for ref in search_result.references if ref.url and not is_blocked_domain(ref.url)]
        safe_refs.sort(key=lambda ref: _source_priority(ref.url))

        candidates: list[ImageCandidate] = []
        seen_urls: set[str] = set()
        for ref in safe_refs[: self._max_pages]:
            try:
                page = self._search.fetch(ref.url)
            except (SearchConfigurationError, SearchProviderError):
                continue
            for item in extract_markdown_images(page.content, ref.url, page.title or ref.title):
                if item.image_url in seen_urls:
                    continue
                seen_urls.add(item.image_url)
                candidates.append(item)
                if len(candidates) >= count:
                    break
            if len(candidates) >= count:
                break

        return ImageSearchResult(request_id=search_result.request_id, candidates=tuple(candidates))
