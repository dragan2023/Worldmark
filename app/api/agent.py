"""「一键入库」AI Agent 接口。

权限口径：需要登录会员（开发环境 dev_bypass_auth 自动以本地开发者身份运行）。
生成结果固定为 candidate 候选状态，公开仍走管理员审核发布流程。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import queue
import threading

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import CurrentMember, require_member
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.contribution import LandmarkContribution
from app.models.enums import IPType, UserRole
from app.models.user import User
from app.services.landmark_intake_agent import (
    LandmarkIntakeAgent,
    LandmarkIntakeDuplicate,
    LandmarkIntakeError,
    LandmarkIntakeUnavailable,
)
from app.services.key_resolution import KeyResolutionService
from app.services.permissions import normalize_role

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])

# 非管理员用户每日免费 AI 共创次数上限（防恶意刷接口，管理员不限）
DAILY_COCREATE_LIMIT = 5


class LandmarkIntakeRequest(BaseModel):
    """自然语言输入：作品名 + 地标名，可选显式指定所属门类。"""

    input: str = Field(min_length=2, max_length=500, examples=["黑神话悟空 小西天"])
    ip_type: str | None = Field(default=None, max_length=20)


def _daily_intake_usage(db: Session, member: CurrentMember) -> dict[str, object]:
    is_admin = normalize_role(member.role) == UserRole.ADMIN
    since = datetime.now(UTC) - timedelta(hours=24)
    used = int(
        db.scalar(
            select(func.count())
            .select_from(LandmarkContribution)
            .where(
                LandmarkContribution.contributor_user_id == member.user_id,
                LandmarkContribution.created_at >= since,
            )
        )
        or 0
    )
    remaining = None if is_admin else max(0, DAILY_COCREATE_LIMIT - used)
    return {
        "limit": None if is_admin else DAILY_COCREATE_LIMIT,
        "used": used,
        "remaining": remaining,
        "unlimited": is_admin,
    }


def _check_daily_quota(db: Session, member: CurrentMember) -> None:
    quota = _daily_intake_usage(db, member)
    if not quota["unlimited"] and (quota["remaining"] or 0) <= 0:
        raise HTTPException(
            status_code=429,
            detail=f"今日免费 AI 共创次数已达上限（{DAILY_COCREATE_LIMIT} 次/24 小时），明天再来继续共创吧！",
        )


def _validate_ip_type(raw: str | None) -> str | None:
    value = (raw or "").strip().lower()
    if not value:
        return None
    try:
        return IPType(value).value
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"不支持的门类：{value}") from exc


def get_intake_agent(
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LandmarkIntakeAgent:
    """装配共创 Agent（全员免费共享平台内置 API，自配个人 Key 时仍优先个人 Key）。"""
    effective = KeyResolutionService(db).cocreate_effective_settings(member, settings)
    return LandmarkIntakeAgent(db, effective)


@router.get("/landmarks/intake/quota")
def intake_quota(
    member: CurrentMember = Depends(require_member),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    return _daily_intake_usage(db, member)


def _record_contribution_and_build_response(
    db: Session,
    member: CurrentMember,
    outcome,
) -> dict[str, object]:
    # 记录贡献归属：发布后用于自动提权（二级 → 一级）
    contributor = db.get(User, member.user_id)
    if contributor is not None and contributor.username:
        contributor_name = contributor.username
    elif contributor is not None and contributor.email:
        contributor_name = contributor.email.split("@")[0]
    else:
        contributor_name = f"会员{member.user_id}"
    db.add(LandmarkContribution(
        landmark_id=outcome.landmark_id,
        contributor_name=contributor_name[:100],
        contributor_user_id=member.user_id,
    ))
    db.commit()

    return {
        "landmark_id": outcome.landmark_id,
        "detail_url": f"/landmarks/{outcome.landmark_id}",
        "work_title": outcome.work_title,
        "ip_type": outcome.ip_type,
        "landmark_name": outcome.landmark_name,
        "address": outcome.address,
        "latitude": outcome.latitude,
        "longitude": outcome.longitude,
        "description": outcome.description,
        "source_url": outcome.source_url,
        "warnings": outcome.warnings,
        "steps": [{"name": step.name, "status": step.status, "detail": step.detail} for step in outcome.steps],
        "search_run_id": outcome.search_run_id,
        "review_note": "条目已作为候选入库（未公开），需管理员审核发布后才会出现在目录中。",
    }


def _sse_event(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/landmarks/intake")
def intake_landmark(
    payload: LandmarkIntakeRequest,
    member: CurrentMember = Depends(require_member),
    agent: LandmarkIntakeAgent = Depends(get_intake_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    _check_daily_quota(db, member)
    ip_type_override = _validate_ip_type(payload.ip_type)
    try:
        outcome = agent.intake(payload.input, ip_type_override=ip_type_override)
    except LandmarkIntakeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LandmarkIntakeDuplicate as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LandmarkIntakeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return _record_contribution_and_build_response(db, member, outcome)


@router.post("/landmarks/intake/stream")
def intake_landmark_stream(
    payload: LandmarkIntakeRequest,
    member: CurrentMember = Depends(require_member),
    agent: LandmarkIntakeAgent = Depends(get_intake_agent),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """SSE 流式推送一键入库各阶段进度（step）与最终结果（result/error）。"""
    _check_daily_quota(db, member)
    ip_type_override = _validate_ip_type(payload.ip_type)
    events: queue.Queue[tuple[str, dict[str, object]] | None] = queue.Queue()

    def worker() -> None:
        try:
            outcome = agent.intake(
                payload.input,
                ip_type_override=ip_type_override,
                on_step=lambda step: events.put(
                    ("step", {"name": step.name, "status": step.status, "detail": step.detail})
                ),
            )
            result = _record_contribution_and_build_response(db, member, outcome)
            events.put(("result", result))
        except LandmarkIntakeUnavailable as exc:
            events.put(("error", {"status_code": 503, "detail": str(exc)}))
        except LandmarkIntakeDuplicate as exc:
            events.put(("error", {"status_code": 409, "detail": str(exc)}))
        except LandmarkIntakeError as exc:
            events.put(("error", {"status_code": 422, "detail": str(exc)}))
        except Exception as exc:
            events.put(("error", {"status_code": 500, "detail": f"一键入库执行失败：{exc}"}))
        finally:
            events.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def generate():
        while True:
            item = events.get()
            if item is None:
                break
            event_name, data = item
            yield _sse_event(event_name, data)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
