"use client";
// 실측 시각 고르기 작은 창(12/4): 날짜 칸의 '가능'을 누르면 칸 위에 떠요(표 칸은 그대로).
// 시각은 업체 영업 반나절 안에서만 보여요(앞 반나절 9~11시 · 뒤 반나절 13~17시). 서버에는 그 반나절을 보내고,
// 고른 시각은 요청을 보낸 뒤 그 업체 채팅에 한 줄로 남겨요. 업체가 어렵다고 하면 채팅이나 '다른 날 제안'으로 맞춰요.
import { useEffect, useRef, useState } from "react";
import { call } from "@/lib/backend/client";
import { dateShort } from "@/lib/format";
import s from "./TimePop.module.css";

type Half = "am" | "pm";
export const TIMES: Record<Half, string[]> = { am: ["09:00", "10:00", "11:00"], pm: ["13:00", "14:00", "15:00", "16:00", "17:00"] };
export const timeWord = (t: string) => `${Number(t.slice(0, 2))}시`;
export const halfOf = (t: string): Half => (Number(t.slice(0, 2)) < 12 ? "am" : "pm");
const W = 260;

export function TimePop({ at, title, halves, taken = [], value, onPick, onClear, onClose }: {
  /** 누른 단추(창을 그 아래에 띄우고, 스크롤하면 따라가요) */
  at: HTMLElement;
  title: string;
  /** 그날 업체가 받는 반나절 */
  halves: Half[];
  /** 그날 다른 업체가 쓴 반나절(그 시각은 못 골라요) */
  taken?: string[];
  value?: string | null;
  onPick: (time: string, half: Half) => void;
  onClear?: () => void;
  onClose: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [r, setR] = useState(() => at.getBoundingClientRect());
  useEffect(() => {
    box.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus({ preventScroll: true });
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    const down = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node) && !at.contains(e.target as Node)) onClose(); };
    const move = () => setR(at.getBoundingClientRect());
    document.addEventListener("keydown", key);
    document.addEventListener("mousedown", down);
    window.addEventListener("scroll", move, true);
    window.addEventListener("resize", move);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("mousedown", down);
      window.removeEventListener("scroll", move, true);
      window.removeEventListener("resize", move);
    };
  }, [at, onClose]);
  const vw = typeof window === "undefined" ? 1440 : window.innerWidth;
  const vh = typeof window === "undefined" ? 900 : window.innerHeight;
  const left = Math.min(Math.max(8, r.left + r.width / 2 - W / 2), vw - W - 8);
  const below = r.bottom + 260 < vh;
  return (
    <div ref={box} className={s.pop} role="dialog" aria-label={`${title} 시각 고르기`}
      style={{ left, width: W, ...(below ? { top: r.bottom + 6 } : { bottom: vh - r.top + 6 }) }}>
      <p className={s.title}><b>{title}</b><button type="button" className={s.x} aria-label="닫기" onClick={onClose}>×</button></p>
      <TimeGrid halves={halves} taken={taken} value={value} onPick={onPick} />
      <p className={s.note}>고른 시각은 업체 채팅으로 함께 가요. 업체가 어렵다고 하면 채팅으로 맞춰요.</p>
      {onClear ? <button type="button" className={s.clear} onClick={onClear}>이 날 빼기</button> : null}
    </div>
  );
}

/** 시각 단추 줄(작은 창 · 일정 바꾸기 시트가 같이 써요). 업체가 받는 반나절의 시각만, 다른 업체가 쓴 반나절은 막아요 */
export function TimeGrid({ halves, taken = [], closed = [], value, onPick }: { halves: Half[]; taken?: string[]; closed?: Half[]; value?: string | null; onPick: (time: string, half: Half) => void }) {
  const times = (["am", "pm"] as Half[]).filter((h) => halves.includes(h) || closed.includes(h)).flatMap((h) => TIMES[h]);
  return (
    <div className={s.grid} role="group" aria-label="시각">
      {times.map((t) => {
        const h = halfOf(t);
        const why = taken.includes(h) ? "다른 업체" : closed.includes(h) && !halves.includes(h) ? "마감" : null;
        const on = value === t;
        return (
          <button key={t} type="button" disabled={!!why} aria-pressed={on} className={on ? `${s.t} ${s.on}` : s.t}
            aria-label={`${timeWord(t)}${why ? ` · ${why}` : ""}`} onClick={() => onPick(t, h)}>
            <span className="mj-num">{timeWord(t)}</span>{why ? <small>{why}</small> : null}
          </button>
        );
      })}
    </div>
  );
}

/** 요청 · 날짜를 보낸 뒤 업체마다 고른 시각을 그 업체 채팅에 한 줄로 남겨요(실패해도 요청은 그대로) */
export async function sendTimes(pid: string, items: { visit_id: string; day: string; time?: string | null }[]): Promise<number> {
  let n = 0;
  for (const x of items) {
    if (!x.time) continue;
    try {
      const v = await call<{ thread_id: string | null }>("GET", `/projects/${encodeURIComponent(pid)}/visits/${encodeURIComponent(x.visit_id)}`);
      if (!v.thread_id) continue;
      await call("POST", `/threads/${encodeURIComponent(v.thread_id)}/messages`, {
        client_key: crypto.randomUUID(),
        kind: "text",
        body: `실측 희망 시각: ${dateShort(x.day)} ${timeWord(x.time)}. 이 시각에 오실 수 있는지 알려 주세요. 어려우면 편한 시각을 말씀해 주세요.`,
      });
      n += 1;
    } catch { /* 채팅 한 줄이 안 가도 요청은 보냈어요 */ }
  }
  return n;
}
