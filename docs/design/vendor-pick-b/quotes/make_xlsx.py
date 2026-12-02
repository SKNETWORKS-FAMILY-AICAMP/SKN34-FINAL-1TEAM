"""서대문구 업체 4곳 · 실측 견적서 · 최종견적서 엑셀 양식 만들기.  python make_xlsx.py"""
import os

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "서대문구-업체4곳-견적서-최종견적서.xlsx")

F = "Arial"
H = Font(name=F, bold=True, color="FFFFFF")
B = Font(name=F, bold=True)
N = Font(name=F)
IN = Font(name=F, color="0000FF")
LINK = Font(name=F, color="008000")
MUTE = Font(name=F, color="7F8A99", italic=True)
HFILL = PatternFill("solid", fgColor="1B66D8")
SUB = PatternFill("solid", fgColor="EBF2FE")
YEL = PatternFill("solid", fgColor="FFFF00")
GREY = PatternFill("solid", fgColor="F1F3F6")
TH = Side(style="thin", color="CED3DA")
BOX = Border(left=TH, right=TH, top=TH, bottom=TH)
WON = '#,##0"원";(#,##0"원");"-"'
WON_DIFF = '+#,##0;-#,##0;"0"'
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
WRAP = Alignment(vertical="center", wrap_text=True)


def head(ws, row, cols):
    for i, c in enumerate(cols, 1):
        cell = ws.cell(row=row, column=i, value=c)
        cell.font, cell.fill, cell.alignment, cell.border = H, HFILL, CENTER, BOX


def widths(ws, ws_w):
    for col, w in ws_w.items():
        ws.column_dimensions[col].width = w


def box(ws, rng):
    for row in ws[rng]:
        for c in row:
            c.border = BOX
            if c.font == Font():
                c.font = N


# 서대문구 업체 4곳씩 12곳(#280 시드 backend/app/demo_assets/mock_vendors.json, 25평 = 공급 84.9㎡ 가견적)
V = [
 # 공정, 업체, 시드 no, 지역, 평점, 리뷰, 끝낸 공사, 실측비, 가견적, 구분, 실측 견적(시연 예시), 부가세 방식, 공사 기간(일), 유효기간
 ("목공", "바른목공", 6, "서대문", 4.15, 33, 38, 0, 1350000, "시드(#280)", 1380000, "포함", 3, "2026-12-22"),
 ("목공", "새솜목공", 8, "서대문", 4.83, 6, 7, 0, 1282500, "시드(#280)", 1320000, "포함", 3, "2026-12-20"),
 ("목공", "품격목공", 5, "서대문", 4.89, 45, 50, 50000, 1755000, "시드(#280)", 1790000, "포함", 4, "2026-12-31"),
 ("목공", "한값목공", 7, "서대문", 3.26, 34, 40, 0, 1215000, "시드(#280) · 간이과세", 1230000, "포함", 3, "2026-12-24"),
 ("마루", "홍제마루공방", 10, "서대문", 4.19, 37, 45, 0, 4125550, "시드(#280)", 4090000, "포함", 2, "2026-12-22"),
 ("마루", "새결마루", 12, "서대문", 4.86, 7, 8, 0, 3742750, "시드(#280)", 4180000, "포함", 2, "2026-12-26"),
 ("마루", "연희플로어", 9, "서대문", 4.88, 65, 71, 30000, 4463250, "시드(#280)", 4500000, "포함", 3, "2026-12-31"),
 ("마루", "북가좌바닥", 11, "서대문", 3.33, 36, 45, 0, 3532650, "시드(#280) · 간이과세", 3560000, "포함", 2, "2026-12-24"),
 ("도배", "바로도배", 2, "서대문", 4.23, 39, 45, 0, 2870296, "시드(#280)", 2840000, "포함", 2, "2026-12-22"),
 ("도배", "알뜰도배", 3, "서대문", 3.36, 44, 58, 0, 2215829, "시드(#280) · 간이과세", 2250000, "포함", 2, "2026-12-30"),
 ("도배", "새길도배", 4, "서대문", 4.71, 7, 8, 0, 2321550, "시드(#280)", 2690000, "별도", 2, "2026-12-22"),
 ("도배", "비단벽지", 1, "서대문", 4.88, 65, 70, 50000, 3562592, "시드(#280)", 3590000, "포함", 3, "2026-12-31"),
]
STD = {"목공": 1350000, "도배": 2591919, "마루": None}

wb = Workbook()

# ── 0 안내 ──
ws = wb.active
ws.title = "안내"
rows = [
 ("믿집 · 서대문구 업체 4곳 견적서 · 최종견적서 양식", B),
 ("공사: 홍제 푸른숲 25평(공급 84.9㎡) · 서대문구 홍제동 · 공사 순서 목공 → 마루 → 도배", N),
 ("", N),
 ("고칠 칸", B),
 ("노란 칸 + 파란 글자 = 업체 · 고객이 적는 칸(낼 금액 · 부가세 방식 · 공사 기간 · 유효기간 · 변경 금액 등)", N),
 ("검은 글자 = 수식(공급가 · 부가세 · 합계 · 차이). 고치지 않음", N),
 ("초록 글자 = 다른 시트 값을 가져온 칸", N),
 ("", N),
 ("규칙(AGENTS.md)", B),
 ("업체 실측 견적서는 업체 자기 양식(PDF · 엑셀 · 사진) + 칸 4개(낼 금액 · 부가세 방식 · 공사 기간 · 유효기간)만 믿집에 적음", N),
 ("공급가 · 부가세 · 합계는 믿집 계산 엔진이 만듦(이 엑셀의 수식은 같은 규칙을 보여 주는 예시)", N),
 ("고객이 보는 금액은 부가세 포함. 부가세 방식: 포함(낼 금액에 부가세 들어 있음) · 별도(낼 금액은 공급가, 부가세 10% 더함) · 면세", N),
 ("추가 금액 · 하자는 업체와 직접. 믿집에는 최종견적서만 남김", N),
 ("", N),
 ("값 출처", B),
 ("업체 · 평점 · 리뷰 · 끝낸 공사 · 실측비 · 가견적: backend/app/demo_assets/mock_vendors.json(지어낸 시험 값). 가견적 = history.quote_won 84.9㎡ 칸", N),
 ("마루 4곳은 #278(마루 공정) 병합 뒤 시드에 생김. 표준견적서는 시장 단가 기준(목공 1,350,000원 · 도배 2,591,919원, 마루는 실측 후)", N),
 ("12곳 모두 서대문구 · 승인 · 단가 확인(#280). 공정마다 평점 최고 · 소통 빠름 · 가격 쌈 · 새 업체로 장단점이 다름", N),
 ("실측 견적 · 최종 금액 · 공사 기간 · 유효기간은 시연 예시 값", N),
]
for i, (t, f) in enumerate(rows, 1):
    c = ws.cell(row=i, column=1, value=t)
    c.font = Font(name=F, bold=True, size=14) if i == 1 else f
ws.cell(row=5, column=1).fill = YEL
ws.cell(row=5, column=1).font = IN
ws.cell(row=7, column=1).font = LINK
ws.column_dimensions["A"].width = 120

# ── 1 업체 목록 ──
ws = wb.create_sheet("업체 목록")
cols = ["공정", "업체", "시드 no", "오는 지역", "평점", "리뷰", "끝낸 공사", "실측비", "가견적(부가세 포함)", "표준견적서", "가견적 − 표준", "구분"]
head(ws, 1, cols)
for r, v in enumerate(V, 2):
    trade, name, no, area, rate, rv, done, fee, est, kind = v[:10]
    vals = [trade, name, no, area, rate if rate is not None else "-", rv, done, fee, est, STD[trade]]
    for c, x in enumerate(vals, 1):
        ws.cell(row=r, column=c, value=x)
    ws.cell(row=r, column=11, value=f'=IF(AND(ISNUMBER(I{r}),ISNUMBER(J{r})),I{r}-J{r},"-")')
    ws.cell(row=r, column=12, value=kind)
    for c in (8, 9, 10):
        ws.cell(row=r, column=c).number_format = WON
    ws.cell(row=r, column=11).number_format = WON_DIFF
    if est is None:
        ws.cell(row=r, column=9, value="단가 확인 전 · 실측 뒤").font = MUTE
    if STD[trade] is None:
        ws.cell(row=r, column=10, value="실측 후").font = MUTE
    if "추가 제안" in kind:
        for c in range(1, 13):
            ws.cell(row=r, column=c).fill = GREY
box(ws, f"A2:L{len(V)+1}")
widths(ws, {"A": 7, "B": 16, "C": 8, "D": 28, "E": 7, "F": 7, "G": 10, "H": 11, "I": 18, "J": 14, "K": 14, "L": 34})
ws.freeze_panes = "C2"

# ── 2 실측 견적서(양식 · 예시: 바른 목공) ──
ws = wb.create_sheet("실측 견적서 양식")
ws["A1"] = "실측 견적서 (업체 양식 예시)"
ws["A1"].font = Font(name=F, bold=True, size=14)
meta = [("공사", "홍제 푸른숲 112동 25평 · 서대문구 홍제동"), ("공정", "목공"), ("업체", "바른목공"), ("실측일", "2026-12-04"), ("작성일", "2026-12-08")]
for i, (k, val) in enumerate(meta, 3):
    ws.cell(row=i, column=1, value=k).font = B
    c = ws.cell(row=i, column=2, value=val)
    c.font, c.fill = IN, YEL
head(ws, 9, ["품목", "규격 · 위치", "수량", "단위", "단가(부가세 포함)", "금액(부가세 포함)"])
LINES = [("문틀 교체", "방 3 · 욕실 2 · 다용도 1", 6, "개", 95000), ("걸레받이 교체", "거실 · 방 전체", 70, "m", 4000),
         ("천장 몰딩 추가", "작은방(깨짐)", 32, "m", 5000), ("문선 마감", "문틀 6개 둘레", 1, "식", 220000), ("자재 운반 · 폐기", "", 1, "식", 150000)]
for i, (a, b, q, u, p) in enumerate(LINES, 10):
    for c, x in enumerate([a, b, q, u, p], 1):
        cell = ws.cell(row=i, column=c, value=x)
        cell.font, cell.fill = IN, YEL
    ws.cell(row=i, column=5).number_format = WON
    ws.cell(row=i, column=6, value=f"=C{i}*E{i}").number_format = WON
last = 9 + len(LINES)
for i in range(last + 1, last + 4):  # 빈 줄
    for c in range(1, 6):
        ws.cell(row=i, column=c).fill = YEL
        ws.cell(row=i, column=c).font = IN
    ws.cell(row=i, column=6, value=f'=IF(C{i}="","",C{i}*E{i})').number_format = WON
end = last + 3
box(ws, f"A9:F{end}")
s = end + 2
ws.cell(row=s, column=1, value="업체 양식 합계").font = B
ws.cell(row=s, column=6, value=f"=SUM(F10:F{end})").number_format = WON
ws.cell(row=s + 2, column=1, value="믿집에 적는 칸 4개").font = Font(name=F, bold=True, size=12)
k4 = [("낼 금액", f"=F{s}", WON), ("부가세 방식", "포함", None), ("공사 기간(일)", 3, None), ("유효기간", "2026-12-22", None)]
for i, (k, val, fmt) in enumerate(k4, s + 3):
    ws.cell(row=i, column=1, value=k).font = B
    c = ws.cell(row=i, column=2, value=val)
    c.font = N if str(val).startswith("=") else IN
    if not str(val).startswith("="):
        c.fill = YEL
    if fmt:
        c.number_format = fmt
r0 = s + 3
dv = DataValidation(type="list", formula1='"포함,별도,면세"', allow_blank=False)
ws.add_data_validation(dv)
dv.add(ws.cell(row=r0 + 1, column=2))
ws.cell(row=r0 + 5, column=1, value="믿집 계산(계산 엔진과 같은 규칙)").font = Font(name=F, bold=True, size=12)
calc = [("공급가", f'=IF(OR(B{r0+1}="별도",B{r0+1}="면세"),B{r0},ROUND(B{r0}/1.1,0))'),
        ("부가세", f'=IF(B{r0+1}="별도",ROUND(B{r0}*0.1,0),IF(B{r0+1}="면세",0,B{r0}-B{r0+6}))'),
        ("합계(고객이 보는 금액)", f"=B{r0+6}+B{r0+7}")]
for i, (k, f) in enumerate(calc, r0 + 6):
    ws.cell(row=i, column=1, value=k).font = B
    ws.cell(row=i, column=2, value=f).number_format = WON
ws.cell(row=r0 + 6, column=3, value="부가세는 따로 저장 · 고객에게는 부가세 포함 합계로 보임").font = MUTE
widths(ws, {"A": 22, "B": 30, "C": 8, "D": 7, "E": 18, "F": 18})

# ── 3 실측 견적 비교(12곳) ──
ws = wb.create_sheet("실측 견적 비교")
cols = ["공정", "업체", "가견적(부가세 포함)", "낼 금액", "부가세 방식", "공사 기간(일)", "유효기간", "공급가", "부가세", "합계", "합계 − 가견적", "합계 − 표준", "확정"]
head(ws, 1, cols)
dv2 = DataValidation(type="list", formula1='"포함,별도,면세"', allow_blank=False)
dv3 = DataValidation(type="list", formula1='"확정,"', allow_blank=True)
ws.add_data_validation(dv2)
ws.add_data_validation(dv3)
CONF = {"바른목공", "홍제마루공방", "바로도배"}
for r, v in enumerate(V, 2):
    trade, name = v[0], v[1]
    ws.cell(row=r, column=1, value=trade)
    ws.cell(row=r, column=2, value=name)
    ws.cell(row=r, column=3, value=f"='업체 목록'!I{r}").font = LINK
    for c, x in zip((4, 5, 6, 7), (v[10], v[11], v[12], v[13])):
        cell = ws.cell(row=r, column=c, value=x)
        cell.font, cell.fill = IN, YEL
    dv2.add(ws.cell(row=r, column=5))
    ws.cell(row=r, column=8, value=f'=IF(OR(E{r}="별도",E{r}="면세"),D{r},ROUND(D{r}/1.1,0))')
    ws.cell(row=r, column=9, value=f'=IF(E{r}="별도",ROUND(D{r}*0.1,0),IF(E{r}="면세",0,D{r}-H{r}))')
    ws.cell(row=r, column=10, value=f"=H{r}+I{r}")
    ws.cell(row=r, column=11, value=f'=IF(ISNUMBER(C{r}),J{r}-C{r},"-")')
    ws.cell(row=r, column=12, value=f"=IF(ISNUMBER('업체 목록'!J{r}),J{r}-'업체 목록'!J{r},\"-\")")
    c = ws.cell(row=r, column=13, value="확정" if name in CONF else None)
    c.font, c.fill = IN, YEL
    dv3.add(c)
    for col in (3, 4, 8, 9, 10):
        ws.cell(row=r, column=col).number_format = WON
    for col in (11, 12):
        ws.cell(row=r, column=col).number_format = WON_DIFF
box(ws, f"A2:M{len(V)+1}")
ws.cell(row=len(V) + 3, column=1, value="새길도배는 '별도'(낼 금액 = 공급가) 예시: 합계 = 공급가 + 부가세 10%").font = MUTE
ws.cell(row=len(V) + 4, column=1, value="확정 칸: 공정마다 한 곳만 '확정'(믿집에서는 고객이 버튼으로 확정, 나머지 요청은 정중히 닫힘)").font = MUTE
widths(ws, {"A": 7, "B": 16, "C": 17, "D": 14, "E": 10, "F": 11, "G": 12, "H": 14, "I": 12, "J": 14, "K": 14, "L": 14, "M": 8})
ws.freeze_panes = "C2"
ws["D1"].comment = Comment("업체가 적는 칸 4개: 낼 금액 · 부가세 방식 · 공사 기간 · 유효기간", "믿집")

# ── 4 최종견적서 ──
ws = wb.create_sheet("최종견적서")
ws["A1"] = "최종견적서 (공정별 확정 업체)"
ws["A1"].font = Font(name=F, bold=True, size=14)
cols = ["공정", "업체", "실측 견적 합계", "변경 금액(+추가 / −감액)", "변경 내용", "최종 낼 금액", "부가세 방식", "공급가", "부가세", "최종 합계", "최종 − 실측", "공사 시작", "공사 끝난 날"]
head(ws, 3, cols)
FIN = [("목공", "바른목공", 0, "실측 견적과 같음", "2026-12-14", "2026-12-16"),
       ("마루", "홍제마루공방", -40000, "걸레받이는 목공에서 함께 → 빼기", "2026-12-17", "2026-12-18"),
       ("도배", "바로도배", 0, "실측 견적과 같음", "2026-12-21", "2026-12-22")]
ROWMAP = {name: i + 2 for i, v in enumerate(V) for name in [v[1]]}
for r, (t, name, chg, memo, st, en) in enumerate(FIN, 4):
    src = ROWMAP[name]
    ws.cell(row=r, column=1, value=t)
    ws.cell(row=r, column=2, value=name)
    ws.cell(row=r, column=3, value=f"='실측 견적 비교'!J{src}").font = LINK
    for c, x in zip((4, 5, 12, 13), (chg, memo, st, en)):
        cell = ws.cell(row=r, column=c, value=x)
        cell.font, cell.fill = IN, YEL
    ws.cell(row=r, column=6, value=f"=C{r}+D{r}")
    c = ws.cell(row=r, column=7, value="포함")
    c.font, c.fill = IN, YEL
    dv2b = DataValidation(type="list", formula1='"포함,별도,면세"')
    ws.add_data_validation(dv2b)
    dv2b.add(c)
    ws.cell(row=r, column=8, value=f'=IF(OR(G{r}="별도",G{r}="면세"),F{r},ROUND(F{r}/1.1,0))')
    ws.cell(row=r, column=9, value=f'=IF(G{r}="별도",ROUND(F{r}*0.1,0),IF(G{r}="면세",0,F{r}-H{r}))')
    ws.cell(row=r, column=10, value=f"=H{r}+I{r}")
    ws.cell(row=r, column=11, value=f"=J{r}-C{r}")
    for col in (3, 4, 6, 8, 9, 10):
        ws.cell(row=r, column=col).number_format = WON
    ws.cell(row=r, column=11).number_format = WON_DIFF
tr = 7
ws.cell(row=tr, column=1, value="합계").font = B
for col in (3, 8, 9, 10, 11):
    c = ws.cell(row=tr, column=col, value=f"=SUM({chr(64+col)}4:{chr(64+col)}6)")
    c.font, c.fill = B, SUB
    c.number_format = WON_DIFF if col == 11 else WON
box(ws, "A4:M7")
ws.cell(row=9, column=1, value="예산(목공 + 도배)").font = B
c = ws.cell(row=9, column=3, value=4500000)
c.font, c.fill, c.number_format = IN, YEL, WON
ws.cell(row=10, column=1, value="목공 + 도배 최종 합계").font = B
ws.cell(row=10, column=3, value="=J4+J6").number_format = WON
ws.cell(row=11, column=1, value="예산 남음(−면 넘음)").font = B
ws.cell(row=11, column=3, value="=C9-C10").number_format = WON_DIFF
ws.cell(row=13, column=1, value="추가 금액 · 하자는 업체와 직접 정하고, 믿집에는 최종 낼 금액 · 부가세 방식 · 공사 끝난 날 · 파일만 남김").font = MUTE
ws.cell(row=14, column=1, value="마루 변경 −40,000원은 시연 예시(걸레받이를 목공에서 같이 해서 뺌)").font = MUTE
widths(ws, {"A": 16, "B": 16, "C": 15, "D": 18, "E": 30, "F": 14, "G": 10, "H": 14, "I": 12, "J": 14, "K": 12, "L": 12, "M": 13})

wb.save(OUT)
print(OUT)
