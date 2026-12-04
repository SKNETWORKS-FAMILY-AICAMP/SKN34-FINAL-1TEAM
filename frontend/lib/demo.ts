// 시연 계정. 시연 데이터는 backend app/demo.py가 만든다.
import type { Session } from "./types";

export const DEMO_EMAIL = "demo@mitjip.test";

/** 시연 고객으로 로그인했는지 (예시 값 채우기 같은 시연 도구를 보일 때) */
export const isDemo = (s: Session | null) => s?.role === "customer" && s.email === DEMO_EMAIL;

/** 시연 시나리오 3개(backend app/demo_scenarios.py가 이 이름으로 만든다). 업체 쪽 행동은 관리자 시연 조종(/admin/demo)에서 눌러요 */
export const SCENARIOS = [
  {
    title: "시나리오1 도배 처음부터",
    desc: "도배 3곳에 날짜를 골라 실측을 요청한 공사예요. 업체 수락 → 실측 → 견적서 → 확정 → 공사 날짜 → 최종견적서까지 이어 가요.",
    ctl: "실측 수락 · 실측함 · 실측 견적서 보냄 → (고객 확정) → 공사 날짜 제안 → (고객 수락) → 최종견적서 보냄",
  },
  {
    title: "시나리오2 목공·도배·마루",
    desc: "목공 · 도배 · 마루 공정마다 3곳 견적서가 와 있어요. 공정마다 한 곳을 확정하면 업체가 앞 공정이 끝난 뒤로 날짜를 내요.",
    ctl: "(고객이 공정마다 확정) → 공사 날짜 제안(목공 → 도배 → 마루) → (고객 수락) → 최종견적서 보냄",
  },
  {
    title: "시나리오3 업체가 안 왔어요",
    desc: "한 곳은 실측 날이 지났는데 오지 않았고, 한 곳은 답을 기다려요. 새 업체를 담아 다시 요청해요.",
    ctl: "(고객 '업체가 안 왔어요') · 답 없음 → (고객이 빈 칸에 새 업체 담기 · 요청) → 실측 수락",
  },
] as const;
