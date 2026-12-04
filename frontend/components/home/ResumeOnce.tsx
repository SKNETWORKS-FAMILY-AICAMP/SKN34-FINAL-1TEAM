"use client";
// 로그인 뒤 기기에 둔 답 + 진행 중 공사면 /?resume=1로 와서 이어 하기 / 새 집 창을 한 번 열어요(C41).
// 홈은 로그인 전 · 뒤가 같은 화면이라(12/3 성민 피드백) 따로 단추 없이 창만 띄워요.
import { useState } from "react";
import { ResumeDialog } from "@/components/my/ResumeDialog";
import type { Ongoing } from "@/lib/guest/api";

export function ResumeOnce({ ongoing }: { ongoing: Ongoing }) {
  const [open, setOpen] = useState(true);
  return (
    <ResumeDialog open={open} onClose={() => setOpen(false)} newHref="/assistant?new=1"
      project={{ name: ongoing.name, short: ongoing.name.replace(" 아파트 ", " "), stepLabel: ongoing.step, href: ongoing.href ?? `/projects/${encodeURIComponent(ongoing.id)}/assistant` }} />
  );
}
