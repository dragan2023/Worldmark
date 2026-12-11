"""M2.3 行中伴游与行后资产核心服务：LBS 打卡山河印章、缓存式 AI 伴游语音、无网离线巡礼包。"""

from __future__ import annotations

from datetime import UTC, datetime
from app.services.amap_nav import build_amap_navigation_url

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.integrations.amap_web_service import AmapConfigurationError, AmapServiceError, AmapWebService
from app.integrations.deepseek_client import DeepSeekClient, DeepSeekClientError
from app.models.companion import LandmarkAudioGuide, LandmarkCheckin, UserAudioUnlock
from app.models.enums import CreditTransactionReason, PublicationStatus, VerificationStatus
from app.models.itinerary import Itinerary, ItineraryDay, ItineraryStop
from app.models.landmark import Landmark
from app.services.amap_cache import TTL_WEATHER, AmapCacheStore, build_amap_cache_key
from app.services.credits_service import COST_AUDIO_UNLOCK, CreditsService
from app.services.route_optimizer import haversine_meters
from app.services.static_map_service import StaticMapService

# 2 公里以内判定为「实地 GPS 认证印章」
ONSITE_RADIUS_METERS = 2000.0

AUDIO_STYLE_PROMPTS: dict[str, str] = {
    "storyteller": "你是一位深谙文学、影视与古建的沉浸式伴游讲述者，请用温暖有画面感的第二人称口吻",
    "scholar": "你是一位严谨而生动的地方文史学者，请用娓娓道来的学术普及口吻",
    "podcast": "你是一位轻松幽默的文化旅行播客主播，请用聊天般自然的口吻",
}


class CompanionNotFound(ValueError):
    """地标或行程不存在或无权访问。"""


class CompanionService:
    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self._db = db
        self._settings = settings or get_settings()

    # ------------------------------------------------------------ LBS 打卡与数字山河印章

    def checkin_landmark(
        self,
        user_id: int,
        landmark_id: int,
        *,
        latitude: float | None = None,
        longitude: float | None = None,
        note: str | None = None,
    ) -> dict[str, object]:
        landmark = self._load_public_landmark(landmark_id)
        distance_meters: float | None = None
        verified_onsite = False
        if (
            latitude is not None
            and longitude is not None
            and landmark.location is not None
            and landmark.location.latitude is not None
            and landmark.location.longitude is not None
        ):
            distance_meters = round(
                haversine_meters((latitude, longitude), (landmark.location.latitude, landmark.location.longitude)),
                1,
            )
            verified_onsite = distance_meters <= ONSITE_RADIUS_METERS

        work_title = landmark.ip_work.title if landmark.ip_work else "山河印迹"
        stamp_title = f"《{work_title}》· {landmark.name}"[:120]

        existing = self._db.scalar(
            select(LandmarkCheckin).where(
                LandmarkCheckin.user_id == user_id,
                LandmarkCheckin.landmark_id == landmark.id,
            )
        )
        if existing is None:
            existing = LandmarkCheckin(
                user_id=user_id,
                landmark_id=landmark.id,
                latitude=latitude,
                longitude=longitude,
                distance_meters=distance_meters,
                verified_onsite=verified_onsite,
                stamp_title=stamp_title,
                note=(note or "").strip() or None,
            )
            self._db.add(existing)
            is_new = True
        else:
            is_new = False
            if verified_onsite and not existing.verified_onsite:
                existing.verified_onsite = True
                existing.latitude = latitude
                existing.longitude = longitude
                existing.distance_meters = distance_meters
            if note and note.strip():
                existing.note = note.strip()

        self._db.commit()
        self._db.refresh(existing)
        return {
            "id": existing.id,
            "is_new_stamp": is_new,
            "landmark_id": existing.landmark_id,
            "stamp_title": existing.stamp_title,
            "verified_onsite": existing.verified_onsite,
            "distance_meters": existing.distance_meters,
            "note": existing.note,
            "checked_in_at": existing.checked_in_at.isoformat() if existing.checked_in_at else None,
        }

    def list_user_stamps(self, user_id: int) -> dict[str, object]:
        rows = self._db.scalars(
            select(LandmarkCheckin)
            .where(LandmarkCheckin.user_id == user_id)
            .order_by(LandmarkCheckin.checked_in_at.desc())
        ).all()
        onsite_count = sum(1 for r in rows if r.verified_onsite)
        return {
            "total_stamps": len(rows),
            "onsite_verified_count": onsite_count,
            "items": [
                {
                    "id": r.id,
                    "landmark_id": r.landmark_id,
                    "stamp_title": r.stamp_title,
                    "verified_onsite": r.verified_onsite,
                    "distance_meters": r.distance_meters,
                    "note": r.note,
                    "checked_in_at": r.checked_in_at.isoformat() if r.checked_in_at else None,
                }
                for r in rows
            ],
        }

    # ------------------------------------------------------------ 缓存式 AI 伴游语音讲解

    def get_or_generate_audio_guide(
        self,
        user_id: int,
        landmark_id: int,
        *,
        style: str = "storyteller",
        llm: DeepSeekClient | None = None,
    ) -> dict[str, object]:
        normalized_style = style if style in AUDIO_STYLE_PROMPTS else "storyteller"
        landmark = self._load_public_landmark(landmark_id)

        credits_svc = CreditsService(self._db)
        pro_active, _ = credits_svc.pro_status(user_id)
        unlocked = self._db.scalar(
            select(UserAudioUnlock).where(
                UserAudioUnlock.user_id == user_id,
                UserAudioUnlock.landmark_id == landmark.id,
            )
        )
        charged = 0
        if not pro_active and unlocked is None and self._settings.platform_hosted_keys:
            credits_svc.charge_credits(
                user_id,
                COST_AUDIO_UNLOCK,
                reason=CreditTransactionReason.AUDIO_UNLOCK.value,
                ref_type="audio_guide",
                ref_id=str(landmark.id),
                note=f"解锁「{landmark.name}」AI 伴游讲解",
            )
            charged = COST_AUDIO_UNLOCK
            self._db.add(UserAudioUnlock(user_id=user_id, landmark_id=landmark.id))
            self._db.commit()

        # 先命中全站共享缓存（同一地标同一风格只生成一次，零重复费用）
        cached = self._db.scalar(
            select(LandmarkAudioGuide).where(
                LandmarkAudioGuide.landmark_id == landmark.id,
                LandmarkAudioGuide.style == normalized_style,
            )
        )
        if cached is not None:
            return self._audio_payload(cached, cache_hit=True, charged_credits=charged)

        script = self._generate_audio_script(landmark, normalized_style, llm=llm)
        duration_seconds = max(60, int(len(script) / 4.2))
        guide = LandmarkAudioGuide(
            landmark_id=landmark.id,
            style=normalized_style,
            script_text=script,
            audio_path=None,
            duration_seconds=duration_seconds,
        )
        self._db.add(guide)
        self._db.commit()
        self._db.refresh(guide)
        return self._audio_payload(guide, cache_hit=False, charged_credits=charged)

    def _generate_audio_script(
        self,
        landmark: Landmark,
        style: str,
        *,
        llm: DeepSeekClient | None = None,
    ) -> str:
        work_title = landmark.ip_work.title if landmark.ip_work else "经典文化作品"
        city = (landmark.location.city_name if landmark.location else None) or ""
        address = (landmark.location.normalized_address if landmark.location else None) or ""
        client = llm
        if client is None and self._settings.deepseek_api_key and self._settings.deepseek_api_key.get_secret_value().strip():
            client = DeepSeekClient(
                self._settings.deepseek_api_key.get_secret_value().strip(),
                base_url=self._settings.deepseek_base_url,
                model=self._settings.deepseek_model,
                thinking=False,
                trust_env=self._settings.http_trust_env,
            )
        if client is not None:
            prompt = (
                f"{AUDIO_STYLE_PROMPTS[style]}，为抵达现实地标「{landmark.name}」（位于{city} {address}）的游客写一段 "
                f"350~550 字的沉浸式伴游语音讲解稿。\n"
                f"关联作品：《{work_title}》。\n"
                f"地标资料：\n{landmark.description}\n"
                "要求：自然口语化、有现场抬头看景的互动感、结尾给一句拍摄或游览小贴士；不要 Markdown 符号。"
            )
            try:
                text = client.chat([{"role": "user", "content": prompt}], temperature=0.7)
                if text and len(text) >= 80:
                    return text
            except DeepSeekClientError:
                pass
        # 无 Key 或上游抖动时，基于真实地标三段式简介生成离线高质量伴游稿
        return (
            f"欢迎来到「{landmark.name}」。这里与《{work_title}》有着深厚的文化渊源，位于{address or city or '此地'}。\n"
            f"{landmark.description}\n"
            f"游览小贴士：{landmark.transit_text or '建议放慢脚步细看建筑细节，并打开实景同框相机留下你的山河印迹。'}"
        )

    @staticmethod
    def _audio_payload(guide: LandmarkAudioGuide, *, cache_hit: bool, charged_credits: int) -> dict[str, object]:
        return {
            "landmark_id": guide.landmark_id,
            "style": guide.style,
            "script_text": guide.script_text,
            "audio_url": guide.audio_path,
            "duration_seconds": guide.duration_seconds,
            "cache_hit": cache_hit,
            "charged_credits": charged_credits,
        }

    # ------------------------------------------------------------ 无网离线巡礼包

    def build_offline_pack(self, user_id: int, itinerary_id: int) -> dict[str, object]:
        itinerary = self._db.scalar(
            select(Itinerary)
            .where(Itinerary.id == itinerary_id, Itinerary.user_id == user_id)
            .options(
                selectinload(Itinerary.days)
                .selectinload(ItineraryDay.stops)
                .selectinload(ItineraryStop.landmark)
                .selectinload(Landmark.location),
                selectinload(Itinerary.days)
                .selectinload(ItineraryDay.stops)
                .selectinload(ItineraryStop.landmark)
                .selectinload(Landmark.ip_work),
            )
        )
        if itinerary is None:
            raise CompanionNotFound("行程不存在或无权访问。")

        amap_key = (
            self._settings.amap_web_service_api_key.get_secret_value().strip()
            if self._settings.amap_web_service_api_key
            else ""
        )
        amap_client = AmapWebService(amap_key) if amap_key else None
        static_map_svc = StaticMapService(amap_client)
        cache_store = AmapCacheStore(self._db)
        weather_cache_by_city: dict[str, dict[str, object] | None] = {}

        days_payload = []
        for day in sorted(itinerary.days, key=lambda d: d.day_number):
            stops_payload = []
            for stop in sorted(day.stops, key=lambda s: s.stop_order):
                lm = stop.landmark
                loc = lm.location if lm else None
                lat = loc.latitude if loc else None
                lng = loc.longitude if loc else None
                amap_nav = (
                    build_amap_navigation_url(
                        lat,
                        lng,
                        lm.name,
                        gcj02_lat=loc.gcj02_latitude if loc else None,
                        gcj02_lng=loc.gcj02_longitude if loc else None,
                        country_code=loc.country_code if loc else "CN",
                    )
                    if lm
                    else None
                )
                stops_payload.append(
                    {
                        "stop_order": stop.stop_order,
                        "time_slot": stop.time_slot,
                        "planned_minutes": stop.planned_minutes,
                        "landmark_id": stop.landmark_id,
                        "landmark_name": lm.name if lm else "",
                        "work_title": lm.ip_work.title if (lm and lm.ip_work) else "",
                        "address": loc.normalized_address if loc else "",
                        "latitude": lat,
                        "longitude": lng,
                        "description": lm.description if lm else "",
                        "transit_text": lm.transit_text if lm else "",
                        "selection_reason": stop.selection_reason,
                        "amap_navigation_url": amap_nav,
                    }
                )
            day_city = ((day.travel_context or {}).get("city") or itinerary.destination_city or "").strip()
            weather_hint = self._resolve_day_weather_hint(
                day_city,
                day.itinerary_date.isoformat(),
                amap_client=amap_client,
                cache_store=cache_store,
                local_memo=weather_cache_by_city,
            )
            days_payload.append(
                {
                    "day_number": day.day_number,
                    "date": day.itinerary_date.isoformat(),
                    "summary": day.summary,
                    "static_map_url": static_map_svc.get_or_create_day_map(day),
                    "weather_hint": weather_hint,
                    "stops": stops_payload,
                }
            )

        return {
            "pack_version": "worldmark-offline-v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "itinerary_id": itinerary.id,
            "title": itinerary.title,
            "destination_city": itinerary.destination_city,
            "start_date": itinerary.start_date.isoformat(),
            "end_date": itinerary.end_date.isoformat(),
            "days": days_payload,
        }

    # ------------------------------------------------------------ 内部工具

    @staticmethod
    def _resolve_day_weather_hint(
        city: str,
        date_iso: str,
        *,
        amap_client: AmapWebService | None,
        cache_store: AmapCacheStore,
        local_memo: dict[str, dict[str, object] | None],
    ) -> str | None:
        if not city:
            return None
        if city not in local_memo:
            cache_key = build_amap_cache_key("v3/weather/weatherInfo", city=city, extensions="all")
            if amap_client is None:
                local_memo[city] = cache_store.get(cache_key)
            else:
                try:
                    local_memo[city] = cache_store.get_or_fetch(
                        cache_key,
                        "v3/weather/weatherInfo",
                        lambda: amap_client.weather_info(city, extensions="all"),
                        ttl_seconds=TTL_WEATHER,
                    )
                except (AmapConfigurationError, AmapServiceError):
                    local_memo[city] = None
        weather_data = local_memo.get(city)
        if not isinstance(weather_data, dict):
            return None
        forecasts = weather_data.get("forecasts") or []
        if isinstance(forecasts, list):
            for cast in forecasts:
                if isinstance(cast, dict) and cast.get("date") == date_iso:
                    day_w = cast.get("dayweather") or ""
                    night_t = cast.get("nighttemp")
                    day_t = cast.get("daytemp")
                    if day_w and day_t is not None and night_t is not None:
                        return f"{day_w} {night_t}~{day_t}°C"
        live = weather_data.get("live")
        if isinstance(live, dict) and live.get("weather"):
            temp = live.get("temperature")
            return f"{live['weather']} {temp}°C" if temp is not None else str(live["weather"])
        return None

    def _load_public_landmark(self, landmark_id: int) -> Landmark:
        landmark = self._db.scalar(
            select(Landmark)
            .where(
                Landmark.id == landmark_id,
                Landmark.deleted_at.is_(None),
                Landmark.verification_status == VerificationStatus.VERIFIED,
                Landmark.published_at.is_not(None),
            )
            .options(selectinload(Landmark.ip_work), selectinload(Landmark.location))
        )
        if landmark is None or landmark.ip_work is None or landmark.ip_work.status != PublicationStatus.PUBLISHED:
            raise CompanionNotFound("地标不存在或尚未公开发布。")
        return landmark
