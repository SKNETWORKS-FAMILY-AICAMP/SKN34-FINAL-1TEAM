"""시연 조종 (멘토 #22): 업체 쪽 행동을 관리자 단추로 일으킨다.

- 켜는 법: DEMO_CONTROL=true. production에서는 켜도 닫힌다(router가 404).
- 업체 행동은 업체 화면이 부르는 service 공개 함수(visit.flow · visit.service · schedule.service)를 그 업체 계정으로
  그대로 부른다. 상태 전이 · 이력 · 알림 · 기한 일 · 금액 계산(계산 엔진)이 진짜와 같다. 상태는 여기서 바꾸지 않는다.
- 시간이 지나야 하는 일(실측 날 · 공사 끝난 날 · 답 기한)은 시연 데이터 도구처럼 날짜 칸만 지난 쪽으로 옮긴다.
  날은 주 단위로 옮겨 요일이 그대로다.
- 업체가 적는 금액 · 파일은 시연 값(QUOTE_WON · FINAL_WON · demo_assets)이다.
"""

import asyncio
import io
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers, UploadFile

from app.auth import repository as auth_repo
from app.auth.models import User
from app.config import settings
from app.democtl.schemas import (
    DealAction,
    DemoActionOut,
    DemoBoardOut,
    DemoProjectOut,
    DemoRowOut,
    VisitAction,
)
from app.files import service as files_service
from app.jobs.models import Job
from app.project.models import Project, ProjectTrade
from app.quote.schemas import QuoteDraftIn
from app.schedule import service as schedule_service
from app.schedule.models import DateProposal, DateRequest, Deal, FinalQuote
from app.schedule.schemas import DoneIn, FinalQuoteIn
from app.seed import sample_pdf
from app.shared.clock import SEOUL
from app.shared.errors import AppError
from app.shared.korean import i_ga
from app.visit import flow as visit_flow
from app.visit import service as visit_service
from app.visit.models import Visit, VisitHold
from app.visit.schemas import WindowIn

VISIT_STATE = {
    "requested": "업체 답 기다림",
    "offered": "고객이 실측 날짜 고를 차례",
    "picked": "업체 수락 기다림",
    "proposed": "업체가 다른 날 제안함",
    "booked": "실측 확정",
    "visited": "실측 받음",
    "quoted": "실측 견적서 보냄",
    "chosen": "업체 확정됨",
    "declined": "업체가 못 받음",
    "expired": "기한 지남",
    "cancelled": "취소됨",
    "no_show": "업체가 안 옴",
    "closed": "닫힘",
}
DEAL_STATE = {
    "confirmed": "공사 날짜 기다림",
    "scheduled": "공사 날짜 정해짐",
    "checking": "공사 끝 · 고객 확인 기다림",
    "fixing": "남은 일 하는 중",
    "done": "공사 끝",
    "reselected": "다시 고름",
}
ACTION = {  # 열쇠 → (단추 이름, 누르면 바뀌는 것)
    "window": ("실측 날짜 보냄", "업체가 되는 기간을 보내요. 고객이 그 안에서 날짜를 골라요."),
    "accept": ("실측 수락", "고객이 고른 날로 실측이 확정돼요."),
    "visited": ("실측함", "실측 날을 지난 날로 옮겨요. 이제 견적서를 보낼 수 있어요."),
    "no_show": ("안 옴", "실측 날을 지난 날로 옮겨요. 고객 화면에서 '업체가 안 왔어요'를 눌러요."),
    "no_reply": (
        "답 없음",
        "업체가 기한까지 답하지 않은 것으로 해요. 요청은 끝나고, 고른 날짜는 풀려요.",
    ),
    "quote": ("실측 견적서 보냄", "업체 양식 견적서 파일과 금액을 보내요."),
    "dates": ("공사 날짜 제안", "앞 공정이 끝난 뒤로 공사 날짜를 내요. 고객이 수락해요."),
    "final": ("최종견적서 보냄", "공사를 끝냈다고 올리고 최종견적서를 보내요."),
}
VISIT_ACTIONS: dict[str, tuple[VisitAction, ...]] = {
    "requested": ("window", "no_reply"),
    "picked": ("accept", "no_reply"),
    "booked": ("visited", "no_show", "quote"),
    "visited": ("quote",),
}
FINAL_FROM = ("scheduled", "fixing", "checking", "done")
# 업체가 적는 낼 금액(부가세 포함으로 적음, 시연 값). 같은 공정 업체끼리 달라 보이게 세 벌
QUOTE_WON = {
    "dobae": (2_980_000, 3_150_000, 3_300_000),
    "mokgong": (1_450_000, 1_620_000, 1_380_000),
    "floor": (3_820_000, 4_100_000, 3_650_000),
    "tile": (1_900_000, 2_050_000, 1_850_000),
}
FINAL_WON = {
    "dobae": (3_030_000, 3_150_000, 3_360_000),
    "mokgong": (1_510_000, 1_620_000, 1_430_000),
    "floor": (3_820_000, 4_180_000, 3_650_000),
    "tile": (1_900_000, 2_050_000, 1_900_000),
}
WORK_DAYS = {"dobae": 3, "mokgong": 2, "floor": 2, "tile": 2}
SPEC = {
    "dobae": "LX 디아망 실크",
    "mokgong": "영림 몰딩 · 걸레받이 60mm",
    "floor": "동화 강마루 진 그랜드",
}
ASSETS = Path(__file__).resolve().parent.parent / "demo_assets"
QUOTE_IMG = {"dobae": "quote-dobae{n}.jpg", "mokgong": "quote-mok{n}.jpg"}
FINAL_PDF = sample_pdf(b"SAMPLE FINAL QUOTE - mitjip demo only")
QUOTE_PDF = sample_pdf(b"SAMPLE QUOTE - mitjip demo only")


def enabled() -> bool:
    """시연 조종을 열지: 환경변수로 켜고, production에서는 늘 닫는다"""
    return settings.demo_control and settings.app_env != "production"


def _today(now: datetime) -> date:
    return now.astimezone(SEOUL).date()


def _pick(vendor_id: uuid.UUID, n: int = 3) -> int:
    """업체마다 늘 같은 시연 값 번호(0 ~ n-1)"""
    return vendor_id.int % n


def _weeks_back(day: date, today: date) -> timedelta:
    """day가 오늘 전이 되도록 거꾸로 옮길 주 수 (요일이 그대로)"""
    return timedelta(weeks=max(0, (day - today).days // 7 + 1))


# ---------------- 읽기 ----------------


async def projects(s: AsyncSession, email: str | None, limit: int = 30) -> list[DemoProjectOut]:
    """최근 공사(고객 이메일로 거를 수 있음)"""
    q = (
        select(Project, User)
        .join(User, User.id == Project.owner_id)
        .where(User.role == "customer")
        .order_by(Project.created_at.desc())
        .limit(limit)
    )
    if email:
        q = q.where(User.email == email.strip().lower())
    rows = (await s.execute(q)).all()
    trades = await _trades(s, [p.id for p, _ in rows])
    return [_project_out(p, u, trades.get(p.id, [])) for p, u in rows]


async def _trades(s: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    out: dict[uuid.UUID, list[str]] = {}
    if not ids:
        return out
    q = select(ProjectTrade.project_id, ProjectTrade.trade).where(ProjectTrade.project_id.in_(ids))
    for pid, trade in (await s.execute(q)).all():
        out.setdefault(pid, []).append(trade)
    return out


def _project_out(p: Project, owner: User, trades: list[str]) -> DemoProjectOut:
    order = ("mokgong", "dobae", "floor", "tile")
    return DemoProjectOut(
        id=p.id,
        code=p.code,
        title=p.title,
        owner_email=owner.email,
        owner_name=owner.name,
        trades=sorted(trades, key=lambda t: order.index(t) if t in order else len(order)),
        created_at=p.created_at,
    )


def _acts(keys: tuple[str, ...]) -> list[DemoActionOut]:
    return [DemoActionOut(key=k, label=ACTION[k][0], hint=ACTION[k][1]) for k in keys]


async def board(s: AsyncSession, project_id: uuid.UUID, now: datetime) -> DemoBoardOut:
    """공사 하나의 업체별 줄과 지금 누를 수 있는 단추"""
    p = await s.get(Project, project_id)
    if p is None:
        raise AppError(404, "not_found", "공사를 찾을 수 없어요.")
    owner = await auth_repo.user_by_id(s, p.owner_id)
    assert owner is not None
    today = _today(now)
    visits = list(
        (
            await s.scalars(
                select(Visit)
                .where(Visit.project_id == p.id, Visit.vendor_id.is_not(None))
                .order_by(Visit.trade, Visit.created_at, Visit.id)
            )
        ).all()
    )
    deals = list(
        (
            await s.scalars(
                select(Deal).where(Deal.project_id == p.id).order_by(Deal.created_at, Deal.id)
            )
        ).all()
    )
    vendor_ids = {x.vendor_id for x in [*visits, *deals] if x.vendor_id}
    emails = dict(
        (await s.execute(select(User.id, User.email).where(User.id.in_(vendor_ids)))).all()
    )
    deal_ids = [d.id for d in deals]
    finals = set(
        (await s.scalars(select(FinalQuote.deal_id).where(FinalQuote.deal_id.in_(deal_ids)))).all()
    )
    to_date = await _deals_to_date(s, deal_ids)
    rows: list[DemoRowOut] = []
    for v in visits:
        keys = VISIT_ACTIONS.get(v.status, ())
        if v.status == "booked" and v.booked_day is not None and v.booked_day < today:
            keys = ("quote",)  # 실측 날이 이미 지남
        rows.append(
            DemoRowOut(
                kind="visit",
                id=v.id,
                trade=v.trade,
                vendor_name=v.vendor_name,
                vendor_email=emails.get(v.vendor_id),
                state=VISIT_STATE.get(v.status, "닫힘"),
                day=v.booked_day,
                half=visit_service.HALF_LABEL.get(v.booked_half or ""),
                actions=_acts(keys),
            )
        )
    for d in deals:
        keys: tuple[str, ...] = ()
        if d.id in to_date:
            keys += ("dates",)
        if d.status in FINAL_FROM and d.id not in finals:
            keys += ("final",)
        rows.append(
            DemoRowOut(
                kind="deal",
                id=d.id,
                trade=d.trade,
                vendor_name=d.vendor_name,
                vendor_email=emails.get(d.vendor_id),
                state=DEAL_STATE.get(d.status, "닫힘"),
                day=d.start_date,
                end=d.end_date,
                actions=_acts(keys),
            )
        )
    trades = (await _trades(s, [p.id])).get(p.id, [])
    return DemoBoardOut(project=_project_out(p, owner, trades), rows=rows)


async def _deals_to_date(s: AsyncSession, deal_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """업체가 공사 날짜를 낼 차례인 확정 건: 처음 낼 때(수락 기다리는 제안 없음) · 고객이 다른 날을 요청함"""
    if not deal_ids:
        return set()
    pending = (
        select(DateProposal.id)
        .where(DateProposal.deal_id == Deal.id, DateProposal.status == "pending")
        .exists()
    )
    asked = (
        select(DateRequest.id)
        .where(DateRequest.deal_id == Deal.id, DateRequest.status == "open")
        .exists()
    )
    q = select(Deal.id).where(
        Deal.id.in_(deal_ids),
        ((Deal.status == "confirmed") & ~pending & ~asked)
        | (Deal.status.in_(("confirmed", "scheduled")) & asked),
    )
    return set((await s.scalars(q)).all())


# ---------------- 업체 행동 ----------------


async def _vendor(s: AsyncSession, vendor_id: uuid.UUID | None) -> User:
    u = await auth_repo.user_by_id(s, vendor_id) if vendor_id else None
    if u is None or u.role != "vendor":
        raise AppError(409, "invalid_state", "업체 계정이 없는 줄이에요.")
    return u


async def _file(s: AsyncSession, owner: User, data: bytes, ctype: str, name: str) -> uuid.UUID:
    """파일 올리기와 같은 길(검사 → 저장 → 행). 저장이 실패하면 디스크 파일을 지운다"""
    upload = UploadFile(
        file=io.BytesIO(data), filename=name, headers=Headers({"content-type": ctype})
    )
    prepared = await files_service.prepare("quote_doc", upload)
    row = await files_service.persist(s, owner.id, prepared)
    try:
        await s.commit()
    except Exception:
        files_service.discard(row)
        raise
    return row.id


async def _quote_doc(s: AsyncSession, vendor: User, trade: str) -> uuid.UUID:
    """업체 양식 견적서 한 장: 도배 · 목공은 견적서 사진, 그 밖은 빈 PDF"""
    pattern = QUOTE_IMG.get(trade)
    path = ASSETS / pattern.format(n=_pick(vendor.id) + 1) if pattern else None
    if path is not None and path.exists():
        data = await asyncio.to_thread(path.read_bytes)
        return await _file(s, vendor, data, "image/jpeg", "실측견적서.jpg")
    return await _file(s, vendor, QUOTE_PDF, "application/pdf", "실측견적서.pdf")


async def act_visit(
    s: AsyncSession, visit_id: uuid.UUID, action: VisitAction, now: datetime
) -> tuple[uuid.UUID, str]:
    """실측 요청 하나에 업체 행동. 돌려주는 값: (공사 id, 알림 문구)"""
    v = await s.get(Visit, visit_id)
    if v is None or v.vendor_id is None:
        raise AppError(404, "not_found", "실측 요청을 찾을 수 없어요.")
    if action not in VISIT_ACTIONS.get(v.status, ()):
        raise AppError(409, "stale", "지금 상태에서는 누를 수 없어요. 새로 불러와 주세요.")
    vendor = await _vendor(s, v.vendor_id)
    pid, name, today = v.project_id, v.vendor_name, _today(now)
    if action == "window":
        tomorrow = today + timedelta(days=1)
        start = max(v.wish_start or tomorrow, tomorrow)
        end = min(max(v.wish_end or start, start + timedelta(days=13)), start + timedelta(days=62))
        await visit_flow.answer_window(s, vendor, v.id, WindowIn(start=start, end=end), now)
        return pid, f"{i_ga(name)} 실측 기간을 보냈어요. 고객 화면에서 날짜를 골라요."
    if action == "accept":
        await visit_flow.accept(s, vendor, v.id, now)
        return pid, f"{i_ga(name)} 실측을 수락했어요. 고객 화면에 실측 확정이 보여요."
    if action in ("visited", "no_show"):
        await _pass_visit_day(s, v, today)
        if action == "visited":
            return pid, f"{name} 실측 날이 지났어요. 이제 '실측 견적서 보냄'을 누를 수 있어요."
        return pid, f"{name} 실측 날이 지났어요. 고객 화면에서 '업체가 안 왔어요'를 눌러요."
    if action == "no_reply":
        asked = v.status == "requested"
        await _expire(s, v, now)
        if asked:
            return pid, f"{i_ga(name)} 기한까지 답하지 않았어요. 고객 화면에서 새 업체를 골라요."
        return (
            pid,
            f"{i_ga(name)} 수락하지 않아 날짜가 풀렸어요. 고객이 다시 고르거나 새 업체를 골라요.",
        )
    # quote: 실측 날이 아직이면 지난 날로 옮기고 보낸다
    if v.status == "booked" and v.booked_day is not None and v.booked_day >= today:
        await _pass_visit_day(s, v, today)
    measured = min(v.booked_day or today, today)
    trade, n = v.trade, _pick(vendor.id)
    fid = await _quote_doc(s, vendor, trade)
    data = QuoteDraftIn(
        file_ids=[fid],
        measured_on=measured,
        entered_amount=QUOTE_WON.get(trade, QUOTE_WON["dobae"])[n],
        vat_mode="included",
        days=WORK_DAYS.get(trade, 2),
        valid_until=today + timedelta(days=14),
        incl_removal=True,
        incl_waste=True,
        incl_moving=trade != "mokgong",
        incl_baseboard=trade != "dobae",
        paper_spec=SPEC.get(trade),
        warranty_months=12,
    )
    await visit_service.save_quote(s, vendor, v.id, data, today)
    await visit_service.send_quote(s, vendor, v.id, today)
    return pid, f"{i_ga(name)} 실측 견적서를 보냈어요. 고객 화면에서 견적서를 비교하고 확정해요."


async def _pass_visit_day(s: AsyncSession, v: Visit, today: date) -> None:
    """시연만: 확정한 실측 날(사본)을 오늘 전 같은 요일로 옮긴다. 상태는 그대로(booked)"""
    if v.status != "booked" or v.booked_day is None:
        raise AppError(409, "stale", "실측이 확정된 요청이 아니에요.")
    back = _weeks_back(v.booked_day, today)
    if back:
        await s.execute(
            update(Visit)
            .where(Visit.id == v.id, Visit.status == "booked")
            .values(booked_day=Visit.booked_day - back)
        )
        await s.commit()
        await s.refresh(v)


async def _expire(s: AsyncSession, v: Visit, now: datetime) -> None:
    """시연만: 업체 답 기한(요청 48시간 · 잡아 둔 반나절)을 지금 전으로 당기고 기한 일을 바로 거둔다.
    상태는 기한 일 처리 함수(visit.jobs)가 worker와 같은 길로 바꾼다."""
    from app import worker  # 조립 층: 기한 일 처리 함수 표

    past = now - timedelta(seconds=1)
    if v.status == "requested":
        kind = "visit_reply_due"
        await s.execute(update(Visit).where(Visit.id == v.id).values(reply_due_at=past))
    else:
        kind = "visit_accept_due"
        await s.execute(
            update(VisitHold)
            .where(
                VisitHold.visit_id == v.id,
                VisitHold.kind == "hold",
                VisitHold.status == "active",
            )
            .values(until=past)
        )
    moved = await s.execute(
        update(Job)
        .where(Job.kind == kind, Job.ref_id == v.id, Job.status == "pending")
        .values(run_at=past)
    )
    await s.commit()
    if not moved.rowcount:
        raise AppError(409, "stale", "거둘 기한 일이 없어요. 새로 불러와 주세요.")
    await worker.sweep(now)
    s.expire_all()


async def act_deal(
    s: AsyncSession, deal_id: uuid.UUID, action: DealAction, now: datetime
) -> tuple[uuid.UUID, str]:
    """확정 건 하나에 업체 행동. 돌려주는 값: (공사 id, 알림 문구)"""
    from app import demo  # 시연 자동 응답과 같은 날짜 내기 (조립 층)

    d = await s.get(Deal, deal_id)
    if d is None:
        raise AppError(404, "not_found", "확정 건을 찾을 수 없어요.")
    vendor = await _vendor(s, d.vendor_id)
    pid, name, today = d.project_id, d.vendor_name, _today(now)
    if action == "dates":
        if d.id not in await _deals_to_date(s, [d.id]):
            raise AppError(409, "stale", "지금은 공사 날짜를 낼 차례가 아니에요.")
        if not await demo.reply_dates(s, vendor, d.id, today):
            raise AppError(409, "stale", "지금은 공사 날짜를 낼 차례가 아니에요.")
        return pid, f"{i_ga(name)} 공사 날짜를 냈어요. 고객 화면에서 공정표에 얹어 보고 수락해요."
    if d.status not in FINAL_FROM:
        raise AppError(409, "not_scheduled", "공사 날짜가 정해진 뒤에 최종견적서를 보내요.")
    if await s.scalar(select(FinalQuote.id).where(FinalQuote.deal_id == d.id).limit(1)):
        raise AppError(409, "already", "최종견적서를 이미 보냈어요.")
    if d.status in ("scheduled", "fixing"):
        await _pass_work(s, d, today)
        done = DoneIn(done_on=d.end_date, note="공사 끝냈어요. 남은 자재는 베란다에 두었어요.")
        await schedule_service.finish(s, vendor, d.id, today, done)
        await s.refresh(d)
    done_on = d.work_done_on or d.end_date or today
    fid = await _file(s, vendor, FINAL_PDF, "application/pdf", "최종견적서.pdf")
    n = _pick(vendor.id)
    data = FinalQuoteIn(
        file_ids=[fid],
        entered_amount=FINAL_WON.get(d.trade, FINAL_WON["dobae"])[n],
        vat_mode="included",
        done_on=done_on,
    )
    await schedule_service.send_final_quote(s, vendor, d.id, data, today)
    return pid, f"{i_ga(name)} 공사를 끝내고 최종견적서를 보냈어요. 고객 화면에서 확인해요."


async def _pass_work(s: AsyncSession, d: Deal, today: date) -> None:
    """시연만: 공사 날(시작 · 끝 · 일하는 날)을 오늘 전 같은 요일로 옮긴다. 상태는 그대로"""
    if d.end_date is None:
        raise AppError(409, "not_scheduled", "공사 날짜가 정해진 뒤에 최종견적서를 보내요.")
    back = _weeks_back(d.end_date, today)
    if not back:
        return
    values: dict = {"end_date": d.end_date - back}
    if d.start_date is not None:
        values["start_date"] = d.start_date - back
    if d.work_days:
        values["work_days"] = [x - back for x in d.work_days]
    await s.execute(update(Deal).where(Deal.id == d.id, Deal.status == d.status).values(**values))
    await s.commit()
    await s.refresh(d)
