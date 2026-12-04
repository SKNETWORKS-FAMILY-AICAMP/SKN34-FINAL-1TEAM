"use client";
// 실측 반나절 달력(2026-11-26 팀 피드백 3: '날짜 더 보기'로 줄이 길어지지 않게 달력에서 날을 누르고 오전 · 오후를 골라요).
// 서버가 준 날(days)만 누를 수 있어요. 달력 칸 자리(요일)만 화면에서 맞추고, 고를 수 있는 날은 계산하지 않아요.
// 11/29 점검: 한 달씩 '2026년 12월' 머리와 ‹ › 로 넘겨 봐요.
// 12/4: '가능' 날을 누르면 작은 창(TimePop)에서 시각을 골라요. 서버에는 그 시각의 반나절을 보내고, 시각은 업체 채팅으로 가요.
import { useCallback, useState } from "react";
import { dateShort, dayParts } from "@/lib/format";
import { TimePop, timeWord } from "./TimePop";
import s from "./HalfCalendar.module.css";

type Half = "am" | "pm";
export type CalDay = { day: string; halves: Half[] };
export type CalPick = { day: string; half: Half; time?: string | null };

const WEEK = ["일", "월", "화", "수", "목", "금", "토"];

const weekday = (iso: string) => new Date(`${iso}T00:00:00Z`).getUTCDay();
const pad = (n: number) => String(n).padStart(2, "0");

/** 첫 달 ~ 마지막 달 키(YYYY-MM) 목록 */
function monthKeys(from: string, to: string): string[] {
  const out: string[] = [];
  let [y, m] = from.split("-").map(Number);
  for (let key = `${y}-${pad(m)}`; key <= to; key = `${y}-${pad(m)}`) {
    out.push(key);
    if (++m > 12) { m = 1; y += 1; }
  }
  return out;
}

/** 한 달 칸(1일 앞 · 말일 뒤 빈칸은 요일 자리 맞춤) */
function monthCells(key: string): (string | null)[] {
  const [y, m] = key.split("-").map(Number);
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const cells: (string | null)[] = Array<string | null>(weekday(`${key}-01`)).fill(null);
  for (let d = 1; d <= last; d++) cells.push(`${key}-${pad(d)}`);
  while (cells.length % 7) cells.push(null);
  return cells;
}

export function HalfCalendar({ days, value, onChange, label }: { days: CalDay[]; value: CalPick | null; onChange: (v: CalPick | null) => void; label: string }) {
  const open = new Map(days.filter((x) => x.halves.length).map((x) => [x.day, x.halves]));
  const sorted = [...open.keys()].sort();
  const [shown, setShown] = useState<string | null>(null);
  const [pop, setPop] = useState<{ day: string; at: HTMLElement } | null>(null);
  const close = useCallback(() => setPop(null), []);
  if (!sorted.length) return null;
  const keys = monthKeys(sorted[0].slice(0, 7), sorted[sorted.length - 1].slice(0, 7));
  const want = shown ?? (value?.day ?? sorted[0]).slice(0, 7);
  const idx = Math.max(0, keys.indexOf(want));
  const key = keys[idx];
  const title = `${key.slice(0, 4)}년 ${Number(key.slice(5, 7))}월`;
  return (
    <div className={s.wrap}>
      <div className={s.nav}>
        <button type="button" className={s.navBtn} aria-label="이전 달" disabled={idx <= 0} onClick={() => setShown(keys[idx - 1])}>‹</button>
        <b className="mj-num" aria-live="polite">{title}</b>
        <button type="button" className={s.navBtn} aria-label="다음 달" disabled={idx >= keys.length - 1} onClick={() => setShown(keys[idx + 1])}>›</button>
      </div>
      <div className={s.week} aria-hidden="true">
        {WEEK.map((w, i) => <span key={w} className={i === 0 ? `${s.head} ${s.sun}` : i === 6 ? `${s.head} ${s.sat}` : s.head}>{w}</span>)}
      </div>
      <section className={s.month} aria-label={`${label} · ${title}`}>
        <div className={s.grid}>
          {monthCells(key).map((d, i) => {
            if (!d) return <span key={i} className={s.blank} aria-hidden="true" />;
            const x = dayParts(d);
            const hs = open.get(d);
            const wd = weekday(d);
            const tone = wd === 0 ? s.sunNum : wd === 6 ? s.satNum : "";
            if (!hs) return <span key={d} className={`${s.cell} ${tone}`} aria-label={`${x.m}월 ${x.d}일 고를 수 없음`}><span className="mj-num">{x.d}</span></span>;
            const picked = value?.day === d;
            return (
              <button key={d} type="button" aria-pressed={picked} aria-haspopup="dialog" aria-label={`${x.m}월 ${x.d}일 ${x.w}요일 가능${picked ? ` · ${value?.time ? timeWord(value.time) : ""} 고름` : ""} · 시각 고르기`}
                className={[s.cell, s.open, tone, picked ? `${s.on} ${s.picked}` : ""].join(" ")} onClick={(e) => setPop({ day: d, at: e.currentTarget })}>
                <span className="mj-num">{x.d}</span>
                <small className="mj-num">{picked ? (value?.time ? timeWord(value.time) : "✓") : "가능"}</small>
              </button>
            );
          })}
        </div>
      </section>
      <p className={s.note}>{value ? `${dayParts(value.day).m}월 ${dayParts(value.day).d}일 (${dayParts(value.day).w})${value.time ? ` ${timeWord(value.time)}` : ""}을 골랐어요. 시각은 업체 채팅으로 함께 가요.` : "‘가능’ 날을 누르면 시각을 골라요. 시각은 업체 채팅으로 함께 가요."}</p>
      {pop ? (
        <TimePop at={pop.at} title={dateShort(pop.day)} halves={open.get(pop.day) ?? []}
          value={value?.day === pop.day ? value.time : null}
          onPick={(time, half) => { onChange({ day: pop.day, half, time }); setPop(null); }}
          onClear={value?.day === pop.day ? () => { onChange(null); setPop(null); } : undefined}
          onClose={close} />
      ) : null}
    </div>
  );
}
