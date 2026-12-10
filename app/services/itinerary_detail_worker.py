"""后台补全行程细节：先返回行程，再补齐价格、大交通与住宿。

放在请求之外的独立会话里执行，避免长任务占住请求连接；失败只标记状态，
不影响已经生成并展示的行程主体。
"""

from __future__ import annotations

import logging

from app.core.auth import CurrentMember
from app.core.config import Settings, get_settings
from app.db.session import SessionLocal
from app.models.enums import MembershipTier, UserRole
from app.models.user import User
from app.services.itinerary_planner import ItineraryPlannerService
from app.services.key_resolution import KeyResolutionService

logger = logging.getLogger("app.services.itinerary_detail_worker")

# 同一行程被重复触发的保护（单进程内足够：任务都是本进程启动的）
_running: set[int] = set()


def _effective_settings_for_user(db, user_id: int) -> Settings:
    """按用户角色解析后台任务的生效密钥，确保普通用户不会越权消耗系统密钥。"""
    user = db.get(User, user_id)
    role = user.role if user is not None else UserRole.LEVEL2
    member = CurrentMember(user_id=user_id, tier=MembershipTier.FREE, role=role)
    return KeyResolutionService(db).effective_settings(member, get_settings())


def refresh_details(user_id: int, itinerary_id: int) -> None:
    if itinerary_id in _running:
        logger.info("itinerary details already running id=%s", itinerary_id)
        return
    _running.add(itinerary_id)
    db = SessionLocal()
    try:
        effective = _effective_settings_for_user(db, user_id)
        ItineraryPlannerService(db, settings=effective).complete_details(user_id, itinerary_id)
    except Exception as exc:  # 后台任务任何异常都不能冒泡
        logger.warning("itinerary details failed id=%s reason=%s", itinerary_id, str(exc)[:200])
        try:
            db.rollback()
            effective = _effective_settings_for_user(db, user_id)
            ItineraryPlannerService(db, settings=effective).mark_details_failed(user_id, itinerary_id, str(exc))
        except Exception:
            logger.exception("itinerary details mark_failed failed id=%s", itinerary_id)
    finally:
        _running.discard(itinerary_id)
        db.close()
