"""跨城大交通建议：城市名归一化匹配，只用带来源的公开参考。"""

from __future__ import annotations

from datetime import date

from app.integrations.search.base import SearchReference, SearchResult
from app.services.intercity_transport import IntercityTransportPlanner, city_key


class FakeSearch:
    def __init__(self, references):
        self._references = references

    def search(self, query, count=5):
        return SearchResult(None, tuple(self._references))


def test_city_key_strips_administrative_suffix():
    assert city_key("石家庄市") == "石家庄"
    assert city_key("开封") == "开封"
    assert city_key("北京市") == "北京"


def test_reference_matches_city_written_without_suffix():
    planner = IntercityTransportPlanner("key")
    planner._search = FakeSearch([
        SearchReference(
            "开封到石家庄火车票预订",
            "https://ctrip.example/kf-sjz",
            "开封-石家庄 单程 08:11 开封北 2时40分 G1557",
        )
    ])

    leg = planner.suggest("开封市", "石家庄市", date(2026, 11, 22))

    assert leg is not None
    assert leg.reference and "2时40分" in leg.reference
    assert leg.source_url == "https://ctrip.example/kf-sjz"
    payload = leg.as_dict()
    assert payload["note"].startswith("参考：")
    assert payload["options"] == []


def test_same_city_returns_none_and_missing_search_degrades():
    assert IntercityTransportPlanner("key").suggest("北京", "北京市", date(2026, 1, 1)) is None

    planner = IntercityTransportPlanner(None)
    leg = planner.suggest("开封", "石家庄", date(2026, 1, 1))
    assert leg is not None and leg.reference is None
    assert leg.as_dict()["note"].startswith("出发前")
