"""「参与共创」页面：AI 生成候选条目 + 同一页完善文字与相册后提交审核。"""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.auth import CurrentMember, LoginRequired, get_current_member
from app.db.session import get_db
from app.models.landmark import Landmark
from app.services.landmark_access import LandmarkAccessError, get_landmark_for_edit

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))


@router.get("/intake", response_class=HTMLResponse, include_in_schema=False)
def intake_page(
    request: Request,
    landmark_id: int | None = Query(default=None, ge=1),
    member: CurrentMember = Depends(get_current_member),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """?landmark_id= 为「完善并提交审核」模式，仅贡献者/管理员可打开。"""
    context: dict[str, object] = {
        "request": request,
        "title": "参与共创｜山河印迹",
        "edit_landmark_id": None,
        "edit_landmark_name": "",
    }
    if landmark_id is not None:
        if member.user_id is None:
            raise LoginRequired(f"/intake?landmark_id={landmark_id}")
        try:
            get_landmark_for_edit(db, member, landmark_id)
        except LandmarkAccessError as exc:
            status_code = 404 if "不存在" in str(exc) else 403
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        landmark = db.scalar(
            select(Landmark)
            .options(selectinload(Landmark.ip_work))
            .where(Landmark.id == landmark_id)
        )
        if landmark is None:
            raise HTTPException(status_code=404, detail="地标不存在。")
        context.update(
            {
                "title": f"完善并提交审核：{landmark.name}｜山河印迹",
                "edit_landmark_id": landmark.id,
                "edit_landmark_name": landmark.name,
            }
        )
    return templates.TemplateResponse(request, "agent_intake.html", context)
