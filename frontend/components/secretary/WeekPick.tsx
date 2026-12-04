"use client";
// 실측 날짜 한 장에서 맞추기(12/1 B안 시안 schedule.html): 업체 줄 × 날짜 8칸. 칸마다 그 업체가 받을 수 있는 날 '가능' 단추 하나,
// 못 받는 날은 빈칸. 12/4: '가능'을 누르면 작은 창(TimePop)에서 시각을 골라요(칸은 그대로). 고른 칸에는 시각이 보이고,
// 시각은 보낸 뒤 업체 채팅에 한 줄로 가요. 하루 두 곳까지(서버 반나절 둘), 그날 다른 업체가 쓴 반나절 시각은 못 골라요.
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { dateShort } from "@/lib/format";
import type { DayPick } from "@/components/visit/OpenDayPicker";
import { TimePop, timeWord } from "@/components/visit/TimePop";
import { freeHalf } from "./flowAll";
import s from "./week.module.css";

type Day = Schemas["VisitOpenDayOut"];
const SPAN = 8;

/** YYYY-MM-DD에서 n일 뒤(보는 칸 범위만 정해요) */
function plus(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

/** 일정 표 머리(12/4 피드백 시안: 실측 · 공사 날짜 표가 같은 모양): 검은 칩(일정 n/2) · 제목 · 고른 수 · 단추 */
export function GridHead({ step, title, count, action }: { step: string; title: string; count?: string; action?: ReactNode }) {
  return (
    <div className={s.head}>
      <span className={s.step}>{step}</span>
      <h4>{title}</h4>
      {count ? <span className={s.count}>{count}</span> : null}
      {action ? <span className={s.act}>{action}</span> : null}
    </div>
  );
}

/** 날짜 칸 머리: 위 요일 · 아래 날(일요일 빨강). dateShort 글을 나눠 써요(날짜 계산 없음) */
export function DayTh({ day }: { day: string }) {
  const [md, w] = dateShort(day).split("(");
  const wd = (w ?? "").replace(")", "");
  return <th scope="col" className={wd === "일" ? `${s.we} ${s.sun}` : wd === "토" ? s.we : undefined}><small>{wd}</small>{md.split(".")[1]}</th>;
}

export function WeekPick({ pid, vendors, today, value, onChange, head }: {
  /** 표 머리(칩 · 제목 · 단추). 주면 고른 수도 머리에 보여요 */
  head?: { step: string; title: string; action?: ReactNode };
  pid: string;
  vendors: { vendor_id: string; name: string; sub?: string }[];
  today: string;
  value: Record<string, DayPick | null>;
  onChange: (vendorId: string, x: DayPick | null) => void;
}) {
  const [got, setGot] = useState<Record<string, Day[] | string> | null>(null);
  const key = vendors.map((v) => v.vendor_id).join(",");
  useEffect(() => {
    let live = true;
    const q = new URLSearchParams({ start: plus(today, 1), end: plus(today, 42) });
    void Promise.all(key.split(",").filter(Boolean).map((id) =>
      call<Schemas["VisitOpenDaysOut"]>("GET", `/projects/${pid}/vendors/${encodeURIComponent(id)}/open-days?${q}`)
        .then((x) => [id, x.days] as const, (e) => [id, errorText(e)] as const)))
      .then((xs) => { if (live) setGot(Object.fromEntries(xs)); });
    return () => { live = false; };
  }, [pid, key, today]);
  // 첫 칸: 어느 업체든 받을 수 있는 가장 이른 날
  const first = got ? Object.values(got).flatMap((x) => (typeof x === "string" ? [] : x.map((d) => d.day))).sort()[0] ?? plus(today, 1) : null;
  const [start, setStart] = useState<string | null>(null);
  const [pop, setPop] = useState<{ id: string; name: string; day: string; at: HTMLElement } | null>(null);
  const close = useCallback(() => setPop(null), []);
  const from = start ?? first;
  if (!got || !from) return <p className={s.note} role="status">업체가 받을 수 있는 날을 불러오는 중이에요</p>;
  const days = Array.from({ length: SPAN }, (_, i) => plus(from, i));
  const open = (id: string, day: string) => { const x = got[id]; return typeof x === "string" ? [] : x.find((d) => d.day === day)?.halves ?? []; };
  // 그날 다른 업체가 쓴 반나절. 하루 두 곳까지는 서버에 다른 반나절로 보내고, 더는 겹침이에요
  const used = (id: string, day: string) => vendors.flatMap((v) => (v.vendor_id !== id && value[v.vendor_id]?.day === day ? [value[v.vendor_id]!.half] : []));
  const clash = (id: string, day: string) => {
    const mine = value[id];
    return mine?.day === day ? used(id, day).includes(mine.half) : freeHalf(open(id, day), used(id, day)) === null;
  };
  const n = vendors.filter((v) => value[v.vendor_id]).length;
  const first0 = first ?? from;
  return (
    <div className={s.wrap}>
      {head ? <GridHead step={head.step} title={head.title} count={`고른 날 ${n}/${vendors.length}`} action={head.action} /> : null}
      <div className={s.top}>
        <b className="mj-num">{dateShort(days[0])} ~ {dateShort(days[SPAN - 1])}</b>
        <span className={s.nav}>
          <button type="button" disabled={from <= first0} onClick={() => setStart(plus(from, -7))} aria-label="앞 주">‹</button>
          <button type="button" disabled={from >= plus(today, 35)} onClick={() => setStart(plus(from, 7))} aria-label="다음 주">›</button>
        </span>
      </div>
      <div className={s.scroll}>
        <table className={s.table}>
          <caption className="mj-sr">업체 줄 · 날짜 칸으로 실측 날짜 고르기</caption>
          <thead>
            <tr>
              <th scope="col">업체</th>
              {days.map((d) => <DayTh key={d} day={d} />)}
            </tr>
          </thead>
          <tbody>
            {vendors.map((v) => (
              <tr key={v.vendor_id}>
                <th scope="row"><b>{v.name}</b>{v.sub ? <small>{v.sub}</small> : null}{typeof got[v.vendor_id] === "string" ? <small className={s.bad}>못 불러왔어요</small> : null}</th>
                {/* 이 주에 받을 수 있는 날이 없으면 줄 하나로 알려요(시안: '희망일 뒤만 돼서 뺐어요' 줄) */}
                {typeof got[v.vendor_id] !== "string" && !days.some((d) => open(v.vendor_id, d).length) ? (
                  <td colSpan={SPAN} className={s.rowNote}>이 주에는 받을 수 있는 날이 없어요. › 로 다음 주를 봐 주세요.</td>
                ) : days.map((d) => {
                  const hs = open(v.vendor_id, d);
                  return (
                    <td key={d}>
                      {hs.length ? (() => {
                        const on = value[v.vendor_id]?.day === d;
                        const bad = clash(v.vendor_id, d);
                        return (
                          <button type="button" aria-pressed={on} aria-haspopup="dialog" aria-label={`${v.name} ${dateShort(d)}${on && value[v.vendor_id]?.time ? ` ${timeWord(value[v.vendor_id]!.time!)}` : ""}${bad ? " · 그날 다 참" : ""} · 시각 고르기`}
                            className={[s.slot, on ? s.on : "", bad ? s.clash : ""].join(" ")} onClick={(e) => setPop({ id: v.vendor_id, name: v.name, day: d, at: e.currentTarget })}>
                            {on ? (value[v.vendor_id]?.time ? <span className="mj-num">{timeWord(value[v.vendor_id]!.time!)}</span> : "✓") : "가능"}<small>{on ? (bad ? "그날 다 참" : "골랐어요") : bad ? "그날 다 참" : " "}</small>
                          </button>
                        );
                      })() : <span className={s.none} aria-hidden="true" />}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className={s.legend}><span className={s.lOn} />고른 날 · 시각 <span className={s.lBad} />그날 다른 업체로 다 참 <span className={s.lNone} />못 받는 날 · &apos;가능&apos;을 누르면 시각을 골라요 {head ? null : <b className="mj-num">고른 날 {n}/{vendors.length}</b>}</p>
      {pop ? (
        <TimePop at={pop.at} title={`${pop.name} · ${dateShort(pop.day)}`} halves={open(pop.id, pop.day)} taken={used(pop.id, pop.day)}
          value={value[pop.id]?.day === pop.day ? value[pop.id]?.time : null}
          onPick={(time, half) => { onChange(pop.id, { day: pop.day, half, time }); setPop(null); }}
          onClear={value[pop.id]?.day === pop.day ? () => { onChange(pop.id, null); setPop(null); } : undefined}
          onClose={close} />
      ) : null}
    </div>
  );
}
