"""B안 화면설계서 · 유스케이스 명세서 만들기: img/rects.json + 아래 내용 → 01 · 02 html.
  python build.py"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
R = json.load(open(os.path.join(HERE, "img", "rects.json"), encoding="utf-8"))
CAP = {False: 56, True: 86}
BASE = "B안 시안 · docs/design/vendor-pick-b (index.html · schedule.html) · 기준 upstream/dev a14e196e · 2026-12-01"

SC = [
 ("B01", "재재 화면 · 기본 정보 카드", "/projects/{id} (재재와 진행하기)", "고객 · 재재", ["UC-B9"],
  "대화 하나 + 오른쪽 플랜. 처음 들어오면 재재가 우리 집 · 표준견적서 카드(성민 v4 C1 · C2 모양)를 먼저 보여 줌",
  ["우리 집 카드: 지역 · 아파트 · 방 · 사는 중 + 면적(계산 엔진, ㎡ 저장 · 평 표시)",
   "표준견적서 카드: 큰 금액(부가세 포함) · 큰 줄 · '믿집 계산'",
   "플랜 3단계 칸: 업체 고르기 · 일정 맞추기 · 공사. 지금 단계만 파란색",
   "머리 단계 띠: 1 업체 고르기 › 2 일정 맞추기 › 3 공사"]),
 ("B02", "공종 카드 · 업체 고르기 (1/3 목공)", "/projects/{id} · 공종 카드", "고객", ["UC-B1", "UC-B2", "UC-B3"],
  "한 장짜리 공종 카드. 공사 순서(목공 → 마루 → 도배)대로 1/3 → 2/3 → 3/3 → 확인이 같은 카드 안에서 넘어감. 새 메시지가 오면 카드는 대화 맨 아래로 다시 붙음",
  ["단계 칩 '공종 1/3'", "단계 점 4칸(공종 3 + 확인). 고른 공종은 옅은 파랑, 건너뛴 공종은 점선",
   "업체 카드 전체가 고르는 자리. 올리면 옅은 파란 테두리, 고르면 진한 파란 테두리", "고른 표시 ✓(색이 아닌 표시도 같이)",
   "업체 배지: 바로 실측 · 단가 확인 전 · 일정 꽉 참", "가견적(부가세 포함, 업체가 확인한 단가로 계산 엔진이 만듦). 단가 확인 전이면 '실측 뒤 금액'",
   "고른 이유 2줄(점수 항목 문구)", "업체 정보 버튼 하나(카드 위에 올린 별도 버튼) → 오른쪽 업체 정보",
   "고른 수 · 3곳까지 안내", "이전: 고른 것 그대로 두고 앞 공종으로(1/3에서는 꺼짐)", "건너뛰기: 플랜에 '나중에'로 남김",
   "다음: 같은 카드가 다음 공종으로 넘어감", "오른쪽 플랜 공정 줄: 고른 수 n/3 · 업체 이름"]),
 ("B03", "업체 정보 (오른쪽 칸)", "/projects/{id} · 업체 정보 창", "고객", ["UC-B1"],
  "업체 정보 버튼을 누르면 플랜 자리에 업체 정보가 열림. 보기만 하고 고르기 버튼은 없음(고르기는 채팅 카드에서만)",
  ["지금 보고 있는 업체 카드에 점선 테두리", "← 플랜으로", "업체 머리: 이름 · 별점 · 리뷰 수 · 끝낸 공사 · (고른 업체면 '✓ 목공에 고름')",
   "가견적 큰 숫자", "탭: 소개 · 리뷰 · 시공 사례 · 자주 묻는 것", "탭 내용(소개 탭은 개업 · 실측비 · 면허 · 보험 · 답 시간)", "안내: 고르기는 채팅의 업체 카드에서"]),
 ("B04", "공종 카드 · 확인 (모아 보기)", "/projects/{id} · 공종 카드 마지막 칸", "고객", ["UC-B3", "UC-B4"],
  "공종 카드의 마지막 칸. 공정별로 고른 업체를 한 장에서 확인하고 실측 요청을 한 번에 보냄",
  ["단계 칩 '확인'", "공정 줄: 고른 업체 칩(건너뛴 공정은 '나중에 고를게요')", "고치기 → 그 공종으로 되돌아감",
   "실측 희망 기간(공사 시작 희망일 기준, 계산 엔진)", "n곳에 실측 요청 보내기(사람이 누름)", "이전"]),
 ("B05", "일정 카드 · 실측 날짜 (1/3)", "/projects/{id} · 일정 카드", "고객 · 업체(답)", ["UC-B5", "UC-B9"],
  "업체 답이 모이면 일정 카드 한 장이 붙음. 실측 날짜 → 견적 확정 → 공사 날짜 → 완료가 같은 카드 안에서 넘어감",
  ["단계 칩 '일정 1/3'", "주간 칸 8일: 고른 날이 업체 이름 칩으로 찍힘", "사용자가 말한 안 되는 요일(월 · 화) 칸 표시",
   "고른 날 칩: 파란 테두리 + ✓ · 점검 '괜찮아요'", "겹치는 날 칩: ✕ + 이유(같은 시간 업체)", "확인 필요 칩: ! + 이유(회사 · 일요일)",
   "업체 정보 버튼(줄마다 하나)", "뺀 업체 줄(희망일 뒤만 됨) · 자리 빔", "고른 날 n/m · 겹치면 '겹치는 날이 있어요'",
   "n곳 날짜 수락하고 다음(사람). 다 안 고르거나 겹치면 꺼짐", "플랜 미니 공정표(오늘 선)"]),
 ("B06", "일정 카드 · 견적 비교 · 확정 (2/3)", "/projects/{id} · 일정 카드", "고객 · 업체(견적서)", ["UC-B6"],
  "실측 견적서가 오면(= 실측 완료) 같은 카드가 견적 표로 바뀜. 줄 전체를 눌러 공정마다 한 곳",
  ["열 머리: 표준 · 가견적 · 실측 견적", "고른 업체 줄(파란 테두리 + ✓)", "안 고른 줄", "업체가 하나뿐인 공정도 직접 고름",
   "업체가 적은 칸의 메모(예: 작은방 천장 빼기)", "n곳 확정하고 다음(사람)"]),
 ("B07", "일정 카드 · 공사 날짜 (3/3)", "/projects/{id} · 일정 카드", "고객 · 업체(날짜 제안)", ["UC-B7"],
  "확정 업체의 공사 날짜를 공정 순서대로 간트에 놓고 점검. 겹치면 업체가 된다고 한 다른 날을 사용자가 고름",
  ["날짜 눈금", "순서가 겹친 막대(빨강)", "점검 결과 '✕ 목공 끝나는 날'", "업체 제안 칩(겹침)", "업체가 된다고 한 다른 날 칩",
   "순서 점검 문구", "공사 날짜 수락(겹치면 꺼짐)"]),
 ("B08", "일정 카드 · 완료", "/projects/{id} · 일정 카드 마지막 칸", "고객", ["UC-B8"],
  "같은 카드가 한 장 요약으로 끝남. 플랜 단계는 '공사'로",
  ["실측 · 확정 · 공사 · 끝 요약", "다음 버튼(전체 공정표)", "머리 단계 띠 ✓ 업체 고르기 · ✓ 일정 맞추기 · 공사", "미니 공정표: 실측(노랑) · 공사(파랑)"]),
 ("B02m", "폰 · 공종 카드", "/projects/{id} · 390px", "고객", ["UC-B2"],
  "폰은 플랜을 위 3칸 줄로, 업체 카드는 세로로 쌓음",
  ["플랜 위 줄: 공정 · n/3 · 상태", "고른 업체 카드", "업체 정보 버튼", "이전 · 건너뛰기 · 다음(40px 이상)"]),
 ("B03m", "폰 · 업체 정보 시트", "/projects/{id} · 390px", "고객", ["UC-B1"],
  "업체 정보는 아래에서 올라오는 시트",
  ["업체 정보 시트", "고르기는 채팅 카드에서 안내", "플랜 위 줄"]),
]

UC = [
 ("UC-B1", "업체 정보 보기", "고객", "-", "업체를 고르기 전에 소개 · 리뷰 · 사례 · 자주 묻는 것을 봄", "공종 카드가 열려 있음",
  ["공종 카드에서 업체의 '업체 정보' 버튼을 누름", "오른쪽 칸(폰은 시트)에 업체 정보가 열림, 지금 보는 카드에 점선 테두리", "탭을 바꿔 리뷰 · 사례 · 자주 묻는 것을 봄", "'← 플랜으로'로 닫음"],
  ["고르기 버튼은 없음. 고르면 '✓ 목공에 고름'만 따라 표시", "리뷰 · 업체가 쓴 글은 데이터로만 보여 줌(재재 지시문에 넣지 않음)"],
  "변경 없음(읽기만)", ["B02", "B03", "B03m"], "GET /projects/{id}/vendors · GET /projects/{id}/vendors/{vendor_id}"),
 ("UC-B2", "공정별 업체 고르기(한 장짜리 카드)", "고객", "재재(안내)", "공사 순서대로 공정마다 업체를 3곳까지 골라 둠", "표준견적서가 있는 공사 · 공정 1개 이상",
  ["재재가 공종 카드 한 장을 대화 맨 아래에 붙임(공종 1/3 목공)", "업체 카드 전체를 눌러 고름 · 다시 누르면 뺌", "다음 → 같은 카드가 2/3 마루, 3/3 도배로 넘어감", "플랜 공정 줄에 고른 수 · 업체 이름이 쌓임"],
  ["공정당 3곳 넘으면 409(slots_full) → '3곳까지' 안내", "단가 확인 전 업체도 고를 수 있음(금액은 실측 뒤)", "중간에 나가면 고른 것은 담기(shortlist)로 남고 다시 오면 그 공종부터"],
  "공정별 담기(shortlist) 행", ["B02", "B04", "B02m"], "GET · POST /projects/{id}/shortlist · DELETE /projects/{id}/shortlist/{vendor_id}"),
 ("UC-B3", "공종 건너뛰기 · 되돌아가기", "고객", "-", "못 정한 공정은 미루고, 앞 공정을 고침", "공종 카드 진행 중",
  ["건너뛰기 → 플랜에 '나중에', 점은 점선", "이전 → 고른 것 그대로 앞 공종으로", "확인 칸의 '고치기' → 그 공종으로"],
  ["0곳 고르고 다음 = 건너뛰기와 같게 볼지 정할 것", "건너뛴 공정은 나중에 플랜에서 눌러 같은 카드로 다시 시작"],
  "건너뛴 공정 표시(화면 상태)", ["B02", "B04"], "-(화면 상태) · 담기는 UC-B2"),
 ("UC-B4", "실측 요청 한 번에 보내기", "고객", "업체", "고른 업체 모두에 실측 요청을 한 번에 보냄", "1곳 이상 고름",
  ["확인 칸에서 공정별 고른 업체 · 실측 희망 기간 확인", "'n곳에 실측 요청 보내기'(사람이 누름)", "재재가 답 기한 · 늦을 수 있는 업체를 안내"],
  ["일부만 실패(이미 보냄 · 3곳 넘음 409)면 그 줄만 실패 표시, 나머지는 보냄", "업체 답 기한 24시간, 지나면 자리 빔(시스템)"],
  "공정별 실측 요청(visit) 생성 · 답 기한 job", ["B04"], "POST /projects/{id}/visits (업체마다) · 묶음 요청 API는 새로 필요"),
 ("UC-B5", "실측 날짜 한 번에 맞추기", "고객", "업체 · 재재", "업체가 된다고 한 날 중에서 업체마다 하나씩 골라 한 번에 수락", "업체 답(가능한 날) 1곳 이상",
  ["일정 카드 1/3: 주간 칸 + 업체 줄마다 날짜 칩", "칩을 고르면 계산 엔진이 겹침 · 휴일 · 희망일을 다시 점검", "사용자가 말한 안 되는 요일은 '확인 필요'로", "'n곳 날짜 수락하고 다음'(사람)"],
  ["같은 시간 겹치면 ✕, 버튼 꺼짐", "희망일 뒤만 되는 업체는 빼기 제안", "답 없는 업체는 기다리지 않고 진행 가능", "수락 사이 업체가 바꾸면 그 줄만 409 → 다시 고르기", "맞는 날이 없으면 '다른 날 물어보기'"],
  "업체마다 실측 날짜 확정", ["B05"], "GET /projects/{id}/visits · POST /projects/{id}/visits/{visit_id}/pick (업체마다)"),
 ("UC-B6", "견적 비교 · 공정별 업체 확정", "고객", "업체", "실측 견적서를 표준 · 가견적과 한 표로 보고 공정마다 한 곳 확정", "실측 견적서 도착(= 실측 완료)",
  ["업체가 견적서를 올리면 같은 카드가 견적 표로 바뀜", "줄 전체를 눌러 공정마다 한 곳", "'n곳 확정하고 다음'(사람)", "나머지 요청은 정중히 닫힘"],
  ["확정은 공정당 1곳", "금액 차이 설명은 업체가 적은 칸 기준, 재재는 계산 엔진 값만"],
  "공정별 deal 생성 · 다른 요청 닫힘", ["B06"], "GET /projects/{id}/quotes · POST /projects/{id}/quotes/{visit_id}/confirm"),
 ("UC-B7", "공사 날짜 한 번에 수락(공정 순서 점검)", "고객", "업체 · 재재", "공정 순서(목공 → 마루 → 도배)대로 공사 날짜를 맞춤", "업체 확정 · 공사 날짜 제안",
  ["간트에 공정 순서대로 제안 날짜를 놓음", "앞 공정과 겹치면 ✕ + 업체가 된다고 한 다른 날 칩", "사용자가 칩을 고름", "'공사 날짜 수락'(사람)"],
  ["순서가 바뀌면 막지 않고 알림(예외 집 있음)", "앞 공정 날짜가 없으면 '앞 공정 먼저'", "맞는 날이 없으면 다른 날 요청"],
  "확정 공정표", ["B07"], "GET /projects/{id}/schedule · POST /projects/{id}/deals/{deal_id}/dates/{proposal_id}/accept · POST …/date-requests"),
 ("UC-B8", "일정 완료 확인 · 공정표", "고객", "-", "맞춘 일정을 한 장으로 확인", "공사 날짜 수락",
  ["같은 카드가 완료 요약으로", "전체 공정표 · 캘린더 내보내기(검토)"], ["-"], "공사 단계로", ["B08"], "GET /projects/{id}/plan · GET /projects/{id}/plan.ics"),
 ("UC-B9", "카드 옆에서 재재에게 묻기", "고객", "재재(AI)", "고르는 중 궁금한 걸 바로 물음", "로그인",
  ["입력칸에 질문", "재재가 계산 엔진 값 · 업체가 적은 칸으로 답", "작업 중인 카드는 답 아래로 다시 붙음"],
  ["재재는 DB에 안 씀 · 확정 · 수락 권한 없음", "LLM 실패면 '설명을 만들지 못했어요' + 계산 결과만"],
  "변경 없음", ["B01", "B05"], "POST /ai/turns"),
]

CSS = """*{box-sizing:border-box}body{margin:0;font-family:"Pretendard Variable","Pretendard","Malgun Gothic",sans-serif;color:#1b222c;background:#f1f3f6;font-size:14px;line-height:1.55}
.page{max-width:1280px;margin:0 auto;padding:28px 24px 60px}h1{font-size:26px;margin:0}.sub{color:#616c7b;margin:4px 0 18px;font-size:13px}
h2{font-size:19px;margin:34px 0 10px;padding-bottom:6px;border-bottom:2px solid #1b222c}
.box{background:#fff;border:1px solid #e3e6eb;border-radius:14px;padding:16px 18px;margin-bottom:12px}
.toc a{color:#1b66d8;text-decoration:none;margin-right:12px;font-size:13px}
.frame{background:#fff;border:1px solid #e3e6eb;border-radius:16px;padding:16px;margin:16px 0;display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:18px;break-inside:avoid}
.frame.m{grid-template-columns:300px 1fr}
.fh{grid-column:1/-1;display:flex;align-items:baseline;gap:10px}.fh b{font-size:17px}.fh code{color:#616c7b;font-size:12.5px}
.shot{position:relative;border:1px solid #e3e6eb;border-radius:10px;overflow:hidden}.shot img{display:block;width:100%}
.mk{position:absolute;width:22px;height:22px;border-radius:50%;background:#db212d;color:#fff;font-size:12px;font-weight:800;display:grid;place-items:center;box-shadow:0 0 0 2px #fff;transform:translate(-40%,-40%)}
.mbox{position:absolute;border:1.5px solid rgba(219,33,45,.8);border-radius:6px}
dl.at{display:grid;grid-template-columns:76px 1fr;gap:4px 10px;margin:0 0 10px;font-size:13px}dl.at dt{color:#7f8a99}dl.at dd{margin:0}
ol.ds{margin:0;padding-left:0;list-style:none;font-size:13px}ol.ds li{display:flex;gap:8px;padding:5px 0;border-top:1px solid #f1f3f6}
ol.ds li i{flex:none;width:20px;height:20px;border-radius:50%;background:#db212d;color:#fff;font-style:normal;font-size:11px;font-weight:800;display:grid;place-items:center;margin-top:1px}
.uc{display:inline-block;font-size:11.5px;font-weight:700;background:#ebf2fe;color:#1856b4;border-radius:6px;padding:1px 7px;margin-right:4px}
table.t{width:100%;border-collapse:collapse;background:#fff;font-size:13px}table.t th,table.t td{border:1px solid #e3e6eb;padding:6px 8px;text-align:left;vertical-align:top}table.t th{background:#f8f9fb}
.c{text-align:center!important;color:#1b66d8;font-weight:800}
.spec{background:#fff;border:1px solid #e3e6eb;border-radius:16px;padding:16px 18px;margin:14px 0;break-inside:avoid}
.spec h3{margin:0 0 10px;font-size:17px}.spec dl{display:grid;grid-template-columns:96px 1fr;gap:6px 12px;margin:0}.spec dt{color:#7f8a99}.spec dd{margin:0}.spec ol,.spec ul{margin:0;padding-left:18px}
.act{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.act div{background:#fff;border:1px solid #e3e6eb;border-radius:12px;padding:10px 12px;font-size:13px}.act b{display:block;font-size:14.5px}
.flow{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:13px}.flow span{background:#fff;border:1px solid #cfe1fe;color:#1856b4;border-radius:8px;padding:4px 9px;font-weight:700}.flow i{color:#acb3be;font-style:normal}
@media print{body{background:#fff}.frame,.spec{break-inside:avoid}}"""


def shot(sid):
    r = R[sid]
    m = sid.endswith("m")
    vis_h = r["h"] - CAP[m]
    marks = ""
    for i, rc in enumerate(r["rects"], 1):
        if not rc:
            continue
        x, y, w, h = rc
        if y > vis_h:
            continue
        L, T = x / r["w"] * 100, y / vis_h * 100
        marks += f'<span class="mbox" style="left:{L:.2f}%;top:{T:.2f}%;width:{w/r["w"]*100:.2f}%;height:{min(h,vis_h-y)/vis_h*100:.2f}%"></span><span class="mk" style="left:{L:.2f}%;top:{T:.2f}%">{i}</span>'
    return f'<div class="shot" style="aspect-ratio:{r["w"]}/{vis_h}"><img src="img/{sid}.png" alt="{sid}" style="height:{r["h"]/vis_h*100:.2f}%;width:100%;object-fit:cover;object-position:top">{marks}</div>'


def doc1():
    toc = " ".join(f'<a href="#{s[0]}">SC-{s[0]} {s[1]}</a>' for s in SC)
    frames = ""
    for sid, title, route, actor, ucs, desc, items in SC:
        frames += f'''<section class="frame {'m' if sid.endswith('m') else ''}" id="{sid}"><div class="fh"><b>SC-{sid} · {title}</b><code>{route}</code></div>
{shot(sid)}<div><dl class="at"><dt>화면 ID</dt><dd>SC-{sid}</dd><dt>경로</dt><dd>{route}</dd><dt>액터</dt><dd>{actor}</dd><dt>크기</dt><dd>{'390 × 844 (폰)' if sid.endswith('m') else '1440 × 900 · 폰 390'}</dd><dt>유스케이스</dt><dd>{''.join(f'<span class="uc">{u}</span>' for u in ucs)}</dd><dt>설명</dt><dd>{desc}</dd></dl>
<ol class="ds">{''.join(f'<li><i>{i}</i><span>{t}</span></li>' for i, t in enumerate(items, 1))}</ol></div></section>'''
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>화면설계서 — B안 업체 고르기 · 일정 맞추기</title><style>{CSS}</style></head><body><div class="page">
<h1>화면설계서 — B안 · 업체 먼저 다 고르기 → 일정 한 번에 맞추기</h1><div class="sub">SKN34 1팀 · 믿집 · {BASE}</div>
<div class="box"><b>범위</b> · 고객 재재 화면에서 업체 고르기(공종 카드)와 일정 맞추기(일정 카드). 화면 10개(웹 8 · 폰 2). 공사 순서 <b>목공 → 마루 → 도배</b>.<br>
<b>읽는 법</b> · 빨간 번호 = 화면 안 요소, 오른쪽 설명 번호와 같음 · 그림은 시안을 띄워 찍은 것(실제 앱 아님)<br>
<b>공통 규칙</b> · 카드 하나 = 일 하나, 진행 중 카드는 대화 맨 아래에 붙음 · 고르기는 카드 전체(테두리 + ✓), 정보 보기는 버튼 하나 · 오른쪽 칸은 보기만 · 금액 · 날짜 · 점검은 계산 엔진 값 · 보내기 · 수락 · 확정은 사람이 누른 버튼으로만 · 남의 공사 404 · 역할 다르면 403</div>
<div class="box"><b>화면 흐름</b><div class="flow" style="margin-top:6px"><span>B01 기본 정보</span><i>→</i><span>B02 공종 1/3 · 2/3 · 3/3</span><i>↔</i><span>B03 업체 정보</span><i>→</i><span>B04 확인 · 한 번에 요청</span><i>→ 업체 답 →</i><span>B05 실측 날짜</span><i>→ 견적서 →</i><span>B06 견적 · 확정</span><i>→ 날짜 제안 →</i><span>B07 공사 날짜</span><i>→</i><span>B08 완료</span></div></div>
<div class="box toc">{toc}</div>
{frames}</div></body></html>'''


def doc2():
    acts = [("고객", "가입한 집주인. 업체 고르기 · 날짜 · 확정을 직접 누름", "UC-B1~B9"), ("재재(AI)", "안내 · 설명 · 초안만. 저장 · 확정 권한 없음", "UC-B2 · B5 · B7 · B9"),
            ("업체", "가능한 날 · 견적서 · 공사 날짜를 보냄", "UC-B4 · B5 · B6 · B7"), ("시스템(기한)", "답 기한 24시간 · 무응답이면 자리 빔(worker sweep_jobs)", "UC-B4 · B5")]
    screens = [s[0] for s in SC]
    trace = "<tr><th>유스케이스</th>" + "".join(f"<th>SC-{s}</th>" for s in screens) + "</tr>"
    for u in UC:
        trace += f"<tr><td><b>{u[0]}</b> {u[1]}</td>" + "".join(f'<td class="c">{"●" if s in u[9] else ""}</td>' for s in screens) + "</tr>"
    specs = ""
    for uid, name, main, sub, goal, pre, flow, alt, post, scr, api in UC:
        specs += f'''<section class="spec" id="{uid}"><h3>{uid} {name}</h3><dl><dt>주 액터</dt><dd>{main}</dd><dt>보조 액터</dt><dd>{sub}</dd><dt>목적</dt><dd>{goal}</dd><dt>선행 조건</dt><dd>{pre}</dd>
<dt>기본 흐름</dt><dd><ol>{''.join(f'<li>{x}</li>' for x in flow)}</ol></dd><dt>대안 · 예외</dt><dd><ul>{''.join(f'<li>{x}</li>' for x in alt)}</ul></dd><dt>사후 조건</dt><dd>{post}</dd>
<dt>관련 화면</dt><dd>{' '.join(f'<a class="uc" href="01_화면설계서.html#{s}">SC-{s}</a>' for s in scr)}</dd><dt>API</dt><dd><code>{api}</code></dd></dl></section>'''
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>유스케이스 명세서 — B안</title><style>{CSS}</style></head><body><div class="page">
<h1>유스케이스 명세서 — B안 · 업체 먼저 다 고르기 → 일정 한 번에 맞추기</h1><div class="sub">SKN34 1팀 · 믿집 · {BASE}</div>
<h2>액터</h2><div class="act">{''.join(f'<div><b>{a}</b>{d}<br><span class="uc" style="margin-top:4px">{u}</span></div>' for a, d, u in acts)}</div>
<h2>화면 × 유스케이스</h2><table class="t">{trace}</table>
<h2>명세</h2>{specs}
<div class="box" style="margin-top:18px"><b>새로 필요한 것(지금 API에 없음)</b><ul style="margin:4px 0 0;padding-left:18px"><li>실측 요청 묶음 보내기(UC-B4) · 묶음 수락(UC-B5): 지금은 업체마다 호출 → 일부 실패(409) 줄만 표시</li><li>공정 순서 점검(목공 → 마루 → 도배)을 계산 엔진 날짜 점검 함수로(UC-B5 · B7)</li><li>사용자가 말한 안 되는 요일 저장 여부(UC-B5)</li><li>건너뛴 공정 상태 저장(UC-B3)</li></ul></div>
</div></body></html>'''


open(os.path.join(HERE, "01_화면설계서.html"), "w", encoding="utf-8").write(doc1())
open(os.path.join(HERE, "02_유스케이스_명세서.html"), "w", encoding="utf-8").write(doc2())
print("ok")
