"""统一积分钱包、流水账本、「山河行帖」卡包与兑换码核心服务。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.credits import (
    CreditTransaction,
    RedeemCode,
    RedeemCodeClaim,
    UserCreditWallet,
    UserPassCard,
)
from app.models.enums import (
    CreditTransactionReason,
    MembershipTier,
    PassCardSource,
    PassCardStatus,
    RedeemCodeKind,
)
from app.models.membership import Membership

PASS_CARD_NAME = "山河行帖"
PASS_CARD_PRO_DAYS = 1
PASS_CARD_CREDITS = 30

# 标准积分消耗表（按 2026 峰值成本模型制定）
COST_ITINERARY_BASIC = 10
COST_ITINERARY_PRO = 30
COST_PDF_EXPORT = 5
COST_AUDIO_UNLOCK = 3

# 16 位防混淆字符集（去除 0/O/1/I/L）
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


class CreditsError(ValueError):
    """积分/行帖/兑换码业务错误基类。"""


class InsufficientCreditsError(CreditsError):
    """用户积分不足，附带上下文便于前端做温柔引导（去共创领行帖 / 激活行帖 / 兑换码）。"""

    def __init__(self, required: int, balance: int, available_cards: int) -> None:
        self.required = required
        self.balance = balance
        self.available_cards = available_cards
        hint = (
            f"当前可用 {balance} 积分，本次需要 {required} 积分。"
            + (
                f"你卡包里还有 {available_cards} 张「{PASS_CARD_NAME}」，激活即可获得 30 积分与 1 天 Pro 权限！"
                if available_cards > 0
                else f"参与共创上架 1 个新地标即可免费获赠 1 张「{PASS_CARD_NAME}」（1 天 Pro + 30 积分）。"
            )
        )
        super().__init__(hint)


@dataclass(frozen=True)
class PassCardActivationResult:
    activated_count: int
    added_credits: int
    added_pro_days: int
    balance_after: int
    pro_expires_at: datetime


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _generate_code(length: int = 16) -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))
    return "-".join(raw[i : i + 4] for i in range(0, length, 4))


class CreditsService:
    """管理积分余额、流水、山河行帖发卡/叠加激活与兑换码核销。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------ 钱包与会员状态

    def get_or_create_wallet(self, user_id: int) -> UserCreditWallet:
        wallet = self._db.get(UserCreditWallet, user_id)
        if wallet is None:
            wallet = UserCreditWallet(user_id=user_id, balance=0, total_earned=0, total_spent=0)
            self._db.add(wallet)
            self._db.flush()
        return wallet

    def pro_status(self, user_id: int) -> tuple[bool, datetime | None]:
        membership = self._db.scalar(select(Membership).where(Membership.user_id == user_id))
        if membership is None or membership.tier != MembershipTier.PREMIUM:
            return False, None
        expires_at = _as_utc(membership.expires_at)
        if expires_at is None:
            return True, None
        now = datetime.now(UTC)
        return expires_at > now, expires_at

    def available_pass_card_count(self, user_id: int) -> int:
        now = datetime.now(UTC)
        rows = self._db.scalars(
            select(UserPassCard).where(
                UserPassCard.user_id == user_id,
                UserPassCard.status == PassCardStatus.AVAILABLE.value,
            )
        ).all()
        return sum(1 for row in rows if row.expires_at is None or _as_utc(row.expires_at) > now)

    def _extend_pro(self, user_id: int, days: int) -> datetime:
        now = datetime.now(UTC)
        membership = self._db.scalar(select(Membership).where(Membership.user_id == user_id))
        if membership is None:
            target = now + timedelta(days=days)
            membership = Membership(user_id=user_id, tier=MembershipTier.PREMIUM, expires_at=target)
            self._db.add(membership)
            self._db.flush()
            return target
        current_expires = _as_utc(membership.expires_at)
        base = current_expires if (membership.tier == MembershipTier.PREMIUM and current_expires and current_expires > now) else now
        target = base + timedelta(days=days)
        membership.tier = MembershipTier.PREMIUM
        membership.expires_at = target
        self._db.flush()
        return target

    def _add_credits(
        self,
        user_id: int,
        delta: int,
        *,
        reason: str,
        ref_type: str | None = None,
        ref_id: str | None = None,
        note: str | None = None,
    ) -> UserCreditWallet:
        wallet = self.get_or_create_wallet(user_id)
        new_balance = wallet.balance + delta
        if new_balance < 0:
            raise InsufficientCreditsError(
                required=-delta,
                balance=wallet.balance,
                available_cards=self.available_pass_card_count(user_id),
            )
        wallet.balance = new_balance
        if delta > 0:
            wallet.total_earned += delta
        elif delta < 0:
            wallet.total_spent += -delta
        self._db.add(
            CreditTransaction(
                user_id=user_id,
                delta=delta,
                balance_after=new_balance,
                reason=reason,
                ref_type=ref_type,
                ref_id=ref_id,
                note=note,
            )
        )
        self._db.flush()
        return wallet

    # ------------------------------------------------------------ 山河行帖：发卡与叠加激活

    def grant_pass_card(
        self,
        user_id: int,
        *,
        source_type: str,
        source_ref: str,
        pro_days: int = PASS_CARD_PRO_DAYS,
        credits_amount: int = PASS_CARD_CREDITS,
        card_name: str = PASS_CARD_NAME,
        commit: bool = True,
    ) -> UserPassCard | None:
        """幂等发放 1 张「山河行帖」至用户卡包；同 source_type + source_ref 仅发一次。"""
        existing = self._db.scalar(
            select(UserPassCard).where(
                UserPassCard.user_id == user_id,
                UserPassCard.source_type == source_type,
                UserPassCard.source_ref == source_ref,
            )
        )
        if existing is not None:
            return None
        card = UserPassCard(
            user_id=user_id,
            card_name=card_name,
            pro_days=pro_days,
            credits_amount=credits_amount,
            source_type=source_type,
            source_ref=source_ref,
            status=PassCardStatus.AVAILABLE.value,
        )
        self._db.add(card)
        self._db.flush()
        if commit:
            self._db.commit()
            self._db.refresh(card)
        return card

    def grant_pass_cards_batch(
        self,
        user_id: int,
        count: int,
        *,
        source_type: str,
        source_ref_prefix: str,
        pro_days: int = PASS_CARD_PRO_DAYS,
        credits_amount: int = PASS_CARD_CREDITS,
        commit: bool = True,
    ) -> list[UserPassCard]:
        """批量发放多张「山河行帖」（管理员发卡或兑换码批量发卡）。"""
        if count < 1 or count > 100:
            raise CreditsError("单次发卡数量需在 1~100 张之间。")
        granted: list[UserPassCard] = []
        for idx in range(1, count + 1):
            card = self.grant_pass_card(
                user_id,
                source_type=source_type,
                source_ref=f"{source_ref_prefix}:{idx}",
                pro_days=pro_days,
                credits_amount=credits_amount,
                commit=False,
            )
            if card is not None:
                granted.append(card)
        if commit:
            self._db.commit()
        return granted

    def activate_pass_cards(
        self,
        user_id: int,
        *,
        card_ids: list[int] | None = None,
        count: int = 1,
    ) -> PassCardActivationResult:
        """激活 1 张或多张「山河行帖」：Pro 天数自动顺延叠加，积分实时入账。"""
        now = datetime.now(UTC)
        query = (
            select(UserPassCard)
            .where(
                UserPassCard.user_id == user_id,
                UserPassCard.status == PassCardStatus.AVAILABLE.value,
            )
            .order_by(UserPassCard.id.asc())
        )
        if card_ids:
            query = query.where(UserPassCard.id.in_(card_ids))
            cards = list(self._db.scalars(query).all())
        else:
            if count < 1:
                raise CreditsError("激活张数至少为 1。")
            cards = list(self._db.scalars(query).all())

        valid_cards = [c for c in cards if c.expires_at is None or _as_utc(c.expires_at) > now]
        if card_ids:
            if len(valid_cards) != len(set(card_ids)):
                raise CreditsError("部分所选「山河行帖」不可用或已激活。")
            selected = valid_cards
        else:
            if len(valid_cards) < count:
                raise CreditsError(f"卡包内可用「{PASS_CARD_NAME}」不足（当前可用 {len(valid_cards)} 张）。")
            selected = valid_cards[:count]

        total_credits = sum(c.credits_amount for c in selected)
        total_days = sum(c.pro_days for c in selected)
        for card in selected:
            card.status = PassCardStatus.ACTIVATED.value
            card.activated_at = now

        wallet = self._add_credits(
            user_id,
            total_credits,
            reason=CreditTransactionReason.PASS_CARD_ACTIVATE.value,
            ref_type="pass_card",
            ref_id=",".join(str(c.id) for c in selected),
            note=f"激活 {len(selected)} 张「{PASS_CARD_NAME}」（+{total_days} 天 Pro / +{total_credits} 积分）",
        )
        pro_expires_at = self._extend_pro(user_id, total_days)
        self._db.commit()
        return PassCardActivationResult(
            activated_count=len(selected),
            added_credits=total_credits,
            added_pro_days=total_days,
            balance_after=wallet.balance,
            pro_expires_at=pro_expires_at,
        )

    # ------------------------------------------------------------ 积分扣费与退款

    def charge_credits(
        self,
        user_id: int,
        amount: int,
        *,
        reason: str,
        ref_type: str | None = None,
        ref_id: str | None = None,
        note: str | None = None,
    ) -> int:
        if amount <= 0:
            return self.get_or_create_wallet(user_id).balance
        wallet = self._add_credits(
            user_id,
            -amount,
            reason=reason,
            ref_type=ref_type,
            ref_id=ref_id,
            note=note,
        )
        self._db.commit()
        return wallet.balance

    def refund_credits(
        self,
        user_id: int,
        amount: int,
        *,
        ref_type: str | None = None,
        ref_id: str | None = None,
        note: str | None = None,
    ) -> int:
        if amount <= 0:
            return self.get_or_create_wallet(user_id).balance
        wallet = self._add_credits(
            user_id,
            amount,
            reason=CreditTransactionReason.REFUND.value,
            ref_type=ref_type,
            ref_id=ref_id,
            note=note or "调用失败自动退还积分",
        )
        self._db.commit()
        return wallet.balance

    # ------------------------------------------------------------ 兑换码（管理员发卡 + 用户核销）

    def create_redeem_code(
        self,
        *,
        kind: str = RedeemCodeKind.PASS_CARDS.value,
        credits_amount: int = 0,
        pro_days: int = 0,
        pass_cards_count: int = 1,
        max_uses: int = 1,
        expires_in_days: int | None = None,
        note: str | None = None,
        created_by: int | None = None,
    ) -> RedeemCode:
        if max_uses < 1:
            raise CreditsError("可用次数至少为 1。")
        if credits_amount <= 0 and pro_days <= 0 and pass_cards_count <= 0:
            raise CreditsError("兑换码至少需包含积分、Pro 天数或山河行帖之一。")
        code = _generate_code()
        expires_at = (datetime.now(UTC) + timedelta(days=expires_in_days)) if expires_in_days else None
        row = RedeemCode(
            code=code,
            kind=kind,
            credits_amount=max(0, credits_amount),
            pro_days=max(0, pro_days),
            pass_cards_count=max(0, pass_cards_count),
            max_uses=max_uses,
            expires_at=expires_at,
            note=(note or "").strip() or None,
            created_by=created_by,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return row

    def claim_redeem_code(self, user_id: int, raw_code: str) -> dict[str, object]:
        normalized = raw_code.strip().upper()
        if not normalized:
            raise CreditsError("请输入兑换码。")
        row = self._db.scalar(select(RedeemCode).where(RedeemCode.code == normalized))
        if row is None:
            raise CreditsError("兑换码无效，请检查拼写。")
        now = datetime.now(UTC)
        if row.expires_at is not None and _as_utc(row.expires_at) <= now:
            raise CreditsError("该兑换码已过期。")
        if row.used_count >= row.max_uses:
            raise CreditsError("该兑换码已被领完。")
        already = self._db.scalar(
            select(RedeemCodeClaim).where(
                RedeemCodeClaim.code_id == row.id,
                RedeemCodeClaim.user_id == user_id,
            )
        )
        if already is not None:
            raise CreditsError("你已经兑换过该兑换码。")

        row.used_count += 1
        self._db.add(RedeemCodeClaim(code_id=row.id, user_id=user_id))

        added_credits = 0
        added_pro_days = 0
        added_cards = 0
        if row.credits_amount > 0:
            self._add_credits(
                user_id,
                row.credits_amount,
                reason=CreditTransactionReason.REDEEM_CODE.value,
                ref_type="redeem_code",
                ref_id=str(row.id),
                note=f"兑换码 {row.code} 入账",
            )
            added_credits = row.credits_amount
        if row.pro_days > 0:
            self._extend_pro(user_id, row.pro_days)
            added_pro_days = row.pro_days
        if row.pass_cards_count > 0:
            granted = self.grant_pass_cards_batch(
                user_id,
                row.pass_cards_count,
                source_type=PassCardSource.REDEEM_CODE.value,
                source_ref_prefix=f"code:{row.id}",
                commit=False,
            )
            added_cards = len(granted)

        self._db.commit()
        return {
            "code": row.code,
            "added_credits": added_credits,
            "added_pro_days": added_pro_days,
            "added_pass_cards": added_cards,
        }

    # ------------------------------------------------------------ 钱包完整快照

    def wallet_snapshot(self, user_id: int) -> dict[str, object]:
        wallet = self.get_or_create_wallet(user_id)
        pro_active, pro_expires_at = self.pro_status(user_id)
        cards = self._db.scalars(
            select(UserPassCard)
            .where(UserPassCard.user_id == user_id)
            .order_by(UserPassCard.status.asc(), UserPassCard.id.desc())
        ).all()
        txs = self._db.scalars(
            select(CreditTransaction)
            .where(CreditTransaction.user_id == user_id)
            .order_by(CreditTransaction.id.desc())
            .limit(30)
        ).all()
        available_cards = [c for c in cards if c.status == PassCardStatus.AVAILABLE.value]
        return {
            "balance": wallet.balance,
            "total_earned": wallet.total_earned,
            "total_spent": wallet.total_spent,
            "pro_active": pro_active,
            "pro_expires_at": pro_expires_at.isoformat() if pro_expires_at else None,
            "show_native_sponsors": not pro_active,
            "available_pass_cards": len(available_cards),
            "pricing": {
                "pass_card_name": PASS_CARD_NAME,
                "pass_card_pro_days": PASS_CARD_PRO_DAYS,
                "pass_card_credits": PASS_CARD_CREDITS,
                "itinerary_basic": COST_ITINERARY_BASIC,
                "itinerary_pro": COST_ITINERARY_PRO,
                "pdf_export": COST_PDF_EXPORT,
                "audio_unlock": COST_AUDIO_UNLOCK,
            },
            "pass_cards": [
                {
                    "id": c.id,
                    "card_name": c.card_name,
                    "pro_days": c.pro_days,
                    "credits_amount": c.credits_amount,
                    "source_type": c.source_type,
                    "status": c.status,
                    "granted_at": c.granted_at.isoformat() if c.granted_at else None,
                    "activated_at": c.activated_at.isoformat() if c.activated_at else None,
                }
                for c in cards
            ],
            "transactions": [
                {
                    "id": t.id,
                    "delta": t.delta,
                    "balance_after": t.balance_after,
                    "reason": t.reason,
                    "note": t.note,
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                }
                for t in txs
            ],
        }
