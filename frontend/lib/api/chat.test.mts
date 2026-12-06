// 설치 없이 Node 내장 타입 제거와 fetch/스트림 대역으로 통신 종료만 확인한다.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { stripTypeScriptTypes } from "node:module";
import { after, test } from "node:test";

const source = (await readFile(new URL("./chat.ts", import.meta.url), "utf8"))
  .replace('import { ApiError, call } from "@/lib/backend/client";', `
    class ApiError extends Error {
      status; code; fields;
      constructor(status, code, message, fields) { super(message); Object.assign(this, {status, code, fields}); }
    }
    const call = () => { throw new Error("이 검사는 일반 API를 부르지 않아요"); };
  `);
const { askAi } = await import(`data:text/javascript;base64,${Buffer.from(stripTypeScriptTypes(source)).toString("base64")}`);
const fetchBefore = globalThis.fetch;
const timerBefore = globalThis.setTimeout;
// 운영 마감은 그대로 두고 대역 검사에서만 기다림을 줄인다.
globalThis.setTimeout = ((fn, ms, ...args) => timerBefore(fn, ms === 40_000 ? 20 : ms === 500 ? 1 : ms, ...args)) as typeof setTimeout;
after(() => { globalThis.fetch = fetchBefore; globalThis.setTimeout = timerBefore; });
const body = { client_key: "same-key", text: "마루 질문", context: {} };
const out = { chat_id: null, rev: null, mode: "free", route: "trade", answer: { failed: false } };
function success() { return new Response(`event: done\ndata: ${JSON.stringify(out)}\n\n`); }

test("fetch가 멈춰도 전체 마감에 종료하고 abort한다", async () => {
  let signal: AbortSignal | null = null;
  globalThis.fetch = async (_, init) => { signal = init!.signal as AbortSignal; return await new Promise(() => {}); };
  await assert.rejects(askAi(body), { code: "timeout" });
  assert.equal(signal!.aborted, true);
});

test("스트림 읽기가 멈춰도 종료하고 reader를 정리한다", async () => {
  let cancelled = false;
  globalThis.fetch = async () => new Response(new ReadableStream({ cancel() { cancelled = true; } }));
  await assert.rejects(askAi(body), { code: "timeout" });
  assert.equal(cancelled, true);
});

test("in_progress만 같은 키와 본문으로 두 번까지 재시도한다", async () => {
  const bodies: unknown[] = [];
  globalThis.fetch = async (_, init) => {
    bodies.push(init!.body);
    return bodies.length < 3 ? Response.json({ error: { code: "in_progress" } }, { status: 409 }) : success();
  };
  assert.deepEqual(await askAi(body), out);
  assert.deepEqual(bodies, Array(3).fill(JSON.stringify(body)));
});

for (const [status, code] of [[409, "conflict"], [503, "result_unknown"]] as const) {
  test(`${code}는 자동으로 다시 보내지 않는다`, async () => {
    let calls = 0;
    globalThis.fetch = async () => { calls++; return Response.json({ error: { code } }, { status }); };
    await assert.rejects(askAi(body), { code });
    assert.equal(calls, 1);
  });
}

test("성공은 done을 반환하고 통신을 정리한다", async () => {
  let signal: AbortSignal | null = null;
  globalThis.fetch = async (_, init) => { signal = init!.signal as AbortSignal; return success(); };
  assert.deepEqual(await askAi(body), out);
  assert.equal(signal!.aborted, true);
});

test("마감 뒤 늦은 fetch 결과는 화면에 출력하지 않는다", async () => {
  let finish: (value: Response) => void = () => {};
  let tokens = 0;
  globalThis.fetch = async () => await new Promise<Response>((resolve) => { finish = resolve; });
  await assert.rejects(askAi(body, { onToken() { tokens++; } }), { code: "timeout" });
  finish(new Response('event: token\ndata: {"text":"늦은 답"}\n\nevent: done\ndata: {}\n\n'));
  await new Promise((resolve) => timerBefore(resolve, 0));
  assert.equal(tokens, 0);
});
