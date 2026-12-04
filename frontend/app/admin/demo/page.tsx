import Link from "next/link";
import { DemoControl } from "@/components/admin/DemoControl";
import { Main, PageHead } from "@/components/site/Frame";
import { adminGate } from "@/lib/api/admin";
import { getDemoBoard, listDemoProjects } from "@/lib/api/democtl";
import { DEMO_EMAIL, SCENARIOS } from "@/lib/demo";
import { tradeLabel } from "@/lib/labels";
import s from "./page.module.css";

export const metadata = { title: "시연 조종", robots: { index: false } };

const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

// 시연 조종(멘토 #22): 업체 쪽 행동(실측 날짜 보냄 · 수락 · 실측함 · 안 옴 · 답 없음 · 견적서 · 공사 날짜 · 최종견적서)을
// 단추로 일으켜요. 고객 화면은 다른 창(시연 고객)으로 열어 두고 이 화면은 관리자 창에서 눌러요. 메뉴에는 없어요.
// API가 꺼져 있으면(DEMO_CONTROL 없음 · production) 목록이 비어 꺼져 있다고만 보여요.
export default async function DemoControlPage({ searchParams }: { searchParams: Promise<{ p?: string | string[]; all?: string | string[] }> }) {
  await adminGate("/admin/demo");
  const sp = await searchParams;
  const all = one(sp.all) === "1";
  const list = await listDemoProjects(all ? undefined : DEMO_EMAIL);
  if (list === null) {
    return (
      <Main>
        <PageHead title="시연 조종" phoneTitle />
        <p className={s.off}>시연 조종이 꺼져 있어요. 로컬 시연 스택의 .env에 DEMO_CONTROL=true를 넣고 API를 다시 띄워 주세요.</p>
      </Main>
    );
  }
  const order = (t: string | null) => { const i = SCENARIOS.findIndex((x) => x.title === t); return i < 0 ? SCENARIOS.length : i; };
  // 시나리오 3개를 먼저, 그다음 최근 순
  const projects = [...list].sort((a, b) => order(a.title) - order(b.title));
  const pick = one(sp.p) ?? projects[0]?.id;
  const board = pick ? await getDemoBoard(pick) : null;
  const sc = SCENARIOS.find((x) => x.title === board?.project.title);
  const href = (id: string) => `/admin/demo?p=${encodeURIComponent(id)}${all ? "&all=1" : ""}`;

  return (
    <Main>
      <PageHead title="시연 조종" phoneTitle desc="업체가 할 일을 단추로 일으켜요. 고객 화면은 다른 창에서 새로 보면 바뀐 것이 보여요." />
      <div className={s.split}>
        <nav className={s.list} aria-label="조종할 공사">
          <p className={s.listHead}>
            <b>{all ? "모든 고객 공사" : "시연 고객 공사"}</b>
            <Link className={s.swap} href={all ? "/admin/demo" : "/admin/demo?all=1"}>{all ? "시연 고객만" : "모든 고객"}</Link>
          </p>
          {projects.length ? (
            <ul className={s.items}>
              {projects.map((p) => (
                <li key={p.id}>
                  <Link className={s.item} href={href(p.id)} aria-current={p.id === board?.project.id ? "page" : undefined}>
                    <b>{p.title ?? p.code}</b>
                    <span className={s.sub}>{p.trades.map(tradeLabel).join(" · ")} · {p.code}{all ? ` · ${p.owner_name}` : ""}</span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className={s.sub}>공사가 없어요. backend에서 python -m app.demo_scenarios로 시연 데이터를 만들어 주세요.</p>
          )}
        </nav>
        <div className={s.main}>
          {board ? (
            <>
              <div className={s.ph}>
                <h2 className={s.pt}>{board.project.title ?? board.project.code}</h2>
                <p className={s.sub}>{board.project.owner_name} · {board.project.owner_email} · {board.project.code}</p>
                {sc ? <p className={s.flow}><b>순서</b> {sc.ctl}</p> : null}
              </div>
              <DemoControl key={board.project.id} initial={board} />
            </>
          ) : (
            <p className={s.sub}>왼쪽에서 공사를 골라 주세요.</p>
          )}
        </div>
      </div>
    </Main>
  );
}
