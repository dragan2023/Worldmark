"""Web 页：「山河行帖」卡包与积分钱包。"""

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.core.auth import CurrentMember, require_page_role
from app.db.session import get_db
from app.models.enums import UserRole
from app.services.credits_service import CreditsService

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))


@router.get("/account/wallet", response_class=HTMLResponse, include_in_schema=False)
def account_wallet_page(
    request: Request,
    member: CurrentMember = Depends(require_page_role(UserRole.LEVEL2)),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    snapshot = CreditsService(db).wallet_snapshot(member.user_id)
    return templates.TemplateResponse(
        request,
        "account_wallet.html",
        {"request": request, "title": "山河行帖与积分｜山河印迹", "wallet": snapshot},
    )
