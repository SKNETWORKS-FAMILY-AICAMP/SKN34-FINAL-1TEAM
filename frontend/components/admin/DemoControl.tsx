"use client";
// 시연 조종 단추(멘토 #22): 공사의 업체별 줄마다 지금 누를 수 있는 업체 행동만 보여요.
// 누르면 POST /admin/demo/{visits|deals}/{id}/{행동} → 바뀐 줄을 받아 그대로 그리고, 한 일 · 고객 화면에서 이어 할 일을 알려요.
// 상태 전이 · 금액 · 날짜는 서버(업체 service · 계산 엔진)가 하고, 이 화면은 그리기만 해요.
import { useState } from "react";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import type { DemoBoard, DemoRow } from "@/lib/api/democtl";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { dateShort } from "@/lib/format";
import { tradeLabel } from "@/lib/labels";
import { enc, send } from "@/components/pro/send";
import s from "./demo.module.css";

const TONE: Record<string, BadgeTone> = {
  "업체 답 기다림": "wait",
  "업체 수락 기다림": "wait",
  "고객이 실측 날짜 고를 차례": "now",
  "업체가 다른 날 제안함": "now",
  "실측 확정": "ok",
  "실측 받음": "ok",
  "실측 견적서 보냄": "now",
  "업체 확정됨": "ok",
  "공사 날짜 기다림": "wait",
  "공사 날짜 정해짐": "ok",
  "공사 끝 · 고객 확인 기다림": "now",
  "공사 끝": "ok",
  "업체가 안 옴": "bad",
  "기한 지남": "bad",
  "업체가 못 받음": "bad",
};

function when(r: DemoRow) {
  if (r.kind === "visit") return r.day ? `실측 ${dateShort(r.day)}${r.half ? ` ${r.half}` : ""}` : null;
  if (!r.day) return null;
  return r.end && r.end !== r.day ? `공사 ${dateShort(r.day)} ~ ${dateShort(r.end)}` : `공사 ${dateShort(r.day)}`;
}

export function DemoControl({ initial }: { initial: DemoBoard }) {
  const [board, setBoard] = useState(initial);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);

  async function act(r: DemoRow, key: string) {
    setBusy(`${r.id}:${key}`);
    setNote(null);
    try {
      const out = await send<Schemas["DemoActOut"]>("POST", `/admin/demo/${r.kind}s/${enc(r.id)}/${enc(key)}`);
      setBoard(out.board);
      setNote({ ok: true, text: out.message });
    } catch (e) {
      setNote({ ok: false, text: errorText(e) });
      await reload(false);
    } finally {
      setBusy(null);
    }
  }

  /** 고객이 다른 창에서 누른 것까지 다시 읽어요 */
  async function reload(clear = true) {
    try {
      setBoard(await call<DemoBoard>("GET", `/admin/demo/projects/${enc(board.project.id)}`));
      if (clear) setNote(null);
    } catch (e) {
      setNote({ ok: false, text: errorText(e) });
    }
  }

  const trades = [...new Set(board.rows.map((r) => r.trade))];
  return (
    <div className={s.wrap}>
      <div className={s.bar}>
        <p className={note ? (note.ok ? s.ok : s.err) : s.hint} role="status" aria-live="polite">
          {note ? note.text : "단추는 지금 그 업체가 할 수 있는 일만 보여요."}
        </p>
        <Button variant="secondary" size="sm" disabled={busy !== null} onClick={() => reload()}>새로 불러오기</Button>
      </div>
      {trades.length ? trades.map((t) => (
        <section key={t} className={s.group} aria-labelledby={`dc-${t}`}>
          <h3 id={`dc-${t}`} className={s.gt}>{tradeLabel(t)}</h3>
          <ul className={s.rows}>
            {board.rows.filter((r) => r.trade === t).map((r) => (
              <li key={`${r.kind}-${r.id}`} className={s.row}>
                <div className={s.who}>
                  <b>{r.vendor_name}</b>
                  <span className={s.kind}>{r.kind === "visit" ? "실측 요청" : "확정 건"}</span>
                  <Badge tone={TONE[r.state] ?? "mute"}>{r.state}</Badge>
                  {when(r) ? <span className={s.when}>{when(r)}</span> : null}
                </div>
                {r.actions.length ? (
                  <div className={s.acts}>
                    {r.actions.map((a) => (
                      <div key={a.key} className={s.act}>
                        <Button
                          variant={a.key === "no_reply" || a.key === "no_show" ? "secondary" : "primary"}
                          size="sm"
                          busy={busy === `${r.id}:${a.key}`}
                          disabled={busy !== null}
                          onClick={() => act(r, a.key)}
                        >
                          {a.label}
                        </Button>
                        <span className={s.ah}>{a.hint}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className={s.wait}>지금은 고객 차례이거나 끝난 줄이에요.</p>
                )}
              </li>
            ))}
          </ul>
        </section>
      )) : <p className={s.wait}>아직 실측을 요청한 업체가 없어요. 고객 화면에서 업체를 담아 요청해 주세요.</p>}
    </div>
  );
}
