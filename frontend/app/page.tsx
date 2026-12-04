// / 홈(C01 로그인 전 · C40 로그인 뒤 · C41 이어 하기 · D10 웹).
// - 견본 숫자는 서버 계산 엔진 값이에요(lib/api/guest.ts, 1시간 둠). 못 받으면 견본 칸을 숨겨요.
// - 로그인 전 · 뒤 같은 화면이에요(12/3). 진행 중 공사가 있으면 맨 위 '진행 중' 띠(누르면 그 공사로)만 더해요.
//   로그인 뒤 기기 답 + 진행 중 공사면 /?resume=1로 와서 그 창이 바로 열려요(C41).
import { AppHeader } from "@/components/site/AppHeader";
import { Main } from "@/components/site/Frame";
import { TabBar } from "@/components/site/TabBar";
import { HomeLinks, ResumeStrip } from "@/components/home/HomeParts";
import { ResumeOnce } from "@/components/home/ResumeOnce";
import { HomeStart } from "@/components/home/HomeStart";
import { getSampleParts } from "@/lib/api/guest";
import type { Ongoing } from "@/lib/guest/api";
import { getRegions, listMyProjects, type ApiProjectItem } from "@/lib/api/project";
import { todaySeoul } from "@/lib/format";
import { projectName, stepName } from "@/lib/guest/info";
import { visitState } from "@/lib/labels";
import { MOCK_V3A } from "@/lib/mock/v3a/mode";
import { MOCK_ONGOING } from "@/lib/mock/v3a/project";
import { getSession } from "@/lib/session";
import s from "@/components/home/home.module.css";

/** 진행 중 공사 하나(가장 최근에 바뀐 것): 누르면 그 공사의 재재 화면으로 가요(#176 흐름) */
function ongoingOf(list: ApiProjectItem[]): (Ongoing & { status: string; href: string }) | null {
  const p = list.find((x) => x.phase !== "done");
  if (!p) return null;
  const mine = p.vendors.find((v) => v.next.who === "customer") ?? p.vendors[0];
  const status = mine ? `${mine.vendor_name} ${visitState(mine.status, "customer").label}` : p.todo?.text ?? stepName(p.current);
  const href = `/projects/${encodeURIComponent(p.id)}/assistant`;
  return { id: p.id, name: projectName(p.emd, p.region, p.trades, p.title), step: stepName(p.current), status, href };
}

export default async function Home({ searchParams }: { searchParams: Promise<{ bye?: string; mock?: string; resume?: string }> }) {
  const { bye, mock, resume } = await searchParams;
  const session = await getSession();
  const member = session?.role === "customer";
  // 개발 예시: /?mock=member로 로그인 뒤 홈(C40 · C41) 모양을 미리 봐요(운영에서는 꺼져요)
  const preview = MOCK_V3A && mock === "member";
  const ongoing = preview ? MOCK_ONGOING : member ? ongoingOf(await listMyProjects().catch(() => [])) : null;

  // 12/3 성민 피드백: 로그인 전 · 뒤 홈을 같은 화면으로(공사 타일 + '또는 말로' + 견본). 진행 중 공사가 있으면 위에 '진행 중' 띠 하나만 더해요
  const [regions, sample] = await Promise.all([getRegions().catch(() => []), getSampleParts()]);
  return (
    <>
      <AppHeader />
      <Main>
        {bye ? <p className={s.bye} role="status">탈퇴했어요.</p> : null}
        {ongoing ? <ResumeStrip name={ongoing.name} status={ongoing.status} href={ongoing.href} /> : null}
        {ongoing && resume === "1" ? <ResumeOnce ongoing={ongoing} /> : null}
        <HomeStart regions={regions} today={todaySeoul()} sample={sample} />
        <HomeLinks guest={!session && !preview} />
      </Main>
      <TabBar />
    </>
  );
}
