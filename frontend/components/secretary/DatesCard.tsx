"use client";
// 공사 날짜 한 번에 보기(12/2 시안 18): 공정마다 업체가 낸 공사 날짜를 한 축에 막대로 보고, 겹치지 않으면 'n곳 수락'.
// 날짜 · 겹침은 서버 값 그대로: 막대 칸은 proposal_days(수락 전, 계산 엔진이 펼친 날) · 공정표 days(수락한 공정),
// 겹침은 fit_pending(다른 공정이 낸 날짜까지 본 겹침), 할 수 있는 날은 fit_pending.start_from · end_by.
// 화면은 날짜를 계산하지 않고, 받은 날짜 글을 순서대로 놓기만 해요.
import { useState } from "react";
import type { ApiPlan } from "@/lib/api/project";
import type { ApiSchedule } from "@/lib/api/schedule";
import { dateShort } from "@/lib/format";
import { tradeLabel } from "@/lib/labels";
import { Button } from "@/components/ui/Button";
import { gwaWa, iGa } from "@/components/vendors/text";
import o from "./OrderCard.module.css";
import s from "./DatesCard.module.css";
import w from "./week.module.css";
import { DayTh, GridHead } from "./WeekPick";

export function DatesCard({ trades, schedule, plan, busy, onAccept, onOther }: {
  trades: string[]; schedule: ApiSchedule; plan: ApiPlan | null; busy: boolean;
  /** 수락 기다리는 날짜들(공정 순서). 버전을 이어 받으며 하나씩 수락해요 */
  onAccept: (items: { dealId: string; proposalId: string }[]) => void;
  /** 겹친 공정: 다른 날 요청 창으로 */
  onOther: (trade: string) => void;
}) {
  // 날짜 칸은 8개씩 넘겨 봐요(12/4: 날짜가 많으면 표 끝이 잘림). 넘기는 칸 수만 정하고 날짜는 받은 글 그대로예요
  const [page, setPage] = useState(0);
  const rows = trades.map((t) => {
    const dl = schedule.trades.find((x) => x.deal.trade === t) ?? null;
    const wait = dl?.dates_state === "proposed" && dl.proposal ? dl.proposal : null;
    const days = wait ? dl!.proposal_days ?? [] : dl?.dates_state === "scheduled" ? (plan?.days ?? []).filter((d) => d.trade === t).map((d) => d.day) : [];
    return { t, dl, wait, days, hit: wait ? dl?.fit_pending?.conflicts ?? [] : [] };
  });
  const pending = rows.filter((r) => r.wait);
  // 겹치거나 순서가 어긋나면(서버 fit) 뒤 공정이 날을 옮겨요: 앞 공정 · 이미 수락한 공정과 안 맞는 줄만 빨갛게
  const moves = (r: (typeof rows)[number]) => r.hit.filter((c) => trades.indexOf(c.trade) < trades.indexOf(r.t) || !pending.some((p) => p.t === c.trade));
  const marked = rows.map((r) => ({ ...r, bad: moves(r) }));
  if (!pending.length) return null;
  const axis = [...new Set(rows.flatMap((r) => r.days))].sort();
  const pages = Math.max(1, Math.ceil(axis.length / SPAN));
  const pg = Math.min(page, pages - 1);
  const view = axis.slice(pg * SPAN, pg * SPAN + SPAN);
  const bad = marked.find((r) => r.bad.length);
  // 12/4 피드백 시안: 실측 날짜 표와 같은 모양(업체 줄 × 날짜 칸). 칸은 받은 날짜 글만 놓아요(날짜 계산 없음)
  const okN = marked.filter((r) => r.days.length && !r.bad.length).length;
  return (
    <div className={o.card}>
      <GridHead step="일정 2/2" title="공사 날짜 한 번에 맞추기" count={`맞는 공정 ${okN}/${rows.length}`}
        action={<Button size="sm" busy={busy} disabled={!!bad} onClick={() => onAccept(pending.map((r) => ({ dealId: r.dl!.deal.id, proposalId: r.wait!.id })))}>공사 날짜 {pending.length}곳 수락</Button>} />
      {pages > 1 ? (
        <div className={w.top}>
          <b className="mj-num">{dateShort(view[0])} ~ {dateShort(view[view.length - 1])}</b>
          <span className={w.nav}>
            <button type="button" disabled={pg === 0} onClick={() => setPage(pg - 1)} aria-label="앞 날짜">‹</button>
            <button type="button" disabled={pg >= pages - 1} onClick={() => setPage(pg + 1)} aria-label="다음 날짜">›</button>
          </span>
        </div>
      ) : null}
      <div className={w.scroll}>
        <table className={`${w.table} ${s.table}`} style={{ minWidth: `${110 + view.length * 56}px` }}>
          <caption className="mj-sr">공정 줄 · 날짜 칸으로 업체가 낸 공사 날짜 보기</caption>
          <thead><tr><th scope="col">업체</th>{view.map((d) => <DayTh key={d} day={d} />)}</tr></thead>
          <tbody>
            {marked.map((r, j) => {
              const label = !r.dl ? "업체 확정 전" : !r.days.length ? "날짜 기다림" : r.bad.length ? `✕ ${gwaWa(r.bad.map((c) => tradeLabel(c.trade)).join(" · "))} 안 맞음` : !r.wait ? "✓ 수락함" : j === 0 ? "✓ 첫 공정" : "✓ 안 겹침";
              const cell = r.bad.length ? s.cBad : !r.wait ? s.cOk : s.cOn;
              return (
                <tr key={r.t}>
                  <th scope="row"><b>{r.dl?.deal.vendor_name ?? tradeLabel(r.t)}</b><small>{tradeLabel(r.t)} · <span className={r.bad.length ? s.no : s.ok}>{label}</span></small></th>
                  {r.days.length && !r.days.some((d) => view.includes(d)) ? (
                    <td colSpan={view.length} className={w.rowNote}>{r.days.some((d) => d > view[view.length - 1]) ? "다음 날짜에 있어요 · › 로 넘겨 봐요" : "앞 날짜에 있어요 · ‹ 로 넘겨 봐요"}</td>
                  ) : view.map((d) => (
                    <td key={d}>{r.days.includes(d) ? <span className={`${s.cell} ${cell}`} aria-label={`${tradeLabel(r.t)} ${dateShort(d)} 공사`}>{tradeLabel(r.t)}<small>{r.bad.length ? "겹침" : r.wait ? "낸 날" : "✓ 확정"}</small></span> : <span className={w.none} aria-hidden="true" />}</td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {bad?.dl ? (
        <div className={s.alt}>
          <span>{iGa(bad.dl.deal.vendor_name)} 낸 날</span>
          {bad.wait ? <span className={`${s.chip} ${s.chipBad}`}>{dateShort(bad.wait.start)} ~ {dateShort(bad.wait.end)}<small>✕ {gwaWa(tradeLabel(bad.bad[0].trade))} 겹치거나 앞서요</small></span> : null}
          <button type="button" className={s.chip} onClick={() => onOther(bad.t)}>다른 날 요청 ›<small>{fitText(bad.dl.fit_pending)}</small></button>
        </div>
      ) : null}
      <p className={o.foot}>
        <span className={bad ? s.no : s.ok}>{bad ? `✕ ${tradeLabel(bad.t)} 날짜가 다른 공정과 안 맞아요 · 다른 날을 요청해요` : trades.length > 1 ? "겹치는 날 없음 · 순서대로예요" : "날짜 확인"}</span>
        {trades.includes("floor") ? <span>마루는 다른 공사와 같은 날 하지 않아요</span> : null}
      </p>
    </div>
  );
}

/** 겹치지 않게 할 수 있는 날(서버 fit_pending 그대로) */
const SPAN = 8;

function fitText(f: { start_from: string | null; end_by: string | null } | null | undefined): string {
  if (f?.start_from && f.end_by) return `${dateShort(f.start_from)} ~ ${dateShort(f.end_by)} 사이면 안 겹쳐요`;
  if (f?.start_from) return `${dateShort(f.start_from)}부터면 안 겹쳐요`;
  if (f?.end_by) return `${dateShort(f.end_by)}까지 끝나면 안 겹쳐요`;
  return "업체에 다른 날을 물어봐요";
}
