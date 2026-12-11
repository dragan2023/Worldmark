"""DeepSeek-backed itinerary generator."""

from datetime import date, timedelta
import json

from app.integrations.deepseek_client import DeepSeekClient, DeepSeekClientError
from app.models.landmark import Landmark
from app.services.amap_agent_tools import AmapAgentToolkit
from app.services.amap_nav import resolve_gcj02_coords
from app.services.mock_itinerary_generator import PlannedDay, PlannedStop


class ItineraryGenerationError(RuntimeError):
    """Raised when the LLM generator cannot produce a valid itinerary."""


class DeepSeekItineraryGenerator:
    version = "deepseek-v2"

    _SYSTEM_PROMPT = """你是一名专业的国内 IP 主题旅行规划师。请根据用户的候选地标、交通、住宿和本地旅行资料，输出完整、可执行的行程 JSON。
输出规则：
1. 只输出 JSON 对象，不要 markdown 或解释文字。
2. 输出必须是完整闭合的 JSON，字段和层级与示例一致。
3. landmark_id 只能使用候选地标清单中的 id，不能编造。
4. 必去 landmark_id 必须全部出现。
5. 同一天优先安排相邻区域，避免折返；有住宿信息时，以住宿为日常动线锚点。
6. 交通、住宿、预算和本地旅行资料是规划依据；价格、余票和营业信息均须以出发前实际查询为准。
7. 同一 landmark_id 在整趟行程中最多安排一次；候选地标少于天数时，某天可以不安排地标
   （系统会用已检索的周边景点与餐饮填补），绝不要靠重复同一地标凑满日程。
8. planning_context.nearby_pois 只是周边地点参考，不要写进 stops（stops 的 landmark_id 只能取候选清单）。"""

    def __init__(
        self,
        client: DeepSeekClient,
        *,
        amap_web_service_api_key: str | None = None,
        amap_toolkit: AmapAgentToolkit | None = None,
    ) -> None:
        self._client = client
        self._amap_key = (amap_web_service_api_key or "").strip() or None
        self._amap_toolkit = amap_toolkit

    def generate(
        self,
        candidates: list[Landmark],
        must_visit_ids: list[int],
        start_date: date,
        total_days: int,
        daily_hours: int,
        planning_context: dict | None = None,
        *,
        amap_web_service_api_key: str | None = None,
    ) -> tuple[PlannedDay, ...]:
        by_id = {item.id: item for item in candidates}
        enriched_context = dict(planning_context or {})
        spatial_facts = self.build_spatial_facts(
            candidates,
            enriched_context,
            amap_web_service_api_key=amap_web_service_api_key,
        )
        if spatial_facts:
            enriched_context["amap_spatial_facts"] = spatial_facts
        prompt = self._build_user_prompt(
            self._describe_candidates(candidates),
            must_visit_ids,
            total_days,
            daily_hours,
            enriched_context,
        )
        try:
            payload = self._client.generate_json(
                [{"role": "system", "content": self._SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
            )
        except DeepSeekClientError as exc:
            raise ItineraryGenerationError(str(exc)) from exc
        return self._parse_days(payload, by_id, must_visit_ids, start_date, total_days)

    def build_spatial_facts(
        self,
        candidates: list[Landmark],
        planning_context: dict | None = None,
        *,
        amap_web_service_api_key: str | None = None,
    ) -> dict | None:
        """可选的高德空间事实注入钩子：拉取目的地天气与站点真实距离摘要，降低地理幻觉。"""
        toolkit = self._amap_toolkit
        if toolkit is None:
            effective_key = (amap_web_service_api_key or self._amap_key or "").strip()
            if not effective_key:
                return None
            toolkit = AmapAgentToolkit(effective_key)
        elif not toolkit.is_configured:
            return None

        cities: list[str] = []
        for item in candidates:
            city = item.location.city_name if item.location else None
            if city and city not in cities:
                cities.append(city)
        for plan_item in (planning_context or {}).get("city_plan") or []:
            if isinstance(plan_item, dict):
                city = str(plan_item.get("city") or "").strip()
                if city and city not in cities:
                    cities.append(city)

        weather_hints: list[dict] = []
        for city in cities[:3]:
            res = toolkit.execute_tool("amap_weather", {"city": city})
            if res.get("ok") and isinstance(res.get("data"), dict):
                data = res["data"]
                weather_hints.append(
                    {
                        "city": data.get("city") or city,
                        "live": data.get("live"),
                        "casts": (data.get("casts") or [])[:2],
                    }
                )

        coord_points: list[tuple[str, str]] = []
        for item in candidates:
            loc = item.location
            if not loc or loc.latitude is None or loc.longitude is None:
                continue
            gcj_lat, gcj_lng = resolve_gcj02_coords(
                loc.latitude,
                loc.longitude,
                gcj02_lat=loc.gcj02_latitude,
                gcj02_lng=loc.gcj02_longitude,
                country_code=loc.country_code,
            )
            if gcj_lat is not None and gcj_lng is not None:
                coord_points.append((item.name, f"{gcj_lng:.6f},{gcj_lat:.6f}"))

        distance_hints: list[dict] = []
        for idx in range(min(len(coord_points) - 1, 3)):
            origin_name, origin_coord = coord_points[idx]
            dest_name, dest_coord = coord_points[idx + 1]
            res = toolkit.execute_tool(
                "amap_route_distance",
                {"origin": origin_coord, "destination": dest_coord, "mode": "driving"},
            )
            if res.get("ok") and isinstance(res.get("data"), dict):
                data = res["data"]
                distance_hints.append(
                    {
                        "from": origin_name,
                        "to": dest_name,
                        "distance_meters": data.get("distance_meters"),
                        "duration_seconds": data.get("duration_seconds"),
                        "mode": "driving",
                    }
                )

        if not weather_hints and not distance_hints:
            return None
        return {
            "weather_hints": weather_hints,
            "route_distance_hints": distance_hints,
        }

    @staticmethod
    def _describe_candidates(candidates: list[Landmark]) -> list[dict]:
        return [
            {
                "id": item.id,
                "name": item.name,
                "work": item.ip_work.title if item.ip_work else "",
                "city": item.location.city_name if item.location else None,
                "address": item.location.normalized_address if item.location else "",
                "summary": item.description,
                "latitude": item.location.latitude if item.location else None,
                "longitude": item.location.longitude if item.location else None,
            }
            for item in candidates
        ]

    @staticmethod
    def _build_user_prompt(
        candidate_rows: list[dict],
        must_visit_ids: list[int],
        total_days: int,
        daily_hours: int,
        planning_context: dict,
    ) -> str:
        example = {
            "days": [
                {
                    "day_number": 1,
                    "summary": "当天主题与动线说明",
                    "stops": [
                        {
                            "landmark_id": 1,
                            "time_slot": "09:00",
                            "planned_minutes": 120,
                            "selection_reason": "与 IP 的关联和纳入此日动线的理由",
                        }
                    ],
                }
            ]
        }
        return (
            f"行程天数：{total_days}；每日可安排时长：约 {daily_hours} 小时。\n"
            f"必去地标编号：{must_visit_ids or []}。\n"
            "请完整覆盖所有行程日；根据实际体验合理决定每天的地标数量和停留时长，不使用固定数量上限。\n"
            "同一地标不要跨天重复；候选地标不够填满天数时，某天可以只写摘要、不安排地标。\n"
            "摘要面向用户，只写自然语言行程，不要出现 stops、landmark_id 等字段名或「系统会补齐」这类解释。\n"
            f"候选地标清单：\n{json.dumps(candidate_rows, ensure_ascii=False, default=str)}\n\n"
            f"交通、住宿、预算和本地旅行资料：\n{json.dumps(planning_context, ensure_ascii=False, default=str)}\n\n"
            f"输出结构示例：\n{json.dumps(example, ensure_ascii=False, default=str)}"
        )

    @staticmethod
    def _parse_days(
        payload: dict,
        by_id: dict[int, Landmark],
        must_visit_ids: list[int],
        start_date: date,
        total_days: int,
    ) -> tuple[PlannedDay, ...]:
        raw_days = payload.get("days")
        if not isinstance(raw_days, list) or not raw_days:
            raise ItineraryGenerationError("Generated itinerary has no days.")
        allowed = set(by_id)
        used_ids: set[int] = set()
        days: list[PlannedDay] = []
        seen_days: set[int] = set()
        for raw_day in raw_days:
            if not isinstance(raw_day, dict):
                raise ItineraryGenerationError("Generated day is malformed.")
            day_number = raw_day.get("day_number")
            if not isinstance(day_number, int) or not 1 <= day_number <= total_days or day_number in seen_days:
                raise ItineraryGenerationError("Generated day number is invalid.")
            seen_days.add(day_number)
            stops: list[PlannedStop] = []
            for raw_stop in raw_day.get("stops") or []:
                if not isinstance(raw_stop, dict):
                    raise ItineraryGenerationError("Generated stop is malformed.")
                landmark_id = raw_stop.get("landmark_id")
                if landmark_id not in allowed:
                    raise ItineraryGenerationError("Generated itinerary references an unknown landmark.")
                minutes = raw_stop.get("planned_minutes")
                planned_minutes = minutes if isinstance(minutes, int) and minutes > 0 else 90
                time_slot = raw_stop.get("time_slot") if isinstance(raw_stop.get("time_slot"), str) else "09:00"
                reason = raw_stop.get("selection_reason") if isinstance(raw_stop.get("selection_reason"), str) else "DeepSeek 推荐的 IP 地标。"
                stops.append(
                    PlannedStop(
                        landmark_id=landmark_id,
                        time_slot=time_slot[:20] or "09:00",
                        planned_minutes=planned_minutes,
                        selection_reason=reason.strip() or "DeepSeek 推荐的 IP 地标。",
                    )
                )
                used_ids.add(landmark_id)
            summary = raw_day.get("summary") if isinstance(raw_day.get("summary"), str) else "围绕已选 IP 地标的建议游览顺序。"
            days.append(
                PlannedDay(
                    day_number=day_number,
                    itinerary_date=start_date + timedelta(days=day_number - 1),
                    summary=summary.strip() or "围绕已选 IP 地标的建议游览顺序。",
                    stops=tuple(stops),
                )
            )
        if len(days) != total_days:
            raise ItineraryGenerationError("Generated itinerary is missing travel days.")
        if set(must_visit_ids) - used_ids:
            raise ItineraryGenerationError("Generated itinerary omitted a required landmark.")
        return tuple(sorted(days, key=lambda day: day.day_number))
