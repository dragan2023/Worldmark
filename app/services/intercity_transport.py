"""跨城大交通建议：只用检索到的公开信息作参考，不编造车次与票价。

基础规划不依赖美团也能给出「去程 / 城市间移动 / 返程」三段提示：说明起止城市、
日期与建议交通方式，并尽量附一条带来源的公开参考（时长/常见车次说法）。
真实班次与价格一律标注为待确认，由用户在 12306 / 航司 / 美团下单前核对。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from app.integrations.search.base import SearchConfigurationError, SearchProviderError
from app.integrations.search.deepseek_web_search import DeepSeekWebSearchProvider

logger = logging.getLogger("app.services.intercity")

SOURCE_LABEL = "DeepSeek 网页检索"


@dataclass(frozen=True)
class IntercityLeg:
    label: str
    from_city: str
    to_city: str
    date: str
    reference: str | None = None
    source_url: str | None = None

    def as_dict(self) -> dict:
        note = "出发前在 12306 或航司/美团核对当日班次与票价。"
        if self.reference:
            note = f"参考：{self.reference}；{note}"
        return {
            "label": self.label,
            "from": self.from_city,
            "to": self.to_city,
            "date": self.date,
            "note": note,
            "source_url": self.source_url,
            "source": SOURCE_LABEL if self.reference else None,
            "options": [],
        }


def city_key(city: str) -> str:
    """比对用的城市名：去掉「市/地区/自治州」等后缀，避免「石家庄市」匹配不到「石家庄」。"""
    text = (city or "").strip()
    for suffix in ("自治州", "地区", "市", "县", "区"):
        if text.endswith(suffix) and len(text) > len(suffix) + 1:
            return text[: -len(suffix)]
    return text


class IntercityTransportPlanner:
    """按「出发地—目的地—日期」给出一条可核对的交通建议。"""

    def __init__(
        self,
        search_api_key: str | None,
        base_url: str | None = None,
        *,
        trust_env: bool = False,
    ) -> None:
        self._search = (
            DeepSeekWebSearchProvider(search_api_key, base_url, trust_env=trust_env)
            if search_api_key
            else None
        )

    def suggest(self, from_city: str, to_city: str, travel_date, *, label: str = "去程") -> IntercityLeg | None:
        origin = (from_city or "").strip()
        destination = (to_city or "").strip()
        if not origin or not destination or city_key(origin) == city_key(destination):
            return None
        reference, source_url = self._reference(origin, destination)
        return IntercityLeg(
            label=label,
            from_city=origin,
            to_city=destination,
            date=travel_date.isoformat() if hasattr(travel_date, "isoformat") else str(travel_date),
            reference=reference,
            source_url=source_url,
        )

    def _reference(self, origin: str, destination: str) -> tuple[str | None, str | None]:
        if self._search is None:
            return None, None
        try:
            result = self._search.search(f"{origin}到{destination} 高铁 动车 时长 票价", count=5)
        except (SearchConfigurationError, SearchProviderError) as exc:
            logger.warning("intercity outcome=search_failed reason=%s", str(exc)[:120])
            return None, None
        origin_key, destination_key = city_key(origin), city_key(destination)
        for reference in result.references:
            text = f"{reference.title or ''} {reference.snippet or ''}".strip()
            if not text:
                continue
            # 只接受同时提到两端城市、且与铁路/航班相关的引用，避免把无关页面当依据
            # 检索结果常写作「开封到石家庄」，与「石家庄市」少一个字，需要归一化后比对
            if origin_key not in text or destination_key not in text:
                continue
            if not any(word in text for word in ("高铁", "动车", "火车", "航班", "票价", "时长")):
                continue
            return _trim_reference(text), reference.url
        return None, None


_TRAIN_CODE = re.compile(r"\b[GDCKTZ]\d{2,4}\b")


def _trim_reference(text: str) -> str:
    """摘要里常混着站点导航与日期；只保留含时长/车次的那一段，最多 100 字。"""
    segments = [segment.strip(" ·-—") for segment in re.split(r"[#|\n]+", text)]
    for segment in segments:
        if not segment:
            continue
        if "分" in segment or _TRAIN_CODE.search(segment):
            return segment[:100]
    return " ".join(text.split())[:100]
