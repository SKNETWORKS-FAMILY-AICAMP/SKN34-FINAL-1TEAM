"use client";
// 재재 보드 '실측' 칸에서 바로 실측 요청(2026-11-26 사용자: 요청 화면이 할 게 많고 불편해서 재재 화면 안으로).
// 공정(도배 · 목공)마다 따로 보내요(2026-11-26 팀 피드백 5: 목공을 담아도 도배만 요청되던 것).
// 담은 업체마다 그 업체가 등록한 영업일에서 반나절 하나를 고르면 그 업체에 보내요(안 고른 업체는 이번에 안 보내요).
// POST /projects/{id}/visits {trade, vendor_ids, picks}: 서버가 영업일 · 빈 반나절 · 한 집 같은 반나절(409)을 다시 봐요.
// 업체마다 달력 대신 한 장의 주간 표(업체 줄 × 날짜 칸)에서 골라요(12/1 B안 시안).
// 현장 정보 칸은 뺐어요(12/3 성민 피드백). 주차 · 엘리베이터 · 사진은 요청 뒤 업체 채팅으로 주고받아요.
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import type { DayPick } from "@/components/visit/OpenDayPicker";
import type { VisitDraft } from "@/lib/api/visit";
import { call, type Schemas } from "@/lib/backend/client";
import { dateShort, won } from "@/lib/format";
import { requestButton, requestSaid, sendable, stuckWhy } from "./boardLink";
import { WeekPick } from "./WeekPick";
import { sendTimes, timeWord } from "@/components/visit/TimePop";
import s from "./flow.module.css";

type Created = Schemas["VisitCreateOut"];
type Act = (key: string, fn: () => Promise<unknown>, said?: string | ((out: unknown) => string | null)) => Promise<void>;

export function BoardVisitRequest({ pid, trade, draft, stuck = [], today, busy, act }: { pid: string; trade: "dobae" | "mokgong" | "floor" | "tile"; draft: VisitDraft; stuck?: { vendor_id: string; state?: string | null }[]; today: string; busy: string | null; act: Act }) {
  const word = trade === "dobae" ? "도배" : trade === "floor" ? "마루" : trade === "tile" ? "타일" : "목공";
  const [days, setDays] = useState<Record<string, DayPick | null>>({});
  const [failed, setFailed] = useState<string | null>(null);
  // 담았지만 지금 요청할 수 없는 업체(안 해요 · 가견적 준비 중 · 두 번 답 없음)는 날짜 대신 까닭을 보이고 보내지 않아요(#291 리뷰)
  const why = new Map(stuck.map((v) => [v.vendor_id, stuckWhy(v.state, trade)]));
  const open = sendable(draft.vendors, stuck);
  const picks = open.flatMap((v) => (days[v.vendor_id] ? [{ vendor_id: v.vendor_id, name: v.name, ...days[v.vendor_id]! }] : []));
  // 같은 반나절에 업체 둘은 안 돼요(서버도 409). 보내기 전에 먼저 알려요
  const halves = picks.map((x) => `${x.day}-${x.half}`);
  const clash = new Set(halves).size !== halves.length;
  const lines = picks.map((x) => ({ vendor_id: x.vendor_id, text: `${x.name} ${dateShort(x.day)}${x.time ? ` ${timeWord(x.time)}` : ""}` }));
  // 요청할 수 있는 업체가 없으면 날짜 칸이 없으니 단추 대신 안내(#292)
  const btn = requestButton(open.length, picks.length, word);
  const send = () => act(`visit-req-${trade}`, async () => {
    setFailed(null);
    const out = await call<Created>("POST", `/projects/${pid}/visits`, { trade, vendor_ids: picks.map((x) => x.vendor_id), picks: picks.map(({ vendor_id, day, half }) => ({ vendor_id, day, half })) });
    if (out.failed.length) setFailed(`${out.failed.length}곳에는 보내지 못했어요. 업체 칸에서 다시 확인해 주세요.`);
    await sendTimes(pid, out.created.flatMap((c) => { const x = picks.find((p) => p.vendor_id === c.vendor_id); return x ? [{ visit_id: c.id, day: x.day, time: x.time }] : []; }));
    return out;
  }, (out) => { const line = requestSaid(lines, (out as Created).created); return line ? `${word} ${line}` : null; });
  // 12/4: 공사 날짜 표와 같은 모양(머리에 칩 · 제목 · 고른 수 · 보내기 단추)
  const action = btn.show ? <Button size="sm" disabled={!picks.length || clash} busy={busy === `visit-req-${trade}`} onClick={() => void send()}>{btn.label}</Button> : null;
  return (
    <div className={s.card}>
      {open.length ? <WeekPick pid={pid} today={today} value={days} head={{ step: "일정 1/2", title: `${word} 실측 날짜 맞추기`, action }}
        vendors={open.map((v) => ({ vendor_id: v.vendor_id, name: v.name, sub: v.estimate_total != null ? `${word} · 가견적 ${won(v.estimate_total)}` : word }))}
        onChange={(id, x) => setDays((d) => ({ ...d, [id]: x }))} /> : null}
      <p className={s.note}>업체 줄마다 &apos;가능&apos;을 눌러 날짜와 시각을 고르면 그 업체에 보내요. 시각은 업체 채팅으로 함께 가고, 업체가 수락하면 확정돼요.</p>
      {draft.vendors.filter((v) => why.has(v.vendor_id)).map((v) => (
        <p key={v.vendor_id} className={s.note}><b>{v.name}</b> · {why.get(v.vendor_id)} · 지금은 실측을 요청할 수 없어요. 업체 칸에서 빼 주세요.</p>
      ))}
      {clash ? <p className="mj-error" role="alert">그날은 다른 업체로 다 찼어요. 다른 날이나 시각을 골라 주세요.</p> : null}
      {failed ? <p className="mj-error" role="alert">{failed}</p> : null}
      {btn.show ? null : <p className={s.note} role="status">{btn.note}</p>}
    </div>
  );
}

type Group = { trade: "dobae" | "mokgong" | "floor" | "tile"; word: string; draft: VisitDraft; stuck: { vendor_id: string; state?: string | null }[] };

/** 실측 날짜 한 번에 맞추기(12/1 B안 시안 d126): 공정 여럿의 담은 업체를 한 표(업체 줄 × 날짜 칸)에 모아 고르고,
 *  한 번 누르면 공정마다 POST /projects/{id}/visits로 보내요. 같은 반나절 두 곳은 '시간 겹침'(서버도 409) */
export function AllVisitRequest({ pid, groups, today, busy, act }: { pid: string; groups: Group[]; today: string; busy: string | null; act: Act }) {
  const [days, setDays] = useState<Record<string, DayPick | null>>({});
  const [failed, setFailed] = useState<string | null>(null);
  const rows = groups.flatMap((g) => sendable(g.draft.vendors, g.stuck).map((v) => ({ ...v, trade: g.trade, word: g.word })));
  const stuck = groups.flatMap((g) => g.draft.vendors.filter((v) => g.stuck.some((x) => x.vendor_id === v.vendor_id)).map((v) => ({ v, why: stuckWhy(g.stuck.find((x) => x.vendor_id === v.vendor_id)?.state, g.trade), word: g.word })));
  const picks = rows.flatMap((v) => (days[v.vendor_id] ? [{ ...v, ...days[v.vendor_id]! }] : []));
  const halves = picks.map((x) => `${x.day}-${x.half}`);
  const clash = new Set(halves).size !== halves.length;
  const lines = picks.map((x) => ({ vendor_id: x.vendor_id, text: `${x.word} ${x.name} ${dateShort(x.day)}${x.time ? ` ${timeWord(x.time)}` : ""}` }));
  if (!rows.length) return <p className={s.note} role="status">지금 실측을 요청할 수 있는 업체가 없어요. 업체 단계에서 담아 주세요.</p>;
  const send = () => act("visit-req-all", async () => {
    setFailed(null);
    const out: Created = { created: [], failed: [] };
    for (const g of groups) {
      const mine = picks.filter((x) => x.trade === g.trade);
      if (!mine.length) continue;
      const r = await call<Created>("POST", `/projects/${pid}/visits`, { trade: g.trade, vendor_ids: mine.map((x) => x.vendor_id), picks: mine.map(({ vendor_id, day, half }) => ({ vendor_id, day, half })) });
      out.created.push(...r.created); out.failed.push(...r.failed);
    }
    if (out.failed.length) setFailed(`${out.failed.length}곳에는 보내지 못했어요. 업체 단계에서 다시 확인해 주세요.`);
    await sendTimes(pid, out.created.flatMap((c) => { const x = picks.find((p) => p.vendor_id === c.vendor_id); return x ? [{ visit_id: c.id, day: x.day, time: x.time }] : []; }));
    return out;
  }, (out) => requestSaid(lines, (out as Created).created));
  const action = <Button size="sm" disabled={!picks.length || clash} busy={busy === "visit-req-all"} onClick={() => void send()}>{picks.length ? `${picks.length}곳에 실측 요청 보내기` : "날짜를 골라 주세요"}</Button>;
  return (
    <div className={s.card}>
      <WeekPick pid={pid} today={today} value={days} head={{ step: "일정 1/2", title: "실측 날짜 한 번에 맞추기", action }}
        vendors={rows.map((v) => ({ vendor_id: v.vendor_id, name: v.name, sub: v.estimate_total != null ? `${v.word} · 가견적 ${won(v.estimate_total)}` : v.word }))}
        onChange={(id, x) => setDays((d) => ({ ...d, [id]: x }))} />
      <p className={s.note}>담은 업체 {rows.length}곳을 한 표에 모았어요. 업체 줄마다 &apos;가능&apos;을 눌러 날짜와 시각을 고르면 그 업체에 보내요. 시각은 업체 채팅으로 함께 가고, 업체가 수락하면 확정돼요.</p>
      {stuck.map(({ v, why, word }) => <p key={v.vendor_id} className={s.note}><b>{v.name}</b>({word}) · {why} · 지금은 실측을 요청할 수 없어요.</p>)}
      {clash ? <p className="mj-error" role="alert">그날은 다른 업체로 다 찼어요. 다른 날이나 시각을 골라 주세요.</p> : null}
      {failed ? <p className="mj-error" role="alert">{failed}</p> : null}
    </div>
  );
}
