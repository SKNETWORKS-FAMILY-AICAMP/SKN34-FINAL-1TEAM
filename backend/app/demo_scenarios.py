"""시연 시나리오 데이터 (멘토 #23). 로컬 개발 · 테스트(APP_ENV=local · test)에서만 만든다.

시연 고객(demo@mitjip.test) 한 명에게 시나리오 공사 3개와 /demo 단계 카드용 공사 3개를 만든다.
업체는 app/demo_vendors.py가 만든 서대문구 업체(도배 · 목공 · 마루 각 4곳)를 쓴다. 먼저 돌려 둔다.
  돌리기: uv run python -m app.demo_vendors   (한 번)
          uv run python -m app.demo_scenarios  (다시 돌리면 공사를 한 벌 더 만든다. /demo는 가장 최근 것을 쓴다)

  시나리오 1 '도배 처음부터': 도배 3곳에 실측 요청(고객이 날짜 고름) → 조종 화면으로 실측 수락 · 실측함 ·
             견적서 보냄 → 고객 확정 → 공사 날짜 제안 → 고객 수락 → 최종견적서 보냄
  시나리오 2 '목공 · 도배 · 마루': 공정마다 3곳 견적서가 옴 → 고객이 공정마다 확정 → 조종 화면으로 공사 날짜를
             앞 공정 뒤로 냄 → 고객 수락 → 최종견적서
  시나리오 3 '업체가 안 왔어요': 한 곳은 실측 날이 지남(고객이 '업체가 안 왔어요'), 한 곳은 답을 기다림(조종 화면
             '답 없음') → 빈 칸에 새 업체를 담아 다시 요청
  단계 카드: 업체 고르기 · 공사 날짜 옴 · 확정 공정표 (실측 요청 · 견적서 비교는 시나리오 1 · 2가 채운다)

넣는 법: 고객 쪽은 화면이 부르는 service 함수(project · visit.flow · schedule)를, 업체 쪽은 시연 조종(democtl.service)을
그대로 부른다. 상태 전이 · 금액(계산 엔진) · 알림 · 기한 일이 화면에서 누른 것과 같다.
"""

import asyncio
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.auth import repository as auth_repo
from app.auth import service as auth_service
from app.auth.models import User
from app.config import settings
from app.db import SessionLocal, engine
from app.demo import CUSTOMER, DEMO_ENVS, demo_password
from app.demo_vendors import vendor_mail
from app.democtl import service as ctl
from app.notify import service as notify_service
from app.project import service as project_service
from app.project.schemas import HomeInfoIn
from app.schedule import service as schedule_service
from app.schedule.models import Deal
from app.schedule.schemas import AcceptIn, ConfirmIn
from app.shared.clock import SEOUL, now_utc
from app.visit import flow as visit_flow
from app.visit import service as visit_service
from app.visit.schemas import ShortlistIn, VendorSlotIn, VisitCreateIn

# 공정 → demo_vendors 업체 번호 (01 · 05 · 09는 달력이 찬 업체라 뺀다)
VENDOR_NO = {"dobae": (2, 3, 4), "mokgong": (6, 7, 8), "floor": (10, 11, 12)}
HOME = {"sido": "seoul", "sgg": "서대문구", "area": Decimal("84.9")}
WORK_ORDER = ("mokgong", "dobae", "floor")  # 공사 순서 (날짜 내기 · 수락 순서)


@dataclass
class Made:
    key: str
    title: str
    code: str
    project_id: uuid.UUID


def _today(now: datetime) -> date:
    return now.astimezone(SEOUL).date()


async def _customer(s, password: str) -> User:
    email, name, phone = CUSTOMER
    user = await auth_repo.user_by_email(s, email)
    if user is None:
        user = await auth_service.create_user(
            s, email=email, name=name, password=password, role="customer", phone=phone
        )
        await s.commit()
    return user


async def _vendors(s) -> dict[str, list[User]]:
    out: dict[str, list[User]] = {}
    for trade, nos in VENDOR_NO.items():
        for no in nos:
            u = await auth_repo.user_by_email(s, vendor_mail(no))
            if u is None:
                raise SystemExit(
                    "시연 업체가 없어요. 먼저 python -m app.demo_vendors 를 돌려 주세요."
                )
            out.setdefault(trade, []).append(u)
    return out


async def _project(s, cust: User, title: str, trades: tuple[str, ...], today: date) -> uuid.UUID:
    """공사 만들기(기본 정보): 서대문구 공급 84.9㎡ · 빈 집 · 실크, 목공은 몰딩 · 걸레받이, 마루는 강마루"""
    data = HomeInfoIn(
        sido=HOME["sido"],
        sgg=HOME["sgg"],
        area_m2=HOME["area"],
        area_basis="supply",
        occupied=False,
        dobae="dobae" in trades,
        grade="basic" if "dobae" in trades else None,
        mokgong=["molding", "base"] if "mokgong" in trades else [],
        floor="maru" if "floor" in trades else None,
        start_date=today + timedelta(days=40),
        title=title,
    )
    return (await project_service.create(s, cust, data, today)).id


async def _ask(
    s, cust: User, pid: uuid.UUID, trade: str, vendors: list[User], now: datetime, pick: bool
) -> list[uuid.UUID]:
    """업체 담기 → 실측 요청. pick이면 업체 영업일에서 반나절을 골라 보낸다(업체 수락 기다림)"""
    today = _today(now)
    for v in vendors:
        await visit_flow.add_shortlist(s, cust, pid, ShortlistIn(trade=trade, vendor_id=v.id))
    picks: list[VendorSlotIn] = []
    taken: set[tuple[date, str]] = set()
    if pick:
        start, end = today + timedelta(days=2), today + timedelta(days=30)
        for v in vendors:
            got = await visit_service.open_days_for_customer(s, cust, pid, v.id, start, end)
            slot = next(
                ((d.day, h) for d in got.days for h in d.halves if (d.day, h) not in taken), None
            )
            if slot is None:
                raise RuntimeError("시연 업체의 빈 실측 날이 없어요.")
            taken.add(slot)
            picks.append(VendorSlotIn(vendor_id=v.id, day=slot[0], half=slot[1]))
    data = VisitCreateIn(
        trade=trade,
        vendor_ids=[v.id for v in vendors],
        picks=picks,
        wish_start=None if pick else today + timedelta(days=2),
        wish_end=None if pick else today + timedelta(days=30),
        message="빈 집이에요. 오시기 전에 연락 주세요.",
    )
    out = await visit_flow.request(s, cust, pid, data, now)
    if out.failed:
        raise RuntimeError("시연 업체에 실측을 요청하지 못했어요.")
    by = {x.vendor_id: x.id for x in out.created}
    return [by[v.id] for v in vendors]


async def _quoted(s, visits: list[uuid.UUID], now: datetime) -> None:
    """업체 쪽(조종 화면과 같은 길): 실측 수락 → 실측 견적서 보냄"""
    for vid in visits:
        await ctl.act_visit(s, vid, "accept", now)
        await ctl.act_visit(s, vid, "quote", now)


async def _deal_of(s, visit_id: uuid.UUID) -> uuid.UUID:
    from sqlalchemy import select

    did = await s.scalar(select(Deal.id).where(Deal.visit_id == visit_id))
    assert did is not None
    return did


async def _confirm(s, cust: User, pid: uuid.UUID, visit_id: uuid.UUID, today: date) -> uuid.UUID:
    out = await schedule_service.confirm(s, cust, pid, visit_id, ConfirmIn(seen_ver=1), today)
    return out.deal.id


async def _scheduled(s, cust: User, pid: uuid.UUID, deals: list[uuid.UUID], now: datetime) -> None:
    """공사 순서대로 업체가 날짜를 내고(조종 화면과 같은 길) 고객이 수락한다"""
    seen = 0
    for did in deals:
        await ctl.act_deal(s, did, "dates", now)
        vendor = await auth_repo.user_by_id(s, (await s.get(Deal, did)).vendor_id)
        job = await schedule_service.job_for(s, vendor, did, _today(now))
        out = await schedule_service.accept_dates(
            s, cust, pid, did, job.proposal.id, AcceptIn(seen_version=seen), _today(now)
        )
        seen = out.final_version


async def build(password: str, now: datetime | None = None) -> list[Made]:
    if settings.app_env not in DEMO_ENVS:  # staging · production에서는 만들지 않는다
        raise SystemExit("시연 데이터는 로컬 개발(APP_ENV=local · test)에서만 만들어요.")
    now = now or now_utc()
    today = _today(now)
    made: list[Made] = []
    try:
        async with SessionLocal() as s:
            cust = await _customer(s, password)
            vs = await _vendors(s)

            async def new(key: str, title: str, trades: tuple[str, ...]) -> uuid.UUID:
                pid = await _project(s, cust, title, trades, today)
                code = (await project_service.get_for(s, cust, pid)).code
                made.append(Made(key, title, code, pid))
                return pid

            # 단계 카드: 업체 고르기(요청 전)
            await new("pick", "단계 · 업체 고르기", ("mokgong", "dobae"))
            # 단계 카드: 공사 날짜 옴 (도배 1곳 확정 → 업체가 날짜 냄)
            pid = await new("dates_received", "단계 · 공사 날짜 옴", ("dobae",))
            (vid,) = await _ask(s, cust, pid, "dobae", vs["dobae"][:1], now, pick=True)
            await _quoted(s, [vid], now)
            did = await _confirm(s, cust, pid, vid, today)
            await ctl.act_deal(s, did, "dates", now)
            # 단계 카드: 확정 공정표 (목공 → 도배 날짜 수락)
            pid = await new("before_work", "단계 · 확정 공정표", ("mokgong", "dobae"))
            deals = []
            for trade, v in (("mokgong", vs["mokgong"][0]), ("dobae", vs["dobae"][1])):
                (vid,) = await _ask(s, cust, pid, trade, [v], now, pick=True)
                await _quoted(s, [vid], now)
                deals.append(await _confirm(s, cust, pid, vid, today))
            await _scheduled(s, cust, pid, deals, now)
            # 시나리오 3: 한 곳은 실측 날이 지남(안 옴) · 한 곳은 답 기다림 · 빈 칸 하나
            pid = await new("s3", "시나리오3 업체가 안 왔어요", ("dobae",))
            (gone,) = await _ask(s, cust, pid, "dobae", vs["dobae"][:1], now, pick=True)
            await ctl.act_visit(s, gone, "accept", now)
            await ctl.act_visit(s, gone, "no_show", now)
            await _ask(s, cust, pid, "dobae", vs["dobae"][1:2], now, pick=False)
            # 시나리오 2: 목공 · 도배 · 마루 공정마다 3곳 견적서가 옴
            pid = await new("s2", "시나리오2 목공·도배·마루", WORK_ORDER)
            for trade in WORK_ORDER:
                await _quoted(s, await _ask(s, cust, pid, trade, vs[trade], now, pick=True), now)
            # 시나리오 1: 도배 3곳에 날짜를 골라 실측 요청(업체 수락 기다림)
            await new("s1", "시나리오1 도배 처음부터", ("dobae",))
            await _ask(s, cust, made[-1].project_id, "dobae", vs["dobae"], now, pick=True)
            # 미리 만든 일의 알림은 읽음으로 둔다(시연을 시작할 때 종 숫자가 0)
            for user in (cust, *(u for us in vs.values() for u in us)):
                await notify_service.mark_all_read(s, user.id)
    finally:
        await engine.dispose()  # 한 번 돌고 끝나는 스크립트: 이 루프에서 연 연결을 닫는다
    return made


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    password = demo_password()  # 로컬 · 테스트가 아니면 여기서 멈춘다
    for m in asyncio.run(build(password)):
        print(f"만들었어요: {m.title} {m.code} · /projects/{m.project_id}")


if __name__ == "__main__":
    main()
