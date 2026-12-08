"use client";
// /projects/{id}/assistant(시연 영상 11~48장면): 서버 상태를 읽어 왼쪽 대화에 지금 단계를 알리고, 고르기 · 단추는 오른쪽 보드(내 공정 플랜)에 둬요.
// #196(멘토 피드백 · 2026-11-25 회의 '채팅에 폼 없음'): 대화에는 글과 '플랜에서 보기' 링크만(폰은 플랜이 대화 위에 열려서 '오른쪽'이라 하지 않아요), 입력은 글뿐이에요.
//   보드에서 처리하면 대화에 결과 한 줄이 붙어요. 시장견적서는 페이지를 옮기지 않고 큰 창(StandardDialog)으로 바로 열려요.
// 보드 단추가 부르는 API(그대로예요):
// - 업체 담기 POST · DELETE /projects/{id}/shortlist · 반나절 고르기 POST …/visits/{vid}/pick(제안이면 proposal/pick)
// - 견적서 확정 POST …/quotes/{vid}/confirm · 공사 날짜 수락 POST …/deals/{did}/dates/{pid}/accept · 추가 금액 POST …/extras/{eid}/answer
// - 공사 끝 확인 POST …/deals/{did}/check · 준비 체크 PUT /projects/{id}/checks/{key}. 실측 요청 · 리뷰는 각 화면으로 가요.
// #197(멘토 피드백 '오른쪽 패널과 채팅이 유기적으로'): AI 답에 나온 업체 이름은 보드 업체 칸에서 강조하고, 일정 답이면 일정 칸으로 옮겨요.
//   업체 칸은 공정별 탭(도배 · 목공, 목공은 고른 공사만)과 찾기 칸이 있고, 공정마다 3곳까지 담아요(서버도 slots_full 409로 막아요).
//   AI 카드 모양은 그대로예요. 강조는 답 글 · 표 · 초안에 나온 이름을 이 공사 업체 목록과 맞춰 봐요(화면에서만).
// 2026-11-26 팀 피드백: 위 칩 줄을 빼고(결정 기록 · 서류는 플랜 머리로), 실측 반나절은 달력으로, 실측을 기다리는 동안 할 거리 카드,
//   목공도 담은 업체에 실측을 요청해요. 견적서 비교 · 확정 · 공사 날짜도 공정 탭마다 같은 칸으로 해요(#206). 마루 · 타일 탭도 목공 탭과 같은 길이에요.
// 2026-11-26 사용자: 업체 담기 · 실측 요청 · 시장견적서도 이 화면 안에서. 업체 보기 · 실측 요청 · 시장견적서 화면은 여기로 넘어와요
//   (보드 업체 칸 · 실측 칸(BoardVisitRequest) · 시장견적서 창). 업체 이름을 누르면 업체 자세히(리뷰 · 사례) 화면이에요.
// - 질문은 POST /ai/turns(로그인한 고객 AI). 금액 · 날짜는 API 값 그대로이고, 저장 · 확정 · 승인은 사람이 보드 단추를 눌러요.
import { useCallback, useEffect, useRef, useState, useTransition, type ReactNode } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { AiAnswer } from "@/components/ai/AiAnswer";
import { vsPct } from "@/components/compare/text";
import { RequoteButton } from "@/components/compare/RequoteButton";
import { incChips, quoteFileHref, termText, vatText } from "@/components/compare/v3";
import { FileRow, InfoChips } from "@/components/project/Kit";
import { Badge } from "@/components/ui/Badge";
import { PreWorkCheck } from "@/components/project/PreWorkCheck";
import { donePhotoHref } from "@/components/schedule/v3text";
import { Button } from "@/components/ui/Button";
import { eunNeun, gwaWa, iGa as iga } from "@/components/vendors/text";
import { askAi, newClientKey, type AiButton, type AiTurnOut } from "@/lib/api/chat";
import type { ApiCompare, ApiFinalQuotes, ApiOverview, ApiSchedule } from "@/lib/api/schedule";
import type { ProjectVendors, ProjectVisits, VisitDraft, VisitProject } from "@/lib/api/visit";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { send } from "@/lib/mock/v3b/client";
import { MOCK_V3B } from "@/lib/mock/v3b/mode";
import { dateSeoul, dateShort, euro, supplyPyeongText, won } from "@/lib/format";
import { sizeLabel, TRADE_ORDER, tradeLabel } from "@/lib/labels";
import { boardStateFor, boardTarget, clampTarget, stdSource, isWaiting, visitSummary, closedVisitLines, closedVisitSummary, quotesTarget, followNow, quoteAction, tabVendors, withQuery, withTrade, fitTrade, fitVendorOpen, CAME_KEYS, CLOSED_VISITS, norm, pickRule, pickStateOf, pickedOf, sendable, stuckSaid, stuckWhy, type PickState } from "./boardLink";
import { FILTERS, SORTS, passes, sortAsk, tradeChecklist, tradeChecks, viewCards, type FilterKey, type SortKey } from "./vendorView";
import { checkLeft, finalSum, flowCards, sameHalf } from "./flowAll";
import { Jaejae } from "./Jaejae";
import { NOW_TASK, PLAN_STEPS } from "./Plan";
import { OrderCard } from "./OrderCard";
import { VendorSide } from "./VendorSide";
import { DatesCard } from "./DatesCard";
import { PastAnswer } from "./PastAnswer";
import { NoticeCopy } from "./NoticeCopy";
import { AllVisitRequest, BoardVisitRequest } from "./BoardVisitRequest";
import { StandardDialog, type StdData } from "./StandardDialog";
import { VendorDialog, type VendorOpen } from "./VendorDialog";
import { Reselect } from "@/components/confirm/Reselect";
import { CancelSheet } from "@/components/visit/CancelSheet";
import { HalfCalendar } from "@/components/visit/HalfCalendar";
import { sendTimes, TimePop, timeWord } from "@/components/visit/TimePop";
import { scheduleViewOf, Windows, type Win, type WinData } from "./Windows";
import { ProjectBoard } from "./ProjectBoard";
import { AiActionContext } from "@/components/ai/AiAnswer";
import s from "./flow.module.css";

type Pick = Schemas["VisitPickOut"];
const CLOSED = CLOSED_VISITS;
type Half = "am" | "pm";

/** 묶음 보내기 결과 한 줄: 된 곳 수와 안 된 줄 까닭(서버 문구 그대로) */
function batchSaid(rows: { name: string; n: number; error?: string | null }[], what: string): string {
  const ok = rows.reduce((n, r) => n + r.n, 0);
  const bad = rows.filter((r) => r.error).map((r) => `${r.name}: ${r.error}`);
  return `${what} ${ok}곳 보냈어요${bad.length ? ` · 안 된 곳 ${bad.join(" / ")}` : ""}`;
}
const enc = encodeURIComponent;
type Trade = "dobae" | "mokgong" | "floor" | "tile";
/** 재재 화면 탭: 공정 탭 + 전체 탭(공정이 둘 이상일 때) */
type Tab = Trade | "all";
/** 대화 시간 줄 글(서울 시각, 예: 12월 1일 오후 2:10) */
function clockNow(at: Date = new Date()): string {
  return new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" }).format(at);
}
/** 다시 왔을 때 한 줄: 공정마다 지금 할 일(같은 할 일이면 묶어요). rows = [공정 이름, 단계 0~8] */
function backSaid(rows: [string, number, string | undefined][]): string {
  const by = new Map<string, string[]>();
  const current: string[] = [];
  for (const [w, n, detail] of rows) {
    if (detail) { current.push(`${w} · ${detail}.`); continue; }
    const k = n >= 8 ? "" : NOW_TASK[n]?.[0] ?? ""; by.set(k, [...(by.get(k) ?? []), w]);
  }
  const parts = [...by].map(([k, ws]) => (k ? `${ws.join(" · ")}${ws.length > 1 ? " 모두" : ""} '${k}' 차례예요.` : `${ws.join(" · ")} 공사는 끝났어요.`));
  return `${[...parts, ...current].join(" ")} ${current.length ? "이어서 아래 카드에서 진행을 볼 수 있어요." : "이어서 아래 카드에서 해요."}`;
}
/** 처음 본 공사인지 이 기기에 적어 둬요(가입 인사 · 공사 순서 카드는 처음 한 번만) */
const SEEN_KEY = (pid: string) => `mj_seen_${pid}`;
const TRADE_WORD: Record<Trade, string> = { dobae: "도배", mokgong: "목공", floor: "마루", tile: "타일" };
const MAX_PICK = 3;
/** 보드 업체 줄 상태 글(지금 단계) */
const BOARD_STATE = ["집 정보", "견적", "고르는 중", "실측", "견적 비교", "날짜 정하기", "공사 중", "끝 확인"];
/** 마루 탭 기다림 카드의 백과 용어(용어 사전에 있는 것) */
const FLOOR_TERM = "마루";
/** 공사 끝 확인 목록(공정마다) */
const DOBAE_CHECK = ["벽지가 들뜨거나 운 곳이 없는지", "이음매가 벌어지지 않았는지", "모서리 · 콘센트 둘레가 깔끔한지", "몰딩 · 걸레받이와 벽지 사이가 뜨지 않았는지"];
const MOK_CHECK = ["몰딩 · 걸레받이 이음매가 벌어지지 않았는지", "문이 걸리지 않고 잘 닫히는지", "못 자국 · 실리콘 마감이 깔끔한지"];
/** 마루 끝 확인 목록 */
const FLOOR_CHECK = ["바닥이 들뜨거나 꺼진 곳이 없는지", "이음새가 벌어지지 않았는지", "벽 쪽 틈 · 걸레받이 마감이 깔끔한지"];
const TILE_CHECK = ["타일이 들뜨거나 깨진 곳이 없는지", "줄눈이 빠진 곳이 없는지", "물이 고이지 않는지"];
export type FlowData = {
  p: VisitProject;
  ov: ApiOverview;
  compare: ApiCompare | null;
  /** 목공 실측 견적서 비교(목공을 고른 공사만, 아니면 null, #206) */
  mokCompare: ApiCompare | null;
  /** 마루 · 타일 실측 견적서 비교(그 공정을 고른 공사만, 아니면 null). 목공과 같은 칸이에요 */
  floorCompare?: ApiCompare | null;
  tileCompare?: ApiCompare | null;
  /** 최종견적서(12/2 #286, 서버가 읽어 넘겨요). 못 읽으면 null */
  finalQuotes?: ApiFinalQuotes | null;
  schedule: ApiSchedule | null;
  /** 공사 일정 조회가 실패했나(null인 schedule과 나눠요, #237 리뷰) */
  scheduleFailed?: boolean;
  /** 시연(모의) 공사(공정표 할 일 체크를 서버에 쓰지 않아요) */
  mock?: boolean;
  visits: ProjectVisits | null;
  vendors: ProjectVendors | null;
  draft: VisitDraft | null;
  /** 목공 실측 요청 초안(목공을 고른 공사만, 아니면 null) */
  mokDraft: VisitDraft | null;
  /** 목공 업체 목록(목공을 고른 공사만, 아니면 null) */
  mokVendors: ProjectVendors | null;
  /** 마루 실측 요청 초안 · 업체 목록(마루를 고른 공사만, 아니면 null). 목공과 같은 길이에요 */
  floorDraft?: VisitDraft | null;
  floorVendors?: ProjectVendors | null;
  /** 타일 실측 요청 초안 · 업체 목록(타일을 고른 공사만, 아니면 null). 목공과 같은 길이에요 */
  tileDraft?: VisitDraft | null;
  tileVendors?: ProjectVendors | null;
  /** 목공 실측 요청(목공을 고른 공사만, 담기 · 빼기 막을 때 봐요) */
  today: string;
  /** 시장견적서 창 값(서버가 읽어 넘겨요). 못 읽으면 시장견적서 화면 링크로 가요 */
  std: StdData | null;
  /** 만든 바로 뒤(?open=standard)면 시장견적서 창을 열고 시작해요 */
  openStd: boolean;
  /** 옛 화면 주소에서 넘어오면 처음에 열 창(#236) */
  openWin?: "plan" | "schedule" | "docs" | "review" | "log" | null;
  /** 공사 일정 창의 보기(공사 날짜 · 추가 금액 · 끝 확인) */
  scheduleView?: "dates" | "extra" | "done" | null;
  /** 업체 자세히 창(옛 업체 화면 주소) */
  openVendor?: VendorOpen;
  /** 옛 업체 확정 주소에서 온 견적서(비교 칸에서 짚어요) */
  focusVisit?: string | null;
  /** 다른 화면에서 넘어올 때 열 보드 칸(?step=2 업체 · 3 실측). 업체 보기 · 실측 요청 화면은 이 화면으로 와요(2026-11-26) */
  step: number | null;
  /** 창에 쓰는 값: 기본 정보 고치기(지역 · 저장된 답 · 잠김) · 공정표 · 공사 전 체크(서버가 읽어 넘겨요) */
  win: { regions: WinData["regions"]; draft: WinData["draft"]; plan: WinData["plan"]; checks: WinData["checks"] };
};

/** 서버 상태 → 플랜 8칸 지금 칸 */
/** 보드 지금 칸(0~7, 다 끝나면 8): 서버 공정별 단계(overview.trades, #203)를 그대로 써요. 위 띠 · 내 공사 목록과 같은 값 */
function stepOf(d: FlowData, trade = "dobae"): number {
  const t = d.ov.trades.find((x) => x.trade === trade);
  if (t) return t.steps.length && t.steps.every((st) => st.state === "done") ? 8 : Math.max(0, t.current - 1);
  const deal = d.schedule?.trades.find((t) => t.deal.trade === "dobae") ?? null;
  if (deal) {
    const st = deal.deal.status;
    if (st === "done") return 8;
    if (st === "checking" || st === "fixing") return 7;
    if (deal.dates_state === "scheduled" || deal.dates_state === "change_requested" || deal.dates_state === "change_proposed") return deal.deal.start_date && deal.deal.start_date <= d.today ? 6 : 5;
    return 5;
  }
  const vs = d.visits?.visits ?? [];
  if (vs.some((v) => v.status === "quoted")) return 4;
  if (vs.some((v) => ["requested", "offered", "picked", "proposed", "booked", "visited"].includes(v.status))) return 3;
  return 2;
}

/** 재재 대화 → 공정 탭(이 기기에만 적어 둬요) */
const CHAT_TRADE_KEY = (chatId: string) => `mj_ai_chat_trade_${chatId}`;

export function ProjectFlow({ data }: { data: FlowData }) {
  const router = useRouter();
  const { p, ov, compare, schedule, visits, vendors, mokVendors, draft, mokDraft, today, std } = data;
  const floorVendors = data.floorVendors ?? null;
  const floorDraft = data.floorDraft ?? null;
  const tileVendors = data.tileVendors ?? null;
  const tileDraft = data.tileDraft ?? null;
  const pid = enc(p.id);
  // 공정 탭(2026-11-27 사용자): 공정이 둘 이상이면 탭마다 대화 · 보드 · 시장견적서를 따로 보여요. 고른 탭은 주소(?trade=)에 둬서 위 띠와 같이 써요
  const sp = useSearchParams();
  const pathname = usePathname();
  // 탭 순서는 공사 순서 목록 하나(lib/labels TRADE_ORDER)를 따라요
  const tradeKeys = (TRADE_ORDER as readonly Trade[]).filter((t) => ov.trades.some((x) => x.trade === t));
  const multi = tradeKeys.length > 1;
  const want = sp.get("trade");
  // 공정을 고르지 않고 들어오면 지금 할 일이 있는 공정(서버 overview.todo)부터 대화 맨 아래 카드에 보여요
  const todoTrade = tradeKeys.find((t) => t === ov.todo?.trade);
  const active: Trade = tradeKeys.includes(want as Trade) ? (want as Trade) : todoTrade ?? (tradeKeys.includes("dobae") ? "dobae" : (tradeKeys[0] ?? "dobae"));
  // 전체 탭(2026-11-30 사용자): 공정이 둘 이상이면 공정끼리 흐름을 한 대화로 봐요. 주소 ?trade=all, 공정을 고르지 않고 들어와도 전체예요.
  // active는 전체 탭에서도 공정 하나(보드 · 창이 쓰는 값)로 두고, 대화 · 보드 자리만 전체 것으로 바꿔요
  const allOn = multi && !tradeKeys.includes(want as Trade);
  const tabKey: Tab = allOn ? "all" : active;
  // 12/1 시안(멘토 피드백): 공정 탭을 없애고 대화는 하나예요. 공정을 고르면 오른쪽 패널만 그 공정 보드로 바뀌어요
  const chatKey: Tab = multi ? "all" : active;
  const isMok = active === "mokgong";
  const isFloor = active === "floor";
  const isTile = active === "tile";
  /** 목공 · 마루 탭: 실측 칸까지만 이 화면에서 해요(견적서 비교 · 확정 · 일정은 아직 도배만) */
  const isOther = isMok || isFloor || isTile;
  /** 도배 밖 공정 중 지금 보는 것(공정이 하나면 목공) */
  const oTrade: "mokgong" | "floor" | "tile" = isFloor ? "floor" : isTile ? "tile" : "mokgong";
  // 도배 칸 내용(비교 · 확정 · 일정)은 도배 탭에서만. 목공이 아닌 공정을 도배로 보지 않아요
  const isDobae = active === "dobae";
  // 주소만 바꿔요(서버에서 화면 값을 다시 읽지 않아 탭이 바로 바뀌어요). useSearchParams가 따라와요
  const pickTrade = (t: Tab) => window.history.replaceState(null, "", withQuery(pathname, window.location.search, { trade: t }));
  const now = stepOf(data, active);
  // 보드 칸(?step) · 업체 자세히(?vendor)로 넘어오면 폰에서도 플랜을 펼쳐 그 칸을 바로 보여요(#237 리뷰)
  const [open, setOpen] = useState(data.step != null || !!data.openVendor);
  // #321 재리뷰 1: 실측 요청에서 일부가 안 됐을 때의 안내. 요청 표가 사라져도(성공한 공정이 목록에서 빠져도) 남아요
  const [visitFail, setVisitFail] = useState<string | null>(null);
  // 지금 할 일 카드를 입력 칸 위 고정 칸에서 펼쳤는지(12/4 멘토 피드백 8 · 10)
  const [pinOpen, setPinOpen] = useState(false);
  const [tab, setTab] = useState(data.step ?? Math.min(now, 7));
  const [stdOpen, setStdOpen] = useState(data.openStd && !!std);
  // 보드 업체 · 실측 칸 공정: 공정 탭이 있으면 늘 고른 탭 공정(#234 리뷰: 탭과 보드가 어긋나지 않게), 하나면 보드 안 전환 단추로 골라요
  const [tradeSel, setTradeSel] = useState<Trade>(active); // 목공만 하는 공사는 목공부터
  const trade: Trade = multi ? active : tradeSel;
  const setTrade = (t: Trade) => { if (!multi && tradeKeys.includes(t)) setTradeSel(t); }; // 이 공사에 없는 공정으로는 안 바꿔요(#249 리뷰)
  const [query, setQuery] = useState("");
  /** 업체 카드 정렬(공정마다). 대화에서 '평점 높은 업체로' 같이 말해도 바뀌어요 */
  const [sortBy, setSortBy] = useState<Partial<Record<Trade, SortKey>>>({});
  /** AI 답에 나온 업체(보드에서 강조) */
  const [hi, setHi] = useState<string[]>([]);
  // 지금 보는 공정 탭(답이 늦게 와도 그때 탭과 견줘요). 탭을 바꾸면 다른 공정 업체 강조는 지워요(#234 리뷰)
  const activeRef = useRef<Tab>(tabKey);
  useEffect(() => { activeRef.current = tabKey; setHi([]); }, [tabKey]);
  /** 업체 자세히 창(보드에서 업체 이름을 누르면) */
  const [vOpen, setVOpen] = useState<VendorOpen>(fitVendorOpen(data.openVendor, tradeKeys, active));
  // 12/2 시안 10: 웹(1024px 이상)은 업체 정보를 오른쪽 칸에, 폰은 큰 창으로
  // 업체 칸은 연 자리(공정 탭 · 단계)에서만 보여요. 다른 공정 · 단계로 옮기면 그 플랜이 보이게 닫혀요
  const [vSide, setVSide] = useState<{ vendorId: string; trade: Trade; at: string } | null>(null);
  const openVendor = (vendorId: string, trade: Trade) => (window.matchMedia("(min-width: 1024px)").matches ? setVSide({ vendorId, trade, at: `${tabKey}/${tab}` }) : setVOpen({ vendorId, trade }));
  /** 비교 칸에서 확정을 묻고 있는 견적서(visit_id). 옛 업체 확정 화면처럼 한 번 더 보고 눌러요 */
  const [confirmAsk, setConfirmAsk] = useState<string | null>(null);
  /** 옛 업체 확정 주소에서 온 견적서(visit_id). 비교 칸에서 그 줄을 짚어요 */
  const [focus, setFocus] = useState<string | null>(data.focusVisit ?? null);
  /** 재재 화면 창(기본 정보 · 공정표 · 채팅 · 리뷰 · 공사 일정 · 용어). 다른 화면으로 옮기지 않아요 */
  const [win, setWin] = useState<Win>(() => {
    const w = data.openWin;
    if (!w) return null;
    if (w === "schedule") return { kind: "schedule", view: scheduleViewOf(data.schedule, data.scheduleView, active) };
    return { kind: w };
  });
  /** 실측 요청 · 실측 취소 창(UC-VND-06) */
  const [cancel, setCancel] = useState<{ id: string; name: string; request: boolean } | null>(null);
  // 묶음 보내기(12/2 #286): 공정 카드 · 날짜 카드에서 고른 값을 모아 한 번에 보내요. 안 된 줄만 따로 알려요
  const [daySel, setDaySel] = useState<Record<string, { day: string; half: Half; time?: string | null } | null>>({});
  const [busyKey, setBusy] = useState<string | null>(null);
  // 하루에 몰기 제안(12/2 7A): 날짜를 낸 업체가 둘 넘으면 서버 계산(calc.slots.one_day)으로 하루를 물어요. 보내기는 사람이 눌러요
  const [oneDay, setOneDay] = useState<Schemas["OneDayOut"] | null>(null);
  const offeredKey = (visits?.visits ?? []).filter((v) => v.status === "offered").map((v) => v.id).sort().join(",");
  useEffect(() => {
    if (data.mock || offeredKey.split(",").length < 2) { setOneDay(null); return; }
    let live = true;
    call<Schemas["OneDayOut"]>("GET", `/projects/${pid}/visits/one-day`).then((x) => live && setOneDay(x.day ? x : null)).catch(() => live && setOneDay(null));
    return () => { live = false; };
  }, [pid, offeredKey, data.mock]);
  /** 지난 카드 중 펼친 것(12/2 10B: 지난 카드는 한 줄로 접어요) */
  const [openPast, setOpenPast] = useState<string[]>([]);
  const [refreshing, startRefresh] = useTransition();
  // 새 화면 값이 올 때까지 단추를 막아요(같은 요청을 두 번 보내 409가 나지 않게)
  const busy = busyKey ?? (refreshing ? "refresh" : null);
  const [err, setErr] = useState<string | null>(null);
  /** 재재 다음 할 일 안내(12/4 피드백 3 · 4)를 잠깐 숨김: 새로 물으면 숨기고, 무언가 처리하면 다시 보여요.
   *  안내 내용은 서버 상태로 정해서 새로고침해도 남아요 */
  const [nudgeOff, setNudgeOff] = useState(false);
  /** 보드에서 처리한 결과 한 줄(대화에 붙어요) */
  const [doneAll, setDoneAll] = useState<{ text: string; trade: Trade }[]>([]);
  const done = allOn ? [] : doneAll.filter((d) => d.trade === active).map((d) => d.text);
  /** 보드에서 처리한 결과 줄은 그 일을 한 공정 탭에만 보여요 */
  const setDone = (fn: (x: string[]) => string[]) => setDoneAll((all) => {
    const mine = all.filter((d) => d.trade === active).map((d) => d.text);
    const next = fn(mine);
    return [...all.filter((d) => d.trade !== active), ...next.map((text) => ({ text, trade: active }))];
  });
  // 재재와 나눈 말은 공정 탭마다 따로(탭을 바꿔도 남아요)
  /** to: 이 답으로 고른 보드 칸(폰에서 '플랜에서 보기' 링크) */
  /** past: 새로고침 전에 나눈 답 글(서버에 저장된 대화를 다시 읽은 것, #225) */
  /** said: 화면에서 바로 한 일 한 줄(정렬 바꿈처럼 재재를 부르지 않은 것) */
  type Ask = { q: string; out?: AiTurnOut; err?: string; to?: number; past?: string; at?: string; said?: string };
  const [asksBy, setAsksBy] = useState<Partial<Record<Tab, Ask[]>>>({});
  const asks = asksBy[chatKey] ?? [];
  const setAsks = (fn: (a: Ask[]) => Ask[]) => setAsksBy((m) => ({ ...m, [chatKey]: fn(m[chatKey] ?? []) }));
  const [chatIds, setChatIds] = useState<Partial<Record<Tab, string>>>({});
  const chatId = chatIds[chatKey] ?? null;
  const setChatId = (id: string) => {
    setChatIds((m) => ({ ...m, [chatKey]: id }));
    // 이 대화가 어느 탭(공정 · 전체) 것인지 이 기기에 적어 둬요(새로고침 뒤 같은 탭에 다시 보여요)
    try { window.localStorage.setItem(CHAT_TRADE_KEY(id), chatKey); } catch { /* 못 적으면 도배 탭으로 */ }
  };
  // 새로고침 · 다시 들어와도 재재와 나눈 대화가 남게, 이 공사의 저장된 대화를 읽어 공정 탭마다 가장 최근 것 하나를 이어요(#225).
  // 남의 공사 대화는 서버가 404라 오지 않아요.
  // 다 읽기 전에는 묻지 않아요(읽는 중에 물으면 chat_id 없이 새 대화가 생겨 이전 대화가 가려져요, #244 리뷰)
  // 목록을 못 읽으면 '저장된 대화 없음'과 다르게 다시 읽어요. 그동안 묻지 않아요(새 대화가 생기면 다음 새로고침에 이전 대화가 가려져요, #244 리뷰)
  const noRestore = !!data.mock || MOCK_V3B; // 모의 시나리오(고정 예시 · 실제 공사 ID 둘 다)는 저장된 대화를 읽지 않아요
  const [restored, setRestored] = useState(noRestore);
  const [restoreFail, setRestoreFail] = useState(false);
  const [restoreTry, setRestoreTry] = useState(0);
  const [lastTalk, setLastTalk] = useState<string | null>(null);
  // 예전에 이 공사 화면을 본 적이 있으면 '다시 오셨어요' 한 줄로 이어요(처음 한 번만 가입 인사 · 공사 순서 카드)
  const [seenBefore, setSeenBefore] = useState(false);
  // 개발 모드는 첫 실행을 두 번 돌려서, 먼저 적은 '봤음'을 다시 읽으면 첫 방문에도 '다시 오셨어요'가 나와요. 공사마다 한 번만 읽어요
  const seenRead = useRef<string | null>(null);
  useEffect(() => {
    if (seenRead.current === pid) return;
    seenRead.current = pid;
    try {
      setSeenBefore(window.localStorage.getItem(SEEN_KEY(pid)) === "1");
      window.localStorage.setItem(SEEN_KEY(pid), "1");
    } catch { /* 못 적으면 처음처럼 */ }
  }, [pid]);
  useEffect(() => {
    if (noRestore) return;
    let off = false;
    (async () => {
      let list: { chat_id: string; updated_at: string }[] | null = null;
      for (let i = 0; i < 3 && list == null && !off; i++) {
        if (i) await new Promise((r) => setTimeout(r, 1000 * i));
        try { list = await call<{ chat_id: string; updated_at: string }[]>("GET", `/ai/threads?project_id=${pid}`); } catch { /* 잠깐 뒤 다시 */ }
      }
      if (off) return;
      if (list == null) { setRestoreFail(true); return; }
      // 시간 줄은 마지막으로 나눈 대화 시각(다시 들어와도 새 대화처럼 보이지 않게)
      const lastAt = list.reduce<string | null>((m, c) => (m == null || c.updated_at > m ? c.updated_at : m), null);
      if (lastAt) setLastTalk(lastAt);
      const latest: Partial<Record<Tab, string>> = {};
      for (const c of [...list].sort((a, b) => b.updated_at.localeCompare(a.updated_at))) {
        // 공정 표시가 없으면 이 공사 첫 공정(목공만 하는 공사의 대화가 없는 도배 탭으로 숨지 않게, #249 리뷰). 전체 탭 대화는 전체로
        const first: Trade = tradeKeys[0] ?? "dobae";
        let t: Tab = first;
        try {
          const raw = window.localStorage.getItem(CHAT_TRADE_KEY(c.chat_id));
          t = raw === "all" && multi ? "all" : fitTrade(raw, tradeKeys, first);
        } catch { /* 기본 첫 공정 */ }
        if (!latest[t]) latest[t] = c.chat_id;
      }
      // 공정마다 따로 읽어요(한 공정이 실패해도 다른 공정 대화는 살아요)
      await Promise.all((Object.entries(latest) as [Tab, string][]).map(async ([t, id]) => {
        let past: Ask[] = [];
        try {
          const d = await call<{ chat_id: string; messages: { role: "user" | "assistant"; text: string; turn: number }[] }>("GET", `/ai/threads/${enc(id)}`);
          for (const m of [...d.messages].sort((a, b) => a.turn - b.turn)) {
            if (m.role === "user") past.push({ q: m.text });
            else if (past.length && past[past.length - 1].past == null) past[past.length - 1].past = m.text;
          }
        } catch { past = []; /* 글은 못 읽어도 같은 대화에 이어 물어요 */ }
        if (off) return;
        setAsksBy((m) => (m[t]?.length ? m : { ...m, [t]: past.map((x) => ({ ...x, past: x.past ?? "" })) }));
        setChatIds((m) => (m[t] ? m : { ...m, [t]: id }));
      }));
      if (!off) setRestored(true);
    })();
    return () => { off = true; };
  }, [pid, noRestore, restoreTry]);
  const [text, setText] = useState("");
  // 대화 맨 위 시간 줄: 지난 대화가 있으면 그 마지막 시각, 처음이면 화면을 연 시각. 서버 그림과 어긋나지 않게 브라우저에서 채워요
  const [openedAt, setOpenedAt] = useState("");
  useEffect(() => { setOpenedAt(clockNow()); }, []);
  const back = seenBefore || lastTalk != null;
  const timeLine = lastTalk ? `마지막 대화 · ${clockNow(new Date(lastTalk))}` : openedAt;
  const end = useRef<HTMLDivElement>(null);
  /** 새 질문을 보내면 대화 끝으로 내려요. 답이 한 화면보다 길면 질문이 맨 위에 오게 올려요(12/3: 빈 자리 · 카드에 가려지던 것) */
  const logRef = useRef<HTMLDivElement>(null);
  const lastQ = useRef<HTMLParagraphElement>(null);
  const turnStart = useRef(false);
  /** 대화 끝에 붙어 있는지(위로 올려 읽는 중이면 false) */
  const stickRef = useRef(true);
  // 보드 칸(?step) · 업체 창(?vendor)으로 넘어온 첫 화면은 대화 끝으로 내리지 않아요(폰에서 위에 펼친 플랜이 가려져요, #237 리뷰)
  const toPlanFirst = useRef(data.step != null || !!data.openVendor);
  // 새로 물은 질문만 세요. 다시 불러온 예전 대화(past)는 넘어온 플랜을 가리지 않아요(#244 리뷰: 복원 뒤 폰에서 대화 끝으로 내려가던 것)
  const fresh = asks.filter((a) => a.past == null).length;
  useEffect(() => {
    // 넘어온 뒤 묻거나 처리하기 전까지는 플랜이 보이게 두어요(개발 모드에서 두 번 돌아도 같아요)
    if (toPlanFirst.current && !fresh && !done.length) { window.scrollTo(0, 0); return; }
    toPlanFirst.current = false;
    if (turnStart.current && logRef.current) {
      turnStart.current = false;
      const log = logRef.current;
      stickRef.current = true;
      requestAnimationFrame(() => { log.scrollTop = log.scrollHeight; });
      return;
    }
    end.current?.scrollIntoView({ block: "end" });
  }, [asks.length, fresh, now, done.length]);
  // 답이 오면: 질문부터 끝까지가 한 화면보다 길면 질문을 맨 위에 두고 붙어 있기를 풀어요(읽는 자리가 밀리지 않게)
  const lastOut = asks[asks.length - 1]?.out;
  useEffect(() => {
    const log = logRef.current;
    const q = lastQ.current;
    if (!log || !q || !lastOut) return;
    requestAnimationFrame(() => {
      const top = q.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop;
      if (log.scrollHeight - top > log.clientHeight) {
        stickRef.current = false;
        log.scrollTo({ top: Math.max(0, top - 12), behavior: "smooth" });
      }
    });
  }, [lastOut]);
  // 대화로 정렬을 바꾸면 업체 카드 정렬 칸이 보이게 올려요
  const lastSaid = asks[asks.length - 1]?.said;
  useEffect(() => {
    const log = logRef.current;
    const bar = log?.querySelector<HTMLElement>('#jj-live [aria-label="정렬 · 필터"]');
    if (!log || !bar || !lastSaid) return;
    requestAnimationFrame(() => {
      stickRef.current = false;
      log.scrollTo({ top: Math.max(0, bar.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop - 12), behavior: "smooth" });
    });
  }, [lastSaid, asks.length]);
  // 대화 끝에 붙어 있기(12/3): 끝 근처(120px 안)에 있으면 카드가 늘거나 새 줄이 와도 끝까지 내려요.
  // 위로 올려 읽는 중이면 그대로 둬요. 이전 대화를 다 불러오면 한 번 끝으로 내려요
  useEffect(() => {
    const log = logRef.current;
    if (!log || !restored || toPlanFirst.current) return;
    stickRef.current = true;
    const bottom = () => { log.scrollTop = log.scrollHeight; };
    const onScroll = () => { stickRef.current = log.scrollHeight - log.scrollTop - log.clientHeight < 120; };
    const mo = new MutationObserver(() => { if (stickRef.current) requestAnimationFrame(bottom); });
    mo.observe(log, { childList: true, subtree: true });
    log.addEventListener("scroll", onScroll, { passive: true });
    requestAnimationFrame(bottom);
    return () => { mo.disconnect(); log.removeEventListener("scroll", onScroll); };
  }, [restored]);
  const nudgeRef = useRef<HTMLDivElement>(null);
  // 비교 칸에서 재재가 말한 업체가 보이게 옮겨요(업체 칸은 VendorRows가 옮겨요)
  useEffect(() => {
    if ((tab === 3 || tab === 4) && (hi.length || focus)) requestAnimationFrame(() => document.querySelector("#jj-board [data-hi]")?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  }, [tab, hi, focus]);
  // 주소로 넘어온 값(?step 보드 칸 · ?vendor 업체 창 · ?open 창 · ?view 공사 일정 화면 · ?open=standard)은 여기 한 곳에서만 적용해요(#237 리뷰).
  // 재재 화면에 있는 채로 이런 주소로 다시 오면 화면을 새로 만들지 않아 useState 처음 값이 안 바뀌어요. 그래서 값이 바뀔 때마다
  // ① 주소가 가리키는 칸 · 창만 열고(다른 창은 닫아요) ② 지금 단계(now) 자동 이동이 덮지 않게 맞춘 뒤 ③ 주소를 정리해요
  const lastNow = useRef(now);
  const came = data.step != null || data.openVendor || data.openWin || data.openStd;
  const cameKey = came ? JSON.stringify([data.step, data.openVendor, data.openWin, data.scheduleView, data.openStd, data.focusVisit]) : "";
  useEffect(() => {
    if (!cameKey) return;
    // 다른 공정 주소로 오면 공정 탭이 바뀌어 now도 같이 바뀌어요. 바로 뒤 now effect가 주소 칸을 지금 단계로 덮지 않게 맞춰 둬요
    lastNow.current = now;
    if (data.step != null) setTab(data.step);
    setVOpen(fitVendorOpen(data.openVendor, tradeKeys, active));
    setFocus(data.focusVisit ?? null);
    setWin(data.openWin ? (data.openWin === "schedule" ? { kind: "schedule", view: scheduleViewOf(data.schedule, data.scheduleView, active) } : { kind: data.openWin }) : null);
    setStdOpen(data.openStd && !!std);
    if (data.step != null || data.openVendor) {
      requestAnimationFrame(() => document.getElementById("jj-live")?.scrollIntoView({ block: "start" }));
    }
    // 한 번만 써요(새로고침 · 뒤로 가기에 다시 열리지 않게). 넘어온 값만 지우고 공정 · 다른 값은 남겨요
    router.replace(withQuery(`/projects/${pid}/assistant`, window.location.search, { ...Object.fromEntries(CAME_KEYS.map((k) => [k, null])), trade: multi ? (allOn && data.step == null && !data.openVendor ? "all" : active) : null }), { scroll: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 넘어온 값(cameKey)이 바뀔 때만
  }, [cameKey]);
  // 단계가 넘어가면 보드도 지금 단계로 옮겨요. 지금 칸 값이 실제로 바뀔 때만(개발 모드 StrictMode는 effect를 두 번 돌려요).
  // 단추가 공정 탭을 바꾸며 칸을 골랐으면(pinTab) 그 칸을 지켜요. 공정이 바뀌어 now가 달라져도 덮지 않아요(#237 리뷰)
  const pinTab = useRef<number | null>(null);
  useEffect(() => {
    const to = followNow(lastNow.current, now, pinTab.current);
    lastNow.current = now;
    pinTab.current = null;
    if (to != null) setTab(to);
  }, [now, active]);

  /** 대화 맨 아래 카드(12/3: 고르기 · 요청 · 확정은 대화에서)를 그 단계로 바꾸고 그 자리로 옮겨요.
   *  trade를 주면 공정도 바꿔요(공정이 바뀌어도 고른 칸을 지켜요) */
  function toBoard(step: number, trade?: Trade) {
    if (multi && (allOn || (trade && trade !== active))) { pinTab.current = step; pickTrade(trade ?? active); }
    setTab(step);
    setOpen(false);
    // 대화 끝 붙어 있기를 풀어요(안 풀면 카드로 옮기자마자 끝으로 다시 내려가요)
    stickRef.current = false;
    requestAnimationFrame(() => document.getElementById("jj-live")?.scrollIntoView({ block: "start", behavior: "smooth" }));
  }

  const vendorsOf = (t: Trade) => (t === "dobae" ? vendors : t === "floor" ? floorVendors : t === "tile" ? tileVendors : mokVendors);
  /** 그 공정의 실측 견적서 비교(#206). 없는 공정이면 null */
  const compareOf = (t: Trade) => (t === "dobae" ? compare : t === "floor" ? data.floorCompare : t === "tile" ? data.tileCompare : data.mokCompare) ?? null;
  const listOf = (t: Trade) => { const x = vendorsOf(t); return [...(x?.local ?? []), ...(x?.nearby ?? [])]; };
  /** 담기 · 빼기를 열지(#220 리뷰): 업체 목록은 재재가 말하면 확정 뒤에도 보여서, 단추는 그 공정 확정 · 실측 상태로 따로 막아요 */
  const pickOf = (t: Trade): PickState => {
    const x = vendorsOf(t);
    return pickStateOf(t, (schedule?.trades ?? []).map((d) => d.deal.trade), visits?.visits ?? [],
      x?.shortlist?.left ?? MAX_PICK - listOf(t).filter((v) => v.shortlisted).length);
  };
  // 12/2 시안 10: 대화의 업체 카드는 이름 · ★ · 체크 · 가견적 · 자세히만(가견적 낮은 순 3곳, 담은 곳 먼저). 담기 · 빼기도 여기서
  const chatVendors = (t: Trade): ReactNode => {
    const list = listOf(t).filter((v) => v.state === "ok" || v.shortlisted);
    const top = [...list.filter((v) => v.shortlisted), ...viewCards(list.filter((v) => !v.shortlisted), "estimate", []).cards].slice(0, 3);
    if (!top.length) return null;
    const pk = pickOf(t);
    return (
      <div className={s.cv} role="list" aria-label={`${TRADE_WORD[t]} 업체`}>
        {top.map((v) => {
          const ck = tradeChecks(t, v);
          return (
            <div key={v.vendor_id} role="listitem" className={v.shortlisted ? `${s.cvc} ${s.cvcOn}` : s.cvc}>
              <b className={s.cvn}>{v.name}</b>
              <span className={s.note}>{v.rating ? <><span className={s.star}>★</span> {v.rating} · </> : ""}리뷰 {v.review_count}</span>
              <CheckLine ck={ck} />
              <span className={s.cvp}>{v.estimate_total != null ? <b className="mj-num">{won(v.estimate_total)}</b> : <b>{stuckWhy(v.state, t) ?? "실측 뒤 금액"}</b>}
                <button type="button" className={s.cvi} onClick={() => openVendor(v.vendor_id, t)} aria-label={`${v.name} 자세히`}>자세히 ›</button></span>
              <PickButton v={v} trade={t} pick={pk} pid={pid} busy={busy} act={act} />
            </div>
          );
        })}
      </div>
    );
  };
  // 첫 진입 추천 질문(멘토 12/1 #5): 지금 단계에 맞는 질문 3개. 누르면 재재에게 물어요(답은 재재가 만들어요)
  const stepsNow = tradeKeys.map((t) => stepOf(data, t));
  const suggest = [
    stepsNow.some((x) => x === 4) ? "실측 견적서가 시장견적서와 왜 달라요?" : null,
    stepsNow.some((x) => x === 3) ? "실측 날에는 뭘 준비해요?" : null,
    stepsNow.some((x) => x >= 5 && x < 8) ? "공사 전에 관리사무소에 뭘 알려야 해요?" : null,
    "시장견적서 금액은 어떻게 나왔어요?",
  // 이미 물은 질문은 빼요(12/4: 새로고침 뒤 같은 칩을 또 눌러 같은 답이 쌓이던 것)
  ].filter((x): x is string => !!x && !asks.some((a) => a.q === x)).slice(0, 3);
  const sideCard = vSide && vSide.at === `${tabKey}/${tab}` ? listOf(vSide.trade).find((v) => v.vendor_id === vSide.vendorId) ?? null : null;
  /** AI 답 → 보드(#197, boardLink.ts): 업체 이름이면 그 업체 강조, 아니면 물은 말로 일정 · 업체 칸.
   *  apply가 false면 칸만 골라요(답을 기다리는 사이 다른 공정 탭으로 바꿨으면 그 탭 보드를 건드리지 않아요, #234 리뷰) */
  function linkBoard(q: string, out: AiTurnOut, apply = true): number | undefined {
    // 견적서를 낸 업체는 업체 목록에 없을 수도 있어 비교 줄 이름도 같이 봐요
    // 공정마다 업체 상태: 견적서를 보냄(비교 칸) · 실측 진행 중(실측 칸). 목공 · 마루 · 타일도 도배와 같아요(#249 리뷰)
    const rowsOf = (t: Trade) => compareOf(t)?.vendors ?? [];
    const stageOf = (t: Trade) => {
      const got = new Set(rowsOf(t).filter((r) => r.latest && r.status === "quoted" && r.vendor_id).map((r) => r.vendor_id!));
      const going = new Set((visits?.visits ?? []).filter((v) => v.trade === t && !CLOSED.includes(v.status)).flatMap((v) => (v.vendor_id ? [v.vendor_id] : [])));
      return { got, at: (id: string) => (got.has(id) ? "quoted" as const : going.has(id) ? "visit" as const : undefined) };
    };
    const trades = ["dobae", "mokgong", "floor", "tile"] as Trade[];
    const by = Object.fromEntries(trades.map((t) => [t, stageOf(t)])) as Record<Trade, ReturnType<typeof stageOf>>;
    const sent = trades.flatMap((t) => rowsOf(t).flatMap((r) => (r.vendor_id ? [{ vendor_id: r.vendor_id, name: r.vendor_name, trade: t, stage: by[t].at(r.vendor_id) }] : [])));
    const names = [...trades.flatMap((t) => listOf(t).map((v) => ({ vendor_id: v.vendor_id, name: v.name, trade: t, stage: by[t].at(v.vendor_id) }))), ...sent];
    // 공정 탭이면 그 탭 공정 업체만 맞춰 봐요(다른 공정 업체 이름으로 보드가 탭과 다른 공정이 되지 않게)
    // 칸 판단은 고른 공정 탭의 상태로(목공 · 마루 · 타일 탭이면 그 공정 견적서 · 확정 · 실측만, #234 리뷰)
    const st = boardStateFor(isOther, { quoted: by.dobae.got.size > 0, deal: !!deal, chosen: vs.length > 0 },
      { quoted: by[oTrade].got.size > 0, deal: !!schedule?.trades.some((d) => d.deal.trade === oTrade), chosen: mvs.length > 0 });
    const to = clampTarget(boardTarget(q, out.answer, tabVendors(names, multi, active), st), st.maxTab);
    if (!to) return undefined;
    if (!apply) return to.tab;
    setTab(to.tab);
    setHi(to.hi);
    if (to.hi.length) setQuery("");
    if (to.trade && (to.trade === "dobae" || vendorsOf(to.trade))) setTrade(to.trade);
    return to.tab;
  }

  /** AI 답 버튼(시장견적서 · 공정표 · 업체 · 실측 · 견적서)을 이 화면 창 · 보드로 열어요. '?동작'은 열 수 있는지만 물어요 */
  function onAiAction(a: string): boolean {
    const dry = a.startsWith("?");
    const k = dry ? a.slice(1) : a;
    const run: Record<string, () => void> = {
      standard: () => (std ? setStdOpen(true) : toBoard(1)),
      plan: () => setWin({ kind: "plan" }),
      vendors: () => toBoard(2),
      visits_new: () => toBoard(3), visits: () => toBoard(3), calendar: () => toBoard(3),
      quotes: () => toBoard(4),
    };
    if (!run[k]) return false;
    if (!dry) run[k]();
    return true;
  }

  /** said: 처리 결과 한 줄. 서버 결과를 보고 정해야 하면 함수로 줘요(null이면 안 붙여요, 예: 실측 요청 일부 실패) */
  // 돌려주는 값: 요청이 실제로 됐는지(#321 재리뷰 2). 막혔거나(다른 요청 중) 실패하면 false라서, 부른 쪽이 다음 화면으로 넘어가지 않아요
  async function act(key: string, fn: () => Promise<unknown>, said?: string | ((out: unknown) => string | null)): Promise<boolean> {
    if (busy) return false;
    setBusy(key);
    setErr(null);
    try {
      const out = await fn();
      const line = typeof said === "function" ? said(out) : said;
      if (line) setDone((x) => [...x, line]);
      setNudgeOff(false);
      startRefresh(() => router.refresh());
      return true; // #321 재리뷰 2
    } catch (e) {
      setErr(errorText(e));
      // 요청 중간에 끊겨도 이미 저장된 것이 있을 수 있어서, 화면을 서버 상태로 다시 불러와요(#321 리뷰 2)
      startRefresh(() => router.refresh());
      return false; // #321 재리뷰 2
    } finally { setBusy(null); }
  }

  const asking = asks.length > 0 && !asks[asks.length - 1].out && !asks[asks.length - 1].err && asks[asks.length - 1].said == null && asks[asks.length - 1].past == null;
  async function ask(q: string, button: AiButton | null = null, fromInput = false) {
    const t = q.trim().slice(0, 1000);
    if (!t || asking || !restored) return; // 답을 기다리는 동안 · 이전 대화를 읽는 동안 새 질문을 막아요(답이 엇갈리지 않게 · 대화 하나로)
    setNudgeOff(true);
    if (fromInput) setText(""); // 입력칸에서 보낼 때만 비워요(질문 버튼은 글이 같아도 쓰던 글을 남겨요)
    // 정렬 부탁('평점 높은 업체로')은 재재를 부르지 않고 업체 카드 정렬만 바꿔요. 담기는 고객이 눌러요
    const sk = button ? null : sortAsk(t);
    if (sk && listOf(trade).length && !schedule?.trades.some((d) => d.deal.trade === trade)) {
      setSortBy((m) => ({ ...m, [trade]: sk }));
      setTab(2);
      setQuery("");
      setHi([]);
      const label = SORTS.find(([k]) => k === sk)?.[1] ?? "";
      setAsks((a) => [...a, { q: t, at: clockNow(), said: `${TRADE_WORD[trade]} 업체를 ${label}으로 바꿨어요. 마음에 드는 곳은 카드의 '실측 요청'을 눌러 주세요.` }]);
      turnStart.current = true;
      return;
    }
    setAsks((a) => [...a, { q: t, at: clockNow() }]);
    turnStart.current = true;
    const from = chatKey; // 물은 탭(답이 올 때 지금 탭과 견줘요). 전체 탭 답은 보드를 바꾸지 않아요
    try {
      const out = await askAi({ client_key: newClientKey(), text: t, chat_id: chatId, context: { screen: now <= 2 ? "vendors" : now <= 4 ? "quotes" : "plan", project_id: p.id, ids: [] }, button }); // 선택지의 길(route) · 칸 정보를 그대로 넘겨요
      if (out.chat_id) setChatId(out.chat_id);
      const to = linkBoard(t, out, activeRef.current === from && from !== "all");
      setAsks((a) => a.map((x, i) => (i === a.length - 1 ? { ...x, out, to } : x)));
    } catch (e) {
      setAsks((a) => a.map((x, i) => (i === a.length - 1 ? { ...x, err: errorText(e) } : x)));
    }
  }

  const deal = schedule?.trades.find((t) => t.deal.trade === "dobae") ?? null;
  const all = (visits?.visits ?? []).filter((v) => v.trade === "dobae");
  // 닫힌 요청(거절 · 기한 지남 · 취소 · 안 옴 · 다시 고름)은 진행 중이 아니에요
  const vs = all.filter((v) => !CLOSED.includes(v.status));
  // 목공 · 마루 · 타일 실측(팀 피드백 5): 그 공정을 고른 공사만
  const otherVendors = vendorsOf(oTrade);
  const otherDraft = isFloor ? floorDraft : isTile ? tileDraft : mokDraft;
  const mvs = otherVendors ? (visits?.visits ?? []).filter((v) => v.trade === oTrade && !CLOSED.includes(v.status)) : [];
  // 대화 카드 · 보드는 고른 공정 탭 것만(목공만 하는 공사도 목공 탭이에요)
  const both = isOther ? mvs : isDobae ? vs : [];
  const showDobae = isDobae;
  const showMok = isOther;
  // 그 공정의 실측 견적서 비교 · 확정(#206: 목공 · 마루 · 타일도 도배와 같은 비교 · 확정 · 날짜 칸)
  const cmp = isOther ? compareOf(oTrade) : compare;
  const myDeal = schedule?.trades.find((t) => t.deal.trade === active) ?? null;
  const plan = `내 ${TRADE_WORD[active]} 플랜`;
  // 공정별 시장견적서 금액(시장 단가 견적의 그 공정 합계). 없으면 전체 금액
  // 시장견적서 금액은 한 출처로(공정별 금액 · 전체 금액 · 창이 같은 기준, #234 리뷰)
  const stdSrc = std ? stdSource(std) : null;
  // 공정이 둘 이상이면 서버 개요 금액의 공정별 시장견적서(standard_basis 한 출처). 시장 단가 줄이 없는 공정(데코타일)이 섞여도 비교 · 서류와 같은 값
  const ovStd = ov.money.by_trade.find((m) => m.trade === active)?.standard ?? null;
  const tradeStd = multi ? ovStd ?? stdSrc?.per?.[active] ?? null : null;
  // 담은 업체는 상태와 상관없이 담은 곳으로 세고, 그중 지금 요청할 수 없는 곳(stuck)은 따로 알려요(#291 리뷰: 탭 숫자 · 업체 칸과 대화가 같게)
  const mokPick = pickedOf(listOf(oTrade));
  const visitRowsOf = (t: Trade) => (visits?.visits ?? []).filter((v) => v.trade === t);
  const openVisits = (t: Trade) => visitRowsOf(t).filter((v) => !CLOSED.includes(v.status));
  const visitSummaryOf = (t: Trade) => visitSummary(openVisits(t)) ?? closedVisitSummary(visitRowsOf(t));
  const closedOf = (t: Trade) => closedVisitLines(visitRowsOf(t));
  const visitTaskOf = (t: Trade): readonly [string, string] => {
    const summary = visitSummaryOf(t);
    return summary ? [openVisits(t).length ? NOW_TASK[3][0] : summary.title, summary.detail] : NOW_TASK[3];
  };
  const visitTodo = (code: string, t: Trade) => code === "visit_requested" || code === "quotes_partial" ? visitSummaryOf(t)?.detail : undefined;
  const ready = listOf("dobae").filter((v) => v.state === "ok");
  const pick = pickedOf(listOf("dobae"));
  // 실측 칸은 요청서 초안 업체 중 지금 요청할 수 있는 곳만 세요(못 하는 곳은 보내도 실패해요)
  const dSend = sendable(draft?.vendors, pick.stuck);
  // 실측 날짜 한 번에 맞추기(12/1 시안 d126): 공정 둘 이상에 아직 요청 안 한 담은 업체가 있으면 한 표로 모아요
  const draftOf = (t: Trade) => (t === "dobae" ? draft : t === "floor" ? floorDraft : t === "tile" ? tileDraft : mokDraft) ?? null;
  const visitGroups = tradeKeys.flatMap((t) => {
    const d = draftOf(t);
    if (!d?.vendors.length || schedule?.trades.some((x) => x.deal.trade === t)) return [];
    return [{ trade: t as "dobae" | "mokgong" | "floor" | "tile", word: TRADE_WORD[t], draft: d, stuck: pickedOf(listOf(t)).stuck }];
  });
  const oneTable = visitGroups.length > 1;
  const oSend = sendable(otherDraft?.vendors, mokPick.stuck);
  // 12/6: 날짜를 아직 안 보낸 '실측 요청'이 있으면 새로고침해도 업체 칸 대신 날짜 고르기 칸으로 열어요(화면을 연 처음 한 번만)
  const sendNow = (isDobae ? dSend : isOther ? oSend : []).length;
  const sendOpened = useRef(false);
  useEffect(() => {
    if (sendOpened.current) return;
    sendOpened.current = true;
    if (data.step == null && now === 2 && sendNow > 0) setTab(3);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 화면을 연 처음 값만 봐요
  }, []);
  // 재재가 말한 업체(hi)를 앞으로
  const quoted = (cmp?.vendors ?? []).filter((r) => r.latest && r.status === "quoted")
    .sort((a, b) => Number(!!b.vendor_id && hi.includes(b.vendor_id)) - Number(!!a.vendor_id && hi.includes(a.vendor_id)));
  const extras = myDeal ? myDeal.extras.items.filter((i) => (i.answer === "pending" || i.answer === "asked") && !i.superseded) : [];
  // 시장견적서 금액은 창 · 비교 칸과 같은 값 하나(업체 견적서 시장 단가, #207 · 부분 공사는 고른 공간 몫). 시장 단가가 오지 않을 때만 기존 시장견적서
  // 전체 시장견적서 금액(stdSource가 고른 한 출처의 합계)
  const stdTotal = multi && ov.money.standard_total != null ? ov.money.standard_total : stdSrc ? stdSrc.total : cmp?.standard_total ?? null; // 그 공정 비교의 시장견적서(#249 리뷰)
  const toPick = both.filter((v) => v.status === "offered" || v.status === "proposed");
  const offered = toPick.filter((v) => v.status === "offered");
  const dayItems = toPick.flatMap((v) => (v.status === "offered" && daySel[v.id] ? [{ visit_id: v.id, day: daySel[v.id]!.day, half: daySel[v.id]!.half }] : []));
  // 업체 답 · 실측 · 견적서를 기다리기만 하는 때(고를 것 · 볼 견적서 · 확정이 없을 때): 기다리는 동안 할 거리를 보여요(팀 피드백 4)
  // 그 탭 공정의 확정 · 견적서만 봐요(#234 리뷰: 도배 견적서 · 확정으로 목공 기다림 카드가 사라지지 않게)
  const waiting = isWaiting(both, { deal: !!myDeal, quoted: quoted.length, toPick: toPick.length });
  const go = (step: number, label = "카드에서 하기") => (
    <button type="button" className={s.boardLink} onClick={() => toBoard(step)}>{label}</button>
  );

  /** 업체가 바꾸자고 한 공사 날짜 수락 · 거절(12/2 8A). 거절은 다른 날짜 요청 창으로 가요 */
  function dateChange(t: Trade): ReactNode {
    const dl = schedule?.trades.find((x) => x.deal.trade === t);
    const x = dl && dl.dates_state === "change_proposed" ? dl.proposal : null;
    if (!dl || !x || !schedule) return null;
    return (
      <div className={s.row}>
        <Button size="sm" busy={busy === `acc${t}`} onClick={() => act(`acc${t}`, () => call("POST", `/projects/${pid}/deals/${enc(dl.deal.id)}/dates/${enc(x.id)}/accept`, { seen_version: schedule.final_version }), `${TRADE_WORD[t]} 새 공사 날짜를 수락했어요`)}>새 날짜로 수락</Button>
        <Button size="sm" variant="secondary" onClick={() => { if (multi && t !== active) pickTrade(t); setWin({ kind: "schedule", view: "dates" }); }}>거절하고 다른 날짜 요청</Button>
      </div>
    );
  }

  // ── 왼쪽 대화: 알림 글 + 오른쪽 링크만(입력 칸 · 고르기 칸 · 확정 단추 없음) ──
  /** keep: 공사 순서 · 업체 카드처럼 그림 카드가 든 말은 접지 않아요 */
  const cards: { key: string; alert?: boolean; keep?: boolean; node: ReactNode }[] = [];
  cards.push({ key: "home", node: (
    <>
      {tradeStd != null
        ? <><p>집 정보와 시장견적서는 끝났어요. <b>{TRADE_WORD[active]}</b> 시장견적서 <b className="mj-num">{won(tradeStd)}</b>(업체 견적이 아니에요).</p><p className={s.why}>전체 시장견적서 <b className="mj-num">{stdTotal != null ? won(stdTotal) : "—"}</b>은 공종별 금액을 합친 금액이에요(부가세 포함).</p></>
        : <p>집 정보와 시장견적서는 끝났어요. 시장견적서 <b className="mj-num">{stdTotal != null ? won(stdTotal) : "—"}</b>(부가세 포함, 업체 견적이 아니에요).</p>}
      {std ? <button type="button" className={s.boardLink} onClick={() => setStdOpen(true)}>시장견적서 보기</button> : <Link href={withTrade(`/projects/${pid}/standard`, multi ? active : null)}>시장견적서 보기</Link>}
    </>
  ) });
  // 지금 할 일은 그 공정 것만(다른 공정 할 일은 그 탭에서)
  const myTodo = multi ? ov.trades.find((t) => t.trade === active)?.todo : ov.todo;
  if (myTodo?.text) cards.push({ key: "todo", alert: true, node: <p><b>{visitTodo(myTodo.code, active) ?? myTodo.text}</b></p> });
  // 공사 순서는 목공 → 도배(→ 마루)예요. 앞 공정이 뒤처져 있으면 뒤 공정 탭에서 먼저 알려요(막지는 않아요)
  const mokStep = multi ? stepOf(data, "mokgong") : 8;
  if (multi && isDobae && mokStep < 6 && now > mokStep) {
    cards.push({ key: "order", alert: true, node: (
      <>
        <p><b>공사 순서는 목공 → 도배예요.</b> 목공이 아직 <b>{PLAN_STEPS[Math.min(mokStep, 7)]}</b> 단계라 도배보다 뒤에 있어요. 목공(몰딩 · 걸레받이 · 문)을 도배 뒤에 하면 새 벽지가 상할 수 있어요.</p>
        <button type="button" className={s.boardLink} onClick={() => pickTrade("mokgong")}>목공 먼저 진행하기</button>
      </>
    ) });
  }
  // 업체가 안 옴 · 답 없음 · 못 받음(12/2 6B): 서버 흐름 글 그대로 먼저 말하고 업체 칸으로
  const lostLine = ov.flow.find((l) => l.kind === "visit_lost" && l.trade === active);
  const closed = !myDeal ? closedOf(active) : [];
  if (closed.length) {
    cards.push({ key: "closed", alert: true, node: <>{closed.map((line) => <p key={line}>{line}.</p>)}{!both.length ? <p>다른 업체에 다시 실측을 요청해 주세요.</p> : null}{!both.length ? go(2, "다른 업체 고르기") : null}</> });
  } else if (lostLine) cards.push({ key: "lost", alert: true, node: <><p>{lostLine.text}</p>{go(2, "다른 업체 고르기")}</> });
  if (showDobae && !vs.length && !deal) {
    cards.push({ key: "vendors", keep: true, node: (
      <>
        <p>{ready.length ? <>이 조건으로 가견적을 낸 업체가 <b>{ready.length}곳</b> 있어요.</> : "이 지역에 가견적을 낸 업체가 아직 없어요."} <b>가견적</b>은 업체가 확인한 단가로 믿집이 계산한 <b>실측 전 금액</b>이에요.</p>
        {/* 다음에 누를 단추를 말해요(정석 피드백 9) */}
        {pick.ok.length ? <p>{`${pick.ok.length}곳을 골랐어요. ${plan} 실측 칸에서 날짜를 골라 바로 요청해요.`}</p>
          : !pick.all.length ? <p>{plan}에서 마음에 드는 곳의 <b>실측 요청</b> 단추를 누르면 돼요.</p> : null}
        {pick.stuck.length ? <p>{stuckSaid(pick.stuck, "dobae", !pick.ok.length)}</p> : null}
        {pick.ok.length ? go(3, "실측 날짜 고르기") : <>{chatVendors("dobae")}{go(2, "업체 더 보기")}</>}
      </>
    ) });
  }
  if (isOther && !mokPick.all.length && !mvs.length) {
    cards.push({ key: "mok-pick", keep: true, node: <><p>{TRADE_WORD[oTrade]} 업체를 골라 주세요. <b>실측 요청</b>을 누르면 실측 날짜를 고를 수 있어요.</p>{chatVendors(oTrade)}{go(2, "업체 더 보기")}</> });
  }
  if (showMok && mokPick.all.length && !mvs.length) {
    cards.push({ key: "mok", node: (
      <>
        {mokPick.ok.length ? <p>{TRADE_WORD[oTrade]} <b>{mokPick.ok.length}곳</b>을 골랐어요. 실측 칸에서 {TRADE_WORD[oTrade]} 날짜도 골라 바로 요청해요.</p> : null}
        {mokPick.stuck.length ? <p>{stuckSaid(mokPick.stuck, oTrade, !mokPick.ok.length)}</p> : null}
        {mokPick.ok.length ? go(3, `${TRADE_WORD[oTrade]} 실측 날짜 고르기`) : go(2)}
      </>
    ) });
  }
  for (const v of both) {
    if (v.status === "requested") cards.push({ key: v.id, node: <p><b>{v.vendor_name}</b>에 실측 날짜를 물어봤어요. 업체가 되는 기간을 보내면 먼저 알려 드릴게요. 궁금한 건 <button type="button" className={s.inlineLink} onClick={() => setWin({ kind: "chat", vendorName: v.vendor_name, visitId: v.id })}>업체 채팅</button>으로 물어보세요.</p> });
    else if (v.status === "offered" || v.status === "proposed") cards.push({ key: v.id, alert: true, node: <><p><b>{iga(v.vendor_name)} {v.status === "proposed" ? "다른 실측 날을 제안했어요." : "실측 되는 날을 보냈어요."}</b> 내 {TRADE_WORD[v.trade as Trade] ?? "도배"} 플랜에서 실측 날짜를 골라 주세요.</p>{go(3, "실측 날짜 고르기")}</> });
    else if (v.status === "picked") cards.push({ key: v.id, node: <><p><b>{v.vendor_name}</b>에 고른 날을 보냈어요. 업체가 수락하면 실측이 확정돼요.</p><p className={s.why}>주차 · 엘리베이터 사정으로 업체가 다른 날을 제안하면 먼저 알려 드릴게요. 그 사이 <button type="button" className={s.inlineLink} onClick={() => setWin({ kind: "chat", vendorName: v.vendor_name, visitId: v.id })}>업체 채팅</button>으로 주고받을 수 있어요.</p></> });
    else if (v.status === "booked") cards.push({ key: v.id, node: <>{v.trade === "mokgong"
      ? <><p><b>{v.vendor_name}</b> 실측이 잡혔어요. 실측 때 업체가 몰딩 · 걸레받이 · 문 치수와 상태를 재고 견적서를 보내요.</p><p className={s.why}>실측 전날: 문과 벽 아래가 보이게 짐을 떼어 두고, 철거 · 폐기물이 견적에 들어가는지 물어보세요.</p></>
      : v.trade === "tile"
      ? <><p><b>{v.vendor_name}</b> 실측이 잡혔어요. 실측 때 업체가 타일 붙일 곳의 크기와 바탕 상태를 보고 견적서를 보내요.</p><p className={s.why}>실측 전날: 현관 · 베란다 바닥과 주방 벽이 보이게 짐을 옮겨 두고, 기존 타일 철거 · 폐기물이 견적에 들어가는지 물어보세요.</p></>
      : v.trade === "floor"
      ? <><p><b>{v.vendor_name}</b> 실측이 잡혔어요. 실측 때 업체가 마루 깔 면적과 기존 바닥 상태를 보고 견적서를 보내요.</p><p className={s.why}>실측 전날: 바닥이 보이게 짐을 한쪽으로 옮겨 두고, 기존 바닥 철거 · 폐기물이 견적에 들어가는지 물어보세요.</p></>
      : <><p><b>{v.vendor_name}</b> 실측이 잡혔어요. 실측 때 업체가 벽 크기와 상태를 재고 견적서를 보내요.</p><p className={s.why}>실측 전날: 가구 앞 벽이 보이게 비워 두고, 벽지 철거 · 폐기물이 견적에 들어가는지 물어보세요.</p></>}</> });
    else if (v.status === "visited") cards.push({ key: v.id, node: <p><b>{v.vendor_name}</b> 실측을 마쳤어요. 실측 견적서를 기다리고 있어요.</p> });
  }
  const oneDayCard = oneDay?.day ? { key: "one-day", alert: true, node: (
    <>
      <p><b>{dateShort(oneDay.day)}</b>에 {oneDay.picks.map((x) => `${multi ? `${TRADE_WORD[x.trade as Trade] ?? ""} ` : ""}${x.vendor_name}`).join(" · ")}을 몰면 실측을 하루에 끝내요. 사는 집이면 그날 하루만 비우면 돼요.</p>
      {oneDay.left.length ? <p className={s.why}>그날 함께 못 오는 곳: {oneDay.left.join(" · ")}. 그날은 더 받을 수 없어요. 따로 골라 주세요.</p> : null}
      <div className={s.row}>
        <Button size="sm" busy={busy === "one-day"} onClick={() => act("one-day", () => send<Schemas["PickBatchOut"]>("POST", `/projects/${pid}/visits/pick-batch`, { items: oneDay.picks.map((x) => ({ visit_id: x.visit_id, day: oneDay.day!, half: x.half })) }), (out) => batchSaid((out as Schemas["PickBatchOut"]).rows.map((r) => ({ name: oneDay.picks.find((x) => x.visit_id === r.visit_id)?.vendor_name ?? "업체", n: r.result ? 1 : 0, error: r.error?.message })), "실측 날짜"))}>이대로 한 번에 보내기</Button>
        <button type="button" className={s.boardLink} onClick={() => toBoard(3)}>따로 고를래요</button>
      </div>
    </>
  ) } : null;
  if (oneDayCard) cards.push(oneDayCard);
  if (waiting) {
    cards.push({ key: "wait", node: (
      <>
        <div className={s.wait} role="status"><span className={s.waitBar} aria-hidden="true" /><span>{visitSummary(both)?.title}</span></div>
        <p>기다리는 동안 미리 해 두면 좋은 것들이에요. 다른 업체도 둘러보고 실측을 더 요청할 수 있어요(공정마다 3곳까지).</p>
        <div className={s.row}>
          <button type="button" className={s.boardLink} onClick={() => toBoard(2)}>다른 업체 둘러보기</button>
          <button type="button" className={s.boardLink} onClick={() => setWin({ kind: "term", name: isMok ? "천장 몰딩" : isFloor ? FLOOR_TERM : isTile ? "가견적" : "실크 벽지" })}>{isMok ? "몰딩 알아보기" : isFloor ? "마루 알아보기" : isTile ? "가견적 알아보기" : "벽지 자재 알아보기"}</button>
          {std ? <button type="button" className={s.boardLink} onClick={() => setStdOpen(true)}>시장견적서 보기</button> : null}
        </div>
      </>
    ) });
  }
  if (quoted.length && !myDeal) {
    cards.push({ key: "compare", alert: true, node: <><p><b>{TRADE_WORD[active]} 견적서가 {quoted.length}곳에서 왔어요.</b> {plan}에서 확인하면 실측 완료예요. 시장견적서와 비교해 보고 확정해요.</p><div className={s.row}>{go(4)}<button type="button" className={s.boardLink} onClick={() => void ask("실측 견적서가 시장견적서와 왜 달라요?")}>시장견적서와 왜 다른지 묻기</button></div></> });
  }
  if (myDeal) {
    const deal = myDeal;
    const d = deal.deal;
    cards.push({ key: "deal", node: <p><b>{euro(d.vendor_name)}</b> 확정했어요(업체 확정). 이제 공사 날짜를 정해요. 확정 금액 <b className="mj-num">{won(d.quote.total)}</b>.</p> });
    if (deal.dates_state === "waiting") cards.push({ key: "dates-wait", node: <p>{iga(d.vendor_name)} 공사 날짜를 올리면 알려 드릴게요.</p> });
    if ((deal.dates_state === "proposed" || deal.dates_state === "change_proposed") && deal.proposal) {
      const x = deal.proposal;
      // 12/2 8A: 수락한 날짜를 바꾸자고 하면 전 날짜 → 새 날짜 · 점검(서버 흐름 글)과 수락 · 거절을 대화에서 바로
      const line = ov.flow.find((l) => l.kind === "dates_proposed" && l.trade === active);
      cards.push({ key: "dates", alert: true, node: deal.dates_state === "change_proposed"
        ? <><p>{line?.text ?? `${iga(d.vendor_name)} 공사 날짜를 바꾸자고 해요 · ${dateShort(x.start)} ~ ${dateShort(x.end)}`}</p>{dateChange(active)}</>
        : <><p><b>{iga(d.vendor_name)} 공사 날짜를 올렸어요.</b> {dateShort(x.start)} ~ {dateShort(x.end)} · {x.workdays}일 · {x.crew}명. {plan}에서 수락하거나 다른 날짜를 요청해요.</p>{go(5)}</> });
    }
    if (deal.dates_state === "scheduled" && d.status === "scheduled") {
      const before = d.start_date && d.start_date > today;
      cards.push({ key: "work", node: before
        ? <><p>공사는 <b>{d.start_date ? dateShort(d.start_date) : ""}</b>에 시작해요. 공사 전에 할 일은 {plan}에서 체크해요. 체크한 건 업체도 봐요.</p>{go(5)}</>
        : <p>공사 중이에요. 궁금한 건 아래에 물어보거나 업체 채팅으로 물어보세요.</p> });
    }
    const last = d.progress?.[0];
    if (last) {
      cards.push({ key: `pg${last.id}`, node: (
        <>
          <p><b>{iga(d.vendor_name)} {dateShort(last.day)}에 진행 사진을 올렸어요.</b>{last.note ? ` "${last.note}"` : ""}</p>
          <ul className={s.pics} aria-label="공사 진행 사진">
            {last.photos.map((fid, i) => <li key={fid}><img src={donePhotoHref(p.id, d.id, fid)} alt={`진행 사진 ${i + 1}`} loading="lazy" /></li>)}
          </ul>
          {d.progress.slice(1, 4).map((x) => <p key={x.id} className={s.why}>{dateShort(x.day)} · 사진 {x.photos.length}장{x.note ? ` · ${x.note}` : ""}</p>)}
        </>
      ) });
    }
    for (const x of extras) cards.push({ key: `x${x.id}`, alert: true, node: <><p><b>{iga(d.vendor_name)} 추가 금액을 요청했어요.</b> {x.title} · <b className="mj-num">{won(x.total)}</b>. {plan}에서 승인하거나 거절해요.</p>{go(6)}</> });
    if (d.status === "checking") cards.push({ key: "check", alert: true, node: <><p><b>{iga(d.vendor_name)} 공사를 마쳤다고 올렸어요.</b> {plan}의 목록으로 같이 확인하고 완료를 눌러요.</p>{go(7)}</> });
    if (d.status === "done") cards.push({ key: "review", node: d.review_open ? <><p><b>공사를 완료했어요.</b> 수고 많으셨어요. {d.vendor_name} 리뷰를 남기면 다음 고객이 업체를 고를 때 도움이 돼요.</p><button type="button" className={s.boardLink} onClick={() => setWin({ kind: "review" })}>리뷰 남기기</button></> : <p>리뷰까지 마쳤어요. 하자가 보이면 {d.vendor_name}에 채팅으로 알려 주세요. 수고 많으셨어요.</p> });
  }

  // 공정마다 확정 견적이 모두 나오면 합친 최종 금액(서버 overview.money 값 그대로)
  // 공정마다 확정 견적이 모두 나오면 합친 금액. 최종견적서가 다 오면 그 합계로 바꿔요(서버 값 그대로, finalSum)
  const sum = multi ? finalSum(data.finalQuotes, ov.money) : null;
  if (sum) {
    const parts = sum.parts.map((m) => `${TRADE_WORD[m.trade as Trade] ?? m.trade} ${won(m.total)}`).join(" + ");
    cards.push({ key: "final", node: sum.kind === "final"
      ? <p><b>최종견적서 합계 <span className="mj-num">{won(sum.total)}</span></b> · {parts}. 확정 합계 {won(sum.confirmed)}에서 바뀐 금액까지 넣은 최종 금액이에요.</p>
      : (
        <>
          <p><b>최종 견적 합계 <span className="mj-num">{won(sum.total)}</span></b> · {parts}. 공종별 확정 견적서를 합친 금액이에요.</p>
          {/* 12/4 추천안: 확정 뒤에는 업체가 든 공정표 카드로 정리해요(금액은 확정 견적 그대로) */}
          <OrderCard plan={data.win.plan} trades={tradeKeys} who={(t) => ov.trades.find((y) => y.trade === t)?.vendor_name ?? null}
            std={(t) => sum.parts.find((m) => m.trade === t)?.total ?? null} />
        </>
      ) });
  }

  // ── 전체 탭 대화: 공정마다 지난 일 · 공정끼리 넘겨주는 말(서버 overview.flow 글 그대로) → 지금 할 일 ──
  const allCards: typeof cards = [];
  // 업체가 만든 일(날짜 제안 · 실측 · 확정 · 공사 날짜)은 그 업체 대화로 바로 넘어가요(멘토 12/1: 업체 대화는 따로, 흐름은 이어지게)
  const chatOf = (who: string | null, trade: string | null): string | null =>
    who ? ((visits?.visits ?? []).find((v) => v.vendor_name === who && (!trade || v.trade === trade))?.id ?? null) : null;
  if (multi) {
    // 12/2 시안 08: 가입하면 줄별 내역이 다 보이고, 공사 순서를 막대로(일 칸 · 금액은 서버 공정표 · 개요 값 그대로)
    // 다시 들어오면 가입 인사 · 공사 순서 카드 대신 한 줄로 이어요(공사 순서는 단추로 다시 봐요)
    allCards.push(back ? { key: "all-home", keep: true, node: (
      <>
        <p>다시 오셨어요. {backSaid(tradeKeys.map((t) => [TRADE_WORD[t], stepOf(data, t), stepOf(data, t) === 3 ? visitSummaryOf(t)?.detail : undefined]))}</p>
        <OrderCard plan={data.win.plan} trades={tradeKeys} std={(t) => ov.money.by_trade.find((m) => m.trade === t)?.standard ?? null} onStd={std ? () => setStdOpen(true) : undefined} />
      </>
    ) } : { key: "all-home", keep: true, node: (
      <>
        <p>가입했어요. 공사는 <b>{tradeKeys.map((t) => TRADE_WORD[t]).join(" → ")}</b> 순서예요{ov.period && ov.period.kind !== "final" ? <>, <b className="mj-num">{ov.period.work_days}일</b>쯤 걸려요</> : null}. 왜 이 순서인지 먼저 보고, 실측 요청 · 확정은 맨 아래 카드에서 해요.</p>
        <OrderCard plan={data.win.plan} trades={tradeKeys} std={(t) => ov.money.by_trade.find((m) => m.trade === t)?.standard ?? null} onStd={std ? () => setStdOpen(true) : undefined} />
      </>
    ) });
    for (const c of flowCards(ov.flow, tradeKeys, tradeLabel)) {
      const go = c.go;
      allCards.push({ key: c.key, alert: c.alert, node: (
        <>
          <p>{c.on ? <span className={s.why}>{dateShort(c.on)} · </span> : null}{c.text}</p>
          {go ? <button type="button" className={s.boardLink} onClick={() => (go.step != null ? toBoard(go.step, go.trade as Trade) : pickTrade(go.trade as Trade))}>{go.label.replace(/ 탭으로$/, " 보기")}</button> : null}
          {c.kind === "dates_proposed" && c.trade ? dateChange(c.trade as Trade) : null}
          {chatOf(c.who, c.trade) ? <button type="button" className={s.boardLink} onClick={() => setWin({ kind: "chat", vendorName: c.who!, visitId: chatOf(c.who, c.trade)! })}>{gwaWa(c.who!)} 대화 열기</button> : null}
        </>
      ) });
    }
    for (const t of tradeKeys) {
      if (schedule?.trades.some((d) => d.deal.trade === t)) continue;
      const lines = closedOf(t);
      if (lines.length) allCards.push({ key: `closed-${t}`, alert: true, node: <><p><b>{TRADE_WORD[t]}</b></p>{lines.map((line) => <p key={line}>{line}.</p>)}{!openVisits(t).length ? <button type="button" className={s.boardLink} onClick={() => toBoard(2, t)}>다른 업체 고르기</button> : null}</> });
    }
    // 견적서가 온 공정: 비교로 가기 + 시장견적서와 왜 다른지 재재에게 묻기(멘토 12/1 #13-2, 설명은 재재 답)
    const q4 = tradeKeys.filter((t) => stepOf(data, t) === 4);
    if (q4.length) allCards.push({ key: "all-quotes", alert: true, node: (
      <>
        <p><b>{q4.map((t) => TRADE_WORD[t]).join(" · ")} 실측 견적서가 왔어요.</b> 확인하면 실측 완료예요. 시장견적서와 견줘 보고 확정해요.</p>
        <div className={s.row}>
          <button type="button" className={s.boardLink} onClick={() => toBoard(4, q4[0])}>견적서 비교하기</button>
          <button type="button" className={s.boardLink} onClick={() => void ask("실측 견적서가 시장견적서와 왜 달라요?")}>시장견적서와 왜 다른지 묻기</button>
        </div>
      </>
    ) });
    // 12/2 시안 18: 업체가 낸 공사 날짜를 한 축에 보고 겹치지 않으면 한 번에 수락(공정표 버전을 이어 받아 하나씩, 겹침 · 버전은 서버가 409)
    if (schedule && schedule.trades.some((x) => x.dates_state === "proposed" && x.proposal)) {
      const sc = schedule;
      allCards.push({ key: "all-dates", alert: true, node: (
        <>
          <p>업체들이 공사 날짜를 냈어요. 순서와 겹치는 날을 확인하고 수락해요.</p>
          <DatesCard trades={tradeKeys} schedule={sc} plan={data.win.plan} busy={busy === "acc-all"}
            onOther={(t) => { pickTrade(t as Trade); setWin({ kind: "schedule", view: "dates" }); }}
            onAccept={(items) => act("acc-all", async () => {
              let ver = sc.final_version;
              // 중간에 실패해도 앞에서 수락된 곳이 화면에 보이게 다시 불러와요
              try {
                for (const x of items) ver = (await call<Schemas["ScheduleOut"]>("POST", `/projects/${pid}/deals/${enc(x.dealId)}/dates/${enc(x.proposalId)}/accept`, { seen_version: ver })).final_version;
              } finally { startRefresh(() => router.refresh()); }
            },`공사 날짜 ${items.length}곳을 수락했어요`)} />
        </>
      ) });
    }
    if (oneDayCard) allCards.push(oneDayCard);
    const top = ov.todo;
    // 다시 온 한 줄이 이미 지금 할 일을 말해요(같은 말을 두 번 하지 않게)
    if (top?.text && !back) {
      const t = tradeKeys.includes(top.trade as Trade) ? (top.trade as Trade) : null;
      allCards.push({ key: "all-todo", alert: true, node: <><p>지금 할 일: <b>{(t ? visitTodo(top.code, t) : undefined) ?? top.text}</b></p>{t ? <button type="button" className={s.boardLink} onClick={() => toBoard(Math.min(stepOf(data, t), 7), t)}>아래 카드에서 하기</button> : null}</> });
    }
    const fin = cards.find((c) => c.key === "final");
    if (fin) allCards.push(fin);
  }
  const shown = multi ? allCards : cards;

  // ── 오른쪽 보드: 단계별 고르기 · 단추 ──
  function board(step: number): ReactNode {
    // 비교 칸부터(4~7)는 고른 공정 탭의 견적서 · 확정(myDeal)이에요. 목공도 같은 칸(#206)
    const deal = myDeal;
    if (step === 0) return (
      <>
        <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "edit" })}>{p.locked ? "기본 정보 보기(요청 뒤라 잠겼어요)" : "기본 정보 고치기"}</Button>
      </>
    );
    if (step === 1) return (
      <>
        {std ? <Button size="sm" onClick={() => setStdOpen(true)}>{tradeStd != null ? `${TRADE_WORD[active]} 시장견적서 보기 · ${won(tradeStd)}` : `시장견적서 보기 · ${won(stdTotal ?? std.view.total)}`}</Button> : <Link href={withTrade(`/projects/${pid}/standard`, multi ? active : null)}>시장견적서 보기 · {stdTotal != null ? won(stdTotal) : "—"}</Link>}
        <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "plan" })}>예상 공정표 보기</Button>
      </>
    );
    if (step === 2) return (
      <>
        {mokVendors && vendors && !multi ? (
          <div className={s.trades} role="tablist" aria-label="공정별 업체">
            {(["dobae", "mokgong"] as Trade[]).map((t) => {
              const n = listOf(t).filter((v) => v.shortlisted).length;
              return <button key={t} type="button" role="tab" aria-selected={trade === t} className={trade === t ? `${s.tradeTab} ${s.tradeOn}` : s.tradeTab} onClick={() => setTrade(t)}>{TRADE_WORD[t]} <span className="mj-num">{n}/{MAX_PICK}</span></button>;
            })}
          </div>
        ) : null}
        {/* 실측을 기다리는 동안에도 다른 업체를 보고 더 담아요(공정마다 3곳까지). 그 공정 업체를 확정한 뒤에는 닫되(공정마다), 재재가 말한 그 공정 업체가 있으면 보여 강조해요(#222 리뷰 회귀) */}
        {!schedule?.trades.some((d) => d.deal.trade === trade) || listOf(trade).some((v) => hi.includes(v.vendor_id)) ? (
          <>
            <div className={s.search} role="search">
              <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="업체 이름 · 지역으로 찾기" aria-label={`${TRADE_WORD[trade]} 업체 찾기`} />
            </div>
            {/* 시장견적서 합계에는 목공 · 마루도 들어 있어서, 가견적 % 기준(도배만 시장 단가 · 서버 값)을 따로 보여요 */}
            {trade === "dobae" && (mokVendors || floorVendors || tileVendors) && vendors ? <p className={s.note}>가견적 %는 도배만 시장 단가 <b className="mj-num">{won(vendors.standard_total)}</b>과 견줘요. 시장견적서 합계에는 {[mokVendors ? "목공" : "", tileVendors ? "타일" : "", floorVendors ? "마루" : ""].filter(Boolean).join(" · ")}도 들어 있어요.</p> : null}
            {/* 고른 일을 안 하는 업체는 '이 일은 안 해요'로 두고, 담은 업체는 상태가 바뀌어도 남겨 빼기를 할 수 있게 해요(#291 리뷰) */}
            <VendorRows list={listOf(trade).filter((v) => v.state === "ok" || v.state === "paper_unsupported" || v.shortlisted)} query={query} hi={hi} trade={trade} pick={pickOf(trade)} pid={pid} busy={busy} act={act} onPicked={() => toBoard(3, trade)} onOpen={(vendorId) => openVendor(vendorId, trade)} sort={sortBy[trade] ?? "estimate"} onSort={(k) => setSortBy((m) => ({ ...m, [trade]: k }))} />
          </>
        ) : <p className={s.note}>{TRADE_WORD[trade]} 업체를 확정했어요. 일정 칸을 봐 주세요.</p>}
        {trade === "dobae" && dSend.length && !deal ? (
          <Button size="lg" block onClick={() => setTab(3)}>{vs.length ? `도배 남은 ${dSend.length}곳도 실측 날짜 고르기 →` : `도배 고른 ${dSend.length}곳 실측 날짜 고르기 →`}</Button>
        ) : null}
        {trade === oTrade && oSend.length ? (
          <Button size="lg" block onClick={() => setTab(3)}>{mvs.length ? `${TRADE_WORD[oTrade]} 남은 ${oSend.length}곳도 실측 날짜 고르기 →` : `${TRADE_WORD[oTrade]} 고른 ${oSend.length}곳 실측 날짜 고르기 →`}</Button>
        ) : null}
      </>
    );
    if (step === 3) return (
      <>
        {oneTable ? <AllVisitRequest pid={pid} groups={visitGroups} today={today} busy={busy} act={act} onSent={openChatAfter} onFail={setVisitFail /* #321 재리뷰 1 */} /> : null}
        {/* 아직 요청하지 않은 담은 업체(draft)에는 실측 요청 뒤에도 보낼 수 있어요 */}
        {!oneTable && showDobae && !deal && draft?.vendors.length ? (
          <>
            {vs.length && dSend.length ? <p className={s.note}>아직 요청하지 않은 도배 업체 {dSend.length}곳에도 보낼 수 있어요.</p> : null}
            <BoardVisitRequest pid={pid} trade="dobae" draft={draft} stuck={pick.stuck} today={today} busy={busy} act={act} onSent={openChatAfter} onFail={setVisitFail /* #321 재리뷰 1 */} />
          </>
        ) : null}
        {showDobae && !vs.length && !deal && !draft?.vendors.length ? <p className={s.note}>먼저 업체 칸에서 도배 업체의 '실측 요청'을 눌러 주세요. <button type="button" className={s.boardLink} onClick={() => { setTrade("dobae"); setTab(2); }}>업체 칸으로</button></p> : null}
        {!oneTable && showMok && otherVendors && otherDraft?.vendors.length ? (
          <>
            {mvs.length && oSend.length ? <p className={s.note}>아직 요청하지 않은 {TRADE_WORD[oTrade]} 업체 {oSend.length}곳에도 보낼 수 있어요.</p> : null}
            <BoardVisitRequest pid={pid} trade={oTrade} draft={otherDraft} stuck={mokPick.stuck} today={today} busy={busy} act={act} onSent={openChatAfter} onFail={setVisitFail /* #321 재리뷰 1 */} />
          </>
        ) : null}
        {showMok && otherVendors && !mvs.length && !otherDraft?.vendors.length ? <p className={s.note}>{TRADE_WORD[oTrade]} 업체를 담으면 여기서 {TRADE_WORD[oTrade]} 실측 날짜도 골라요. <button type="button" className={s.boardLink} onClick={() => { setTrade(oTrade); setTab(2); }}>{TRADE_WORD[oTrade]} 업체 칸으로</button></p> : null}
        {/* 업체 × 날짜 표(12/2 1A): 날짜를 낸 업체가 둘 넘으면 한 표로 고르고, 다른 날 제안은 카드로 */}
        {offered.length > 1 ? <PickTable pid={pid} rows={offered.map((v) => ({ id: v.id, name: v.vendor_name }))} value={daySel} onSel={(id, x) => setDaySel((d) => ({ ...d, [id]: x }))} /> : null}
        {toPick.filter((v) => offered.length < 2 || v.status !== "offered").map((v) => (
          <div key={v.id} data-hi={v.vendor_id && hi.includes(v.vendor_id) ? "1" : undefined}>
            {v.vendor_id && hi.includes(v.vendor_id) ? <span className={s.hiTag}>재재가 말한 업체</span> : null}
            <PickCard pid={pid} visitId={v.id} name={v.vendor_name} proposal={v.status === "proposed"} busy={busy} act={act} onSel={v.status === "offered" ? (x) => setDaySel((d) => ({ ...d, [v.id]: x })) : undefined} />
          </div>
        ))}
        {dayItems.length > 1 || (offered.length > 1 && dayItems.length) ? (<>
          {sameHalf(dayItems) ? <p className={s.note} role="status">같은 날을 고른 곳이 많아요. 그날은 더 받을 수 없어요. 다른 날을 골라 주세요.</p> : null}
          <Button size="lg" block disabled={sameHalf(dayItems)} busy={busy === "pick-all"} onClick={() => act("pick-all", async () => { const out = await send<Schemas["PickBatchOut"]>("POST", `/projects/${pid}/visits/pick-batch`, { items: dayItems }); await sendTimes(pid, out.rows.filter((r) => r.result).map((r) => ({ visit_id: r.visit_id, day: daySel[r.visit_id]?.day ?? "", time: daySel[r.visit_id]?.time }))); return out; }, (out) => batchSaid((out as Schemas["PickBatchOut"]).rows.map((r) => ({ name: toPick.find((v) => v.id === r.visit_id)?.vendor_name ?? "업체", n: r.result ? 1 : 0, error: r.error?.message })), "실측 날짜"))}>
            고른 {dayItems.length}곳 실측 날짜 한 번에 보내기
          </Button>
        </>) : null}
        {/* 업체마다 카드 하나: 상태 · 큰 채팅 단추 · 취소(정석 피드백 10: 채팅 단추가 작아 찾기 어려움) */}
        {both.map((v) => {
          const on = !!v.vendor_id && hi.includes(v.vendor_id);
          const canNoShow = v.status === "booked" && visits?.board.some((r) => r.visit_id === v.id && r.can.visited);
          return (
          <div key={`c${v.id}`} data-hi={on ? "1" : undefined} className={on ? `${s.card} ${s.vrowHi}` : s.card}>
            <h4>{mokVendors || floorVendors || tileVendors ? `${TRADE_WORD[v.trade as Trade] ?? ""} ` : ""}{v.vendor_name}{on ? <span className={s.hiTag}>재재가 말한 업체</span> : null}</h4>
            {!toPick.includes(v) ? <p className={s.note}>{canNoShow ? "실측 시각 지남" : VISIT_WORD[v.status] ?? "진행 중"}</p> : null}
            <Button size="lg" block icon="chat" onClick={() => setWin({ kind: "chat", vendorName: v.vendor_name, visitId: v.id })}>{gwaWa(v.vendor_name)} 채팅하기</Button>
            {canNoShow ? <Button size="sm" variant="secondary" block disabled={!!busy} busy={busy === `no-show-${v.id}`} onClick={() => act(`no-show-${v.id}`, () => send("POST", `/projects/${pid}/visits/${enc(v.id)}/visited`, { result: "no_show" }), `${v.vendor_name} 실측 불참을 기록했어요`)}>업체가 안 왔어요</Button> : null}
            {/* 답 전 요청은 '요청 취소', 잡힌 실측은 '실측 취소'(UC-VND-06). 실측을 다녀간 뒤에는 취소하지 않아요 */}
            {["requested", "offered", "picked", "proposed", "booked"].includes(v.status) ? (
              <button type="button" className={s.boardLink} onClick={() => setCancel({ id: v.id, name: v.vendor_name, request: v.status !== "booked" })}>{v.status === "booked" ? "실측 취소" : "요청 취소"}</button>
            ) : null}
          </div>
          );
        })}
        {/* 요청한 뒤에도 같은 공정 다른 업체에 더 요청할 수 있어요(공정마다 3곳까지). 업체 목록으로 가는 길을 여기 둬요 */}
        {[...new Set(both.map((v) => v.trade as Trade))].filter((t) => !pickOf(t).locked && pickOf(t).left > 0).map((t) => (
          <button key={`more-${t}`} type="button" className={s.boardLink} onClick={() => toBoard(2, t)}>다른 {TRADE_WORD[t]} 업체에도 요청하기 · {pickOf(t).left}곳 더</button>
        ))}
      </>
    );
    if (step === 4) {
      // 옛 실측 견적서 비교 · 업체 확정 화면과 같은 규칙(#237 리뷰): 유효기간이 지나면 확정 대신 다시 요청, 확정은 한 번 더 보고 눌러요
      const soon = [...new Set(quoted.flatMap((r) => r.valid_soon_at ?? []).map((x) => dateSeoul(x)))].sort();
      // 견적서 확인 = 실측 완료(12/2 #286): 고객이 확인한 견적서만 비교 · 확정 칸에 들어가요
      const unacked = quoted.filter((r) => !r.latest?.customer_ack_at);
      const acked = quoted.filter((r) => !!r.latest?.customer_ack_at);
      const tradeStd = ov.money.by_trade.find((m) => m.trade === active)?.standard ?? null;
      return (
      <>
        {deal ? (
          <div className={s.card}>
            <h4>{euro(deal.deal.vendor_name)} 확정했어요</h4>
            <p className={s.note}>확정한 견적서는 바뀌지 않아요. 공사 날짜는 {iga(deal.deal.vendor_name)} 올려요.</p>
            <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "schedule", view: "dates" })}>공사 날짜 보기</Button>
          </div>
        ) : null}
        {quoted.length && !deal ? (
          <>
            {unacked.length ? (
              <div className={s.card} role="group" aria-label="도착한 견적서 확인">
                <h4>실측 견적서 {unacked.length}개가 왔어요</h4>
                <p className={s.note}>확인하면 비교 표에 넣어요. 확인이 끝나야 실측 완료예요.</p>
                {unacked.map((r) => (
                  <div key={r.visit_id} className={s.vrow}>
                    <div className={s.vcol}><b>{r.vendor_name}</b><InfoChips items={incChips(r.latest!)} label={`${r.vendor_name} 포함됐나요`} /></div>
                    <b className="mj-num">{r.latest!.total != null ? won(r.latest!.total) : "—"}</b>
                  </div>
                ))}
                <Button size="sm" busy={busy === "ack"} onClick={() => act("ack", async () => {
                  // 하나가 안 돼도 된 것은 화면에 보이게 다시 불러와요(다시 눌러 같은 걸 또 보내지 않게)
                  try {
                    const rs = await Promise.allSettled(unacked.map((r) => send("POST", `/projects/${pid}/quotes/${enc(r.latest!.id)}/ack`)));
                    const bad = rs.find((x): x is PromiseRejectedResult => x.status === "rejected");
                    if (bad) throw bad.reason;
                  } finally { startRefresh(() => router.refresh()); }
                }, `견적서 ${unacked.length}개를 확인했어요 · 실측 완료`)}>확인했어요 · 비교에 넣기</Button>
              </div>
            ) : null}
            {soon.length ? <p className={s.why}>유효기간이 다가오면 {soon.map((x) => dateShort(x)).join(" · ")}에 알려 드려요. 지나면 확정할 수 없고 견적서를 다시 요청해요.</p> : null}
            {acked.map((r) => {
              const q = r.latest!;
              const said = !!r.vendor_id && hi.includes(r.vendor_id);
              const on = said || focus === r.visit_id;
              const what = quoteAction(r, null);
              const others = quoted.filter((x) => x.visit_id !== r.visit_id).map((x) => x.vendor_name);
              return (
              <div key={r.visit_id} data-hi={on ? "1" : undefined} className={on ? `${s.card} ${s.vrowHi}` : s.card}>
                <h4>{r.vendor_name}{said ? <span className={s.hiTag}>재재가 말한 업체</span> : null}{r.expired ? <> <Badge tone="bad">유효기간 지남</Badge></> : null}</h4>
                <b className="mj-num">{q.total != null ? won(q.total) : "—"}</b>
                <span className={s.note}>실측 견적서 · 확정 전 금액{r.vs_direction !== "same" && vsPct(r.vs_standard, r.vs_direction) ? ` · 시장견적서보다 ${vsPct(r.vs_standard, r.vs_direction)}` : ""}</span>
                {r.estimate_total != null ? <span className={s.note}>가견적(실측 전) {won(r.estimate_total)}</span> : null}
                {/* 12/4 멘토 피드백 11(추천 C): 시장견적서 · 가견적 · 실측 견적서를 나란히. 값은 서버 값 그대로(화면 계산 없음) */}
                <div className={s.q3} role="group" aria-label={`${r.vendor_name} 금액 비교`}>
                  <div><small>시장견적서 · {TRADE_WORD[active]}</small><b className="mj-num">{tradeStd != null ? won(tradeStd) : "—"}</b><small>믿집 참고 금액</small></div>
                  <div><small>가견적 · 실측 전</small><b className="mj-num">{r.estimate_total != null ? won(r.estimate_total) : "—"}</b><small>업체 단가로 계산</small></div>
                  <div className={s.q3On}><small>실측 견적서</small><b className="mj-num">{q.total != null ? won(q.total) : "—"}</b><small>{r.vs_direction !== "same" && vsPct(r.vs_standard, r.vs_direction) ? `시장견적서보다 ${vsPct(r.vs_standard, r.vs_direction)}` : "업체가 적은 금액"}</small></div>
                </div>
                {q.entered_amount != null && q.entered_amount !== q.total ? <span className={s.note}>업체가 적은 금액 {won(q.entered_amount)} · {vatText(q.vat_mode)}</span> : null}
                <span className={s.note}>{r.expired ? `${q.valid_until ? `${dateShort(q.valid_until)}까지 유효 · ` : ""}지났어요 · 확정할 수 없어요` : termText(q)}</span>
                <InfoChips items={incChips(q)} label={`${r.vendor_name} 포함됐나요`} />
                {q.files.filter((f) => f.content_type.startsWith("image/")).slice(0, 1).map((f) => (
                  // 업체가 올린 사진 견적서는 카드 안에서 바로 봐요(크기는 CSS가 잡아요)
                  // eslint-disable-next-line @next/next/no-img-element
                  <img key={f.file_id} className={s.qimg} src={quoteFileHref(p.id, q.id, f.file_id)} alt={`${r.vendor_name}이 올린 실측 견적서`} />
                ))}
                {q.files.map((f) => <FileRow key={f.file_id} name={f.filename} type={f.content_type} size={f.size} href={quoteFileHref(p.id, q.id, f.file_id)} />)}
                {what === "requote" ? <RequoteButton projectId={p.id} visitId={r.visit_id} vendorName={r.vendor_name} /> : null}
                {what === "requoted" && r.requote_at ? <span className={s.note}>{dateShort(r.requote_at)}에 견적서를 다시 요청했어요. 새 견적서가 오면 확정해요.</span> : null}
                {(what === "confirm" || what === "wait") && confirmAsk !== r.visit_id ? (
                  <Button size="sm" disabled={what === "wait"} onClick={() => setConfirmAsk(r.visit_id)}>마음에 들어요 · {euro(r.vendor_name)} 확정</Button>
                ) : null}
                {what === "confirm" && confirmAsk === r.visit_id ? (
                  <div className={s.card} role="group" aria-label={`${euro(r.vendor_name)} 확정할까요?`}>
                    <h4>{euro(r.vendor_name)} 확정할까요?</h4>
                    <p className={s.note}>확정 금액 <b className="mj-num">{q.total != null ? won(q.total) : "—"}</b>(부가세 포함){q.sent_at ? ` · ${dateShort(q.sent_at)} 받은 견적서` : ""}{q.days != null ? ` · 공사 ${q.days}일` : ""}</p>
                    <p className={s.note}>이 견적서로 고정돼요. {others.length ? `${others.join(" · ")} 실측 견적서는 닫히고, ` : ""}공사 날짜는 {iga(r.vendor_name)} 올려요.</p>
                    <div className={s.row}>
                      <Button size="sm" variant="secondary" disabled={busy === `c${r.visit_id}`} onClick={() => setConfirmAsk(null)}>닫기</Button>
                      <Button size="sm" busy={busy === `c${r.visit_id}`}
                        // 옛 업체 확정(ConfirmCard)과 같이 send: 모의 모드는 API를 부르지 않고 '확정' 단계로 넘어가요(#237 리뷰)
                        onClick={() => act(`c${r.visit_id}`, () => send("POST", `/projects/${pid}/quotes/${enc(r.visit_id)}/confirm`, { seen_ver: r.seen_ver }, { step: "confirmed" }), `${euro(r.vendor_name)} 확정했어요`)}>{euro(r.vendor_name)} 확정</Button>
                    </div>
                  </div>
                ) : null}
                <button type="button" className={s.textBtn} onClick={() => setWin({ kind: "chat", vendorName: r.vendor_name, visitId: r.visit_id })}>채팅으로 더 묻기</button>
                {!pickOf(active).locked && pickOf(active).left > 0 ? <button type="button" className={s.textBtn} onClick={() => toBoard(2, active)}>다른 업체도 받아 보기</button> : null}
              </div>
              );
            })}
            <p className={s.why}>확정은 직접 눌러요. 확정하면 다른 업체 견적서는 닫혀요.</p>
          </>
        ) : null}
        {!quoted.length && !deal ? <p className={s.note}>실측 뒤 업체가 견적서를 보내면 여기서 시장견적서와 견줘 확정해요.</p> : null}
        {/* 확정 전 다시 고르기(UC-QUO-03): 이 공정 실측 요청을 모두 닫고 업체 칸에서 다시 골라요 */}
        {both.length && !deal ? <Reselect projectId={p.id} trade={active} title="업체를 다시 고를까요?" body="지금 요청한 실측과 받은 견적서가 모두 닫혀요. 업체 칸에서 다시 골라요." /> : null}
      </>
      );
    }
    if (step === 5) {
      const x = deal && (deal.dates_state === "proposed" || deal.dates_state === "change_proposed") ? deal.proposal : null;
      return (
        <>
          {deal && x ? (
            <div className={s.card}>
              <h4>{iga(deal.deal.vendor_name)} 올린 공사 날짜</h4>
              <p>{dateShort(x.start)} ~ {dateShort(x.end)} · {x.workdays}일 · {x.crew}명</p>
              <div className={s.row}>
                <Button size="sm" busy={busy === "accept"} onClick={() => act("accept", () => call("POST", `/projects/${pid}/deals/${enc(deal.deal.id)}/dates/${enc(x.id)}/accept`, { seen_version: schedule!.final_version }), "공사 날짜를 수락했어요")}>이 날짜로 수락</Button>
                <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "schedule", view: "dates" })}>다른 날짜 요청</Button>
              </div>
            </div>
          ) : null}
          {deal ? <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "schedule", view: "dates" })}>공사 날짜 보기 · 바꾸기</Button> : null}
          {ov.checks.length ? <PreWorkCheck projectId={p.id} checks={ov.checks} start={deal?.deal.start_date ?? null} /> : null}
          {ov.checks.length ? <NoticeCopy trades={(schedule?.trades ?? []).flatMap((x) => x.deal.status === "scheduled" && x.deal.start_date && x.deal.end_date
            ? [{ word: TRADE_WORD[x.deal.trade as Trade] ?? x.deal.trade, start: x.deal.start_date, end: x.deal.end_date, vendor: x.deal.vendor_name }] : [])} /> : null}
          <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "plan" })}>공정표 보기</Button>
          {/* 공사 날짜를 수락하기 전이면 확정을 풀고 다시 고를 수 있어요(UC-QUO-03) */}
          {deal && (deal.dates_state === "waiting" || deal.dates_state === "proposed") ? (
            <Reselect projectId={p.id} trade={active} dealId={deal.deal.id} title={`${deal.deal.vendor_name} 대신 다른 업체를 고를까요?`} body="확정을 풀고 실측부터 다시 요청해요. 받은 공사 날짜는 닫혀요." />
          ) : null}
        </>
      );
    }
    if (step === 6) return (
      <>
        {deal ? extras.map((x) => (
          <div key={x.id} className={s.card}>
            <h4>추가 금액 · {x.title}</h4>
            <b className="mj-num">{won(x.total)}</b>
            <p className={s.why}>이유: {x.reason.replace(/[.。]\s*$/, "")}. 승인해야 금액에 더해져요.</p>
            <div className={s.row}>
              <Button size="sm" busy={busy === `xa${x.id}`} onClick={() => act(`xa${x.id}`, () => call("POST", `/projects/${pid}/deals/${enc(deal.deal.id)}/extras/${enc(x.id)}/answer`, { answer: "approve" }), `추가 금액(${x.title})을 승인했어요`)}>승인</Button>
              <Button size="sm" variant="secondary" busy={busy === `xr${x.id}`} onClick={() => act(`xr${x.id}`, () => call("POST", `/projects/${pid}/deals/${enc(deal.deal.id)}/extras/${enc(x.id)}/answer`, { answer: "reject" }), `추가 금액(${x.title})을 거절했어요`)}>거절</Button>
              {x.answer === "asked" ? <span className={s.note}>채팅으로 물어봤어요</span> : <Button size="sm" variant="weak" busy={busy === `xq${x.id}`} onClick={() => act(`xq${x.id}`, () => call("POST", `/projects/${pid}/deals/${enc(deal.deal.id)}/extras/${enc(x.id)}/answer`, { answer: "ask" }), "추가 금액을 채팅으로 물어봤어요")}>물어볼래요</Button>}
            </div>
          </div>
        )) : null}
        {deal ? <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "schedule", view: "extra" })}>추가 금액 · 공사 일정 보기</Button> : null}
      </>
    );
    return (
      <>
        {deal?.deal.status === "checking" ? (
          <div className={s.card}>
            <h4>완료 전에 같이 확인해요</h4>
            <ul className={s.auto}>{(isMok ? MOK_CHECK : isFloor ? FLOOR_CHECK : isTile ? TILE_CHECK : DOBAE_CHECK).map((x) => <li key={x}>{x}</li>)}</ul>
            <div className={s.row}>
              <Button size="sm" busy={busy === "done"} onClick={() => act("done", () => call("POST", `/projects/${pid}/deals/${enc(deal.deal.id)}/check`, { result: "done" }), "공사 완료를 확인했어요")}>확인했어요, 완료</Button>
              <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "schedule", view: "done" })}>고칠 곳이 있어요</Button>
            </div>
          </div>
        ) : null}
        {deal && data.finalQuotes ? <FinalQuotes pid={pid} out={data.finalQuotes} /> : null}
        {/* 완료 확인은 공정마다 따로예요(목록이 공정마다 달라요). 이 공정을 마치면 남은 공정으로 바로 가요 */}
        {multi && deal?.deal.status === "done" ? (() => {
          const left = checkLeft((schedule?.trades ?? []).map((t) => t.deal), active) as Trade[];
          return left.length ? (
            <div className={s.card}>
              <p><b>{left.map((t) => TRADE_WORD[t]).join(" · ")}</b>도 공사 끝 확인이 남았어요.</p>
              <div className={s.row}>{left.map((t) => <Button key={t} size="sm" onClick={() => pickTrade(t)}>{TRADE_WORD[t]} 끝 확인하러 가기</Button>)}</div>
            </div>
          ) : null;
        })() : null}
        {deal?.deal.status === "done" && deal.deal.review_open ? <Button size="sm" onClick={() => setWin({ kind: "review" })}>리뷰 남기기</Button> : null}
        {deal ? <Button size="sm" variant="secondary" onClick={() => setWin({ kind: "schedule", view: "done" })}>공사 끝 확인 보기</Button> : null}
      </>
    );
  }

  // ── 오른쪽 내 공사 보드(12/3): 보기 · 체크만. 값은 서버 값 그대로 ──
  const facts = [p.emd ?? p.sgg, sizeLabel({ m2: p.areaM2, basis: p.areaBasis }), ...(ov.pyeong ? [supplyPyeongText(ov.pyeong, p.areaBasis)] : []), p.occupied ? "살면서 공사" : "빈 집",
    tradeKeys.map((t) => TRADE_WORD[t]).join(" · "), ...(p.startDate ? [`공사 시작 희망 ${dateShort(p.startDate)}`] : [])];
  // 실측 · 공사 날짜 단계에서 고객이 할 일이 없으면(업체 차례) 그 글(12/4: 기다리는 단계가 할 일처럼 보이던 것)
  const waitOf = (t: Trade): readonly [string, string] | null => {
    const n = stepOf(data, t);
    if (n === 3) {
      const vs = openVisits(t);
      if (!vs.length || vs.some((v) => v.status === "offered" || v.status === "proposed")) return null;
      const summary = visitSummary(vs);
      return summary ? [summary.title, summary.detail] : null;
    }
    if (n === 5) {
      const dl = schedule?.trades.find((d) => d.deal.trade === t);
      // 12/6: 수락한 날짜(scheduled)는 업체 차례가 아니에요. 날짜를 기다리거나 다른 날짜를 요청했을 때만
      return dl && (dl.dates_state === "waiting" || dl.dates_state === "requested" || dl.dates_state === "change_requested") ? ["업체 답 기다리는 중", "업체가 공사 날짜를 정하는 중이에요"] : null;
    }
    return null;
  };
  /** 패널 공정 줄 오른쪽 상태(12/4: '실측'만 쓰던 것을 업체 답 상태로) */
  const rowState = (t: Trade, n: number): string => {
    if (n === 3) {
      return visitSummaryOf(t)?.short ?? BOARD_STATE[n];
    }
    if (n === 5) {
      const st = schedule?.trades.find((d) => d.deal.trade === t)?.dates_state;
      return st === "proposed" || st === "change_proposed" ? "날짜 왔어요" : st === "scheduled" ? "날짜 확정" : "날짜 기다림";
    }
    return BOARD_STATE[n];
  };
  const boardVendors = tradeKeys.map((t) => {
    const x = ov.trades.find((y) => y.trade === t);
    const n = stepOf(data, t);
    // 담은 업체 이름으로 써요(12/3: '1곳 고름'보다 '한값목공 담음'이 읽기 쉬워요)
    const pk = listOf(t).filter((v) => v.shortlisted).map((v) => v.name);
    const name = x?.vendor_name ?? (pk.length ? `${pk[0]}${pk.length > 1 ? ` 외 ${pk.length - 1}곳` : ""}` : "아직 요청 안 함");
    return { trade: t, label: TRADE_WORD[t], name, picked: pk.length, state: x?.overdue ? "기한 지남" : n >= 8 ? "완료" : rowState(t, n) };
  });
  const per = ov.period;
  // 고정 줄 · 진행 칸이 같은 공정을 가리키게: 가장 늦은(할 일이 남은) 공정이 '지금 할 일'이에요(ProjectBoard와 같은 규칙)
  const liveT = tradeKeys.filter((t) => stepOf(data, t) < 8);
  const leadStep = liveT.length ? Math.min(...liveT.map((t) => stepOf(data, t))) : 8;
  const leadTs = liveT.filter((t) => stepOf(data, t) === leadStep);
  const leadT = (leadStep === 3 ? leadTs.find((t) => !waitOf(t)) : undefined) ?? leadTs[0] ?? active;
  // 12/6: 공사 날짜를 수락했으면(scheduled) '공사 날짜 수락' 대신 '공사 날짜 확정'(오른쪽 진행 칸과 같은 말)
  const DATES_SET: readonly [string, string] = ["공사 날짜 확정", "공사 전에 관리사무소 신고 · 이웃 안내를 챙겨요"];
  const datesSet = (t: string) => schedule?.trades.find((d) => d.deal.trade === t)?.dates_state === "scheduled";
  const taskOf = (n: number, t: Trade) => n === 3 ? visitTaskOf(t) : n === 5 && datesSet(t) ? DATES_SET : NOW_TASK[n];
  /** 12/4 멘토 피드백 9(추천 C): 한 곳에 실측 요청을 보내면 그 업체 채팅을 바로 열어요 */
  const openChatAfter = (sent: { visitId: string; vendorName: string }[]) => { if (sent.length === 1) setWin({ kind: "chat", vendorName: sent[0].vendorName, visitId: sent[0].visitId }); };
  /** 예정 공정표에서 그 공정의 공사일 수(서버 plan.days 그대로 셈) */
  const planDays = (t: string) => new Set((data.win.plan?.days ?? []).filter((d) => d.trade === t).map((d) => d.day)).size || null;
  // 맨 아래 카드 앞 재재 한마디: 지금 단계면 할 일, 지난 단계면 끝난 것, 앞 단계면 아직(글은 화면 문구, 숫자 없음)
  const liveWait = tab === now ? waitOf(active) : null;
  const liveSay = liveWait ? `${tab === 3 ? `${TRADE_WORD[active]} · ${liveWait[0]}.` : `${eunNeun(TRADE_WORD[active])} 지금 업체 차례예요.`} ${liveWait[1]}. 아래 카드에서 진행을 볼 수 있어요.`
    : tab === now && tab === 3 ? `${TRADE_WORD[active]} · ${visitTaskOf(active)[0]}. ${visitTaskOf(active)[1]}. 아래 카드에서 이어서 진행해요.`
    : tab === now && taskOf(tab, active)
    ? `${eunNeun(TRADE_WORD[active])} 지금 '${taskOf(tab, active)[0]}' 차례예요. ${taskOf(tab, active)[1]}. 아래 카드에서 해요.`
    : tab < now ? `${TRADE_WORD[active]} '${PLAN_STEPS[tab]}' 단계는 끝났어요. 한 내용을 아래 카드에서 볼 수 있어요.`
    : `${TRADE_WORD[active]} '${PLAN_STEPS[tab]}' 단계는 아직이에요. 앞 단계를 먼저 끝내면 열려요.`;
  // 담기 · 실측 요청 뒤 재재 한마디(12/4 피드백 3 · 4). 서버 값이 새로 온 뒤에만 보여요(담은 수 · 단계가 맞게)
  const pickedNames = (t: Trade) => listOf(t).filter((v) => v.shortlisted).map((v) => v.name);
  const readyT = tradeKeys.filter((t) => stepOf(data, t) === 2 && pickedNames(t).length > 0);
  const emptyT = tradeKeys.filter((t) => stepOf(data, t) === 2 && pickedNames(t).length === 0);
  const sentT = tradeKeys.filter((t) => stepOf(data, t) === 3);
  // 업체를 담았고 아직 요청 전이면 '실측 날짜 잡기', 실측 요청 뒤 업체 차례만 남았으면 이어지는 순서 + 공정별 상태
  const nudge: "pick" | "visit" | null = readyT.length ? "pick" : sentT.length && sentT.every((t) => waitOf(t)) ? "visit" : null;
  const nudgeBody = refreshing || nudgeOff ? null : nudge === "pick" ? (
    <>
      <p><b>{readyT.map((t) => `${TRADE_WORD[t]} ${pickedNames(t).join(" · ")}`).join(", ")}</b> 날짜를 고를 차례예요.{" "}
        {emptyT.length ? `${emptyT.map((t) => TRADE_WORD[t]).join(" · ")} 업체도 같은 방법으로 요청해요. 고른 곳부터 먼저 보내도 돼요.` : "이제 업체 실측 날짜를 잡아봐요!"}</p>
      <div className={s.nudgeBtns}>
        <Button size="sm" onClick={() => toBoard(3, readyT[0])}>실측 날짜 고르기 →</Button>
        {emptyT.map((t) => <Button key={t} size="sm" variant="secondary" onClick={() => toBoard(2, t)}>{TRADE_WORD[t]} 업체 보기</Button>)}
      </div>
    </>
  ) : nudge === "visit" ? (
    <>
      <p>업체별 실측 진행 상황이에요.</p>
      {/* 공정마다 지금 상태를 한곳에(12/4: 공정 탭을 하나씩 눌러 봐야 하던 것) */}
      <ul className={s.nudgeStat} aria-label="공정별 실측 상태">
        {sentT.flatMap((t) => openVisits(t).map((v) => <li key={v.id}><b>{TRADE_WORD[t]}</b><span>{v.vendor_name}</span><em>{visitSummary([v])?.short}</em></li>))}
      </ul>
      <p className={s.why}>실측을 마치면 업체가 실측 견적서를 보내요.</p>
      <div className={s.nudgeBtns}>
        <Button size="sm" variant="secondary" onClick={() => toBoard(3, sentT[0])}>보낸 요청 보기 →</Button>
        {emptyT.map((t) => <Button key={t} size="sm" variant="secondary" onClick={() => toBoard(2, t)}>{TRADE_WORD[t]} 업체 보기</Button>)}
      </div>
    </>
  ) : null;
  // 안내가 새로 보이면(처리 뒤) 보이게 옮겨요(위 카드에서 눌러도 안내를 놓치지 않게)
  const nudgeKey = nudgeBody ? `${nudge}:${readyT.join(",")}:${sentT.join(",")}` : "";
  useEffect(() => {
    if (nudgeKey) requestAnimationFrame(() => nudgeRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  }, [nudgeKey]);
  const nudgeView = nudgeBody ? (
    <div ref={nudgeRef} className={s.bot}>
      <div className={s.face}><Jaejae mouth="smile" /></div>
      <div className={s.bubble} role="status">{nudgeBody}</div>
    </div>
  ) : null;
  // 질문 하나 + 재재 답(예전 대화는 PastAnswer)
  const askView = (a: Ask, i: number) => (
    <div key={`a${i}`} className={s.msgs} style={{ padding: 0, justifyContent: "flex-start" }}>
      {a.at ? <p className={s.timeLine}>{a.at}</p> : null}
      <p className={s.me} ref={i === asks.length - 1 ? lastQ : undefined}>{a.q}</p>
      <div className={s.bot}><div className={s.face}><Jaejae mouth={a.out || a.said ? "smile" : "flat"} /></div><div className={s.bubble}>
        {a.past != null ? <PastAnswer text={a.past} /> : a.said ? <p>✓ {a.said}</p> : a.out ? <><AiAnswer answer={a.out.answer} projectId={p.id} onPick={(q, b) => void ask(q, b ?? null)} />{a.to != null ? go(a.to) : null}</> : a.err ? <p className="mj-error">{a.err}</p> : <p className={s.typing} role="status"><span className={s.dots} aria-hidden="true"><i /><i /><i /></span><span className="mj-sr">재재가 답을 쓰고 있어요</span></p>}</div></div>
    </div>
  );
  // ── 대화 맨 아래 카드(12/1 B안 시안): 지금 단계의 고르기 · 요청 · 확정. 공정 · 단계는 카드 안에서 바꿔요 ──
  const live = (
    <div id="jj-live" className={s.live} role="group" aria-label={`${TRADE_WORD[active]} ${PLAN_STEPS[tab]}`}>
      {multi ? (
        <div className={s.liveTrades} role="tablist" aria-label="공정">
          {/* 단계 숫자는 아래 칩 한 곳에만(탭은 이름만) */}
          {tradeKeys.map((t) => <button key={t} type="button" role="tab" aria-selected={t === active} className={t === active ? `${s.liveTab} ${s.liveTabOn}` : s.liveTab} onClick={() => pickTrade(t)}>{TRADE_WORD[t]}</button>)}
        </div>
      ) : null}
      {/* 시안 채팅 카드 머리: 검은 칩(공정 단계 n/8) · 제목 · 단계 점 */}
      <div className={s.liveStep}>
        <span className={s.liveChip}>{TRADE_WORD[active]} {tab + 1}/8</span><h4>{PLAN_STEPS[tab]}</h4>{tab === now ? <Badge tone="now">지금</Badge> : null}
        <span className={s.liveDots} aria-hidden="true">{PLAN_STEPS.map((x, i) => <i key={x} className={i === tab ? s.dOn : i < now ? s.dOk : undefined} />)}</span>
      </div>
      {board(tab)}
      {/* 시안 채팅 카드 아래: 왼쪽 단계 글 · 오른쪽 ← 이전 · 다음 → */}
      <div className={s.liveFoot}>
        <span className="mj-num">{tab + 1}/8 단계{tab === now ? " · 지금" : tab < now ? " · 끝남" : " · 아직"}</span>
        <button type="button" className={s.nb} disabled={tab === 0} onClick={() => setTab(tab - 1)}>← 이전</button>
        <button type="button" className={s.nb} disabled={tab === 7} onClick={() => setTab(tab + 1)}>다음 →</button>
      </div>
    </div>
  );
  return (
    <div className={s.page}>
      <button type="button" className={s.planBar} aria-expanded={open} aria-controls="jj-board" onClick={() => setOpen((v) => !v)}><b>내 공사 보드</b><span>{open ? "접기" : "보기"}</span></button>
      <div className={s.body}>
        <section className={s.chat} aria-label={allOn ? "재재와 대화 · 전체" : multi ? `재재와 대화 · ${TRADE_WORD[active]}` : "재재와 대화"}>
          <AiActionContext.Provider value={onAiAction}>
          <div ref={logRef} className={`${s.msgs} ${s.log}`} role="log" aria-live="polite">
            {timeLine ? <p className={s.timeLine}>{timeLine}</p> : null}
            {shown.map((c, i) => {
              // 지난 카드는 한 줄로 접어요(12/2 10B): 알림이 아니고 마지막 두 장보다 앞이면. 누르면 펼쳐요
              const fold = !c.alert && !c.keep && i < shown.length - 2 && !openPast.includes(c.key);
              return (
                <div key={c.key} className={`${s.bot} ${c.alert ? s.alert : ""} ${fold ? s.past : ""}`}>
                  <div className={s.face}>{i === 0 ? <Jaejae mouth={c.alert ? "open" : "smile"} /> : null}</div>
                  <div className={s.bubble}>{c.alert ? <span className={s.mark}>● 정할 것</span> : null}{c.node}{fold ? <button type="button" className={s.pastOpen} onClick={() => setOpenPast((x) => [...x, c.key])}>펼치기</button> : null}</div>
                </div>
              );
            })}
            {/* 12/3: 예전 대화는 카드 위, 이번에 물은 말 · 처리 줄은 카드 아래(보통 채팅처럼 새 말이 맨 아래에 와요) */}
            {asks.map((a, i) => (a.past != null ? askView(a, i) : null))}
            {!restored && !restoreFail ? <p className={s.done} role="status">이전 대화를 불러오는 중이에요</p> : null}
            {restored ? (
              // 12/1 시안 채팅처럼: 지난 단계는 한 줄로 접고, 재재 한마디 + 지금 단계 카드
              <>
                {Math.min(now, 8) > 0 ? (
                  <p className={s.done}>✓ {TRADE_WORD[active]} 지난 단계 {PLAN_STEPS.slice(0, Math.min(now, 8)).map((x, i) => <button key={x} type="button" className={s.pastOpen} onClick={() => setTab(i)}>{i + 1}. {x}</button>)}</p>
                ) : null}
                <div className={s.bot}>
                  <div className={s.face}><Jaejae mouth="smile" /></div>
                  <div className={`${s.bubble} ${s.liveBubble}`}><p>{liveSay}</p>{pinOpen ? <p className={s.note}>지금 할 일 카드는 아래 고정 칸에 펼쳐 놨어요.</p> : live}</div>
                </div>
              </>
            ) : null}
            {done.map((t, i) => <p key={`d${i}`} className={s.done} role="status">✓ {t}</p>)}
            {err ? <p className="mj-error" role="alert">{err}</p> : null}
            {/* #321 재리뷰 1 */}
            {visitFail ? <p className="mj-error" role="alert">{visitFail} <button type="button" className={s.inlineLink} onClick={() => setVisitFail(null)}>닫기</button></p> : null}
            {asks.map((a, i) => (a.past == null ? askView(a, i) : null))}
            {/* 담기 · 실측 요청 뒤 안내는 가장 새 말이라 맨 아래에(새로 물으면 사라져요) */}
            {nudgeView}
            {/* 새 말이 오면 여기까지 내려요(대화 칸 안에서만 스크롤) */}
            <div ref={end} />
          </div>
          </AiActionContext.Provider>
          {/* 12/4 멘토 피드백 8 · 10: 대화가 쌓여도 지금 할 일은 입력 칸 위에 고정. 누르면 그 카드로 가요 */}
          <div className={pinOpen ? `${s.pinWrap} ${s.pinWrapOpen}` : s.pinWrap}>
          <div className={s.pin}>
            <span className={s.pinTag}>지금 할 일</span>
            <b>{leadStep >= 8 ? "공사가 모두 끝났어요" : `${TRADE_WORD[leadT]} · ${waitOf(leadT)?.[0] ?? taskOf(leadStep, leadT)?.[0] ?? PLAN_STEPS[leadStep]}`}</b>
            {/* 펼치면 대화는 그대로 두고 이 자리에서 카드를 써요. 접으면 카드는 대화 맨 아래로 돌아가요 */}
            <button type="button" className={s.pinGo} aria-expanded={pinOpen} onClick={() => { if (!pinOpen) toBoard(Math.min(leadStep, 7), leadT); setPinOpen((x) => !x); }}>{pinOpen ? "접기 ∨" : "펼치기 ∧"}</button>
          </div>
          {pinOpen ? <div className={s.pinBody}>{live}</div> : null}
          </div>
          <div className={s.dock}>
            {restoreFail ? <p className="mj-error" role="alert">이전 대화를 불러오지 못했어요. <Button size="sm" variant="secondary" onClick={() => { setRestoreFail(false); setRestoreTry((n) => n + 1); }}>다시 불러오기</Button></p> : null}
            {restored && !asks.some((a) => a.past == null) ? (
              <div className={s.sugg} role="group" aria-label="이렇게 물어볼 수 있어요">
                {suggest.map((q) => <button key={q} type="button" className={s.chip} onClick={() => void ask(q)}>{q}</button>)}
              </div>
            ) : null}
            <form className={s.input} onSubmit={(e) => { e.preventDefault(); void ask(text, null, true); }}>
              <label className="mj-sr" htmlFor="pflow-in">재재에게 물을 말</label>
              <textarea id="pflow-in" rows={1} maxLength={1000} value={text} placeholder="궁금한 걸 물어보세요" onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void ask(text, null, true); } }} />
              {asking ? <span className={s.waitBtn} role="status" aria-label="답 기다리는 중"><i aria-hidden="true" /></span>
                : <button type="submit" className={s.sendBtn} disabled={!text.trim() || !restored} aria-label="보내기"><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M12 19V5M5 12l7-7 7 7" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" /></svg></button>}
            </form>
          </div>
        </section>
        {vSide && sideCard ? <VendorSide pid={pid} trade={vSide.trade} card={sideCard} back="진행으로" onBack={() => setVSide(null)} onFull={() => { setVOpen({ vendorId: vSide.vendorId, trade: vSide.trade }); setVSide(null); }} />
          : <ProjectBoard open={open} facts={facts} onHome={() => setWin({ kind: "edit" })} std={stdTotal} onStd={() => (std ? setStdOpen(true) : router.push(withTrade(`/projects/${pid}/standard`, multi ? active : null)))}
              vendors={boardVendors} onVendors={() => toBoard(2)} trades={tradeKeys.map((t) => { const x = ov.trades.find((y) => y.trade === t); return { trade: t, label: TRADE_WORD[t], now: stepOf(data, t), start: x?.start_date ?? null, end: x?.end_date ?? null, wait: waitOf(t), visitTask: visitTaskOf(t), days: planDays(t), set: schedule?.trades.find((d) => d.deal.trade === t)?.dates_state === "scheduled" }; })} active={active} onTrade={(t) => pickTrade(t as Trade)}
              onStep={(i, t) => toBoard(i, tradeKeys.find((k) => k === t))}
              period={per ? { start: per.start, end: per.end, days: per.work_days, final: per.kind === "final" } : null}
              onPlan={() => setWin({ kind: "plan" })} onDocs={() => setWin({ kind: "docs" })} onLog={() => setWin({ kind: "log" })} />}
      </div>
      {cancel ? (
        <CancelSheet open onClose={() => setCancel(null)} projectId={p.id} visitId={cancel.id} vendorName={cancel.name} request={cancel.request}
          onDone={() => { setDone((x) => [...x, `${cancel.name} ${cancel.request ? "요청" : "실측"}을 취소했어요`]); setCancel(null); startRefresh(() => router.refresh()); }} />
      ) : null}
      <VendorDialog pid={pid} open={vOpen} onClose={() => setVOpen(null)} busy={busy} act={act}
        pick={pickOf(vOpen?.trade ?? "dobae")} />
      {std ? <StandardDialog open={stdOpen} onClose={() => setStdOpen(false)} onPick={() => { setStdOpen(false); toBoard(2); }} data={std} pid={pid} locked={p.locked} basis={vendors?.standard_total ?? null} trade={multi ? active : undefined}
        onEdit={() => { setStdOpen(false); setWin({ kind: "edit" }); }} onPlan={() => { setStdOpen(false); setWin({ kind: "plan" }); }} /> : null}
      <Windows win={win} onClose={() => setWin(null)} onOpen={setWin} onStd={std ? () => { setWin(null); setStdOpen(true); } : undefined} onVendor={(vendorId) => { setWin(null); setVOpen({ vendorId, trade: active }); }}
        onBoard={(to) => { const q = to === "quotes" ? quotesTarget(tradeKeys, active) : { trade: active, step: 2 }; setWin(null); toBoard(q.step, q.trade); }} data={{ ...data.win, pid, projectId: p.id, today, locked: p.locked, schedule, scheduleFailed: !!data.scheduleFailed, startDate: p.startDate,
        mock: !!data.mock, projectName: p.shortName, sizeText: sizeLabel({ m2: p.areaM2, basis: p.areaBasis }), trades: tradeKeys, trade: active,
        warrantyMonths: cmp?.vendors.find((r) => r.visit_id === myDeal?.deal.visit_id)?.latest?.warranty_months ?? null }}
        onDone={(said) => { setWin(null); setDone((x) => [...x, said]); startRefresh(() => router.refresh()); }} />
    </div>
  );
}

// #321 재리뷰 2: 성공 여부를 돌려줘요
type Act = (key: string, fn: () => Promise<unknown>, said?: string) => Promise<boolean>;
const VISIT_WORD: Record<string, string> = { requested: "날짜 묻는 중", picked: "고른 날 보냄 · 업체 수락 기다림", booked: "실측 예정", visited: "다녀감 · 견적서 기다림", quoted: "견적서 옴" };

type Card = ProjectVendors["local"][number];
/** 보드 업체 줄(#197): 찾기 낱말로 거르고, AI 답에 나온 업체는 위로 올려 강조해요. 공정마다 3곳까지 담아요 */
/** 담기 · 빼기(업체 칸 · 대화 업체 카드가 같이 써요). 확정 · 실측 요청 · 남은 칸 규칙은 pickRule 그대로 */
function PickButton({ v, trade, pick, pid, busy, act, hint, round, onPicked }: { v: Card; trade: Trade; pick: PickState; pid: string; busy: string | null; act: Act; hint?: boolean; round?: boolean; /** 담은 뒤 날짜 줄 열기 */ onPicked?: () => void }) {
  if (pick.live.has(v.vendor_id)) return <span className={s.note}>요청함 ✓</span>;
  const rule = pickRule(v, pick);
  const can = v.state === "ok" ? rule : { add: false, remove: rule.remove };
  // #321 재리뷰 2: 담기가 실제로 됐을 때만 true
  const go = async (): Promise<boolean> => (can.add || can.remove) ? act(v.vendor_id, () => v.shortlisted ? call("DELETE", `/projects/${pid}/shortlist/${enc(v.vendor_id)}?trade=${trade}`) : call("POST", `/projects/${pid}/shortlist`, { trade, vendor_id: v.vendor_id }), `${TRADE_WORD[trade]} ${v.name}${v.shortlisted ? " 뺐어요" : " 골랐어요"}`) : false;
  // 12/4 멘토 피드백 7 · 9: '+' 대신 글 단추 '실측 요청'. 누르면 그 업체 날짜 줄이 바로 열려요(onPicked). 보내기 전에는 '날짜 고르는 중'
  if (round) return (
    <button type="button" className={[s.reqb, v.shortlisted ? s.reqbOn : ""].join(" ")} aria-pressed={!!v.shortlisted} aria-label={`${v.name} ${v.shortlisted ? "날짜 고르는 중 · 빼기" : "실측 요청"}`}
      disabled={busy === v.vendor_id || !(can.add || can.remove)} onClick={(e) => { e.stopPropagation(); const add = !v.shortlisted; void go().then((ok) => { if (ok && add) onPicked?.(); }); /* #321 재리뷰 2: 담기 실패 · 중복 차단이면 화면을 그대로 둬요 */ }}>{v.shortlisted ? "날짜 고르는 중" : "실측 요청"}</button>
  );
  return (
    <Button size="sm" variant={v.shortlisted ? "secondary" : "weak"} className={hint && can.add ? s.pickHint : undefined} busy={busy === v.vendor_id} disabled={!(can.add || can.remove)}
      onClick={() => (can.add || can.remove) && act(v.vendor_id, () => v.shortlisted ? call("DELETE", `/projects/${pid}/shortlist/${enc(v.vendor_id)}?trade=${trade}`) : call("POST", `/projects/${pid}/shortlist`, { trade, vendor_id: v.vendor_id }), `${TRADE_WORD[trade]} ${v.name}${v.shortlisted ? " 뺐어요" : " 골랐어요"}`)}>
      {v.shortlisted ? "빼기" : "실측 요청"}
    </Button>
  );
}

/** 업체 체크: 맞은 수와 빠진 것만(✓ 줄을 늘어놓지 않아요) */
function CheckLine({ ck }: { ck: { items: { key: string; label: string; ok: boolean }[]; n: number } }) {
  const miss = ck.items.filter((x) => !x.ok).map((x) => x.label);
  return (
    <span className={s.vck}>
      <b className={s.vckN3}>조건 {ck.n}/{ck.items.length}</b>
      {miss.length ? <span className={s.vckN}>빠짐: {miss.join(", ")}</span> : null}
    </span>
  );
}

function VendorRows({ list, query, hi, trade, pick, pid, busy, act, onOpen, sort, onSort, onPicked }: { list: Card[]; query: string; hi: string[]; trade: Trade; pick: PickState; pid: string; busy: string | null; act: Act; onOpen: (vendorId: string) => void; sort: SortKey; onSort: (k: SortKey) => void; onPicked?: () => void }) {
  const key = norm(query);
  // 정렬 · 필터(12/2 A안): 처음엔 가견적 낮은 순 · 필터 없음(정렬은 대화로도 바꿔서 위에서 받아요). 걸린 업체는 흐리게 뒤로, 담은 업체는 그대로
  const [on, setOn] = useState<FilterKey[]>([]);
  const found = list.filter((v) => !key || norm(`${v.name} ${v.sgg}`).includes(key));
  const view = viewCards(found, sort, on);
  const shown = [...view.cards].sort((a, b) => Number(hi.includes(b.vendor_id)) - Number(hi.includes(a.vendor_id)));
  const full = !pick.locked && pick.left <= 0;
  // 아직 하나도 안 담았으면 '담기' 단추를 테두리로 짚어 줘요(정석 피드백 9)
  const none = !list.some((v) => v.shortlisted);
  const first = useRef<HTMLDivElement>(null);
  const [all, setAll] = useState(false);
  // 강조가 바뀌면 그 업체가 보이게 옮겨요
  useEffect(() => { if (hi.length) first.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [hi]);
  if (!list.length) return <p className={s.note}>이 지역에 {TRADE_WORD[trade]} 가견적을 낸 업체가 아직 없어요.</p>;
  if (!shown.length) return <p className={s.note} role="status">찾는 업체가 없어요. 업체 이름이나 구 이름으로 찾아 주세요.</p>;
  const onKeys = on;
  // 공정별 체크리스트(12/2 3C): 그 공정에서 볼 3가지를 위에 두고, 업체마다 ✓ 맞춘 수로 견줘요
  const ckl = tradeChecklist(trade);
  return (
    <div className={s.vlist}>
      <p className={s.ckl}>{TRADE_WORD[trade]} 업체는 {ckl.items.map((x, i) => <span key={x.key}>{i ? ", " : ""}{x.label}</span>)}을 봐요.{ckl.why ? <span className={s.cklWhy}>{ckl.why}</span> : null}</p>
      <div className={s.srt} role="group" aria-label="정렬 · 필터">
        {SORTS.map(([k, l]) => <button key={k} type="button" aria-pressed={sort === k} className={sort === k ? `${s.chip} ${s.chipOn}` : s.chip} onClick={() => onSort(k)}>{l}</button>)}
        {FILTERS.map(([k, l]) => { const f = on.includes(k); return <button key={k} type="button" aria-pressed={f} className={f ? `${s.chip} ${s.chipF}` : s.chip} onClick={() => setOn((x) => (f ? x.filter((y) => y !== k) : [...x, k]))}>{l}</button>; })}
        <span className={s.srtN} role="status">{found.length}곳 중 {view.pass}곳</span>
      </div>
      <div className={s.vgrid}>
      {shown.slice(0, all ? shown.length : 8).map((v, i) => {
        const on = hi.includes(v.vendor_id);
        const ck = tradeChecks(trade, v);
        const dim = !passes(v, onKeys);
        const nope = stuckWhy(v.state, trade); // 담았지만 지금 못 하는 업체도 까닭을 같은 말로
        return (
          <div key={v.vendor_id} ref={on && i === 0 ? first : undefined} className={[s.vcard, v.shortlisted ? s.vcardOn : "", on ? s.vrowHi : "", dim ? s.vrowDim : ""].join(" ")}>
            <div className={s.vt}><b>{v.name}</b>{on ? <span className={s.hiTag}>재재가 말한 업체</span> : null}</div>
            <PickButton round v={v} trade={trade} pick={pick} pid={pid} busy={busy} act={act} hint={none} onPicked={onPicked} />
            <span className={s.vm}>{v.rating ? <><span className={s.star}>★</span> {v.rating} · </> : ""}리뷰 {v.review_count} · 시공 {v.done_count}</span>
            <CheckLine ck={ck} />
            <div className={s.vp}>
              {nope ? <span className={s.note}>{nope}</span> : <b className="mj-num">{v.estimate_total != null ? won(v.estimate_total) : "—"}</b>}
              <button type="button" className={s.info} onClick={() => onOpen(v.vendor_id)} aria-label={`${v.name} 자세히`}>자세히 ›</button>
            </div>
          </div>
        );
      })}
      </div>
      <p className={s.vcnt} role="status">{Math.max(MAX_PICK - pick.left, 0)}곳에 요청해요 · 공정마다 {MAX_PICK}곳까지</p>
      {pick.locked ? <p className={s.note}>{TRADE_WORD[trade]} 업체를 확정해서 더 담거나 뺄 수 없어요. 업체 정보는 볼 수 있어요.</p> : null}
      {shown.length > 8 ? <button type="button" className={s.boardLink} onClick={() => setAll((x) => !x)}>{all ? "접기" : `업체 ${shown.length - 8}곳 더 보기`}</button> : null}
      {full ? <p className={s.note}>{eunNeun(TRADE_WORD[trade])} {MAX_PICK}곳에 다 요청했어요. 4번째는 안 돼요 · 바꾸려면 하나를 빼 주세요.</p> : null}
    </div>
  );
}

/** 최종견적서(12/2 #286): 공정별 확정 · 최종 · 변경 · 합계(모두 서버 계산 엔진 값). 아직 안 온 공정은 '기다리는 중' */
function FinalQuotes({ pid, out }: { pid: string; out: ApiFinalQuotes }) {
  if (!out.rows.length) return null;
  const sign = (n: number) => (n === 0 ? "0원" : `${n > 0 ? "+" : "−"}${won(Math.abs(n))}`);
  return (
    <div className={s.card} aria-label="최종견적서">
      <h4>최종견적서 <span className={s.note}>부가세 포함 · 믿집 계산</span></h4>
      {out.rows.map((r) => (
        <div key={r.deal_id} className={`${s.vrow} ${s.vrowWrap}`}>
          <div className={s.vcol}><b>{TRADE_WORD[r.trade as Trade] ?? r.trade} · {r.vendor_name}</b><span className={s.note}>{r.final ? `확정 ${r.confirmed_total != null ? won(r.confirmed_total) : "—"} · 변경 ${r.change != null ? sign(r.change) : "—"}` : "최종견적서를 기다리는 중"}</span></div>
          <b className="mj-num">{r.final ? won(r.final.total) : "—"}</b>
          {/* 파일은 금액 아래 한 줄 전체(폰 360에서 금액과 겹치지 않게) */}
          {r.final?.files.length ? <div className={s.vfiles}>{r.final.files.map((f) => <FileRow key={f.file_id} name={f.filename} type={f.content_type} size={f.size} href={`/api/projects/${enc(pid)}/final-quotes/${enc(r.final!.id)}/files/${enc(f.file_id)}`} />)}</div> : null}
        </div>
      ))}
      {out.final_total != null ? <p className={s.note}>합계 <b className="mj-num">{won(out.final_total)}</b> · 확정 합계 {won(out.confirmed_total)}</p> : null}
      <p className={s.why}>추가 금액 · 하자는 업체와 직접 이야기해요. 믿집은 최종견적서만 모아 둬요.</p>
    </div>
  );
}

function PickCard({ pid, visitId, name, proposal, busy, act, onSel }: { pid: string; visitId: string; name: string; proposal: boolean; busy: string | null; act: Act; onSel?: (x: { day: string; half: Half; time?: string | null } | null) => void }) {
  const [pick, setPick] = useState<Pick | null>(null);
  const [failed, setFailed] = useState(false);
  const [sel, setSel] = useState<{ day: string; half: Half; time?: string | null } | null>(null);
  useEffect(() => { void call<Pick>("GET", `/projects/${pid}/visits/${enc(visitId)}`).then(setPick).catch(() => setFailed(true)); }, [pid, visitId]);
  // 업체가 보낸 날을 달력으로(팀 피드백 3)
  // 업체가 다른 날을 제안했으면(proposed) 제안한 반나절만 골라요. 영업일 전체를 보이면 제안 밖 날을 눌러 409가 나요(PickBoard와 같은 규칙)
  const offer = proposal && pick?.proposal ? pick.proposal.slots : null;
  const days = offer
    ? [...new Set(offer.map((x) => x.day))].sort().map((day) => ({ day, halves: (["am", "pm"] as Half[]).filter((h) => offer.some((x) => x.day === day && x.half === h)) }))
    : (pick?.days ?? []).map((d) => ({ day: d.day, halves: (["am", "pm"] as Half[]).filter((h) => d[h]) })).filter((d) => d.halves.length);
  return (
    <div className={s.card}>
      <h4>{name} · {offer ? "업체가 제안한 실측 날짜 고르기" : "실측 날짜 고르기"}</h4>
      {offer && pick?.proposal?.note ? <p className={s.why}>업체 말: {pick.proposal.note}</p> : null}
      <div className={s.vlist}>
        {days.length ? <HalfCalendar days={days} value={sel} onChange={(x) => { setSel(x); onSel?.(x); }} label={`${name} 실측 고를 수 있는 날`} /> : null}
        {failed ? <p className={s.note}>고를 수 있는 날을 불러오지 못했어요. 새로고침하거나 업체 채팅으로 물어봐 주세요.</p> : null}
        {pick && !days.length ? <p className={s.note}>고를 수 있는 날이 없어요. 업체 채팅으로 다른 날을 물어봐 주세요.</p> : null}
      </div>
      <Button size="sm" disabled={!sel} busy={busy === `p${visitId}`} onClick={() => sel && act(`p${visitId}`, async () => { const out = await call("POST", `/projects/${pid}/visits/${enc(visitId)}/${proposal ? "proposal/pick" : "pick"}`, { day: sel.day, half: sel.half }); await sendTimes(pid, [{ visit_id: visitId, day: sel.day, time: sel.time }]); return out; }, `${name}에 ${dateShort(sel.day)}${sel.time ? ` ${timeWord(sel.time)}` : ""}을 보냈어요. 시각은 업체 채팅으로 함께 갔어요`)}>
        {sel ? `${dateShort(sel.day)}${sel.time ? ` ${timeWord(sel.time)}` : ""}로 보내기` : "날짜와 시각을 골라 주세요"}
      </Button>
    </div>
  );
}

/** 실측 날짜 표(12/2 1A): 날짜를 낸 업체가 둘 넘으면 업체 줄 × 날짜 칸으로 한눈에 봐요. 칸마다 열린 반나절 단추,
 *  같은 반나절을 두 곳이 고르면 '겹침', 날짜 머리에 그날 고른 곳 수. 날짜 · 반나절은 서버 값(GET …/visits/{id}) 그대로 */
function PickTable({ pid, rows, value, onSel }: { pid: string; rows: { id: string; name: string }[]; value: Record<string, { day: string; half: Half; time?: string | null } | null>; onSel: (id: string, x: { day: string; half: Half; time?: string | null } | null) => void }) {
  const [got, setGot] = useState<Record<string, Pick | null> | null>(null);
  const [pop, setPop] = useState<{ id: string; name: string; day: string; at: HTMLElement } | null>(null);
  const close = useCallback(() => setPop(null), []);
  const key = rows.map((r) => r.id).join(",");
  useEffect(() => {
    let live = true;
    void Promise.all(key.split(",").map((id) => call<Pick>("GET", `/projects/${pid}/visits/${enc(id)}`).then((x) => [id, x] as const, () => [id, null] as const)))
      .then((xs) => { if (live) setGot(Object.fromEntries(xs)); });
    return () => { live = false; };
  }, [pid, key]);
  if (!got) return <p className={s.note} role="status">업체가 보낸 날짜를 불러오는 중이에요</p>;
  const open = (id: string, day: string, h: Half) => !!got[id]?.days.find((d) => d.day === day)?.[h];
  const days = [...new Set(rows.flatMap((r) => (got[r.id]?.days ?? []).filter((d) => d.am || d.pm).map((d) => d.day)))].sort();
  const picked = (day: string) => rows.filter((r) => value[r.id]?.day === day).length;
  // 12/4: 날짜만 골라요(시각은 업체와 채팅). 같은 날 두 곳이면 겹침
  const used = (id: string, day: string) => rows.flatMap((r) => (r.id !== id && value[r.id]?.day === day ? [value[r.id]!.half] : []));
  const clash = (id: string, day: string) => !!value[id] && used(id, day).includes(value[id]!.half);
  return (
    <div className={s.card}>
      <h4>업체 × 날짜로 실측 날짜 고르기</h4>
      <p className={s.note}>업체마다 &apos;가능&apos;을 눌러 날짜와 시각을 골라요. 하루에 두 곳까지 올 수 있고, 시각은 업체 채팅으로 함께 가요.</p>
      <div className={s.dayWrap}>
        <table className={s.dayTable}>
          <caption className="mj-sr">업체가 낸 실측 날짜(업체 줄 · 날짜 칸)</caption>
          <thead><tr><th scope="col">업체</th>{days.map((d) => <th key={d} scope="col">{dateShort(d)}{picked(d) ? <small className={s.dayN}>{picked(d)}곳</small> : null}</th>)}</tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <th scope="row">{r.name}{got[r.id] === null ? <small className={s.dayN}>못 불러옴</small> : null}</th>
                {days.map((d) => (
                  <td key={d}>
                    {(() => {
                      const hs = (["am", "pm"] as Half[]).filter((h) => open(r.id, d, h));
                      if (!hs.length) return null;
                      const on = value[r.id]?.day === d;
                      const bad = on && clash(r.id, d);
                      const t = on ? value[r.id]?.time : null;
                      return <button type="button" aria-pressed={on} aria-haspopup="dialog" aria-label={`${r.name} ${dateShort(d)}${t ? ` ${timeWord(t)}` : ""}${bad ? " · 겹침" : ""} · 시각 고르기`} className={[s.dayBtn, on ? s.dayOn : "", bad ? s.dayBad : ""].join(" ")} onClick={(e) => setPop({ id: r.id, name: r.name, day: d, at: e.currentTarget })}>{on ? `✓ ${t ? timeWord(t) : "골랐어요"}` : "가능"}{bad ? " · 겹침" : ""}</button>;
                    })()}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pop ? (
        <TimePop at={pop.at} title={`${pop.name} · ${dateShort(pop.day)}`} halves={(["am", "pm"] as Half[]).filter((h) => open(pop.id, pop.day, h))} taken={used(pop.id, pop.day)}
          value={value[pop.id]?.day === pop.day ? value[pop.id]?.time : null}
          onPick={(time, half) => { onSel(pop.id, { day: pop.day, half, time }); setPop(null); }}
          onClear={value[pop.id]?.day === pop.day ? () => { onSel(pop.id, null); setPop(null); } : undefined}
          onClose={close} />
      ) : null}
    </div>
  );
}
