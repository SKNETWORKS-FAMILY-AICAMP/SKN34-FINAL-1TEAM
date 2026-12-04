"use client";
// 내 공사(로그인, 12/4 시안): 진행 중 공사마다 큰 카드 하나 — 지금 할 일 · 공정별 진행 8칸 · 고른 공정의 단계별 내용 · 최근 진행.
// 오른쪽 열은 끝난 공사. 단계 · 할 일 · 업체 상태 · 기록은 API 값 그대로이고, 날짜 계산은 하지 않아요.
import Link from "next/link";
import { useState } from "react";
import type { ApiLogItem, ApiMyProject } from "@/lib/api/schedule";
import { dateSeoul, dateShort } from "@/lib/format";
import { stepIndex } from "@/lib/guest/info";
import { gradeLabel, sizeLabel, TRADE_ORDER, tradeLabel, visitState } from "@/lib/labels";
import { logLines } from "@/components/project/logText";
import { PLAN_STEPS } from "@/components/secretary/Plan";
import s from "./myBoard.module.css";

export type BoardProject = { p: ApiMyProject; name: string; log: ApiLogItem[] | null };

const at = (t: string) => (TRADE_ORDER as readonly string[]).indexOf(t);
const sorted = (p: ApiMyProject) => [...p.trade_steps].sort((a, b) => at(a.trade) - at(b.trade));
const base = (p: ApiMyProject) => `/projects/${encodeURIComponent(p.id)}/assistant`;

/** 공정 한 단계 설명: 담은 업체 · 업체 상태처럼 API에 있는 값만 넣어요 */
function stepText(p: ApiMyProject, trade: string, i: number, done: boolean): string {
  const vs = p.vendors.filter((v) => v.trade === trade);
  const names = vs.map((v) => v.vendor_name).join(" · ");
  switch (i) {
    case 0: return `${[sizeLabel(p.size), trade === "dobae" ? gradeLabel(p.grades.dobae) : null].filter(Boolean).join(" · ")} 기준으로 공사 범위를 정${done ? "했어요" : "해요"}.`;
    case 1: return done ? "시장견적서로 줄별 내역을 받았어요." : "시장견적서로 줄별 내역을 받아요.";
    case 2: return vs.length ? `${names} ${vs.length}곳 담음.` : "공정마다 3곳까지 담아요.";
    case 3: return vs.length ? vs.map((v) => `${v.vendor_name} ${visitState(v.status, "customer").label}`).join(" · ") : "담은 업체와 실측 날짜를 맞춰요.";
    case 4: return "실측 견적서가 오면 시장견적서와 나란히 비교해요.";
    case 5: return "업체가 공사 날짜를 내면 공정 순서대로 맞춰요.";
    case 6: return "정한 날에 업체가 공사해요.";
    default: return "끝을 확인하고 리뷰를 남겨요.";
  }
}

function Live({ c }: { c: BoardProject }) {
  const { p } = c;
  const tracks = sorted(p);
  const todo = p.todo?.text ? p.todo : null;
  const [sel, setSel] = useState<string>(todo?.trade && tracks.some((t) => t.trade === todo.trade) ? todo.trade : tracks[0]?.trade ?? "");
  const made = dateShort(dateSeoul(p.created_at));
  const meta = [p.apt_name, `${made} 시작`, sizeLabel(p.size), p.trades.includes("dobae") ? gradeLabel(p.grades.dobae) : null].filter(Boolean).join(" · ");
  const todoVendors = todo?.trade ? p.vendors.filter((v) => v.trade === todo.trade) : [];
  const track = tracks.find((t) => t.trade === sel);
  const now = track ? stepIndex(track.current) : 0;
  const lines = logLines(c.log ?? []).reverse().slice(0, 5);
  const tradeOf = new Map((c.log ?? []).map((x) => [x.at, x.trade]));
  return (
    <article className={s.card} aria-labelledby={`mb-${p.id}`}>
      <div className={s.top}>
        <div>
          <p className={s.live}>진행 중</p>
          <h2 id={`mb-${p.id}`} className={s.title}>{c.name}</h2>
          <p className={`${s.meta} mj-num`}>{meta}</p>
        </div>
        <Link className={s.more} href={base(p)}>현황 보기 ›</Link>
      </div>

      <div className={s.todo}>
        <div className={s.todoText}>
          <small>지금 할 일</small>
          <b>{todo ? `${todo.text}${todo.trade && !todo.text.includes(tradeLabel(todo.trade)) ? ` · ${tradeLabel(todo.trade)}` : ""}` : "재재와 다음 할 일을 이어가요"}</b>
          {todoVendors.length ? (
            <p className={s.todoVendors}>
              {todoVendors.map((v) => <span key={`${v.trade}-${v.vendor_name}`}><b>{v.vendor_name}</b> <em className={v.status === "chosen" ? s.ok : undefined}>{visitState(v.status, "customer").label}</em></span>)}
            </p>
          ) : null}
        </div>
        <Link className={`mj-btn mj-btn-pri ${s.todoBtn}`} href={todo?.link ?? base(p)}>{todo?.action ?? "이어서 하기"}</Link>
      </div>

      <section className={s.grid} aria-labelledby={`mg-${p.id}`}>
        <div className={s.gridHead}>
          <h3 id={`mg-${p.id}`}>공정별 진행</h3>
          <small>공정을 누르면 단계별 내용이 보여요</small>
        </div>
        <div className={s.table}>
          <div className={s.row} aria-hidden="true">
            <span className={s.corner} />
            {PLAN_STEPS.map((x, i) => <span key={x} className={s.colHead}><i className="mj-num">{i + 1}</i> {x}</span>)}
          </div>
          {tracks.map((t) => {
            const n = stepIndex(t.current);
            const on = t.trade === sel;
            return (
              <button key={t.trade} type="button" className={on ? `${s.row} ${s.rowOn}` : s.row} aria-pressed={on} aria-label={`${tradeLabel(t.trade)} ${Math.min(n + 1, 8)}/8 · 지금 ${PLAN_STEPS[Math.min(n, 7)]} · 단계별 내용 보기`} onClick={() => setSel(t.trade)}>
                <span className={s.rowHead} aria-hidden="true"><b>{tradeLabel(t.trade)}</b><small className="mj-num">{Math.min(n + 1, 8)}/8</small></span>
                {PLAN_STEPS.map((x, i) => (
                  <span key={x} aria-hidden="true" className={i < n ? `${s.cell} ${s.done}` : i === n ? `${s.cell} ${s.cur}` : s.cell}>
                    {i < n ? <>✓{i < 2 ? <small className="mj-num">{made}</small> : null}</> : i === n ? <>{x}<small>진행 중</small></> : null}
                  </span>
                ))}
              </button>
            );
          })}
        </div>
      </section>

      <div className={s.bottom}>
        <section aria-labelledby={`ms-${p.id}`}>
          <h3 id={`ms-${p.id}`} className={s.h3}>{tradeLabel(sel)} · 단계별 내용</h3>
          <ol className={s.steps}>
            {PLAN_STEPS.map((x, i) => (
              <li key={x} className={i < now ? s.sDone : i === now ? s.sNow : undefined}>
                <span className={s.dot} aria-hidden="true">{i < now ? "✓" : i + 1}</span>
                <div>
                  <b>{i + 1}. {x}</b>
                  <p>{stepText(p, sel, i, i < now)}</p>
                </div>
                <small className="mj-num">{i === now ? "지금" : i < now && i < 2 ? made : ""}</small>
              </li>
            ))}
          </ol>
        </section>
        <section aria-labelledby={`ml-${p.id}`}>
          <h3 id={`ml-${p.id}`} className={s.h3}>최근 진행</h3>
          {lines.length ? (
            <ol className={s.log}>
              {lines.map((x) => {
                const tr = tradeOf.get(x.at);
                return (
                  <li key={x.key}>
                    <time className="mj-num" dateTime={x.at}>{x.time}</time>
                    <div><p>{x.text}</p><small>{tr ? tradeLabel(tr) : "전체"}</small></div>
                  </li>
                );
              })}
            </ol>
          ) : <p className={s.empty}>실측을 요청하면 여기에 한 줄씩 쌓여요</p>}
        </section>
      </div>
    </article>
  );
}

function Past({ p, name }: { p: ApiMyProject; name: string }) {
  const chosen = p.vendors.filter((v) => v.status === "chosen");
  return (
    <article className={s.past} aria-label={name}>
      <div className={s.pastTop}><b>{name}</b><small>공사 끝</small></div>
      <p className={`${s.meta} mj-num`}>{[dateShort(dateSeoul(p.created_at)) + " 시작", sizeLabel(p.size)].join(" · ")}</p>
      {sorted(p).map((t) => (
        <p key={t.trade} className={s.pastBar}><b>{tradeLabel(t.trade)}</b><span aria-hidden="true">{PLAN_STEPS.map((x) => <i key={x} />)}</span><small className="mj-num">8/8 완료</small></p>
      ))}
      <p className={s.pastText}>공사가 끝났어요{chosen.length ? ` · 하자가 보이면 ${chosen.map((v) => v.vendor_name).join(" · ")}에 연락해요` : ""}</p>
      {chosen.map((v) => <p key={`${v.trade}-${v.vendor_name}`} className={s.pastVendor}>{v.vendor_name} <em>✓ 업체 확정</em></p>)}
      <Link className={s.more} href={base(p)}>현황 보기 ›</Link>
    </article>
  );
}

export function MyBoard({ live, past }: { live: BoardProject[]; past: { p: ApiMyProject; name: string }[] }) {
  return (
    <div className={past.length ? s.cols : undefined}>
      <div className={s.main}>
        {live.map((c) => <Live key={c.p.id} c={c} />)}
      </div>
      {past.length ? (
        <aside className={s.side} aria-label="지난 공사">
          <h2 className={s.sideT}>지난 공사</h2>
          {past.map((x) => <Past key={x.p.id} p={x.p} name={x.name} />)}
        </aside>
      ) : null}
    </div>
  );
}
