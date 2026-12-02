"""화면설계서 · 유스케이스 명세서 만들기: img/rects.json(.claude/rec/snap_full.py로 찍음) + 아래 내용 → 01 · 02 html.
  python build.py"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
R = json.load(open(os.path.join(HERE, "img", "rects.json"), encoding="utf-8"))
CAP = {False: 56, True: 86}
BASE = "full.html(웹 전체 흐름) · index.html(폰) · 기준 upstream/dev 73e769cb · 2026-12-02 초안"

# (그림 키, 화면 ID, 제목, 경로, 액터, 유스케이스, 설명, 번호 설명)
SC = [
 ("H01", "01", "홈", "/", "손님", ["UC-01"],
  "처음 화면. 할 일 하나만 보여 줌(11/30 · 12/1 멘토 피드백)",
  ["머리: 믿집 · 지금 화면 이름", "한 줄 소개 + 재재", "'인테리어 받기' 버튼 하나", "'AI 채팅에 묻기'는 뺌(바뀐 점 표시)"]),
 ("H02", "02", "원하는 공사 고르기", "/start · 1/3", "손님", ["UC-01"],
  "기본으로 체크된 것 없이 여러 개 고름. 해요/안 해요 질문 없이 고른 공정 칸만 다음에 물음",
  ["단계 표시 1/3", "공사 버튼(고르면 진한 테두리). 목공 · 마루 · 도배", "준비 중 공사(욕실 · 타일 · 필름)는 꺼짐", "'확인 · n개'. 하나도 안 고르면 꺼짐"]),
 ("H03", "03", "우리 집 · 한 칸씩 입력", "/start · 2/3", "손님", ["UC-01"],
  "본인인증처럼 새 칸이 위에 생기고 쓴 칸은 아래로 쌓임. 공통 5칸 + 고른 공정 칸만(1개 6칸 · 2개 7칸 · 3개 8칸)",
  ["단계 표시 2/3 · 칸 n/8", "지금 묻는 칸(용어는 점선 밑줄)", "'!' 용어 설명 단추", "누르면 줄 아래에 설명이 펼쳐짐", "고르는 단추(40px 이상)", "쓴 칸 목록(눌러서 고치기)"]),
 ("H04", "04", "손님 표준견적서 · 가입", "/start · 3/3", "손님", ["UC-02"],
  "공정 합계만 보이고 줄별 내역은 흐리게. 가입 버튼 하나. 적은 정보는 가입 뒤 그대로 이어짐",
  ["단계 표시 3/3", "공정 합계(부가세 포함, 계산 엔진)", "마루는 '실측 후'", "줄별 내역은 흐리게 가림", "가린 줄 수 · 가입 안내", "'가입하고 재재와 이어 하기'", "업체 보기 · 예시 질문 칩은 뺌"]),
 ("F01", "05", "재재 첫 화면", "/projects/{id}", "고객 · 재재", ["UC-03", "UC-13"],
  "탭 없이 대화 하나. 왼쪽은 재재 대화와 업체 채팅 목록, 오른쪽은 플랜. 재재가 표준견적서와 공사 순서부터 보여 줌",
  ["왼쪽 대화 목록: 재재 · 공사 이름", "표준견적서 카드(믿집 계산, 부가세 포함)", "공사 순서 카드: 목공 → 마루 → 도배", "위 단계 띠: 업체 고르기 › 일정 맞추기 › 공사 › 끝", "오른쪽 플랜: 공정별 상태 칩 · 8칸 진행 막대 · 미니 공정표", "입력창: 부탁하거나 묻기 · '보내기 · 수락 · 확정은 직접'"]),
 ("F02", "06", "공종 카드 · 업체 고르기 + 업체 정보", "/projects/{id} · 공종 카드", "고객 · 재재", ["UC-04", "UC-05", "UC-06"],
  "한 장짜리 공종 카드. 1/3 → 2/3 → 3/3 → 확인이 같은 카드 안에서 넘어감. 카드를 눌러도 되고 대화로 부탁해도 됨",
  ["단계 칩 '공종 1/3'", "단계 점 4칸(공종 3 + 확인)", "업체 카드 전체가 고르는 자리(올리면 옅은 테두리, 고르면 진한 테두리 + ✓)", "업체 배지: 바로 확정 · 새 업체 · 일정 빠듯 · 간이과세", "지금 보는 업체", "업체 정보 버튼 하나(카드 위 별도 버튼)", "고른 수 · 3곳까지 안내", "이전(1/3에서 꺼짐)", "건너뛰기 → 플랜에 '나중에'", "다음 → 같은 카드가 다음 공종으로", "오른쪽 업체 정보: 이름 · 별점 · 끝낸 공사 · 가견적", "탭: 소개 · 리뷰 · 시공 사례 · 자주 묻는 것", "보기만 · 고르기는 대화 카드에서"]),
 ("F03", "07", "공종 카드 · 확인 · 한 번에 요청", "/projects/{id} · 공종 카드 마지막 칸", "고객 · 재재", ["UC-06", "UC-07"],
  "공정별로 고른 업체와 가견적 범위를 한 장에서 확인. 보내기는 사람이 한 번 누름",
  ["단계 칩 '확인'", "공정 · 고른 업체 · 가견적 범위(건너뛴 공정은 '나중에')", "이전", "'n곳에 실측 요청 보내기'(사람)", "3곳 한도 안내에서 고른 '그대로 둘게'", "플랜 공정 줄: n/3 · 업체 이름"]),
 ("V01", "08", "업체 채팅", "/projects/{id} · 업체 채팅", "고객 · 업체", ["UC-08"],
  "업체마다 따로 있는 대화. 재재 대화와 섞이지 않음. 견적서 · 최종견적서 파일도 여기로 옴",
  ["왼쪽 업체 채팅 목록(새 글 점)", "머리: 업체 이름 · '이 업체와만 보이는 대화'", "업체 글(데이터로만 보여 줌)", "업체가 보낸 파일(실측 견적서 · 금액 · 부가세 · 기간 · 유효기간)", "고객 글", "재재 대화로 돌아가기"]),
 ("F04", "09", "일정 카드 · 실측 날짜 (1/3)", "/projects/{id} · 일정 카드", "고객 · 업체 · 재재", ["UC-09", "UC-13"],
  "업체가 된다고 한 날 중 업체마다 하나씩. \"월화 회사\" · \"겹치지 않게\"라고 하면 재재가 칩을 골라 둠. 수락은 사람",
  ["단계 칩 '일정 1/3'", "주간 칸 8일: 고른 날이 업체 이름 칩으로", "사용자가 말한 안 되는 요일(월 · 화)", "고른 날 칩: 테두리 + ✓ · '괜찮아요'", "확인 필요 칩: ! 일요일", "뺀 업체 줄(희망일 뒤만 됨)", "고른 날 n/m · 겹치면 '겹치는 날이 있어요'", "'n곳 날짜 수락'(겹치거나 덜 고르면 꺼짐)", "미니 공정표"]),
 ("F05", "10", "일정 카드 · 견적 비교 · 확정 (2/3)", "/projects/{id} · 일정 카드", "고객 · 업체 · 재재", ["UC-10"],
  "실측 견적서가 오면(= 실측 완료) 같은 카드가 견적 표로 바뀜. \"제일 싼 데로\"라고 하면 재재가 공정마다 골라 둠",
  ["단계 칩 '일정 2/3'", "고른 줄(테두리 + ✓): 가견적 · 실측 견적 · 차이", "안 고른 줄", "업체가 적은 칸 메모(부가세 별도 등)", "공정마다 한 곳 골랐는지", "'3곳 확정'(사람)", "업체 채팅 목록(견적서가 온 업체)"]),
 ("F07", "11", "일정 카드 · 공사 날짜 · 순서 점검 (3/3)", "/projects/{id} · 일정 카드", "고객 · 업체 · 재재", ["UC-11"],
  "확정 업체의 공사 날짜를 목공 → 마루 → 도배 순서로 간트에 놓고 점검. 겹치면 업체가 된다고 한 다른 날을 고름",
  ["단계 칩 '일정 3/3'", "날짜 눈금", "겹치는 날 칩(✕ 목공 끝나는 날)", "업체가 된다고 한 다른 날(✓ 목공 다음 날, 고름)", "순서 점검 결과", "'공사 날짜 3곳 수락'(사람)", "미니 공정표"]),
 ("F06", "12", "최종견적서로 끝", "/projects/{id}", "고객 · 업체", ["UC-12"],
  "공사가 끝나면 업체가 최종견적서를 올림. 재재가 공정별로 모아 보여 줌",
  ["공정 · 업체 · 실측 견적 · 변경 · 최종(부가세 포함, 계산 엔진)", "변경 금액 줄(업체가 적은 칸)", "합계 8,270,000원", "예산 대비 남은 금액", "리뷰 쓰기 · 최종견적서 모아 받기", "위 단계 띠 '끝'", "플랜: 공정 모두 '끝'"]),
 ("B02m", "13", "폰 · 공종 카드", "/projects/{id} · 390px", "고객", ["UC-05"],
  "폰은 플랜을 위 3칸 줄로, 업체 카드는 세로로 쌓음",
  ["플랜 위 줄: 공정 · n/3 · 상태", "고른 업체 카드", "업체 정보 버튼", "이전 · 건너뛰기 · 다음(40px 이상)"]),
 ("B03m", "14", "폰 · 업체 정보 시트", "/projects/{id} · 390px", "고객", ["UC-04"],
  "업체 정보는 아래에서 올라오는 시트",
  ["업체 정보 시트", "고르기는 채팅 카드에서 안내", "플랜 위 줄"]),
]

# (ID, 이름, 주 액터, 보조 액터, 목적, 선행 조건, 기본 흐름, 대안 · 예외, 사후 조건, 관련 화면 ID, API)
UC = [
 ("UC-01", "공사 고르고 우리 집 정보 넣기", "손님", "-", "가입 전에 원하는 공사와 집 정보를 넣어 표준견적서를 받을 준비", "없음(비로그인)",
  ["홈에서 '인테리어 받기'", "원하는 공사를 여러 개 고르고 '확인 · n개'", "공통 5칸(지역 · 아파트 · 넓이 · 사는 중 · 희망일) + 고른 공정 칸을 한 칸씩", "모르는 용어는 '!'로 설명 보기", "'표준견적서 받기'"],
  ["하나도 안 고르면 확인 꺼짐", "쓴 칸을 눌러 고치기", "준비 중 공사는 못 고름", "면적은 ㎡로 저장 · 평은 표시만"],
  "손님 정보(브라우저 저장)", ["01", "02", "03"], "POST /guest/standard"),
 ("UC-02", "손님 표준견적서 보고 가입", "손님", "-", "공정 합계를 보고 가입해 재재로 이어 감", "UC-01 끝",
  ["공정별 합계(부가세 포함) 확인", "줄별 내역은 흐리게, 가입 안내", "'가입하고 재재와 이어 하기' → 가입 · 로그인", "적은 정보로 공사가 만들어짐"],
  ["마루처럼 기준 단가가 없는 공정은 '실측 후'", "가입을 그만두면 손님 정보는 브라우저에만 남음"],
  "공사(project) · 공정 생성", ["04"], "POST /guest/standard · 가입 · 공사 만들기(기존)"),
 ("UC-03", "재재 첫 안내 받기", "고객", "재재", "처음 들어오면 표준견적서와 공사 순서를 봄", "로그인 · 공사 있음",
  ["재재가 표준견적서 카드 · 공사 순서 카드를 보여 줌", "오른쪽 플랜에 공정별 상태 · 미니 공정표", "업체 고르기로 이어짐"],
  ["공정이 1개면 순서 이야기를 하지 않음, 2개면 마루를 뺌", "LLM 실패면 '설명을 만들지 못했어요' + 계산 결과만"],
  "변경 없음", ["05"], "GET /projects/{id} · GET /projects/{id}/plan · POST /ai/turns"),
 ("UC-04", "업체 정보 보기", "고객", "-", "고르기 전에 소개 · 리뷰 · 사례 · 자주 묻는 것을 봄", "공종 카드가 열려 있음",
  ["업체의 '업체 정보' 버튼", "오른쪽 칸(폰은 시트)에 업체 정보, 보는 카드 표시", "탭 바꿔 보기", "'← 플랜으로'로 닫음"],
  ["고르기 버튼 없음. 고른 업체면 '✓ 목공에 고름'만", "리뷰 · 업체 글은 데이터로만(재재 지시문에 안 넣음)"],
  "변경 없음", ["06", "14"], "GET /projects/{id}/vendors · GET /projects/{id}/vendors/{vendor_id}"),
 ("UC-05", "공정별 업체 고르기 · 대화로 부탁", "고객", "재재", "공사 순서대로 공정마다 3곳까지 골라 둠", "표준견적서가 있는 공사",
  ["공종 카드 1/3 목공", "카드를 눌러 고르거나 \"바른이랑 품격으로 골라 줘\"처럼 부탁", "재재가 조건(빠른 곳 · 싼 곳)대로 카드에 표시하고 이유를 말함", "다음 → 2/3 마루 → 3/3 도배"],
  ["4번째는 '3곳까지' 안내 + 빼고 넣기 · 그대로 두기 단추", "단가 확인 전 업체도 고를 수 있음(금액은 실측 뒤)", "중간에 나가면 담기로 남고 다시 오면 그 공종부터"],
  "공정별 담기(shortlist)", ["06", "13"], "GET · POST /projects/{id}/shortlist · DELETE /projects/{id}/shortlist/{vendor_id} · POST /ai/turns"),
 ("UC-06", "공종 건너뛰기 · 되돌아가기", "고객", "-", "못 정한 공정은 미루고 앞 공정을 고침", "공종 카드 진행 중",
  ["건너뛰기 → 플랜에 '나중에', 점은 점선", "이전 → 고른 것 그대로 앞 공종으로", "확인 칸 '고치기' → 그 공종으로"],
  ["0곳 고르고 다음 = 건너뛰기로 볼지 정할 것", "건너뛴 공정은 플랜에서 눌러 같은 카드로 다시"],
  "건너뛴 공정 표시(화면 상태)", ["06", "07"], "-(화면 상태)"),
 ("UC-07", "실측 요청 한 번에 보내기", "고객", "업체 · 재재", "고른 업체 모두에 실측 요청을 한 번에", "1곳 이상 고름",
  ["확인 칸에서 공정별 업체 · 실측 희망 기간 확인", "\"보내 줘\"라고 해도 재재는 버튼까지만 안내", "'n곳에 실측 요청 보내기'(사람)", "업체 채팅 목록이 생기고 답 기한 안내"],
  ["일부 실패(이미 보냄 · 409)면 그 줄만 표시", "답 기한 24시간, 지나면 자리 빔(시스템)"],
  "업체마다 실측 요청(visit) · 답 기한 job", ["07"], "POST /projects/{id}/visits (업체마다) · 묶음 요청은 새로 필요"),
 ("UC-08", "업체와 채팅", "고객", "업체", "업체와 주차 · 호수 같은 것을 직접 이야기하고 파일을 받음", "실측 요청 보낸 업체",
  ["왼쪽 업체 채팅 목록에서 업체를 누름", "업체마다 따로 있는 대화", "업체가 실측 견적서 · 최종견적서 파일을 보냄", "재재 대화로 돌아감"],
  ["재재는 업체 채팅에 끼지 않음", "고객 연락처는 업체마다 동의했을 때만", "추가 금액 · 하자는 업체와 직접(믿집은 최종견적서만)"],
  "채팅 메시지 · 파일", ["08"], "GET /threads · GET · POST /threads/{thread_id}/messages · GET /threads/{thread_id}/files/{file_id}"),
 ("UC-09", "실측 날짜 한 번에 맞추기", "고객", "업체 · 재재", "업체가 된다고 한 날 중 업체마다 하나씩 골라 한 번에 수락", "업체 답 1곳 이상",
  ["일정 카드 1/3: 주간 칸 + 업체별 날짜 칩", "\"월화 회사라 안 돼, 겹치지 않게\" → 재재가 기억하고 칩을 고름", "칩을 바꾸면 계산 엔진이 겹침 · 휴일 · 희망일을 다시 점검", "'n곳 날짜 수락'(사람)"],
  ["같은 시간 겹치면 ✕ · 버튼 꺼짐", "희망일 뒤만 되는 업체는 빼기", "답 없는 업체는 기다리지 않음", "수락 사이 업체가 바꾸면 그 줄만 409"],
  "업체마다 실측 날짜 확정", ["09"], "GET /projects/{id}/visits · POST /projects/{id}/visits/{visit_id}/pick (업체마다)"),
 ("UC-10", "견적 비교 · 공정별 확정", "고객", "업체 · 재재", "실측 견적을 가견적과 한 표로 보고 공정마다 한 곳 확정", "실측 견적서 도착(= 실측 완료)",
  ["같은 카드가 견적 표로 바뀜", "줄을 누르거나 \"제일 싼 데로\" 부탁", "재재가 계산 엔진 합계와 이유를 말함", "'3곳 확정'(사람) → 나머지 요청 닫힘"],
  ["확정은 공정당 1곳", "금액 차이 설명은 업체가 적은 칸 기준"],
  "공정별 deal · 다른 요청 닫힘", ["10"], "GET /projects/{id}/quotes · POST /projects/{id}/quotes/{visit_id}/confirm"),
 ("UC-11", "공사 날짜 · 공정 순서 점검", "고객", "업체 · 재재", "목공 → 마루 → 도배 순서대로 공사 날짜를 맞춤", "업체 확정 · 날짜 제안",
  ["간트에 제안 날짜를 공정 순서대로", "앞 공정과 겹치면 ✕ + 업체가 된다고 한 다른 날", "\"순서 맞게 해 줘\" → 재재가 다른 날 칩을 고름", "'공사 날짜 수락'(사람)"],
  ["순서가 바뀌면 막지 않고 알림", "맞는 날이 없으면 다른 날 요청"],
  "확정 공정표", ["11"], "GET /projects/{id}/schedule · POST /projects/{id}/deals/{deal_id}/dates/{proposal_id}/accept · POST …/date-requests"),
 ("UC-12", "최종견적서 받기", "고객", "업체 · 재재", "공사가 끝나고 공정별 최종 금액을 한 번에 봄", "공사 끝",
  ["업체가 업체 채팅에 최종견적서 파일 + 금액 칸", "재재가 공정별 실측 견적 · 변경 · 최종 · 합계를 보여 줌", "예산 대비 남은 금액", "리뷰 쓰기"],
  ["금액 · 합계는 계산 엔진만", "추가 금액 다툼은 업체와 직접"],
  "최종견적서 버전", ["12"], "최종견적서 API 새로 필요 · 리뷰(기존)"),
 ("UC-13", "재재에게 묻기 · 부탁하기", "고객", "재재(AI)", "카드를 쓰는 중 궁금한 걸 묻거나 대신 골라 달라고 함", "로그인",
  ["입력창이나 제안 칩", "재재가 계산 엔진 값 · 업체가 적은 칸으로 답하거나 카드에 골라 둠", "작업 중 카드는 답 아래로 다시 붙음"],
  ["재재는 DB에 안 씀 · 보내기 · 수락 · 확정 권한 없음", "LLM 실패면 '설명을 만들지 못했어요' + 계산 결과만"],
  "변경 없음(고른 표시는 화면 상태)", ["05", "06", "09", "10", "11"], "POST /ai/turns"),
]
SID = {s[0]: s[1] for s in SC}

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
.act{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}.act div{background:#fff;border:1px solid #e3e6eb;border-radius:12px;padding:10px 12px;font-size:13px}.act b{display:block;font-size:14.5px}
.flow{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:13px}.flow span{background:#fff;border:1px solid #cfe1fe;color:#1856b4;border-radius:8px;padding:4px 9px;font-weight:700}.flow i{color:#acb3be;font-style:normal}
.grp{display:grid;grid-template-columns:repeat(3,1fr);gap:8px 16px}.grp div b{display:block;font-size:12.5px;color:#616c7b}.grp a{display:block;margin:2px 0}
@media print{body{background:#fff}.frame,.spec{break-inside:avoid}}"""



def shot(key):
    r = R[key]
    m = key.endswith("m")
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
    return f'<div class="shot" style="aspect-ratio:{r["w"]}/{vis_h}"><img src="img/{key}.png" alt="SC-{SID[key]}" style="height:{r["h"]/vis_h*100:.2f}%;width:100%;object-fit:cover;object-position:top">{marks}</div>'


GROUPS = [("가입 전 · 손님", ["01", "02", "03", "04"]), ("업체 고르기", ["05", "06", "07"]), ("업체 채팅", ["08"]),
          ("일정 맞추기", ["09", "10", "11"]), ("끝", ["12"]), ("폰", ["13", "14"])]
CASES = [("입력 칸", "6개", "7개", "8개"), ("공종 카드", "'업체 고르기' 한 칸 · 이전 없음", "공종 1/2 → 2/2 → 확인", "1/3 → 2/3 → 3/3 → 확인"),
         ("한 번에 요청", "3곳", "5곳", "7곳"), ("공정 순서 점검", "없음", "목공 → 도배", "목공 → 마루 → 도배"),
         ("재재 순서 안내", "하지 않음", "마루 이야기 뺌", "전부"), ("공사 기간", "12/14 ~ 15", "12/14 ~ 18", "12/14 ~ 22"),
         ("최종 합계(부가세 포함)", "2,840,000원", "4,220,000원", "8,270,000원")]


def doc1():
    byid = {s[1]: s for s in SC}
    toc = "".join(f'<div><b>{g}</b>' + "".join(f'<a href="#SC-{i}">SC-{i} {byid[i][2]}</a>' for i in ids) + "</div>" for g, ids in GROUPS)
    frames = ""
    for key, sid, title, route, actor, ucs, desc, items in SC:
        m = key.endswith("m")
        frames += f'''<section class="frame {'m' if m else ''}" id="SC-{sid}"><div class="fh"><b>SC-{sid} · {title}</b><code>{route}</code></div>
{shot(key)}<div><dl class="at"><dt>화면 ID</dt><dd>SC-{sid}</dd><dt>경로</dt><dd>{route}</dd><dt>액터</dt><dd>{actor}</dd><dt>크기</dt><dd>{'390 × 844 (폰)' if m else '1440 × 900'}</dd><dt>유스케이스</dt><dd>{''.join(f'<a class="uc" href="02_유스케이스_명세서.html#{u}">{u}</a>' for u in ucs)}</dd><dt>설명</dt><dd>{desc}</dd></dl>
<ol class="ds">{''.join(f'<li><i>{i}</i><span>{t}</span></li>' for i, t in enumerate(items, 1))}</ol></div></section>'''
    cases = "<tr><th>달라지는 것</th><th>1개 · 도배만</th><th>2개 · 목공 + 도배</th><th>3개 · 목공 + 마루 + 도배</th></tr>" + "".join(
        f"<tr><td><b>{a}</b></td><td>{b}</td><td>{c}</td><td>{d}</td></tr>" for a, b, c, d in CASES)
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>화면설계서 — 재재 처음부터 최종견적서까지</title><style>{CSS}</style></head><body><div class="page">
<h1>화면설계서 — 재재 · 처음부터 최종견적서까지</h1><div class="sub">SKN34 1팀 · 믿집 · {BASE}</div>
<div class="box"><b>범위</b> · 손님 시작(홈 · 공사 고르기 · 한 칸씩 입력 · 표준견적서) → 재재 대화 하나에서 업체 고르기(공종 카드) → 업체 채팅 → 일정 맞추기(일정 카드) → 최종견적서. 화면 14개(웹 12 · 폰 2). 공사 순서 <b>목공 → 마루 → 도배</b>.<br>
<b>읽는 법</b> · 빨간 번호 = 화면 안 요소, 오른쪽 설명 번호와 같음 · 그림은 시안(full.html · index.html)을 띄워 찍은 것, 실제 앱 아님 · 업체는 서대문구 4곳씩(#280 시드), 금액은 25평 · 공급 84.9㎡ 예시<br>
<b>공통 규칙</b> · 카드 하나 = 일 하나, 진행 중 카드는 같은 자리에서 다음 칸으로 · 고르기는 카드 전체(테두리 + ✓), 정보 보기는 버튼 하나 · 오른쪽 칸은 보기만 · 금액 · 날짜 · 점검은 계산 엔진 값 · 재재는 고르기 · 초안 · 점검까지, 보내기 · 수락 · 확정은 사람이 누른 버튼으로만 · 남의 공사 404 · 역할 다르면 403</div>
<div class="box"><b>화면 흐름</b><div class="flow" style="margin-top:6px"><span>01 홈</span><i>→</i><span>02 공사 고르기</span><i>→</i><span>03 한 칸씩 입력</span><i>→</i><span>04 손님 결과 · 가입</span><i>→</i><span>05 재재 첫 화면</span><i>→</i><span>06 공종 1/3 · 2/3 · 3/3</span><i>→</i><span>07 확인 · 한 번에 요청</span><i>→ 업체 답 →</i><span>09 실측 날짜</span><i>→ 견적서 →</i><span>10 견적 · 확정</span><i>→ 날짜 제안 →</i><span>11 공사 날짜</span><i>→ 공사 끝 →</i><span>12 최종견적서</span></div>
<div style="font-size:13px;color:#616c7b;margin-top:6px">08 업체 채팅은 07 뒤로 언제든 왼쪽 목록에서 열림(견적서 · 최종견적서 파일이 오는 곳)</div></div>
<div class="box toc grp">{toc}</div>
{frames}
<h2 id="cases">공사 1 · 2 · 3개일 때 달라지는 것</h2>
<div class="box">같은 집(홍제 푸른숲 25평) · 같은 업체로 공정 수만 바꿈. 화면 구조는 같고 칸 수 · 단계 수 · 순서 안내만 달라짐. 전체 비교 그림은 <a href="../cases/공사-1-2-3개-경우비교.pdf">cases/공사-1-2-3개-경우비교.pdf</a></div>
<table class="t">{cases}</table>
</div></body></html>'''


def doc2():
    acts = [("손님", "가입 전 방문자. 공사 고르기 · 집 정보 · 표준견적서까지", "UC-01 · 02"), ("고객", "가입한 집주인. 고르기 · 보내기 · 수락 · 확정을 직접 누름", "UC-03~13"),
            ("재재(AI)", "안내 · 설명 · 대신 골라 두기 · 점검. 저장 · 확정 권한 없음", "UC-03 · 05 · 07 · 09~13"), ("업체", "가능한 날 · 견적서 · 공사 날짜 · 최종견적서 · 채팅", "UC-07~12"),
            ("시스템(기한)", "답 기한 24시간 · 무응답이면 자리 빔(worker sweep_jobs)", "UC-07 · 09")]
    screens = [s[1] for s in SC]
    trace = "<tr><th>유스케이스</th>" + "".join(f"<th>SC-{s}</th>" for s in screens) + "</tr>"
    for u in UC:
        trace += f"<tr><td><b>{u[0]}</b> {u[1]}</td>" + "".join(f'<td class="c">{"●" if s in u[9] else ""}</td>' for s in screens) + "</tr>"
    specs = ""
    for uid, name, main, sub, goal, pre, flow, alt, post, scr, api in UC:
        specs += f'''<section class="spec" id="{uid}"><h3>{uid} {name}</h3><dl><dt>주 액터</dt><dd>{main}</dd><dt>보조 액터</dt><dd>{sub}</dd><dt>목적</dt><dd>{goal}</dd><dt>선행 조건</dt><dd>{pre}</dd>
<dt>기본 흐름</dt><dd><ol>{''.join(f'<li>{x}</li>' for x in flow)}</ol></dd><dt>대안 · 예외</dt><dd><ul>{''.join(f'<li>{x}</li>' for x in alt)}</ul></dd><dt>사후 조건</dt><dd>{post}</dd>
<dt>관련 화면</dt><dd>{' '.join(f'<a class="uc" href="01_화면설계서.html#SC-{s}">SC-{s}</a>' for s in scr)}</dd><dt>API</dt><dd><code>{api}</code></dd></dl></section>'''
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>유스케이스 명세서 — 재재 처음부터 최종견적서까지</title><style>{CSS}</style></head><body><div class="page">
<h1>유스케이스 명세서 — 재재 · 처음부터 최종견적서까지</h1><div class="sub">SKN34 1팀 · 믿집 · {BASE}</div>
<h2>액터</h2><div class="act">{''.join(f'<div><b>{a}</b>{d}<br><span class="uc" style="margin-top:4px">{u}</span></div>' for a, d, u in acts)}</div>
<h2>화면 × 유스케이스</h2><table class="t">{trace}</table>
<h2>명세</h2>{specs}
<div class="box" style="margin-top:18px"><b>새로 필요한 것(지금 dev API에 없음)</b><ul style="margin:4px 0 0;padding-left:18px">
<li>실측 요청 묶음 보내기(UC-07) · 실측 날짜 묶음 수락(UC-09): 지금은 업체마다 호출 → 일부 실패(409) 줄만 표시</li>
<li>공정 순서 점검(목공 → 마루 → 도배)을 계산 엔진 날짜 점검 함수로(UC-09 · 11). dev는 마루가 floor로 들어왔고 순서 표는 목공 → 도배만</li>
<li>사용자가 말한 안 되는 요일 저장 여부(UC-09)</li><li>건너뛴 공정 상태 저장(UC-06)</li>
<li>최종견적서 버전 · 공정별 합계(UC-12)</li>
<li>재재가 카드에 대신 골라 두는 도구(UC-05 · 09 · 10 · 11): 화면 상태만 바꾸고 저장은 사람이 누를 때</li></ul></div>
<div class="box"><b>정해야 할 것</b><ul style="margin:4px 0 0;padding-left:18px"><li>0곳 고르고 '다음' = 건너뛰기로 볼지</li><li>4번째 업체(다른 구) 추가 제안을 둘지</li><li>실측 완료 기준 = 견적서 도착으로 할지</li><li>공정 순서가 바뀐 날짜를 막을지, 알리기만 할지(지금 안은 알리기만)</li></ul></div>
</div></body></html>'''


open(os.path.join(HERE, "01_화면설계서.html"), "w", encoding="utf-8").write(doc1())
open(os.path.join(HERE, "02_유스케이스_명세서.html"), "w", encoding="utf-8").write(doc2())
print("ok")
