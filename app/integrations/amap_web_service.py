from dataclasses import dataclass
from typing import Any

import httpx


class AmapConfigurationError(RuntimeError):
    """Raised when the optional Web service key is not configured."""


class AmapServiceError(RuntimeError):
    """Raised when Amap rejects or cannot complete a Web service request."""


@dataclass(frozen=True)
class AmapPoi:
    poi_id: str
    name: str
    address: str
    location: str | None
    reference_cost: int | None = None
    rating: float | None = None


class AmapWebService:
    """Small anti-corruption client for Amap Web Service APIs."""

    # The Basic Search service enabled for this project maps to the v3 POI API.
    # Keep the v5 API out of this client unless its separate service entitlement is
    # explicitly required in a later phase.
    poi_endpoint = "https://restapi.amap.com/v3/place/text"
    poi_around_v5_endpoint = "https://restapi.amap.com/v5/place/around"
    poi_around_v3_endpoint = "https://restapi.amap.com/v3/place/around"
    geocode_endpoint = "https://restapi.amap.com/v3/geocode/geo"
    regeo_endpoint = "https://restapi.amap.com/v3/geocode/regeo"
    distance_endpoint = "https://restapi.amap.com/v3/distance"
    walking_endpoint = "https://restapi.amap.com/v5/direction/walking"
    driving_endpoint = "https://restapi.amap.com/v5/direction/driving"
    bicycling_endpoint = "https://restapi.amap.com/v5/direction/bicycling"
    transit_endpoint = "https://restapi.amap.com/v5/direction/transit/integrated"
    inputtips_endpoint = "https://restapi.amap.com/v3/assistant/inputtips"
    weather_endpoint = "https://restapi.amap.com/v3/weather/weatherInfo"
    staticmap_endpoint = "https://restapi.amap.com/v3/staticmap"
    district_endpoint = "https://restapi.amap.com/v3/config/district"

    def __init__(self, api_key: str | None, transport: httpx.BaseTransport | None = None) -> None:
        self._api_key = api_key
        self._transport = transport

    def search_poi(
        self, keywords: str, city: str | None = None, page_size: int = 10, *, include_details: bool = False
    ) -> tuple[AmapPoi, ...]:
        normalized_keywords = keywords.strip()
        if not normalized_keywords:
            raise ValueError("POI keywords cannot be empty.")
        payload: dict[str, Any] = {
            "key": self._key(),
            "keywords": normalized_keywords,
            "offset": min(max(page_size, 1), 25),
            "page": 1,
            "extensions": "all" if include_details else "base",
        }
        if city:
            payload["city"] = city.strip()
            payload["citylimit"] = "true"
        body = self._get(self.poi_endpoint, payload)
        pois = body.get("pois") or body.get("data") or []
        return tuple(
            AmapPoi(
                poi_id=str(item.get("id") or item.get("poi_id") or ""),
                name=str(item.get("name") or ""),
                address=str(item.get("address") or ""),
                location=str(item.get("location")) if item.get("location") else None,
                reference_cost=self._positive_int((item.get("biz_ext") or {}).get("cost")),
                rating=self._positive_float((item.get("biz_ext") or {}).get("rating")),
            )
            for item in pois
        )

    @staticmethod
    def _positive_int(value: object) -> int | None:
        try:
            parsed = int(float(str(value)))
        except (TypeError, ValueError):
            return None
        return parsed if parsed > 0 else None

    @staticmethod
    def _positive_float(value: object) -> float | None:
        try:
            parsed = float(str(value))
        except (TypeError, ValueError):
            return None
        return parsed if parsed > 0 else None

    def geocode(self, address: str, city: str | None = None) -> str | None:
        params: dict[str, Any] = {"key": self._key(), "address": address}
        if city:
            params["city"] = city
        body = self._get(self.geocode_endpoint, params)
        geocodes = body.get("geocodes") or []
        return str(geocodes[0].get("location")) if geocodes and geocodes[0].get("location") else None

    def walking_distance(self, origin: str, destination: str) -> dict[str, int] | None:
        body = self._get(
            self.walking_endpoint,
            {"key": self._key(), "origin": origin, "destination": destination, "show_fields": "cost"},
        )
        route = body.get("route") or {}
        paths = route.get("paths") or []
        if not paths:
            return None
        path = paths[0]
        return {"distance_meters": int(path.get("distance") or 0), "duration_seconds": int(path.get("cost", {}).get("duration") or path.get("duration") or 0)}

    def walking_polyline(self, origin_gcj02: str, dest_gcj02: str) -> dict[str, Any] | None:
        """获取高德步行规划真实道路折线及距离/耗时（GCJ-02），失败或无 Key 安全返回 None。"""
        return self._direction_polyline(self.walking_endpoint, origin_gcj02, dest_gcj02)

    def driving_polyline(self, origin_gcj02: str, dest_gcj02: str) -> dict[str, Any] | None:
        """获取高德驾车规划真实道路折线及距离/耗时（GCJ-02），失败或无 Key 安全返回 None。"""
        return self._direction_polyline(self.driving_endpoint, origin_gcj02, dest_gcj02)

    def distance_matrix(
        self,
        origins_gcj02: list[str],
        destination_gcj02: str,
        *,
        mode: int = 1,
    ) -> list[dict[str, int]]:
        """批量距离测量（v3/distance），单次最多 100 个起点。mode: 0直线 1驾车 3步行。"""
        cleaned_origins = [item.strip() for item in origins_gcj02 if item and item.strip()]
        if not cleaned_origins:
            return []
        body = self._get(
            self.distance_endpoint,
            {
                "key": self._key(),
                "origins": "|".join(cleaned_origins[:100]),
                "destination": destination_gcj02.strip(),
                "type": mode,
            },
        )
        results = body.get("results") or []
        parsed: list[dict[str, int]] = []
        for item in results:
            parsed.append(
                {
                    "origin_id": int(float(item.get("origin_id") or 0)),
                    "dest_id": int(float(item.get("dest_id") or 0)),
                    "distance_meters": int(float(item.get("distance") or 0)),
                    "duration_seconds": int(float(item.get("duration") or 0)),
                }
            )
        return parsed

    def driving_route(self, origin_gcj02: str, dest_gcj02: str) -> dict[str, Any] | None:
        """驾车路径规划（v5/direction/driving），返回距离、耗时、打车费估算与道路折线。"""
        try:
            body = self._get(
                self.driving_endpoint,
                {
                    "key": self._key(),
                    "origin": origin_gcj02,
                    "destination": dest_gcj02,
                    "show_fields": "cost,polyline",
                },
            )
        except (AmapConfigurationError, AmapServiceError):
            return None
        route = body.get("route") or {}
        paths = route.get("paths") or []
        if not paths:
            return None
        path = paths[0]
        cost = path.get("cost") or {}
        taxi_cost = self._positive_int(route.get("taxi_cost") or cost.get("taxi_cost"))
        return {
            "distance_meters": int(float(path.get("distance") or 0)),
            "duration_seconds": int(float(cost.get("duration") or path.get("duration") or 0)),
            "taxi_cost": taxi_cost,
            "tolls": self._positive_int(cost.get("tolls")),
            "polyline": self._extract_polyline(path.get("steps") or []),
        }

    def transit_route(
        self,
        origin_gcj02: str,
        dest_gcj02: str,
        city1: str,
        city2: str | None = None,
    ) -> dict[str, Any] | None:
        """公共交通综合规划（v5/direction/transit/integrated）。"""
        try:
            body = self._get(
                self.transit_endpoint,
                {
                    "key": self._key(),
                    "origin": origin_gcj02,
                    "destination": dest_gcj02,
                    "city1": city1.strip(),
                    "city2": (city2 or city1).strip(),
                    "show_fields": "cost,polyline",
                },
            )
        except (AmapConfigurationError, AmapServiceError):
            return None
        route = body.get("route") or {}
        transits = route.get("transits") or []
        if not transits:
            return None
        transit = transits[0]
        cost = transit.get("cost") or {}
        polyline: list[list[float]] = []
        summaries: list[str] = []
        for segment in transit.get("segments") or []:
            walking = segment.get("walking") or {}
            if walking:
                self._append_raw_polyline(polyline, walking.get("polyline"))
                for step in walking.get("steps") or []:
                    self._append_raw_polyline(polyline, step.get("polyline"))
                walk_dist = int(float(walking.get("distance") or 0))
                if walk_dist > 0:
                    summaries.append(f"步行{walk_dist}米")
            bus = segment.get("bus") or {}
            buslines = bus.get("buslines") or []
            if buslines:
                first_line = buslines[0]
                line_name = str(first_line.get("name") or "公交/地铁").split("(")[0].strip()
                summaries.append(line_name)
                self._append_raw_polyline(polyline, first_line.get("polyline"))
            railway = segment.get("railway") or {}
            if railway.get("name"):
                summaries.append(str(railway.get("name")))
        return {
            "distance_meters": int(float(transit.get("distance") or 0)),
            "duration_seconds": int(float(cost.get("duration") or transit.get("duration") or 0)),
            "transit_fee": self._positive_float(cost.get("transit_fee")),
            "segments_summary": " → ".join(summaries) if summaries else "公共交通换乘",
            "polyline": polyline,
        }

    def bicycling_route(self, origin_gcj02: str, dest_gcj02: str) -> dict[str, Any] | None:
        """骑行路径规划（v5/direction/bicycling）。"""
        return self._direction_polyline(self.bicycling_endpoint, origin_gcj02, dest_gcj02)

    def reverse_geocode(self, gcj02_lng: float, gcj02_lat: float) -> dict[str, Any] | None:
        """逆地理编码（v3/geocode/regeo），返回省市区、adcode、标准地址与最近 POI。"""
        body = self._get(
            self.regeo_endpoint,
            {
                "key": self._key(),
                "location": f"{gcj02_lng:.6f},{gcj02_lat:.6f}",
                "extensions": "all",
                "radius": 1000,
            },
        )
        regeocode = body.get("regeocode") or {}
        if not regeocode:
            return None
        comp = regeocode.get("addressComponent") or {}
        city_val = comp.get("city")
        if isinstance(city_val, list):
            city_name = str(comp.get("province") or "")
        else:
            city_name = str(city_val or comp.get("province") or "")
        pois = regeocode.get("pois") or []
        nearest_poi: dict[str, Any] | None = None
        if pois:
            first_poi = pois[0]
            nearest_poi = {
                "poi_id": str(first_poi.get("id") or ""),
                "name": str(first_poi.get("name") or ""),
                "address": str(first_poi.get("address") or ""),
                "distance_meters": self._positive_int(first_poi.get("distance")),
                "location": str(first_poi.get("location") or "") or None,
            }
        return {
            "formatted_address": str(regeocode.get("formatted_address") or ""),
            "province": str(comp.get("province") or ""),
            "city": city_name,
            "district": str(comp.get("district") or ""),
            "adcode": str(comp.get("adcode") or ""),
            "township": str(comp.get("township") or ""),
            "nearest_poi": nearest_poi,
        }

    def input_tips(self, keywords: str, city: str | None = None) -> list[dict[str, Any]]:
        """输入提示（v3/assistant/inputtips），返回联想列表。"""
        normalized = keywords.strip()
        if not normalized:
            return []
        params: dict[str, Any] = {
            "key": self._key(),
            "keywords": normalized,
            "datatype": "all",
        }
        if city and city.strip():
            params["city"] = city.strip()
            params["citylimit"] = "true"
        body = self._get(self.inputtips_endpoint, params)
        tips = body.get("tips") or []
        results: list[dict[str, Any]] = []
        for tip in tips:
            location = tip.get("location")
            if isinstance(location, list) or not location:
                location_str = None
            else:
                location_str = str(location)
            address = tip.get("address")
            results.append(
                {
                    "poi_id": str(tip.get("id") or ""),
                    "name": str(tip.get("name") or ""),
                    "address": "" if isinstance(address, list) else str(address or ""),
                    "district": str(tip.get("district") or ""),
                    "location": location_str,
                    "adcode": str(tip.get("adcode") or ""),
                }
            )
        return results

    def weather_info(self, adcode_or_city: str, extensions: str = "all") -> dict[str, Any] | None:
        """天气查询（v3/weather/weatherInfo），返回实况 + 未来预报。"""
        normalized = adcode_or_city.strip()
        if not normalized:
            return None
        ext = extensions if extensions in ("base", "all") else "all"
        live_data: dict[str, Any] | None = None
        forecast_data: dict[str, Any] | None = None

        if ext == "all":
            # 高德 weatherInfo extensions=all 返回预报；实况需 extensions=base
            body_forecast = self._get(
                self.weather_endpoint,
                {"key": self._key(), "city": normalized, "extensions": "all"},
            )
            forecasts = body_forecast.get("forecasts") or []
            if forecasts:
                forecast_data = forecasts[0]
            try:
                body_live = self._get(
                    self.weather_endpoint,
                    {"key": self._key(), "city": normalized, "extensions": "base"},
                )
                lives = body_live.get("lives") or []
                if lives:
                    live_data = lives[0]
            except AmapServiceError:
                live_data = None
        else:
            body_live = self._get(
                self.weather_endpoint,
                {"key": self._key(), "city": normalized, "extensions": "base"},
            )
            lives = body_live.get("lives") or []
            if lives:
                live_data = lives[0]

        if live_data is None and forecast_data is None:
            return None
        source = forecast_data or live_data or {}
        return {
            "city": str(source.get("city") or normalized),
            "adcode": str(source.get("adcode") or ""),
            "province": str(source.get("province") or ""),
            "reporttime": str(source.get("reporttime") or ""),
            "live": live_data,
            "forecasts": (forecast_data or {}).get("casts") or [],
        }

    def static_map_image(
        self,
        markers: str | list[str],
        paths: str | list[str] | None = None,
        size: str = "750*420",
        scale: int = 2,
    ) -> bytes:
        """静态地图（v3/staticmap），返回 PNG 图片字节。"""
        markers_param = "|".join(markers) if isinstance(markers, list) else markers
        params: dict[str, Any] = {
            "key": self._key(),
            "markers": markers_param,
            "size": size,
            "scale": scale,
        }
        if paths:
            params["paths"] = "|".join(paths) if isinstance(paths, list) else paths
        try:
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                response = client.get(self.staticmap_endpoint, params=params)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise AmapServiceError("Amap static map request failed.") from exc
        content_type = (response.headers.get("content-type") or "").lower()
        if "json" in content_type or response.content.lstrip().startswith(b"{"):
            try:
                err_body = response.json()
                msg = str(err_body.get("info") or err_body.get("infocode") or "Amap static map error.")
            except ValueError:
                msg = "Amap static map returned non-image response."
            raise AmapServiceError(msg)
        return response.content

    def district_info(
        self,
        keywords: str,
        subdistrict: int = 1,
        extensions: str = "base",
    ) -> list[dict[str, Any]]:
        """行政区划查询（v3/config/district）。"""
        normalized = keywords.strip()
        if not normalized:
            return []
        body = self._get(
            self.district_endpoint,
            {
                "key": self._key(),
                "keywords": normalized,
                "subdistrict": min(max(subdistrict, 0), 3),
                "extensions": extensions if extensions in ("base", "all") else "base",
            },
        )
        return list(body.get("districts") or [])

    def search_around(
        self,
        location_gcj02: str,
        keywords: str | None = None,
        types: str | None = None,
        radius: int = 1000,
        page_size: int = 10,
    ) -> tuple[AmapPoi, ...]:
        """周边搜索：优先 v5/place/around，无权限或失败优雅降级 v3/place/around。"""
        clamped_size = min(max(page_size, 1), 25)
        clamped_radius = min(max(radius, 100), 50000)
        v5_params: dict[str, Any] = {
            "key": self._key(),
            "location": location_gcj02.strip(),
            "radius": clamped_radius,
            "page_size": clamped_size,
            "page_num": 1,
            "show_fields": "business",
        }
        if keywords and keywords.strip():
            v5_params["keywords"] = keywords.strip()
        if types and types.strip():
            v5_params["types"] = types.strip()

        try:
            body = self._get(self.poi_around_v5_endpoint, v5_params)
            pois = body.get("pois") or body.get("data") or []
            if pois or not keywords:
                return self._parse_pois(pois)
        except AmapServiceError:
            pass

        v3_params: dict[str, Any] = {
            "key": self._key(),
            "location": location_gcj02.strip(),
            "radius": clamped_radius,
            "offset": clamped_size,
            "page": 1,
            "extensions": "all",
        }
        if keywords and keywords.strip():
            v3_params["keywords"] = keywords.strip()
        if types and types.strip():
            v3_params["types"] = types.strip()
        body = self._get(self.poi_around_v3_endpoint, v3_params)
        return self._parse_pois(body.get("pois") or [])

    def _parse_pois(self, pois: list[dict[str, Any]]) -> tuple[AmapPoi, ...]:
        return tuple(
            AmapPoi(
                poi_id=str(item.get("id") or item.get("poi_id") or ""),
                name=str(item.get("name") or ""),
                address=str(item.get("address") or ""),
                location=str(item.get("location")) if item.get("location") else None,
                reference_cost=self._positive_int(
                    (item.get("biz_ext") or item.get("business") or {}).get("cost")
                ),
                rating=self._positive_float(
                    (item.get("biz_ext") or item.get("business") or {}).get("rating")
                ),
            )
            for item in pois
        )

    def _direction_polyline(
        self, endpoint: str, origin_gcj02: str, dest_gcj02: str
    ) -> dict[str, Any] | None:
        try:
            body = self._get(
                endpoint,
                {
                    "key": self._key(),
                    "origin": origin_gcj02,
                    "destination": dest_gcj02,
                    "show_fields": "cost,polyline",
                },
            )
        except (AmapConfigurationError, AmapServiceError):
            return None
        route = body.get("route") or {}
        paths = route.get("paths") or []
        if not paths:
            return None
        path = paths[0]
        distance_meters = int(float(path.get("distance") or 0))
        duration_raw = (path.get("cost") or {}).get("duration") or path.get("duration") or 0
        duration_seconds = int(float(duration_raw))
        return {
            "distance_meters": distance_meters,
            "duration_seconds": duration_seconds,
            "polyline": self._extract_polyline(path.get("steps") or []),
        }

    @classmethod
    def _extract_polyline(cls, steps: list[dict[str, Any]]) -> list[list[float]]:
        polyline: list[list[float]] = []
        for step in steps:
            cls._append_raw_polyline(polyline, step.get("polyline"))
        return polyline

    @staticmethod
    def _append_raw_polyline(polyline: list[list[float]], raw: Any) -> None:
        if not raw or not isinstance(raw, str):
            return
        for pair in raw.split(";"):
            parts = pair.split(",")
            if len(parts) != 2:
                continue
            try:
                coord = [float(parts[0]), float(parts[1])]
            except ValueError:
                continue
            if not polyline or polyline[-1] != coord:
                polyline.append(coord)

    def _key(self) -> str:
        if not self._api_key:
            raise AmapConfigurationError("AMAP_WEB_SERVICE_API_KEY is not configured.")
        return self._api_key

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                response = client.get(endpoint, params=params)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise AmapServiceError("Amap Web Service request failed.") from exc
        body = response.json()
        if str(body.get("status", "1")) != "1":
            raise AmapServiceError(str(body.get("info") or body.get("infocode") or "Amap Web Service returned an error."))
        return body
