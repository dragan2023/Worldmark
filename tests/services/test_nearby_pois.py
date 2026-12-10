"""周边景点检索：只接受能在检索结果里找到的地名，编造的名称一律丢弃。"""

from __future__ import annotations

from app.integrations.search.base import SearchReference, SearchResult
from app.services.nearby_pois import NearbyPoiService


class FakeSearch:
    def __init__(self, references):
        self._references = references

    def search(self, query, count=8):
        return SearchResult(None, tuple(self._references))


class FakeLLM:
    def __init__(self, payload):
        self._payload = payload
        self.prompts: list[str] = []

    def generate_json(self, messages, **kwargs):
        self.prompts.append(messages[-1]["content"])
        return self._payload


def _service(references, payload):
    llm = FakeLLM(payload)
    service = NearbyPoiService("key", llm)
    service._search = FakeSearch(references)  # 注入检索替身
    return service, llm


def test_keeps_only_names_grounded_in_search_results():
    references = [
        SearchReference("正定古城旅游攻略", "https://a.example/zhengding", "正定古城墙与隆兴寺都在正定县城内，夜景不错。"),
        SearchReference("石家庄特色小吃盘点", "https://b.example/food", "缸炉烧饼是石家庄一带的传统面食，老字号店铺集中在桥西区。"),
    ]
    payload = {
        "pois": [
            {"name": "正定古城", "kind": "scenic", "why": "夜景与古城墙", "ref": 1},
            {"name": "缸炉烧饼", "kind": "food", "why": "本地传统面食", "ref": 2},
            {"name": "赵州桥", "kind": "scenic", "why": "编造：检索结果里没有", "ref": 1},
        ]
    }
    service, _ = _service(references, payload)

    pois = service.find("石家庄市", ["历史文化"], exclude_names=["滹沱河"], limit=8)

    assert [poi.name for poi in pois] == ["正定古城", "缸炉烧饼"]
    assert [poi.kind for poi in pois] == ["scenic", "food"]
    assert pois[0].url == "https://a.example/zhengding"
    assert pois[1].url == "https://b.example/food"


def test_filters_guide_titles_and_excluded_landmarks():
    references = [
        SearchReference("石家庄旅游攻略", "https://a.example/guide", "石家庄旅游攻略大全，包含正定古城、滹沱河。"),
    ]
    payload = {
        "pois": [
            {"name": "石家庄旅游攻略", "kind": "scenic", "why": "攻略", "ref": 1},
            {"name": "滹沱河", "kind": "scenic", "why": "已安排的 IP 地标", "ref": 1},
            {"name": "正定古城", "kind": "scenic", "why": "古城墙", "ref": 1},
        ]
    }
    service, _ = _service(references, payload)

    pois = service.find("石家庄市", [], exclude_names=["滹沱河"])

    assert [poi.name for poi in pois] == ["正定古城"]


def test_missing_llm_or_search_returns_empty():
    service = NearbyPoiService(None, FakeLLM({"pois": []}))
    assert service.find("石家庄市", []) == ()

    service = NearbyPoiService("key", None)
    assert service.find("石家庄市", []) == ()
