import json
import queue
import threading

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from app.core.auth import CurrentMember, require_role
from app.models.enums import PublicationStatus, UserRole
from app.db.session import get_db
from app.models.itinerary import Itinerary
from app.schemas.itinerary import (
    ItineraryCreateRequest,
    ItineraryDayResponse,
    ItineraryListItem,
    ItineraryListResponse,
    ItineraryResponse,
    ItineraryStopResponse,
    ItineraryUpdateRequest,
)
from app.core.config import get_settings
from app.models.enums import CreditTransactionReason
from app.services.credits_service import (
    COST_ITINERARY_BASIC,
    COST_ITINERARY_PRO,
    CreditsService,
    InsufficientCreditsError,
)
from app.services.itinerary_detail_worker import refresh_details
from app.services.itinerary_exports import ItineraryExportService
from app.services.itinerary_planner import (
    EnhancementUnavailable,
    ItineraryConflict,
    ItineraryNotFound,
    ItineraryPlannerService,
)
from app.services.itinerary_validator import ItineraryValidationError
from app.services.key_resolution import KeyResolutionService

router = APIRouter(prefix="/api/v1/itineraries", tags=["itineraries"])


def _user_id(member: CurrentMember) -> int:
    """已认证会员 id。

    require_role(LEVEL1) 已保证 user_id 非空；不再为匿名访客创建共享 guest 身份。
    """
    assert member.user_id is not None  # 由权限依赖保证
    return member.user_id


UNAVAILABLE_LANDMARK_NAME = "地点已不可用"
UNAVAILABLE_NOTE = "该地点已下架或删除；保留你的备注与时间安排，但不再展示地点内容。"


def _generation_mode(itinerary: Itinerary) -> str:
    version = (itinerary.generator_version or "").lower()
    if "meituan" in version or "confirmed" in version:
        return "enhanced"
    if "deepseek" in version:
        return "llm"
    return "basic"


def _enhancement_warnings(itinerary: Itinerary) -> list[str]:
    summary = itinerary.budget_summary or {}
    warning = summary.get("meituan_plan_warning")
    return [str(warning)] if warning else []


def _response(itinerary: Itinerary) -> ItineraryResponse:
    return ItineraryResponse(
        id=itinerary.id,
        title=itinerary.title,
        status=itinerary.status,
        version=itinerary.version,
        start_date=itinerary.start_date,
        end_date=itinerary.end_date,
        daily_hours=itinerary.daily_hours,
        origin_city=itinerary.origin_city,
        return_city=itinerary.return_city,
        traveler_count=itinerary.traveler_count,
        budget_amount=itinerary.budget_amount,
        transport_preference=itinerary.transport_preference,
        auto_fill_nearby=itinerary.auto_fill_nearby,
        interests=itinerary.interests,
        lodging_mode=itinerary.lodging_mode,
        lodging_name=itinerary.lodging_name,
        lodging_address=itinerary.lodging_address,
        lodging_city=itinerary.lodging_city,
        lodging_reference=itinerary.lodging_reference,
        transport_reference=itinerary.transport_reference,
        budget_summary=itinerary.budget_summary,
        destination_country=itinerary.destination_country,
        destination_province=itinerary.destination_province,
        destination_city=itinerary.destination_city,
        generator_version=itinerary.generator_version,
        generation_mode=_generation_mode(itinerary),
        enhancement_warnings=_enhancement_warnings(itinerary),
        validation_error_summary=itinerary.validation_error_summary,
        created_at=itinerary.created_at,
        days=[
            ItineraryDayResponse(
                day_number=day.day_number,
                itinerary_date=day.itinerary_date,
                summary=day.summary,
                supplemental_items=day.supplemental_items,
                travel_context=day.travel_context,
                stops=[
                    _stop_response(stop)
                    for stop in sorted(day.stops, key=lambda value: value.stop_order)
                ],
            )
            for day in sorted(itinerary.days, key=lambda value: value.day_number)
        ],
        disclaimer="计划只基于已发布 IP 地标生成；交通、票价、营业、预约、天气及安全信息请在出行前向官方确认。",
    )


def _stop_response(stop) -> ItineraryStopResponse:
    """把行程站点映射为响应；地点被软删或已撤回时给占位而不是 500。"""
    landmark = stop.landmark
    if landmark is None:
        return ItineraryStopResponse(
            landmark_id=stop.landmark_id,
            stop_order=stop.stop_order,
            time_slot=stop.time_slot,
            planned_minutes=stop.planned_minutes,
            selection_reason=stop.selection_reason,
            user_note=stop.user_note,
            landmark_name=UNAVAILABLE_LANDMARK_NAME,
            work_title="",
            availability="unavailable",
            availability_note=UNAVAILABLE_NOTE,
        )
    public = (
        landmark.published_at is not None
        and landmark.ip_work is not None
        and landmark.ip_work.status == PublicationStatus.PUBLISHED
    )
    return ItineraryStopResponse(
        landmark_id=stop.landmark_id,
        stop_order=stop.stop_order,
        time_slot=stop.time_slot,
        planned_minutes=stop.planned_minutes,
        selection_reason=stop.selection_reason,
        user_note=stop.user_note,
        landmark_name=landmark.name,
        work_title=landmark.ip_work.title if landmark.ip_work else "",
        # 未公开时只保留用户看到过的名称，不再回传当前地址/交通内容
        normalized_address=landmark.location.normalized_address if (public and landmark.location) else None,
        transit_text=landmark.transit_text if public else None,
        data_updated_at=landmark.updated_at if public else None,
        availability="available" if public else "unavailable",
        availability_note=None if public else "该地点当前未公开，内容可能仍在重新审核；出发前请以官方信息确认。",
    )


def _planner(db: Session, member: CurrentMember) -> ItineraryPlannerService:
    return ItineraryPlannerService(db, KeyResolutionService(db).effective_settings(member, get_settings()))


def _needs_platform_credits(db: Session, member: CurrentMember) -> bool:
    """仅当开启平台托管模式、且非管理员、且用户未自配个人 DeepSeek Key 时走积分扣费。"""
    settings = get_settings()
    if not settings.platform_hosted_keys:
        return False
    from app.services.permissions import normalize_role

    if normalize_role(member.role) == UserRole.ADMIN:
        return False
    return KeyResolutionService(db).user_key(_user_id(member), "deepseek") is None


def _charge_for_itinerary(db: Session, member: CurrentMember, *, enhanced: bool) -> int:
    if not _needs_platform_credits(db, member):
        return 0
    amount = COST_ITINERARY_PRO if enhanced else COST_ITINERARY_BASIC
    reason = CreditTransactionReason.ITINERARY_PRO.value if enhanced else CreditTransactionReason.ITINERARY_BASIC.value
    note = "深度/增强行程规划" if enhanced else "基础行程规划"
    CreditsService(db).charge_credits(_user_id(member), amount, reason=reason, ref_type="itinerary", note=note)
    return amount


def _credits_error_detail(exc: InsufficientCreditsError) -> dict[str, object]:
    return {
        "code": "insufficient_credits",
        "message": str(exc),
        "required": exc.required,
        "balance": exc.balance,
        "available_pass_cards": exc.available_cards,
        "wallet_url": "/account/wallet",
        "intake_url": "/intake",
    }


def _sse_event(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _stream_itinerary_action(action) -> StreamingResponse:
    events: queue.Queue[tuple[str, dict[str, object]] | None] = queue.Queue()

    def emit(stage: str, message: str) -> None:
        events.put(("progress", {"stage": stage, "message": message}))

    def worker() -> None:
        try:
            response_model = action(emit)
            events.put(("result", response_model.model_dump(mode="json")))
        except EnhancementUnavailable as exc:
            events.put(
                (
                    "error",
                    {
                        "status_code": 422,
                        "detail": {
                            "code": "enhancement_unavailable",
                            "reason": exc.reason,
                            "message": str(exc),
                            "config_url": exc.config_url,
                            "fallback": "取消「外部行程增强」即可使用基础规划生成行程。",
                        },
                    },
                )
            )
        except ItineraryValidationError as exc:
            events.put(("error", {"status_code": 422, "detail": str(exc)}))
        except Exception as exc:
            events.put(("error", {"status_code": 500, "detail": f"行程生成失败：{exc}"}))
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


@router.post("/stream", dependencies=[Depends(require_role(UserRole.LEVEL1))])
def create_itinerary_stream(
    payload: ItineraryCreateRequest,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """SSE 流式推送基础行程生成的阶段进度与最终结果。"""
    try:
        charged = _charge_for_itinerary(db, member, enhanced=False)
    except InsufficientCreditsError as exc:
        raise HTTPException(status_code=402, detail=_credits_error_detail(exc)) from exc
    planner = _planner(db, member)
    user_id = _user_id(member)

    def run(emit):
        try:
            return _response(planner.create(user_id, payload, on_progress=emit))
        except Exception:
            if charged > 0:
                CreditsService(db).refund_credits(user_id, charged, ref_type="itinerary", note="基础行程生成失败自动退还")
            raise

    return _stream_itinerary_action(run)


@router.post("/finalize/stream", dependencies=[Depends(require_role(UserRole.LEVEL1))])
def finalize_itinerary_stream(
    payload: ItineraryCreateRequest,
    background_tasks: BackgroundTasks,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """SSE 流式推送外部增强行程的阶段进度与最终结果。"""
    try:
        charged = _charge_for_itinerary(db, member, enhanced=True)
    except InsufficientCreditsError as exc:
        raise HTTPException(status_code=402, detail=_credits_error_detail(exc)) from exc
    planner = _planner(db, member)
    user_id = _user_id(member)

    def run(emit):
        try:
            itinerary = planner.finalize(user_id, payload, on_progress=emit)
        except Exception:
            if charged > 0:
                CreditsService(db).refund_credits(user_id, charged, ref_type="itinerary", note="深度行程增强失败自动退还")
            raise
        if (itinerary.budget_summary or {}).get("detail_status") == "pending":
            background_tasks.add_task(refresh_details, user_id, itinerary.id)
        return _response(itinerary)

    return _stream_itinerary_action(run)


@router.post("", response_model=ItineraryResponse, dependencies=[Depends(require_role(UserRole.LEVEL1))])
def create_itinerary(
    payload: ItineraryCreateRequest,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> ItineraryResponse:
    try:
        charged = _charge_for_itinerary(db, member, enhanced=False)
    except InsufficientCreditsError as exc:
        raise HTTPException(status_code=402, detail=_credits_error_detail(exc)) from exc
    try:
        itinerary = _planner(db, member).create(_user_id(member), payload)
    except ItineraryValidationError as exc:
        if charged > 0:
            CreditsService(db).refund_credits(_user_id(member), charged, ref_type="itinerary", note="基础行程参数校验失败自动退还")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        if charged > 0:
            CreditsService(db).refund_credits(_user_id(member), charged, ref_type="itinerary", note="基础行程生成异常自动退还")
        raise
    return _response(itinerary)


@router.post("/finalize", response_model=ItineraryResponse, dependencies=[Depends(require_role(UserRole.LEVEL1))])
def finalize_itinerary(
    payload: ItineraryCreateRequest,
    background_tasks: BackgroundTasks,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> ItineraryResponse:
    try:
        charged = _charge_for_itinerary(db, member, enhanced=True)
    except InsufficientCreditsError as exc:
        raise HTTPException(status_code=402, detail=_credits_error_detail(exc)) from exc
    try:
        itinerary = _planner(db, member).finalize(_user_id(member), payload)
    except EnhancementUnavailable as exc:
        if charged > 0:
            CreditsService(db).refund_credits(_user_id(member), charged, ref_type="itinerary", note="外部增强不可用自动退还")
        raise HTTPException(
            status_code=422,
            detail={
                "code": "enhancement_unavailable",
                "reason": exc.reason,
                "message": str(exc),
                "config_url": exc.config_url,
                "fallback": "取消「外部行程增强」即可使用基础规划生成行程。",
            },
        ) from exc
    except ItineraryValidationError as exc:
        if charged > 0:
            CreditsService(db).refund_credits(_user_id(member), charged, ref_type="itinerary", note="增强行程校验失败自动退还")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        if charged > 0:
            CreditsService(db).refund_credits(_user_id(member), charged, ref_type="itinerary", note="增强行程生成异常自动退还")
        raise
    if (itinerary.budget_summary or {}).get("detail_status") == "pending":
        # 先返回行程，价格/大交通/住宿在后台补全，页面轮询状态后自动刷新
        background_tasks.add_task(refresh_details, _user_id(member), itinerary.id)
    return _response(itinerary)


@router.get("/{itinerary_id}/detail-status")
def itinerary_detail_status(
    itinerary_id: int,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> dict:
    """补全进度：pending / done / failed（页面据此决定是否刷新）。"""
    itinerary = _planner(db, member).get_owned(_user_id(member), itinerary_id)
    summary = itinerary.budget_summary or {}
    return {
        "detail_status": summary.get("detail_status") or "done",
        "detail_error": summary.get("detail_error"),
        "version": itinerary.version,
    }


@router.post("/{itinerary_id}/reprocess-meituan", response_model=ItineraryResponse, dependencies=[Depends(require_role(UserRole.LEVEL1))])
def reprocess_meituan_itinerary(
    itinerary_id: int,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> ItineraryResponse:
    try:
        itinerary = _planner(db, member).reprocess_meituan_plan(_user_id(member), itinerary_id)
    except ItineraryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ItineraryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _response(itinerary)


@router.post("/choice-preview", dependencies=[Depends(require_role(UserRole.LEVEL1))])
def preview_itinerary_choices(
    payload: ItineraryCreateRequest,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)),
    db: Session = Depends(get_db),
) -> dict:
    try:
        # 与 create/finalize 使用同一套用户密钥注入，绝不回落到系统密钥。
        return _planner(db, member).preview_choices(payload)
    except ItineraryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("", response_model=ItineraryListResponse, dependencies=[Depends(require_role(UserRole.LEVEL1))])
def list_itineraries(
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)), db: Session = Depends(get_db)
) -> ItineraryListResponse:
    items = _planner(db, member).list_owned(_user_id(member))
    return ItineraryListResponse(
        items=[
            ItineraryListItem(
                id=item.id, title=item.title, status=item.status, version=item.version,
                start_date=item.start_date, end_date=item.end_date, created_at=item.created_at,
            )
            for item in items
        ]
    )


@router.get("/{itinerary_id}", response_model=ItineraryResponse, dependencies=[Depends(require_role(UserRole.LEVEL1))])
def get_itinerary(
    itinerary_id: int, member: CurrentMember = Depends(require_role(UserRole.LEVEL1)), db: Session = Depends(get_db)
) -> ItineraryResponse:
    try:
        return _response(_planner(db, member).get_owned(_user_id(member), itinerary_id))
    except ItineraryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{itinerary_id}", response_model=ItineraryResponse, dependencies=[Depends(require_role(UserRole.LEVEL1))])
def update_itinerary(
    itinerary_id: int, payload: ItineraryUpdateRequest,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)), db: Session = Depends(get_db),
) -> ItineraryResponse:
    try:
        itinerary = _planner(db, member).update_days(
            _user_id(member),
            itinerary_id,
            payload.title,
            payload.days,
            expected_version=payload.expected_version,
        )
    except ItineraryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ItineraryConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ItineraryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _response(itinerary)


@router.delete("/{itinerary_id}", status_code=204, dependencies=[Depends(require_role(UserRole.LEVEL1))])
def delete_itinerary(
    itinerary_id: int, member: CurrentMember = Depends(require_role(UserRole.LEVEL1)), db: Session = Depends(get_db)
) -> Response:
    try:
        _planner(db, member).delete(_user_id(member), itinerary_id)
    except ItineraryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(status_code=204)


@router.get("/{itinerary_id}/exports/{file_format}", dependencies=[Depends(require_role(UserRole.LEVEL1))])
def export_itinerary(
    itinerary_id: int, file_format: str,
    member: CurrentMember = Depends(require_role(UserRole.LEVEL1)), db: Session = Depends(get_db),
) -> Response:
    try:
        itinerary = _planner(db, member).get_owned(_user_id(member), itinerary_id)
    except ItineraryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    service = ItineraryExportService(db)
    exporters = {
        "html": service.export_html,
        "docx": service.export_docx,
        "xlsx": service.export_xlsx,
        "pdf": service.export_pdf,
    }
    if file_format not in exporters:
        raise HTTPException(status_code=404, detail="Unsupported itinerary export format.")
    if file_format == "pdf" and _needs_platform_credits(db, member):
        from app.services.credits_service import COST_PDF_EXPORT

        pro_active, _ = CreditsService(db).pro_status(_user_id(member))
        if not pro_active:
            try:
                CreditsService(db).charge_credits(
                    _user_id(member),
                    COST_PDF_EXPORT,
                    reason=CreditTransactionReason.PDF_EXPORT.value,
                    ref_type="itinerary",
                    ref_id=str(itinerary.id),
                    note=f"导出《{itinerary.title}》巡礼手账 PDF",
                )
            except InsufficientCreditsError as exc:
                raise HTTPException(status_code=402, detail=_credits_error_detail(exc)) from exc
    file = exporters[file_format](itinerary)
    return Response(content=file.content, media_type=file.media_type, headers={"Content-Disposition": f'attachment; filename="{file.filename}"'})
