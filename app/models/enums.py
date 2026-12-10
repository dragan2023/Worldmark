from enum import StrEnum


class MembershipTier(StrEnum):
    FREE = "free"
    LITE = "lite"
    PREMIUM = "premium"


class UserRole(StrEnum):
    """权限角色（与付费 MembershipTier 相互独立）。"""

    ADMIN = "admin"
    LEVEL1 = "level1"
    LEVEL2 = "level2"


class UserStatus(StrEnum):
    ACTIVE = "active"
    BANNED = "banned"


class IPType(StrEnum):
    LITERATURE = "literature"
    GAME = "game"
    SCREEN = "screen"
    ANIME = "anime"
    HISTORY = "history"
    MUSIC = "music"
    FOLKLORE = "folklore"


class PassCardStatus(StrEnum):
    AVAILABLE = "available"
    ACTIVATED = "activated"
    EXPIRED = "expired"


class PassCardSource(StrEnum):
    SIGNUP_GIFT = "signup_gift"
    CONTRIBUTION_REWARD = "contribution_reward"
    ADMIN_GRANT = "admin_grant"
    REDEEM_CODE = "redeem_code"


class CreditTransactionReason(StrEnum):
    PASS_CARD_ACTIVATE = "pass_card_activate"
    ITINERARY_BASIC = "itinerary_basic"
    ITINERARY_PRO = "itinerary_pro"
    PDF_EXPORT = "pdf_export"
    AUDIO_UNLOCK = "audio_unlock"
    REDEEM_CODE = "redeem_code"
    ADMIN_GRANT = "admin_grant"
    REFUND = "refund"


class RedeemCodeKind(StrEnum):
    CREDITS = "credits"
    PRO_DAYS = "pro_days"
    PASS_CARDS = "pass_cards"
    BUNDLE = "bundle"


class VerificationStatus(StrEnum):
    CANDIDATE = "candidate"
    VERIFIED = "verified"
    REJECTED = "rejected"


class PublicationStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class ItineraryStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
