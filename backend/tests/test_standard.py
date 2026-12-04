"""시장견적서: 처음 볼 때 계산해 저장하고, 집 정보를 고치면 새 버전을 쌓는다."""

from tests.conftest import query
from tests.helpers import signup, vendor_signup
from tests.test_project import body


def test_standard_is_saved_once_and_counts_only_included(api):
    signup(api)
    p = api.post(
        "/projects",
        json=body(size={"basis": "supply", "m2": "105.8"}, occupied=False, balcony_ext=False),
    ).json()
    r = api.get(f"/projects/{p['id']}/standard")
    assert r.status_code == 200, r.text
    st = r.json()
    assert [t["trade"] for t in st["trades"]] == ["mokgong", "dobae"]
    dobae = st["trades"][1]
    # v3: 도배지 줄 = 96.0 벽지 평 × 시장 평균 10,749원 (옛 317.4㎡ × 3,325원 → 2,878,687 · 3,166,556)
    assert dobae["supply"] == 2_855_236 and dobae["total"] == 3_140_760
    assert dobae["man_day"] == "7.5"
    counted = sum(ln["amount"] for ln in dobae["lines"] if ln["state"] in ("included", "separate"))
    assert counted == dobae["supply"]
    assert st["total"] == sum(t["total"] for t in st["trades"]) == st["supply"] + st["vat"]
    assert st["code"] == p["code"] and st["pyeong"] == "32.0"
    assert st["budget"] == {"band": "500-700", "status": "within", "over_by": None}

    again = api.get(f"/projects/{p['id']}/standard").json()
    assert again["trades"][1]["version"] == 1
    assert len(query("select 1 from standard_quotes")) == 2


def test_edit_makes_a_new_version(api):
    signup(api)
    p = api.post("/projects", json=body()).json()
    first = api.get(f"/projects/{p['id']}/standard").json()
    edited = body(trades={"dobae": {"spaces": ["a"], "grade": "economy"}})
    assert api.patch(f"/projects/{p['id']}", json=edited).status_code == 200
    st = api.get(f"/projects/{p['id']}/standard").json()
    assert [t["trade"] for t in st["trades"]] == ["dobae"]
    assert st["trades"][0]["version"] == 2 and st["trades"][0]["grade"] == "economy"
    assert st["total"] < first["total"]
    assert st["project_rev"] == 2


def test_only_owner_sees_the_standard(api):
    signup(api)
    p = api.post("/projects", json=body()).json()
    signup(api, "other@mitjip.test")
    assert api.get(f"/projects/{p['id']}/standard").status_code == 404
    assert vendor_signup(api).status_code == 201
    assert api.get(f"/projects/{p['id']}/standard").status_code == 404


def test_lost_save_race_keeps_my_projects_working(api, monkeypatch):
    """같은 집을 동시에 열어 시장견적서 저장이 겹쳐도(버전 충돌) 내 공사 목록은 500이 아니다."""
    from app.quote import service as quote_service

    signup(api)
    # 공사가 둘이면 첫 공사 충돌 뒤 다음 공사를 읽을 때 로그인 사용자를 다시 본다
    ps = [api.post("/projects", json=body()).json() for _ in range(2)]
    for p in ps:
        assert api.get(f"/projects/{p['id']}/standard").status_code == 200
    saved = len(query("select 1 from standard_quotes"))
    real, calls = quote_service._latest, []

    async def seen_before_other_saved(s, project_id):
        # 첫 번째 읽기는 다른 요청이 저장하기 전 모습(빈 값)이라 같은 버전을 또 저장하려 한다
        calls.append(project_id)
        return {} if len(calls) == 1 else await real(s, project_id)

    monkeypatch.setattr(quote_service, "_latest", seen_before_other_saved)
    r = api.get("/projects")
    assert r.status_code == 200, r.text
    assert sorted(x["id"] for x in r.json()) == sorted(p["id"] for p in ps)
    assert len(query("select 1 from standard_quotes")) == saved


def test_lost_plan_race_keeps_overview_working(api, monkeypatch):
    """가입 직후 화면이 공정표를 동시에 만들어 저장이 겹쳐도(버전 충돌) overview는 500이 아니다."""
    from app.schedule import service as schedule_service

    signup(api)
    p = api.post("/projects", json=body()).json()
    assert api.get(f"/projects/{p['id']}/overview").status_code == 200
    saved = len(query("select 1 from plans"))
    real, calls = schedule_service._latest, []

    async def seen_before_other_saved(s, project_id, kind):
        # 첫 예상 공정표 읽기는 다른 요청이 저장하기 전 모습(없음)이라 같은 버전을 또 저장하려 한다
        if kind == "expected":
            calls.append(kind)
            if len(calls) == 1:
                return None
        return await real(s, project_id, kind)

    monkeypatch.setattr(schedule_service, "_latest", seen_before_other_saved)
    r = api.get(f"/projects/{p['id']}/overview")
    assert r.status_code == 200, r.text
    assert r.json()["pyeong"] is not None
    assert len(query("select 1 from plans")) == saved
