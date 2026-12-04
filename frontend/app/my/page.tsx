// /my — 내 공사(12/4 시안). 고객만. 진행 중 공사는 큰 카드(지금 할 일 · 공정별 8칸 · 단계별 내용 · 최근 진행),
// 끝난 공사는 오른쪽 '지난 공사' 열. 공사가 하나여도 재재 화면으로 바로 보내지 않아요('현황 보기 ›'로 가요). 이 고객 소식이 오면 다시 읽어요.
// 로그인 전(12/4)은 로그인 화면으로 보내지 않고 GuestMy(이 기기의 가입 전 공사 · 안내)를 보여요. 다른 역할은 그 역할 첫 화면으로.
import { AppHeader } from "@/components/site/AppHeader";
import { Main, PageHead } from "@/components/site/Frame";
import { TabBar } from "@/components/site/TabBar";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { GuestMy } from "@/components/my/GuestMy";
import { MyBoard } from "@/components/my/MyBoard";
import { LiveRefresh } from "@/components/schedule/LiveRefresh";
import { getProjectLog, listMyProjectsV3 } from "@/lib/api/schedule";
import { projectName } from "@/lib/guest/info";
import { mockSession, requireRoleV3b as requireRole } from "@/lib/mock/v3b/session";
import { getSession } from "@/lib/session";

export const metadata = { title: "내 공사" };

export default async function MyPage() {
  if (!(await getSession()) && !(await mockSession())) {
    return (
      <>
        <AppHeader phone={{ title: "내 공사" }} />
        <Main>
          <PageHead title="내 공사" />
          <GuestMy />
        </Main>
      </>
    );
  }
  await requireRole("customer", "/my");
  const mine = await listMyProjectsV3();
  const name = (p: (typeof mine)[number]) => projectName(p.emd, p.region, p.trades, p.title);
  const liveP = mine.filter((p) => p.phase !== "done");
  // 최근 진행은 진행 중 공사마다 기록 API(GET /projects/{id}/log) 그대로
  const live = await Promise.all(liveP.map(async (p) => ({ p, name: name(p), log: await getProjectLog(p.id).catch(() => null) })));
  const past = mine.filter((p) => p.phase === "done").map((p) => ({ p, name: name(p) }));

  return (
    <>
      <AppHeader phone={{ title: "내 공사" }} />
      <Main>
        <PageHead
          title="내 공사"
          desc={mine.length ? `${mine.length}건 · 최근에 바뀐 순서` : undefined}
        />
        {mine.length ? (
          <MyBoard live={live} past={past} />
        ) : (
          <EmptyState icon="home" title="아직 만든 공사가 없어요" action={<Button href="/start">인테리어 받기</Button>}>
            집 정보와 공정을 넣으면 시장견적서와 예상 공정표를 받아요
          </EmptyState>
        )}
      </Main>
      <TabBar />
      <LiveRefresh />
    </>
  );
}
