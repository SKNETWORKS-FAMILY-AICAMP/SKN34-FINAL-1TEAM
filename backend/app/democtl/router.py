"""시연 조종 API (멘토 #22). DEMO_CONTROL=true이고 production이 아닐 때만 열리고(아니면 404), 관리자만 쓴다."""

import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user_optional
from app.auth.models import User
from app.db import get_session
from app.democtl import service
from app.democtl.schemas import (
    DealAction,
    DemoActOut,
    DemoBoardOut,
    DemoProjectOut,
    VisitAction,
)
from app.schedule import service as schedule_service
from app.shared.clock import now_utc
from app.shared.errors import AppError
from app.visit import service as visit_service

router = APIRouter(prefix="/admin/demo", tags=["시연 조종"])


async def demo_admin(user: User | None = Depends(current_user_optional)) -> User:
    """꺼져 있으면 로그인과 상관없이 404(있는지도 알리지 않음), 켜져 있으면 관리자만"""
    if not service.enabled():
        raise AppError(404, "not_found", "찾을 수 없어요.")
    if user is None:
        raise AppError(401, "login_required", "로그인해 주세요.")
    if user.role != "admin":
        raise AppError(403, "forbidden", "이 기능을 쓸 권한이 없어요.")
    return user


async def demo_session(s: AsyncSession = Depends(get_session)) -> AsyncIterator[AsyncSession]:
    """업체 행동이 남긴 화면 신호(실측 · 확정 건)를 응답 전에 보낸다. 오류로 끝나면 버린다."""
    try:
        yield s
    except Exception:
        visit_service.drop_later(s)
        schedule_service.drop_later(s)
        raise
    await visit_service.flush_later(s)
    await schedule_service.flush_later(s)


Session = Depends(demo_session, scope="function")


@router.get("/projects", response_model=list[DemoProjectOut], summary="조종할 공사 (최근 순)")
async def projects(
    email: str | None = Query(default=None, max_length=254, description="고객 이메일로 거르기"),
    _: User = Depends(demo_admin),
    s: AsyncSession = Session,
) -> list[DemoProjectOut]:
    return await service.projects(s, email)


@router.get(
    "/projects/{project_id}", response_model=DemoBoardOut, summary="공사의 업체별 줄과 누를 단추"
)
async def board(
    project_id: uuid.UUID, _: User = Depends(demo_admin), s: AsyncSession = Session
) -> DemoBoardOut:
    return await service.board(s, project_id, now_utc())


@router.post(
    "/visits/{visit_id}/{action}",
    response_model=DemoActOut,
    summary="실측 요청에 업체 행동 (실측 날짜 보냄 · 수락 · 실측함 · 안 옴 · 답 없음 · 견적서 보냄)",
)
async def act_visit(
    visit_id: uuid.UUID,
    action: VisitAction,
    _: User = Depends(demo_admin),
    s: AsyncSession = Session,
) -> DemoActOut:
    pid, message = await service.act_visit(s, visit_id, action, now_utc())
    return DemoActOut(message=message, board=await service.board(s, pid, now_utc()))


@router.post(
    "/deals/{deal_id}/{action}",
    response_model=DemoActOut,
    summary="확정 건에 업체 행동 (공사 날짜 제안 · 최종견적서 보냄)",
)
async def act_deal(
    deal_id: uuid.UUID,
    action: DealAction,
    _: User = Depends(demo_admin),
    s: AsyncSession = Session,
) -> DemoActOut:
    pid, message = await service.act_deal(s, deal_id, action, now_utc())
    return DemoActOut(message=message, board=await service.board(s, pid, now_utc()))
