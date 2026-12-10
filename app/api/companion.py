"""M2.3 行中伴游与数字山河印章 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import CurrentMember, require_member
from app.core.config import get_settings
from app.db.session import get_db
from app.services.companion_service import CompanionNotFound, CompanionService
from app.services.credits_service import InsufficientCreditsError
from app.services.key_resolution import KeyResolutionService

router = APIRouter(prefix="/api/v1/companion", tags=["companion"])


class CheckinRequest(BaseModel):
    landmark_id: int
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    note: str | None = Field(default=None, max_length=300)


class AudioGuideRequest(BaseModel):
    style: str = Field(default="storyteller", pattern="^(storyteller|scholar|podcast)$")


@router.post("/checkins")
def checkin_landmark(
    payload: CheckinRequest,
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return CompanionService(db).checkin_landmark(
            member.user_id,
            payload.landmark_id,
            latitude=payload.latitude,
            longitude=payload.longitude,
            note=payload.note,
        )
    except CompanionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/stamps")
def list_my_stamps(
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    return CompanionService(db).list_user_stamps(member.user_id)


@router.post("/landmarks/{landmark_id}/audio-guide")
def landmark_audio_guide(
    landmark_id: int,
    payload: AudioGuideRequest = AudioGuideRequest(),
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    effective = KeyResolutionService(db).effective_settings(member, get_settings())
    try:
        return CompanionService(db, settings=effective).get_or_generate_audio_guide(
            member.user_id,
            landmark_id,
            style=payload.style,
        )
    except CompanionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InsufficientCreditsError as exc:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "insufficient_credits",
                "message": str(exc),
                "required": exc.required,
                "balance": exc.balance,
                "available_pass_cards": exc.available_cards,
                "wallet_url": "/account/wallet",
            },
        ) from exc


@router.get("/itineraries/{itinerary_id}/offline-pack")
def get_itinerary_offline_pack(
    itinerary_id: int,
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return CompanionService(db).build_offline_pack(member.user_id, itinerary_id)
    except CompanionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
