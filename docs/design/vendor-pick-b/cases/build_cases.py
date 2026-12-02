"""공사 1 · 2 · 3개 경우 비교판: full.html 스타일을 가져와 cases.html 만들기.  python build_cases.py"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
FULL = open(os.path.join(HERE, "..", "full.html"), encoding="utf-8").read()
STYLE = re.search(r"<style>(.*?)</style>", FULL, re.S).group(1)
STYLE = re.sub(r"body\{width:1440px;height:900px;overflow:hidden;position:relative;font-size:15px\}", "body{font-size:15px;background:#f7f7f5}", STYLE)

TR = {"mokgong": "목공", "maru": "마루", "dobae": "도배"}
CASES = [("도배만 (1개)", ["dobae"]), ("목공 + 도배 (2개)", ["mokgong", "dobae"]), ("목공 + 마루 + 도배 (3개)", ["mokgong", "maru", "dobae"])]
FIELD = {"mokgong": ("목공 · 걸레받이 !", "바꿔요"), "maru": ("마루 · 강마루 · 장판 !", "강마루"), "dobae": ("도배 · 실크 · 합지 !", "실크")}
STD = {"mokgong": "1,350,000원", "maru": "실측 후", "dobae": "2,591,919원"}
DAYS = {"mokgong": 3, "maru": 2, "dobae": 2}
PICK = {"mokgong": "바른 · 품격", "maru": "홍제 · 새결", "dobae": "바로 · 알뜰 · 새길"}
NPICK = {"mokgong": 2, "maru": 2, "dobae": 3}
FINAL = {"mokgong": ("바른목공", 1380000), "maru": ("홍제마루공방", 4050000), "dobae": ("바로도배", 2840000)}
WORK = {  # 공사 날짜(케이스마다 공정 순서대로)
    1: {"dobae": (14, 15)},
    2: {"mokgong": (14, 16), "dobae": (17, 18)},
    3: {"mokgong": (14, 16), "maru": (17, 18), "dobae": (21, 22)},
}
won = lambda n: f"{n:,}원"


def tchips(ts):
    return '<div class="tg3 mini">' + "".join(
        f'<div class="tgb {"on" if k in ts else ""}"><b>{n}</b></div>' for k, n in TR.items()) + "</div>"


def fields(ts):
    base = [("지역", "서대문구"), ("아파트 이름", "홍제 푸른숲"), ("넓이", "25평"), ("공사할 때 집", "살면서 공사"), ("공사 시작 희망일", "12월 14일")]
    rows = base + [FIELD[k] for k in ["mokgong", "maru", "dobae"] if k in ts]
    return f'<div class="stp">칸 {len(rows)}개 = 공통 5 + 공정 {len(ts)}</div>' + "".join(
        f'<div class="fd {"tr2" if i >= 5 else ""}"><span>{a}</span><b>{b}</b></div>' for i, (a, b) in enumerate(rows))


def guest(ts):
    rows = "".join(f'<tr><td>{TR[k]}</td><td>{"<b>"+STD[k]+"</b>" if STD[k] != "실측 후" else "<span style=color:var(--ink3)>실측 후</span>"}</td></tr>' for k in ["mokgong", "maru", "dobae"] if k in ts)
    return f'<table class="q gq"><tr><th style="text-align:left">표준견적서 · 부가세 포함</th><th>금액</th></tr>{rows}<tr class="lk"><td colspan="2">줄별 내역은 가입 뒤</td></tr></table>'


def first(ts):
    order = [k for k in ["mokgong", "maru", "dobae"] if k in ts]
    if len(order) == 1:
        say = "도배 하나라 <b>순서 걱정 없이</b> 업체만 고르면 돼요. 살면서 하는 집이라 방마다 나눠 하는 업체가 좋아요."
    else:
        say = f"공사 순서는 <b>{' → '.join(TR[k] for k in order)}</b>예요. 앞 공정이 끝나야 다음 공정을 해요."
    li = "".join(f'<li><span>{i+1} {TR[k]} · {DAYS[k]}일</span></li>' for i, k in enumerate(order))
    return f'<div class="tx" style="font-size:14px">{say}</div><div class="card"><div class="ch"><h4>공사 순서</h4><span class="src">믿집 계산</span></div><ul class="lines">{li}</ul></div>'


def stepcard(ts):
    order = [k for k in ["mokgong", "maru", "dobae"] if k in ts]
    n = len(order)
    out = ""
    for i, k in enumerate(order):
        dots = "".join(f'<i class="{"on" if j == i else "ok" if j < i else ""}"></i>' for j in range(n + 1))
        nxt = f"다음 · {TR[order[i+1]]} →" if i < n - 1 else "다 골랐어요 →"
        prev = '<button class="nb" disabled>← 이전</button>' if i == 0 else '<button class="nb">← 이전</button>'
        chip = f"공종 {i+1}/{n}" if n > 1 else "업체 고르기"
        out += f'<div class="card sm"><div class="ch"><span class="chip">{chip}</span><h4>{TR[k]} 업체 · 4곳</h4><div class="dots">{dots}</div></div><div class="nav">{"" if n == 1 else prev}<button class="nb">건너뛰기</button><button class="nb pri">{nxt}</button></div></div>'
    return out


def confirm(ts):
    order = [k for k in ["mokgong", "maru", "dobae"] if k in ts]
    tot = sum(NPICK[k] for k in order)
    rows = "".join(f'<tr><td><b>{TR[k]}</b></td><td style="text-align:left">{PICK[k]}</td></tr>' for k in order)
    return f'<div class="card sm"><div class="ch"><span class="chip">확인</span><h4>모아 보기</h4></div><table class="q">{rows}</table><div class="nav"><span class="cnt">{tot}곳</span><button class="nb pri">{tot}곳에 실측 요청 보내기</button></div></div>'


def visit(ts):
    order = [k for k in ["mokgong", "maru", "dobae"] if k in ts]
    rule = "실측은 순서 상관없음 · 같은 시간만 ✕" if len(order) > 1 else "업체끼리 같은 시간만 ✕ (한 공정)"
    return f'<div class="card sm"><div class="ch"><span class="chip">일정 1/3</span><h4>실측 날짜</h4></div><div style="font-size:13px">업체 {sum(NPICK[k] for k in order)}곳 줄 · {rule}</div></div>'


def gantt(c, ts):
    order = [k for k in ["mokgong", "maru", "dobae"] if k in ts]
    x = lambda d: (d - 12) / 12 * 100
    rows = ""
    for i, k in enumerate(order):
        a, b = WORK[c][k]
        ok = "✓ 첫 공정" if i == 0 else f"✓ {TR[order[i-1]]} 뒤"
        rows += f'<div class="gr"><span>{TR[k]}</span><div class="gb"><i class="ok" style="left:{x(a):.1f}%;width:{(b-a+1)/12*100:.1f}%"></i></div><em class="ok">{ok}</em></div>'
    rule = "순서 점검 없음(한 공정)" if len(order) == 1 else f"순서 점검: {' → '.join(TR[k] for k in order)} · 앞 공정 끝난 다음 날부터"
    end = max(b for a, b in WORK[c].values())
    return f'<div class="card sm"><div class="ch"><span class="chip">일정 3/3</span><h4>공사 날짜</h4></div>{rows}<div style="font-size:12.5px;color:var(--ink3);margin-top:6px">{rule} · 12/{end} 끝</div></div>'


def plan(ts):
    order = [k for k in ["mokgong", "maru", "dobae"] if k in ts]
    return "".join(f'<div class="tr"><div class="tn">{TR[k]}<span class="st now">{NPICK[k]}곳 고름</span></div><div class="bar8">{"".join("<i class=d></i>" if j < 2 else "<i></i>" for j in range(8))}</div></div>' for k in order) + \
        ('<div style="font-size:12px;color:var(--ink3)">공정 1개면 폰 위 줄도 1칸 · 미니 공정표 1줄</div>' if len(order) == 1 else "")


def final(ts):
    order = [k for k in ["mokgong", "maru", "dobae"] if k in ts]
    rows = "".join(f'<tr><td>{TR[k]} · {FINAL[k][0]}</td><td><b>{won(FINAL[k][1])}</b></td></tr>' for k in order)
    tot = sum(FINAL[k][1] for k in order)
    return f'<div class="card sm"><div class="ch"><h4>최종견적서</h4><span class="src">부가세 포함</span></div><table class="q">{rows}<tr><td><b>합계</b></td><td><b>{won(tot)}</b></td></tr></table></div>'


ROWS = [("원하는 공사 고르기", lambda c, ts: tchips(ts)), ("한 칸씩 입력(고른 공정 칸만)", lambda c, ts: fields(ts)), ("손님 표준견적서", lambda c, ts: guest(ts)),
        ("재재 첫 말 · 공사 순서", lambda c, ts: first(ts)), ("업체 고르기 카드(한 장)", lambda c, ts: stepcard(ts)), ("확인 · 한 번에 요청", lambda c, ts: confirm(ts)),
        ("실측 날짜", lambda c, ts: visit(ts)), ("공사 날짜", gantt), ("오른쪽 플랜", lambda c, ts: plan(ts)), ("최종견적서", lambda c, ts: final(ts))]

DIFF = [("입력 칸", "6개", "7개", "8개"), ("업체 고르기", "카드 1칸 · '업체 고르기' · 이전 없음", "공종 1/2 → 2/2 → 확인", "공종 1/3 → 2/3 → 3/3 → 확인"),
        ("요청 수", "3곳", "5곳", "7곳"), ("공정 순서 점검", "없음", "목공 → 도배", "목공 → 마루 → 도배"), ("겹침이 생기는 곳", "업체끼리 같은 실측 시간만", "+ 도배가 목공 끝나는 날과 겹침", "+ 마루가 목공 끝나는 날과 겹침"),
        ("공사 기간", "12/14 ~ 15 (2일)", "12/14 ~ 18 (5일)", "12/14 ~ 22 (9일)"), ("최종 합계", "2,840,000원", "4,220,000원", "8,270,000원"),
        ("재재가 덜 말할 것", "순서 · 다른 공정 이야기 안 함", "마루 이야기 안 함", "-")]

html = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>공사 1 · 2 · 3개 경우 비교</title><style>{STYLE}
.page{{max-width:1360px;margin:0 auto;padding:28px 24px 60px}}h1{{font-size:26px;margin:0}}.lead{{color:var(--ink3);margin:4px 0 18px;font-size:14px}}
.grid{{display:grid;grid-template-columns:150px repeat(3,1fr);gap:12px;align-items:start}}
.colh{{font-weight:800;font-size:16px;background:var(--ink);color:#fff;border-radius:12px;padding:10px 14px}}
.rowh{{font-size:13.5px;font-weight:700;color:var(--ink2);padding-top:12px}}
.cell{{background:#fff;border:1px solid var(--line);border-radius:14px;padding:12px}}
.card.sm{{padding:10px 12px;margin-top:6px}}.card.sm .nav{{margin-top:8px;padding-top:8px}}.card.sm .nb{{height:32px;padding:0 10px;font-size:12.5px}}
.tg3.mini{{margin-top:0}}.tg3.mini .tgb{{height:48px;padding:6px 10px}}.tg3.mini .tgb b{{font-size:15px}}
.fd{{padding:5px 2px;font-size:13px}}.fd.tr2{{background:#f6f9ff}}
.gx{{display:none}}.gr{{grid-template-columns:44px 1fr 86px;height:28px;font-size:12.5px}}
.diff{{width:100%;border-collapse:collapse;background:#fff;margin-top:26px;font-size:14px}}.diff th,.diff td{{border:1px solid var(--line);padding:8px 10px;text-align:left}}.diff th{{background:#f4f4f1}}
</style></head><body><div class="page">
<h1>공사 1 · 2 · 3개 — 경우별로 무엇이 달라지나</h1><div class="lead">같은 집(홍제 푸른숲 25평 · 서대문구) · 같은 업체(서대문구 4곳) · 공사 순서 목공 → 마루 → 도배 · 금액은 엑셀 '서대문구-업체4곳-견적서-최종견적서'와 같은 시연 값</div>
<div class="grid"><div></div>{"".join(f'<div class="colh">{n}</div>' for n, _ in CASES)}
{"".join(f'<div class="rowh">{title}</div>' + "".join(f'<div class="cell">{fn(i+1, ts)}</div>' for i, (n, ts) in enumerate(CASES)) for title, fn in ROWS)}
</div>
<table class="diff"><tr><th>달라지는 것</th>{"".join(f"<th>{n}</th>" for n, _ in CASES)}</tr>{"".join(f"<tr><td><b>{r[0]}</b></td><td>{r[1]}</td><td>{r[2]}</td><td>{r[3]}</td></tr>" for r in DIFF)}</table>
</div></body></html>'''
open(os.path.join(HERE, "cases.html"), "w", encoding="utf-8").write(html)
print("ok")
