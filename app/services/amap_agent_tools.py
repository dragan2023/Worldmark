"""高德 MCP 风格 AI 空间工具集（OpenAI Function Calling Schema + 执行器）。

对标高德开放平台 MCP Server 核心空间能力，供行程规划、地标研究等 Agent 调用；
在未配置 AMAP_WEB_SERVICE_API_KEY 或上游异常时，优雅返回结构化降级说明而不抛出未捕获异常。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from sqlalchemy.orm import Session

AMAP_OPENAI_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "amap_geocode",
            "description": "将中国境内结构化地址或地名转换为 GCJ-02 经纬度坐标与行政区信息。",
            "parameters": {
                "type": "object",
                "properties": {
                    "address": {"type": "string", "description": "需要解析的地址或地点名称"},
                    "city": {"type": "string", "description": "可选，限定查询城市（如 北京市、成都市）"},
                },
                "required": ["address"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_regeo",
            "description": "根据 GCJ-02 经纬度坐标进行逆地理编码，返回省市区、街道门牌与 adcode。",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "GCJ-02 经纬度坐标，格式为 '经度,纬度'（例如 '116.481488,39.990464'）",
                    },
                },
                "required": ["location"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_search_poi",
            "description": "按关键字搜索高德 POI（景点、场馆、商圈、餐饮、酒店等），返回名称、地址与坐标。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keywords": {"type": "string", "description": "搜索关键字"},
                    "city": {"type": "string", "description": "可选，指定城市名或 adcode"},
                    "page_size": {"type": "integer", "description": "返回条数，1-25，默认 10"},
                },
                "required": ["keywords"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_search_around",
            "description": "以指定 GCJ-02 坐标为中心检索周边 POI（餐饮、地铁站、停车场、景点等）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "中心点 GCJ-02 坐标，格式 '经度,纬度'"},
                    "keywords": {"type": "string", "description": "可选，周边搜索关键字"},
                    "radius": {"type": "integer", "description": "搜索半径（米），默认 1000，最大 50000"},
                    "page_size": {"type": "integer", "description": "返回条数，1-25，默认 10"},
                },
                "required": ["location"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_route_distance",
            "description": "计算两点之间的高德路径距离（米）与预计耗时（秒），支持步行、驾车或公交。",
            "parameters": {
                "type": "object",
                "properties": {
                    "origin": {"type": "string", "description": "起点 GCJ-02 坐标，格式 '经度,纬度'"},
                    "destination": {"type": "string", "description": "终点 GCJ-02 坐标，格式 '经度,纬度'"},
                    "mode": {
                        "type": "string",
                        "enum": ["walking", "driving", "transit"],
                        "description": "出行方式：walking（步行）、driving（驾车）、transit（公交），默认 walking",
                    },
                    "city": {"type": "string", "description": "公交模式下的城市名或 citycode（transit 时建议提供）"},
                },
                "required": ["origin", "destination"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_weather",
            "description": "查询中国城市实时天气与未来多日天气预报，用于行程穿衣与室外取景提示。",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "城市名称或行政区划编码 adcode（如 杭州、330100）"},
                },
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_district",
            "description": "查询行政区划层级（省/市/区县）、adcode 编码及中心点坐标。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keywords": {"type": "string", "description": "行政区名称或 adcode"},
                    "subdistrict": {"type": "integer", "description": "下级行政区级数（0-3），默认 1"},
                },
                "required": ["keywords"],
            },
        },
    },
]


class AmapAgentToolkit:
    """高德空间工具执行器（安全降级，绝不泄露密钥或抛出未捕获异常）。"""

    _ENDPOINTS = {
        "geocode": "https://restapi.amap.com/v3/geocode/geo",
        "regeo": "https://restapi.amap.com/v3/geocode/regeo",
        "search_poi": "https://restapi.amap.com/v3/place/text",
        "search_around": "https://restapi.amap.com/v3/place/around",
        "walking": "https://restapi.amap.com/v5/direction/walking",
        "driving": "https://restapi.amap.com/v5/direction/driving",
        "transit": "https://restapi.amap.com/v3/direction/transit/integrated",
        "weather": "https://restapi.amap.com/v3/weather/weatherInfo",
        "district": "https://restapi.amap.com/v3/config/district",
    }

    def __init__(
        self,
        amap_key: str | None = None,
        db: Session | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._amap_key = (amap_key or "").strip()
        self._db = db
        self._transport = transport
        self._timeout = timeout

    @property
    def is_configured(self) -> bool:
        return bool(self._amap_key)

    def execute_tool(self, name: str, arguments: dict[str, Any] | str | None = None) -> dict[str, Any]:
        """执行指定高德空间工具，始终返回结构化字典。"""
        tool_name = (name or "").strip()
        parsed_args, parse_err = self._parse_arguments(arguments)
        if parse_err:
            return {"ok": False, "degraded": True, "tool": tool_name, "error": parse_err}

        handlers = {
            "amap_geocode": self._tool_geocode,
            "amap_regeo": self._tool_regeo,
            "amap_search_poi": self._tool_search_poi,
            "amap_search_around": self._tool_search_around,
            "amap_route_distance": self._tool_route_distance,
            "amap_weather": self._tool_weather,
            "amap_district": self._tool_district,
        }
        handler = handlers.get(tool_name)
        if handler is None:
            return {"ok": False, "degraded": True, "tool": tool_name, "error": f"未知高德工具：{tool_name}"}

        if not self._amap_key:
            return {
                "ok": False,
                "degraded": True,
                "tool": tool_name,
                "error": "未配置 AMAP_WEB_SERVICE_API_KEY，高德实时空间工具已降级。",
                "hint": "请先配置高德 Web 服务 Key，或基于本地已有坐标与资料进行推理。",
            }

        try:
            data = handler(parsed_args)
            return {"ok": True, "degraded": False, "tool": tool_name, "data": data}
        except ValueError as exc:
            return {"ok": False, "degraded": True, "tool": tool_name, "error": f"参数错误：{exc}"}
        except (httpx.HTTPError, RuntimeError) as exc:
            return {"ok": False, "degraded": True, "tool": tool_name, "error": f"高德服务请求异常：{exc}"}
        except Exception as exc:  # noqa: BLE001 - 保证工具调用绝不抛未捕获异常
            return {"ok": False, "degraded": True, "tool": tool_name, "error": f"工具执行异常：{exc}"}

    @staticmethod
    def _parse_arguments(arguments: dict[str, Any] | str | None) -> tuple[dict[str, Any], str | None]:
        if arguments is None:
            return {}, None
        if isinstance(arguments, dict):
            return arguments, None
        if isinstance(arguments, str):
            raw = arguments.strip()
            if not raw:
                return {}, None
            try:
                loaded = json.loads(raw)
            except json.JSONDecodeError as exc:
                return {}, f"参数 JSON 解析失败：{exc}"
            if not isinstance(loaded, dict):
                return {}, "工具参数必须为 JSON 对象。"
            return loaded, None
        return {}, "工具参数格式不支持。"

    def _get_json(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        query = dict(params)
        query["key"] = self._amap_key
        client_kwargs: dict[str, Any] = {"timeout": self._timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        with httpx.Client(**client_kwargs) as client:
            response = client.get(endpoint, params=query)
            response.raise_for_status()
            body = response.json()
        if str(body.get("status")) != "1":
            info = body.get("info") or "AMAP_ERROR"
            infocode = body.get("infocode") or ""
            raise RuntimeError(f"{info} ({infocode})".strip())
        return body

    def _tool_geocode(self, args: dict[str, Any]) -> dict[str, Any]:
        address = str(args.get("address") or "").strip()
        if not address:
            raise ValueError("address 不能为空")
        params: dict[str, Any] = {"address": address}
        if args.get("city"):
            params["city"] = str(args["city"]).strip()
        body = self._get_json(self._ENDPOINTS["geocode"], params)
        geocodes = body.get("geocodes") or []
        items = [
            {
                "formatted_address": item.get("formatted_address"),
                "province": item.get("province"),
                "city": item.get("city"),
                "district": item.get("district"),
                "adcode": item.get("adcode"),
                "location": item.get("location"),
                "level": item.get("level"),
            }
            for item in geocodes[:5]
        ]
        return {"count": len(items), "items": items}

    def _tool_regeo(self, args: dict[str, Any]) -> dict[str, Any]:
        location = str(args.get("location") or "").strip()
        if not location and args.get("lng") is not None and args.get("lat") is not None:
            location = f"{args['lng']},{args['lat']}"
        if not location or "," not in location:
            raise ValueError("location 须为 '经度,纬度' 格式")
        body = self._get_json(
            self._ENDPOINTS["regeo"],
            {"location": location, "extensions": "base"},
        )
        regeocode = body.get("regeocode") or {}
        comp = regeocode.get("addressComponent") or {}
        city = comp.get("city")
        if isinstance(city, list):
            city = comp.get("province") or ""
        return {
            "formatted_address": regeocode.get("formatted_address") or "",
            "province": comp.get("province") or "",
            "city": city or "",
            "district": comp.get("district") or "",
            "adcode": comp.get("adcode") or "",
            "location": location,
        }

    def _tool_search_poi(self, args: dict[str, Any]) -> dict[str, Any]:
        keywords = str(args.get("keywords") or "").strip()
        if not keywords:
            raise ValueError("keywords 不能为空")
        page_size = min(max(int(args.get("page_size") or 10), 1), 25)
        params: dict[str, Any] = {"keywords": keywords, "offset": page_size, "page": 1, "extensions": "base"}
        if args.get("city"):
            params["city"] = str(args["city"]).strip()
            params["citylimit"] = "true"
        body = self._get_json(self._ENDPOINTS["search_poi"], params)
        return {"items": self._simplify_pois(body.get("pois") or [])}

    def _tool_search_around(self, args: dict[str, Any]) -> dict[str, Any]:
        location = str(args.get("location") or "").strip()
        if not location or "," not in location:
            raise ValueError("location 须为 '经度,纬度' 格式")
        radius = min(max(int(args.get("radius") or 1000), 50), 50000)
        page_size = min(max(int(args.get("page_size") or 10), 1), 25)
        params: dict[str, Any] = {
            "location": location,
            "radius": radius,
            "offset": page_size,
            "page": 1,
            "extensions": "base",
        }
        if args.get("keywords"):
            params["keywords"] = str(args["keywords"]).strip()
        body = self._get_json(self._ENDPOINTS["search_around"], params)
        return {"items": self._simplify_pois(body.get("pois") or [])}

    @staticmethod
    def _simplify_pois(pois: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result = []
        for item in pois:
            result.append(
                {
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "type": str(item.get("type") or ""),
                    "address": str(item.get("address") or ""),
                    "location": str(item.get("location") or ""),
                    "cityname": str(item.get("cityname") or ""),
                    "adname": str(item.get("adname") or ""),
                    "distance": item.get("distance"),
                }
            )
        return result

    def _tool_route_distance(self, args: dict[str, Any]) -> dict[str, Any]:
        origin = str(args.get("origin") or "").strip()
        destination = str(args.get("destination") or "").strip()
        if not origin or not destination:
            raise ValueError("origin 与 destination 不能为空")
        mode = str(args.get("mode") or "walking").strip().lower()
        if mode not in {"walking", "driving", "transit"}:
            raise ValueError("mode 仅支持 walking、driving 或 transit")

        if mode == "transit":
            params: dict[str, Any] = {"origin": origin, "destination": destination}
            if args.get("city"):
                params["city"] = str(args["city"]).strip()
            body = self._get_json(self._ENDPOINTS["transit"], params)
            route = body.get("route") or {}
            transits = route.get("transits") or []
            if not transits:
                return {"mode": mode, "distance_meters": None, "duration_seconds": None}
            first = transits[0]
            return {
                "mode": mode,
                "distance_meters": int(float(first.get("distance") or 0)),
                "duration_seconds": int(float(first.get("duration") or 0)),
            }

        endpoint = self._ENDPOINTS[mode]
        body = self._get_json(
            endpoint,
            {"origin": origin, "destination": destination, "show_fields": "cost"},
        )
        route = body.get("route") or {}
        paths = route.get("paths") or []
        if not paths:
            return {"mode": mode, "distance_meters": None, "duration_seconds": None}
        path = paths[0]
        duration_raw = (path.get("cost") or {}).get("duration") or path.get("duration") or 0
        return {
            "mode": mode,
            "distance_meters": int(float(path.get("distance") or 0)),
            "duration_seconds": int(float(duration_raw)),
        }

    def _tool_weather(self, args: dict[str, Any]) -> dict[str, Any]:
        city = str(args.get("city") or "").strip()
        if not city:
            raise ValueError("city 不能为空")
        live_body = self._get_json(self._ENDPOINTS["weather"], {"city": city, "extensions": "base"})
        lives = live_body.get("lives") or []
        live = lives[0] if lives else {}

        forecast_body = self._get_json(self._ENDPOINTS["weather"], {"city": city, "extensions": "all"})
        forecasts = forecast_body.get("forecasts") or []
        casts = forecasts[0].get("casts") if forecasts else []
        return {
            "city": live.get("city") or (forecasts[0].get("city") if forecasts else city),
            "adcode": live.get("adcode") or (forecasts[0].get("adcode") if forecasts else ""),
            "live": {
                "weather": live.get("weather"),
                "temperature": live.get("temperature"),
                "winddirection": live.get("winddirection"),
                "windpower": live.get("windpower"),
                "humidity": live.get("humidity"),
            }
            if live
            else None,
            "casts": [
                {
                    "date": c.get("date"),
                    "dayweather": c.get("dayweather"),
                    "nightweather": c.get("nightweather"),
                    "daytemp": c.get("daytemp"),
                    "nighttemp": c.get("nighttemp"),
                }
                for c in (casts or [])[:4]
            ],
        }

    def _tool_district(self, args: dict[str, Any]) -> dict[str, Any]:
        keywords = str(args.get("keywords") or "").strip()
        if not keywords:
            raise ValueError("keywords 不能为空")
        subdistrict = min(max(int(args.get("subdistrict") if args.get("subdistrict") is not None else 1), 0), 3)
        body = self._get_json(
            self._ENDPOINTS["district"],
            {"keywords": keywords, "subdistrict": subdistrict, "extensions": "base"},
        )
        districts = body.get("districts") or []
        return {
            "districts": [
                {
                    "name": d.get("name"),
                    "adcode": d.get("adcode"),
                    "citycode": d.get("citycode"),
                    "level": d.get("level"),
                    "center": d.get("center"),
                    "subdistricts": [
                        {"name": sub.get("name"), "adcode": sub.get("adcode"), "level": sub.get("level")}
                        for sub in (d.get("districts") or [])[:20]
                    ],
                }
                for d in districts[:5]
            ]
        }
