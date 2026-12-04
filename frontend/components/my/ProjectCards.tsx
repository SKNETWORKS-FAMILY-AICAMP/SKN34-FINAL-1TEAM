// 내 공사 카드(C42 폰 · D09 웹 2열): 공사 이름 · 아파트 · 공정별 8칸 · 업체 수 · 지금 할 일 · 채팅하러 가기.
// 카드 크기는 같게, 자세한 업체 상태는 업체 수 줄에 마우스를 올리면 보여요(11/30 멘토). 단계 · 할 일은 API 값 그대로예요.
import Link from "next/link";
import type { ApiMyProject } from "@/lib/api/schedule";
import type { BoardRow } from "@/lib/api/visit";
import { dateSeoul, dateShort } from "@/lib/format";
import { gradeLabel, sizeLabel, TRADE_ORDER, tradeLabel, visitState } from "@/lib/labels";
import { stepIndex } from "@/lib/guest/info";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { PROJECT_STEPS, Steps } from "@/components/ui/Steps";
import { Group, Small } from "@/components/project/Kit";
import { boardState } from "@/components/visit/text";
import { myVendorRows } from "@/components/secretary/boardLink";
import s from "./cards.module.css";

export type MyCard = { p: ApiMyProject; name: string; rows: BoardRow[] | null };

/** 업체 수 한 줄(멘토 12/1 #10): 담음 · 견적서 · 확정. 자세한 업체 상태는 마우스를 올리면 보여요 */
function vendorCount(c: MyCard, base: string): { text: string; detail: string } | null {
  const vs = c.p.vendors;
  if (!vs.length) return null;
  const quoted = vs.filter((v) => v.status === "quoted" || v.status === "chosen").length;
  const chosen = vs.filter((v) => v.status === "chosen").length;
  const detail = myVendorRows(base, vs, c.rows).map(({ vendor: v, row: r }) => `${tradeLabel(v.trade)} ${r?.vendor_name ?? v.vendor_name} · ${(r ? boardState(r) : visitState(v.status, "customer")).label}`).join(" / ");
  return { text: [`업체 ${vs.length}곳 담음`, quoted ? `견적서 ${quoted}곳` : null, chosen ? `확정 ${chosen}곳` : null].filter(Boolean).join(" · "), detail };
}

function Card({ c }: { c: MyCard }) {
  const { p } = c;
  const base = `/projects/${encodeURIComponent(p.id)}`;
  // 서버 단계 번호는 1부터, 칸은 0부터(#203). 공정이 둘 이상이면 공정마다 한 줄(목공 → 타일 → 마루 → 도배 순)
  const at = (t: string) => (TRADE_ORDER as readonly string[]).indexOf(t);
  const tracks = [...p.trade_steps].sort((a, b) => at(a.trade) - at(b.trade));
  // 구분 값은 지역 대신 아파트 이름(멘토 12/1 #10), 없으면 면적부터
  const small = [p.apt_name, sizeLabel(p.size), p.trades.includes("dobae") ? gradeLabel(p.grades.dobae) : null, `마지막 소식 ${dateShort(dateSeoul(p.updated_at))}`].filter(Boolean).join(" · ");
  const todo = p.todo && p.todo.text ? p.todo : null;
  const chat = `${base}/assistant`;
  const count = vendorCount(c, base);
  // 카드 전체가 재재 화면으로 가는 링크예요(멘토 #8). 단추는 '채팅하러 가기' 하나(멘토 #9)
  return (
    <li className={s.item}>
      <Group as="article" className={s.card}>
        <div className={s.head}>
          <h2 className={s.title}><Link className={s.name} href={chat}>{c.name}<Icon name="chevron-right" size={18} /></Link></h2>
          <Small>{small}</Small>
        </div>
        {/* 공정이 둘 이상이면 공정마다 한 줄(이름 · 8칸 막대 · n/8 · 지금 단계). 단계 글자 8개를 공정마다 되풀이하지 않아요 */}
        {tracks.length > 1
          ? (
            <ul className={s.mini} aria-label="공정별 단계">
              {tracks.map((t) => {
                const i = stepIndex(t.current);
                return (
                  <li key={t.trade}>
                    <b>{tradeLabel(t.trade)}</b>
                    <span className={s.miniBar} aria-hidden="true">{PROJECT_STEPS.map((x, k) => <i key={x.label} className={k < i ? s.mOk : k === i ? s.mOn : undefined} />)}</span>
                    <span className={s.miniNow}><span className="mj-num">{Math.min(i + 1, PROJECT_STEPS.length)}/{PROJECT_STEPS.length}</span> {PROJECT_STEPS[Math.min(i, PROJECT_STEPS.length - 1)]?.label}</span>
                  </li>
                );
              })}
            </ul>
          )
          : <Steps current={stepIndex(p.current)} />}
        <p className={s.count} title={count?.detail}>{count ? count.text : "아직 담은 업체가 없어요"}</p>
        <div className={s.todo}>
          <p className={s.todoText}>{todo?.text || "업체를 담을 차례예요"}</p>
          <div className={s.todoBtn}><Button size="sm" href={chat}>채팅하러 가기</Button></div>
        </div>
      </Group>
    </li>
  );
}

export function ProjectCards({ items }: { items: MyCard[] }) {
  return (
    <ul className={s.grid} aria-label="내 공사 목록">
      {items.map((c) => <Card key={c.p.id} c={c} />)}
    </ul>
  );
}
