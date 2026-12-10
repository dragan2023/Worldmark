"""DeepSeek 多通道合规地标找图引擎单测：黑名单拦截、权威域优先与非实景图过滤。"""

from app.integrations.images.deepseek_web_images import (
    DeepSeekWebImageProvider,
    extract_markdown_images,
    is_blocked_domain,
)
from app.integrations.search.base import SearchReference, SearchResult
from app.integrations.search.deepseek_web_search import FetchedPage


def test_blocked_commercial_stock_domains_are_rejected():
    assert is_blocked_domain("https://www.vcg.com/creative/12345") is True
    assert is_blocked_domain("https://cdn.shutterstock.com/photo.jpg") is True
    assert is_blocked_domain("https://stock.tuchong.com/image/1") is True
    assert is_blocked_domain("https://www.shanxi.gov.cn/wl/xiaoxitian.html") is False


def test_extract_markdown_images_filters_logos_and_blocked_hosts():
    md = """
    ![站点 Logo](https://www.shanxi.gov.cn/static/logo.png)
    ![二维码](https://www.shanxi.gov.cn/img/qrcode.jpg)
    ![侵权图](https://img.vcg.com/real.jpg)
    ![小西天大雄宝殿实景](https://www.shanxi.gov.cn/uploads/xiaoxitian_hall.jpg)
    ![动图](https://www.shanxi.gov.cn/uploads/loading.gif)
    """
    items = extract_markdown_images(md, "https://www.shanxi.gov.cn/tour/xiaoxitian", "山西文旅")
    assert len(items) == 1
    assert items[0].image_url == "https://www.shanxi.gov.cn/uploads/xiaoxitian_hall.jpg"
    assert items[0].title == "小西天大雄宝殿实景"
    assert "官方公开资料" in (items[0].license or "")


def test_deepseek_web_image_provider_prioritizes_gov_and_open_sources():
    class FakeSearch:
        def __init__(self) -> None:
            self.fetched: list[str] = []

        def search(self, query: str, count: int = 8) -> SearchResult:
            return SearchResult(
                request_id="req-1",
                references=(
                    SearchReference("视觉中国图库", "https://www.vcg.com/xiaoxitian", "商用图"),
                    SearchReference("普通游记", "https://blog.example.com/post", "游记"),
                    SearchReference("山西省文旅厅官网", "https://wlt.shanxi.gov.cn/xiaoxitian", "官方介绍"),
                ),
            )

        def fetch(self, url: str) -> FetchedPage:
            self.fetched.append(url)
            if "gov.cn" in url:
                return FetchedPage("山西文旅", "![小西天悬塑](https://wlt.shanxi.gov.cn/pic/1.jpg)")
            return FetchedPage("游记", "![山门](https://blog.example.com/pic/2.jpg)")

    fake = FakeSearch()
    provider = DeepSeekWebImageProvider(None, search_provider=fake, max_pages_to_fetch=2)
    result = provider.search("隰县 小西天", count=4)

    # 视觉中国被拦截；政府官网排在普通游记之前抓取
    assert fake.fetched == ["https://wlt.shanxi.gov.cn/xiaoxitian", "https://blog.example.com/post"]
    assert len(result.candidates) == 2
    assert result.candidates[0].image_url == "https://wlt.shanxi.gov.cn/pic/1.jpg"
    assert "官方公开资料" in (result.candidates[0].license or "")
