"""周边景点与餐饮检索：只用 DeepSeek 网页检索结果，经模型抽取后逐条校验来源。

设计约束（与全站「不编造」口径一致）：

1. 检索：``POST /v1/tools/search`` 拿真实网页引用（标题/摘要/URL）；
2. 抽取：让模型只从这些引用里挑出景点/餐饮，并标注引用序号；
3. 校验：地名必须能在对应引用的标题或摘要中原样找到，否则丢弃。

因此本服务产出的每个地点都可回溯到一条真实网页；检索或模型任一环节不可用时
直接返回空列表，行程仍按原有 IP 地标生成，不会因为补充信息而失败。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace

from app.integrations.deepseek_client import DeepSeekClient, DeepSeekClientError
from app.integrations.search.base import SearchConfigurationError, SearchProviderError
from app.integrations.search.deepseek_web_search import DeepSeekWebSearchProvider

logger = logging.getLogger("app.services.nearby_poi")

SOURCE_LABEL = "DeepSeek 网页检索"

_SYSTEM_PROMPT = """你是旅行资料整理助手。任务：从给定的网页检索结果中，挑出适合加入行程的现实景点与餐饮。
硬性规则：
1. 只能使用检索结果里明确出现过的地点名称，绝不新增、改写或凭常识补充地名；
2. 每个地点必须标注它出现的检索结果序号 ref（从 1 开始）；
3. 与「已安排 IP 地标」同名或同一处的地点不要重复挑；
4. 只输出 JSON 对象，不要解释文字。"""

_USER_TEMPLATE = """城市：{city}
用户兴趣：{interests}
已安排的 IP 地标（不要重复挑选）：{landmarks}

网页检索结果：
{listing}

请输出：
{{"pois": [{{"name": "地点名称（与检索结果完全一致）", "kind": "scenic 或 food", "why": "一句话亮点，不超过 40 字", "ref": 1}}]}}
要求：总数不超过 {limit} 个；scenic 至少 4 个、food 至少 3 个（检索结果里确实有才挑，没有就少给）；
名称必须能在对应 ref 的标题或摘要中找到。"""

# 明显是「攻略/指南/榜单」而非具体地点的名称：不作为行程点位
_NON_POI_SUFFIX = ("攻略", "指南", "大全", "排行榜", "一日游", "两日游", "三日游", "旅游路线", "自由行")
_POI_HINTS = (
    "景区", "公园", "古城", "古镇", "寺", "塔", "馆", "街", "山", "湖", "河", "园", "祠", "庙",
    "陵", "楼", "桥", "村", "宫", "殿", "城", "门", "巷", "苑", "林", "泉", "洞", "峰", "广场",
)
_NAME_CLEAN = re.compile(r"[「」【】《》\"“”'‘’\s]+")


@dataclass(frozen=True)
class NearbyPoi:
    name: str
    kind: str  # scenic | food
    city: str
    url: str | None = None
    why: str | None = None
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class NearbyPoiService:
    """检索并校验周边地点；任何异常都降级为空结果。"""

    def __init__(
        self,
        search_api_key: str | None,
        llm: DeepSeekClient | None = None,
        *,
        base_url: str | None = None,
        amap=None,
        trust_env: bool = False,
    ) -> None:
        self._search = (
            DeepSeekWebSearchProvider(search_api_key, base_url, trust_env=trust_env)
            if search_api_key
            else None
        )
        self._llm = llm
        self._amap = amap

    @property
    def available(self) -> bool:
        return self._search is not None and self._llm is not None

    def find(
        self,
        city: str,
        interests: list[str],
        *,
        exclude_names: list[str] | None = None,
        limit: int = 8,
    ) -> tuple[NearbyPoi, ...]:
        if not self.available or not city:
            return ()
        exclude = {name.strip() for name in (exclude_names or []) if name and name.strip()}
        references = self._collect(city, interests)
        if not references:
            return ()
        listing = "\n".join(
            f"{index}. {item['title']}\n   摘要：{item['snippet']}\n   链接：{item['url']}"
            for index, item in enumerate(references, start=1)
        )
        prompt = _USER_TEMPLATE.format(
            city=city,
            interests="、".join(interests) or "历史文化、自然风景、美食",
            landmarks="、".join(sorted(exclude)) or "无",
            listing=listing,
            limit=limit,
        )
        try:
            payload = self._llm.generate_json(
                [{"role": "system", "content": _SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
            )
        except DeepSeekClientError as exc:
            logger.warning("nearby_poi outcome=llm_failed city=%s reason=%s", city, str(exc)[:120])
            return ()
        basic = self._validate(payload.get("pois"), city, references, exclude, limit)
        if self._amap is None or not basic:
            return basic
        located: list[NearbyPoi] = []
        for poi in basic:
            address, latitude, longitude = self._locate(poi.name, city)
            located.append(
                replace(poi, address=address, latitude=latitude, longitude=longitude)
            )
        return tuple(located)

    def _locate(self, name: str, city: str):
        """用高德 POI 补地址与坐标；取不到就返回空，绝不猜测位置。"""
        if self._amap is None:
            return None, None, None
        try:
            pois = self._amap.search_poi(name, city, page_size=1)
        except Exception:  # 高德异常不影响主流程
            return None, None, None
        if not pois:
            return None, None, None
        poi = pois[0]
        longitude = latitude = None
        if poi.location and "," in poi.location:
            raw_lng, _, raw_lat = poi.location.partition(",")
            try:
                longitude, latitude = float(raw_lng), float(raw_lat)
            except ValueError:
                longitude = latitude = None
        return poi.address or None, latitude, longitude

    # ---------------------------------------------------------------- 内部

    def _collect(self, city: str, interests: list[str]) -> list[dict]:
        queries = [
            f"{city} 值得去的景点 景区 开放时间",
            f"{city} 特色小吃 老字号 本地餐馆 推荐",
        ]
        if interests:
            queries.insert(0, f"{city} {' '.join(interests)} 景点")
        references: list[dict] = []
        seen: set[str] = set()
        for query in queries:
            try:
                result = self._search.search(query, count=8)
            except (SearchConfigurationError, SearchProviderError) as exc:
                logger.warning("nearby_poi outcome=search_failed city=%s reason=%s", city, str(exc)[:120])
                continue
            for reference in result.references:
                url = (reference.url or "").strip()
                text = f"{reference.title or ''} {reference.snippet or ''}"
                if not url or url in seen or not text.strip():
                    continue
                seen.add(url)
                references.append({"title": reference.title or "", "snippet": reference.snippet or "", "url": url})
        return references

    @staticmethod
    def _validate(raw_items, city: str, references: list[dict], exclude: set[str], limit: int) -> tuple[NearbyPoi, ...]:
        if not isinstance(raw_items, list):
            return ()
        pois: list[NearbyPoi] = []
        seen: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = _clean_name(item.get("name"))
            kind = "food" if str(item.get("kind") or "").strip().lower() == "food" else "scenic"
            if not _plausible_poi(name, kind) or name in seen or name in exclude:
                continue
            matched = _match_reference(name, references, item.get("ref"))
            if matched is None:
                continue  # 检索结果里找不到这个名字：判定为编造，丢弃
            why = str(item.get("why") or "").strip()
            pois.append(
                NearbyPoi(
                    name=name,
                    kind=kind,
                    city=city,
                    url=matched["url"],
                    why=why[:60] or None,
                )
            )
            seen.add(name)
            if len(pois) >= limit:
                break
        return tuple(pois)


def _clean_name(value) -> str:
    text = _NAME_CLEAN.sub("", str(value or "")).strip("（）()·-—、,，.。:：")
    # 检索结果里常见「中和轩（中山西店）」被截断成半截括号，去掉括号段只留主名
    for opening, closing in (("（", "）"), ("(", ")")):
        if opening in text and closing not in text:
            text = text.split(opening, 1)[0].strip()
        elif closing in text and opening not in text:
            text = text.split(closing, 1)[0].strip()
    return text[:40]


def _plausible_poi(name: str, kind: str = "scenic") -> bool:
    if len(name) < 2:
        return False
    if any(name.endswith(suffix) for suffix in _NON_POI_SUFFIX):
        return False
    if kind == "food":
        return True  # 小吃/菜品名通常很短（如「缸炉烧饼」），不做特征词限制
    # 景点名过短又没有任何地点特征词时，多半是城市或泛称
    if len(name) <= 3 and not any(hint in name for hint in _POI_HINTS):
        return False
    return True


def _match_reference(name: str, references: list[dict], ref_hint) -> dict | None:
    """返回包含该地名的引用；优先使用模型给出的 ref 序号。"""
    try:
        index = int(ref_hint)
    except (TypeError, ValueError):
        index = 0
    if 1 <= index <= len(references):
        candidate = references[index - 1]
        if name in f"{candidate['title']}{candidate['snippet']}":
            return candidate
    for candidate in references:
        if name in f"{candidate['title']}{candidate['snippet']}":
            return candidate
    return None
