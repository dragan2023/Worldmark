"""积分钱包、「山河行帖」卡包与兑换码 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import CurrentMember, require_member, require_role
from app.db.session import get_db
from app.models.enums import PassCardSource, RedeemCodeKind, UserRole
from app.services.credits_service import CreditsError, CreditsService

router = APIRouter(tags=["wallet"])


class ActivatePassCardRequest(BaseModel):
    card_ids: list[int] | None = None
    count: int = Field(default=1, ge=1, le=30)


class RedeemCodeClaimRequest(BaseModel):
    code: str = Field(min_length=4, max_length=32)


class AdminCreateRedeemCodeRequest(BaseModel):
    kind: str = RedeemCodeKind.PASS_CARDS.value
    credits_amount: int = Field(default=0, ge=0, le=100000)
    pro_days: int = Field(default=0, ge=0, le=3650)
    pass_cards_count: int = Field(default=1, ge=0, le=100)
    max_uses: int = Field(default=1, ge=1, le=10000)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    note: str | None = Field(default=None, max_length=200)


class AdminGrantPassCardRequest(BaseModel):
    user_id: int
    count: int = Field(default=1, ge=1, le=100)
    note: str | None = Field(default=None, max_length=200)


@router.get("/api/v1/wallet")
def get_my_wallet(
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    return CreditsService(db).wallet_snapshot(member.user_id)


@router.post("/api/v1/wallet/pass-cards/activate")
def activate_my_pass_cards(
    payload: ActivatePassCardRequest,
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    service = CreditsService(db)
    try:
        result = service.activate_pass_cards(
            member.user_id,
            card_ids=payload.card_ids,
            count=payload.count,
        )
    except CreditsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "activated_count": result.activated_count,
        "added_credits": result.added_credits,
        "added_pro_days": result.added_pro_days,
        "balance_after": result.balance_after,
        "pro_expires_at": result.pro_expires_at.isoformat(),
    }


@router.post("/api/v1/wallet/redeem")
def claim_redeem_code(
    payload: RedeemCodeClaimRequest,
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return CreditsService(db).claim_redeem_code(member.user_id, payload.code)
    except CreditsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/v1/admin/redeem-codes", dependencies=[Depends(require_role(UserRole.ADMIN))])
def admin_create_redeem_code(
    payload: AdminCreateRedeemCodeRequest,
    member: CurrentMember = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        row = CreditsService(db).create_redeem_code(
            kind=payload.kind,
            credits_amount=payload.credits_amount,
            pro_days=payload.pro_days,
            pass_cards_count=payload.pass_cards_count,
            max_uses=payload.max_uses,
            expires_in_days=payload.expires_in_days,
            note=payload.note,
            created_by=member.user_id,
        )
    except CreditsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "id": row.id,
        "code": row.code,
        "kind": row.kind,
        "credits_amount": row.credits_amount,
        "pro_days": row.pro_days,
        "pass_cards_count": row.pass_cards_count,
        "max_uses": row.max_uses,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


@router.post("/api/v1/admin/pass-cards/grant", dependencies=[Depends(require_role(UserRole.ADMIN))])
def admin_grant_pass_cards(
    payload: AdminGrantPassCardRequest,
    member: CurrentMember = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    from datetime import UTC, datetime

    ref_prefix = f"admin:{member.user_id}:{int(datetime.now(UTC).timestamp() * 1000)}"
    try:
        cards = CreditsService(db).grant_pass_cards_batch(
            payload.user_id,
            payload.count,
            source_type=PassCardSource.ADMIN_GRANT.value,
            source_ref_prefix=ref_prefix,
        )
    except CreditsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"user_id": payload.user_id, "granted_count": len(cards)}
