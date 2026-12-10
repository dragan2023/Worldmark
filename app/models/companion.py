"""M2.3 伴游高价值闭环数据模型：LBS 打卡山河印章 + 缓存式 AI 伴游语音。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LandmarkCheckin(Base):
    """LBS 打卡与数字「山河印章」点亮记录（同一用户同一地标幂等点亮 1 枚印章）。"""

    __tablename__ = "landmark_checkins"
    __table_args__ = (UniqueConstraint("user_id", "landmark_id", name="uq_landmark_checkins_user_landmark"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    landmark_id: Mapped[int] = mapped_column(ForeignKey("landmarks.id", ondelete="CASCADE"), index=True, nullable=False)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    distance_meters: Mapped[float | None] = mapped_column(Float)
    verified_onsite: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stamp_title: Mapped[str] = mapped_column(String(120), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LandmarkAudioGuide(Base):
    """缓存式 AI 伴游语音讲解：按 (landmark_id, style) 全站共享缓存，避免重复 TTS 费用。"""

    __tablename__ = "landmark_audio_guides"
    __table_args__ = (UniqueConstraint("landmark_id", "style", name="uq_landmark_audio_guides_landmark_style"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    landmark_id: Mapped[int] = mapped_column(ForeignKey("landmarks.id", ondelete="CASCADE"), index=True, nullable=False)
    style: Mapped[str] = mapped_column(String(32), nullable=False, default="storyteller")
    script_text: Mapped[str] = mapped_column(Text, nullable=False)
    audio_path: Mapped[str | None] = mapped_column(String(255))
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=180)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UserAudioUnlock(Base):
    """非 Pro 用户单次积分（3 积分）解锁的地标语音记录，一次解锁永久可听。"""

    __tablename__ = "user_audio_unlocks"
    __table_args__ = (UniqueConstraint("user_id", "landmark_id", name="uq_user_audio_unlocks_user_landmark"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    landmark_id: Mapped[int] = mapped_column(ForeignKey("landmarks.id", ondelete="CASCADE"), index=True, nullable=False)
    unlocked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
