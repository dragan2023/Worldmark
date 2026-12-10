"""相册编辑入口（兼容旧链接）：统一收敛到「参与共创」页的完善与提交审核流程。

历史上相册有独立的编辑页，导致「上传即上线」绕过管理员审核。现在相册与文字
描述一起在 `/intake?landmark_id=<id>` 完成，提交后进入待审核状态。
"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.core.auth import CurrentMember, require_page_role
from app.db.session import get_db
from app.models.enums import UserRole
from app.services.landmark_access import LandmarkAccessError, get_landmark_for_edit

router = APIRouter()


@router.get("/landmarks/{landmark_id}/album/edit", include_in_schema=False)
def album_edit_page(
    landmark_id: int,
    member: CurrentMember = Depends(require_page_role(UserRole.LEVEL2)),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """页面级先判权限：匿名跳登录，非贡献者/管理员返回说明性 403。"""
    try:
        get_landmark_for_edit(db, member, landmark_id)
    except LandmarkAccessError as exc:
        status_code = 404 if "不存在" in str(exc) else 403
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return RedirectResponse(f"/intake?landmark_id={landmark_id}", status_code=303)
