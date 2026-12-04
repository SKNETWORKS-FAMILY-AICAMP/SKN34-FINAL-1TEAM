"""시연 조종(#22) · 시연 시나리오(#23): 꺼져 있거나 production이면 404, 관리자만, 업체 행동은 업체 service와
같은 상태 전이(두 번 누르면 409), 시나리오 시드는 /demo 단계마다 공사를 하나씩 만든다."""

import asyncio
import copy

import pytest

from app import demo_scenarios, demo_vendors
from app.config import settings
from app.demo import CUSTOMER, demo_password
from tests.conftest import query
from tests.helpers import make_admin, signup, use


@pytest.fixture
def control_on(monkeypatch):
    monkeypatch.setattr(settings, "demo_control", True)


def _small_spec() -> dict:
    spec = copy.deepcopy(demo_vendors.load_spec())
    for v in spec["vendors"]:
        h = v["history"]
        h["done"] = min(h["done"], 2)
        h["stars"] = [min(h["done"], 2), 0, 0, 0, 0] if h["done"] else [0, 0, 0, 0, 0]
        v["calendar"] = None
    return spec


def test_closed_unless_turned_on(api, monkeypatch):
    make_admin(api)
    monkeypatch.setattr(settings, "demo_control", False)
    assert api.get("/admin/demo/projects").status_code == 404  # 꺼져 있으면 없는 주소
    monkeypatch.setattr(settings, "demo_control", True)
    monkeypatch.setattr(settings, "app_env", "production")
    assert api.get("/admin/demo/projects").status_code == 404  # 운영은 켜도 닫힘


def test_admin_only(api, control_on):
    api.cookies.clear()
    assert api.get("/admin/demo/projects").status_code == 401
    use(api, signup(api))
    assert api.get("/admin/demo/projects").status_code == 403
    make_admin(api)
    assert api.get("/admin/demo/projects").status_code == 200


def _board(api, pid: str) -> list[dict]:
    r = api.get(f"/admin/demo/projects/{pid}")
    assert r.status_code == 200, r.text
    return r.json()["rows"]


def _act(api, row: dict, action: str, code: int = 200) -> dict:
    r = api.post(f"/admin/demo/{row['kind']}s/{row['id']}/{action}")
    assert r.status_code == code, r.text
    return r.json()


def test_scenarios_then_vendor_actions(api, control_on):
    pw = demo_password()
    asyncio.run(demo_vendors.build(pw, spec=_small_spec()))
    made = {m.key: m for m in asyncio.run(demo_scenarios.build(pw))}

    # /demo 단계 카드: 할 일이 그 단계인 공사가 하나씩 있다
    api.cookies.clear()
    assert api.post("/auth/login", json={"email": CUSTOMER[0], "password": pw}).status_code == 200
    todo = {p["title"]: p["todo"]["code"] for p in api.get("/projects").json()}
    assert todo == {
        "단계 · 업체 고르기": "pick",
        "단계 · 공사 날짜 옴": "dates_received",
        "단계 · 확정 공정표": "before_work",
        "시나리오3 업체가 안 왔어요": "visit_requested",
        "시나리오2 목공·도배·마루": "quotes_arrived",
        "시나리오1 도배 처음부터": "visit_requested",
    }
    customer = api.cookies.get(settings.session_cookie)
    admin = make_admin(api)

    s1 = str(made["s1"].project_id)
    a, b, c = _board(api, s1)
    assert [x["state"] for x in (a, b, c)] == ["업체 수락 기다림"] * 3
    assert {x["key"] for x in a["actions"]} == {"accept", "no_reply"}
    _act(api, a, "accept")
    _act(api, a, "accept", 409)  # 두 번 누르면 막힘
    _act(api, a, "visited")
    out = _act(api, a, "quote")
    assert out["board"]["rows"][0]["state"] == "실측 견적서 보냄"
    _act(api, b, "no_reply")  # 업체가 수락하지 않음 → 잡아 둔 날이 풀려 고객이 다시 고름
    assert query("select status from visits where id = $1", b["id"])[0]["status"] == "offered"
    (q,) = query("select supply, vat, total from vendor_quotes where visit_id = $1", a["id"])
    assert q["total"] > 0 and q["supply"] + q["vat"] == q["total"]  # 계산 엔진(간이과세면 부가세 0)

    use(api, customer)
    r = api.post(f"/projects/{s1}/quotes/{a['id']}/confirm", json={"seen_ver": 1})
    assert r.status_code == 200, r.text
    use(api, admin)
    deal = next(x for x in _board(api, s1) if x["kind"] == "deal")
    _act(api, deal, "final", 409)  # 공사 날짜 전
    _act(api, deal, "dates")
    _act(api, deal, "dates", 409)
    (prop,) = query("select id from date_proposals where deal_id = $1", deal["id"])
    use(api, customer)
    r = api.post(
        f"/projects/{s1}/deals/{deal['id']}/dates/{prop['id']}/accept", json={"seen_version": 0}
    )
    assert r.status_code == 200, r.text
    use(api, admin)
    _act(api, deal, "final")
    _act(api, deal, "final", 409)
    (d,) = query("select status, end_date, work_done_on from deals where id = $1", deal["id"])
    assert d["status"] == "checking" and d["work_done_on"] == d["end_date"]
    assert query("select count(*) n from final_quotes where deal_id = $1", deal["id"])[0]["n"] == 1

    # 시나리오 3: 답을 기다리던 업체는 '답 없음'으로 기한 지남, 실측 날이 지난 업체는 견적서만
    gone, waiting = _board(api, str(made["s3"].project_id))
    assert [x["key"] for x in gone["actions"]] == ["quote"]
    _act(api, waiting, "no_reply")
    (v,) = query("select status, expired_reason from visits where id = $1", waiting["id"])
    assert (v["status"], v["expired_reason"]) == ("expired", "reply")


def test_dates_after_earlier_trade_pending(api, control_on):
    """공정마다 '공사 날짜 제안'을 누르면 뒤 공정은 앞 공정이 낸(수락 전) 날짜 다음 날부터 낸다(한 번에 수락)"""
    pw = demo_password()
    asyncio.run(demo_vendors.build(pw, spec=_small_spec()))
    made = {m.key: m for m in asyncio.run(demo_scenarios.build(pw))}
    api.cookies.clear()
    assert api.post("/auth/login", json={"email": CUSTOMER[0], "password": pw}).status_code == 200
    customer = api.cookies.get(settings.session_cookie)
    admin = make_admin(api)
    s2 = str(made["s2"].project_id)
    pick = {"mokgong": "바른목공", "floor": "홍제마루공방"}
    rows = [x for x in _board(api, s2) if pick.get(x["trade"]) == x["vendor_name"]]
    use(api, customer)
    for x in rows:
        r = api.post(f"/projects/{s2}/quotes/{x['id']}/confirm", json={"seen_ver": 1})
        assert r.status_code == 200, r.text
    use(api, admin)
    deals = {x["trade"]: x for x in _board(api, s2) if x["kind"] == "deal"}
    _act(api, deals["mokgong"], "dates")
    _act(api, deals["floor"], "dates")
    got = {
        r["trade"]: r
        for r in query(
            "select d.trade, p.start_date, p.end_date from date_proposals p"
            " join deals d on d.id = p.deal_id where d.project_id = $1 and p.status = 'pending'",
            made["s2"].project_id,
        )
    }
    assert got["floor"]["start_date"] > got["mokgong"]["end_date"]
