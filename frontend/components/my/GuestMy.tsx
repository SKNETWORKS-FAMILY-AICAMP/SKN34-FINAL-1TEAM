"use client";
// 로그인 전 '내 공사'(12/4): 로그인 화면으로 바로 보내지 않고, 이 기기에 둔 가입 전 답(mj_guest_v3)이 있으면 그 공사를 카드로,
// 없으면 내 공사에서 무엇을 보는지 세 줄과 시작 · 로그인 단추를 보여요. 서버에 묻지 않아요(답은 이 기기에만 있어요).
import { useEffect, useState } from "react";
import { JoinDialog } from "@/components/auth/JoinDialog";
import { Button } from "@/components/ui/Button";
import { readGuest, type GuestSaved } from "@/lib/guest/store";
import { sizeLabel } from "@/lib/labels";
import s from "./guestMy.module.css";

/** 가입 전 답에서 고른 공정 이름(도배 · 목공 · 마루) */
function tradesOf(i: GuestSaved["info"]): string[] {
  return [
    i.mok || (i.mokgong?.length ?? 0) > 0 ? "목공" : null,
    i.floor ? "마루" : null,
    i.dobae ? "도배" : null,
  ].filter((x): x is string => !!x);
}

export function GuestMy() {
  // 저장된 답은 브라우저에서만 읽어요(서버 그림과 어긋나지 않게 처음엔 '읽는 중')
  const [g, setG] = useState<GuestSaved | null | undefined>(undefined);
  const [join, setJoin] = useState(false);
  useEffect(() => { setG(readGuest()); }, []);
  if (g === undefined) return <p className={s.wait} role="status">이 기기에 둔 공사를 찾는 중이에요</p>;
  return (
    <>
      {g ? (
        <section className={s.card} aria-labelledby="gm-t">
          <small className={s.tag}>가입 전에 만든 공사 · 이 기기에만 있어요</small>
          <h2 id="gm-t">{g.info.title?.trim() || "내 집 공사"}</h2>
          <p className={s.meta}>{[g.info.emd || g.info.sgg, sizeLabel({ m2: g.info.area_m2, basis: g.info.area_basis }), tradesOf(g.info).join(" · ")].filter(Boolean).join(" · ")}</p>
          <p>로그인하면 넣은 답 그대로 내 공사로 저장되고, 재재와 업체 고르기 · 실측 날짜 잡기를 이어서 해요.</p>
          <div className={s.btns}>
            <Button size="lg" onClick={() => setJoin(true)}>로그인하고 대화 이어가기</Button>
            <Button size="lg" variant="secondary" href="/">답 고치기 · 시장견적서 보기</Button>
          </div>
        </section>
      ) : (
        <section className={s.card} aria-labelledby="gm-t">
          <h2 id="gm-t">로그인하면 내 공사를 여기서 봐요</h2>
          <ul className={s.list}>
            <li><b>시장견적서 · 업체 가견적</b>우리 집 조건으로 계산한 금액과 업체 가견적을 견줘요</li>
            <li><b>실측 · 공사 날짜</b>담은 업체의 날짜를 한 표에서 맞춰요</li>
            <li><b>재재와 대화</b>공정마다 지금 할 일을 알려 주고 궁금한 걸 물어요</li>
          </ul>
          <div className={s.btns}>
            <Button size="lg" href="/">인테리어 시작하기</Button>
            <Button size="lg" variant="secondary" href="/login?next=%2Fmy">로그인</Button>
          </div>
        </section>
      )}
      <JoinDialog open={join} onClose={() => setJoin(false)} />
    </>
  );
}
