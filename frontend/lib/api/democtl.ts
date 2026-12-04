// 서버 쪽 읽기: 시연 조종(멘토 #22, 관리자). API가 꺼져 있으면(DEMO_CONTROL · production) 404라 null이에요.
import { serverGet, type Schemas as S } from "@/lib/backend/server";

export type DemoProject = S["DemoProjectOut"];
export type DemoBoard = S["DemoBoardOut"];
export type DemoRow = S["DemoRowOut"];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** 최근 공사(고객 이메일로 거르기). 시연 조종이 꺼져 있으면 null */
export async function listDemoProjects(email?: string) {
  const qs = email ? `?email=${encodeURIComponent(email)}` : "";
  return serverGet<DemoProject[]>(`/admin/demo/projects${qs}`);
}

export async function getDemoBoard(id: string) {
  return UUID.test(id) ? serverGet<DemoBoard>(`/admin/demo/projects/${encodeURIComponent(id)}`) : null;
}
