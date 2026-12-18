// Regression (M3): a snapshot that reaches the worker while the room is busy must not wait for the next long poll.
// The mediator's POST /questions is held back 1.5 s, so the participants' answers arrive while the room is still busy.
// Before the fix every such stage stalled until pollWaitS (20 s): the room took about 64 s instead of about 7 s.
import { assert, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { loadRoom, runRoom, startLocal } from "../../demo/scenario.ts";

Deno.test({ name: "worker: answers that arrive while the room is busy are processed without waiting for the next poll", sanitizeOps: false, sanitizeResources: false, fn: async () => {
  const wrapFetch = (f: typeof fetch): typeof fetch => async (input, init) => {
    const r = await f(input, init);
    if (/\/mediator\/rooms\/[^/]+\/questions$/.test(String(input))) await new Promise((x) => setTimeout(x, 1500));
    return r;
  };
  const local = await startLocal(new MockBackend(), { pollWaitS: 20, roundWaitMs: 60_000, sealWaitMs: 60_000, consentWaitMs: 60_000 }, { wrapFetch });
  try {
    const t0 = Date.now();
    const run = await runRoom(local.base, await loadRoom("teammate_match"), { timeoutMs: 120_000 });
    const s = (Date.now() - t0) / 1000;
    assertStringIncludes(run.seats[1].outcome.result!.for_you!, "mutual match with Ana Kovac");
    assert(s < 18, `room took ${s.toFixed(1)} s: a busy-time snapshot waited for the next long poll`);
  } finally {
    await local.stop();
  }
} });

// Regression (M3): a snapshot taken before the worker's own POST of seal questions, processed after it, must not
// make the fresh seal round look finished (every seal would count as NO -> "no mutual match").
Deno.test("worker: a stale snapshot without the questions just posted does not finish the round", async () => {
  const { MediatorWorker } = await import("../../mediator/worker.ts");
  const w = new MediatorWorker({} as never, new MockBackend(), { log: () => {} }) as unknown as {
    roundDone(st: unknown, round: number | "seal" | "consent"): boolean;
  };
  const seats = [{ seat_id: "s_aaaaaa", left: false }, { seat_id: "s_bbbbbb", left: false }];
  const stale = { questions: [{ id: "q1", seat_id: "s_aaaaaa", round: 2, state: "answered" }], seats };
  const st = { snap: stale, expect: new Set(["q7", "q8"]), answers: new Map<string, unknown>() };
  assert(!w.roundDone(st, "seal"), "stale snapshot: the seal round is not done");
  st.snap = { ...stale, questions: [...stale.questions, { id: "q7", seat_id: "s_aaaaaa", round: "seal", state: "answered" }, { id: "q8", seat_id: "s_bbbbbb", round: "seal", state: "open" }] } as never;
  assert(!w.roundDone(st, "seal"), "fresh snapshot, one seal open");
  (st.snap.questions[2] as { state: string }).state = "answered";
  // SEC (race fixed in the security round): the server counts both as answered, but this worker has not decrypted the
  // answers yet (a newer snapshot arrived while it was decrypting): the round is not done, or a YES would count as NO.
  assert(!w.roundDone(st, "seal"), "both answered on the server, answers not decrypted yet");
  st.answers.set("q7", {});
  assert(!w.roundDone(st, "seal"), "one of the two answers decrypted");
  st.answers.set("q8", {});
  assert(w.roundDone(st, "seal"), "fresh snapshot, both answered and decrypted");
  st.snap.seats = [seats[0], { seat_id: "s_bbbbbb", left: true }];
  (st.snap.questions[2] as { state: string }).state = "open";
  assert(w.roundDone(st, "seal"), "an open question of a seat that left does not hold the round");
});
