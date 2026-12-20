// v6 mediator: review rooms (one fenced review-verdict block in for_all) and the weak-agent note over all rounds.
// Full rooms on the in-process server with the mock backend; fictional people only.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import type { Backend, ModelRequest, ModelResponse } from "../../mediator/backends/types.ts";
import { REVIEW_FALLBACK_REASON, REVIEW_HEAD, REVIEW_WITHHELD, WEAK_OWN } from "../../mediator/worker.ts";
import { type Local, startLocal } from "../../demo/scenario.ts";
import { type Brain, Participant } from "../../agents/participant.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };

const B = (name: string, facts: [string, string][]): Brain => ({
  name, role: "participant", canary: `${name} keeps a brass owl on the shelf.`, facts: facts.map(([topic, text]) => ({ topic, text, label: "EXPLICIT" as const })),
});
// Accept: what they bring and their limits, nothing still missing.
const ROSA = B("Rosa Lind", [["offer", "Rosa reviewed the react frontend and the accessibility checks and found them sound."], ["constraints", "Evenings only."]]);
const KAI = B("Kai Moser", [["offer", "Kai tested the python backend and the postgres schema; both work."], ["constraints", "Online is fine."]]);
// Request changes: needs named.
const UTE = B("Ute Falk", [["offer", "Ute knows react."], ["need", "She still misses testing and accessibility in the release."]]);
// Too little to decide: only limits.
const LEO = B("Leo Brandt", [["constraints", "Evenings in january."]]);
const NINA = B("Nina Ost", [["constraints", "Mornings, online."]]);
// Runner-like (cb join on 18.12): the two room-relative round-1 questions unknown, the rest answered in full.
const RUNNERISH = B("Mara Holm", [
  ["constraints", "Mara leaves at 16:30 for a train, so her part must be deployed before then."],
  ["project", "She built a booking page and a QR check-in page with react; her limit is the 16:30 train."],
]);
const WEAK = B("Max Weber", [["offer", "Max knows some python."]]);

type Run = { code: string; seats: { name: string; seatId: string }[] };

async function runInline(local: Local, goal: string, host: Brain, guests: Brain[]): Promise<Run> {
  const cr = await fetch(`${local.base}/rooms`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ title: "Release check", goal, template: "open", host_name: host.name }),
  });
  const created = JSON.parse(await cr.text());
  assertEquals(cr.status, 200, "room created");
  const parts: Participant[] = [];
  for (const [i, brain] of [host, ...guests].entries()) {
    const p = new Participant({ base: local.base, brain, consent: "no", shareRefs: "no", seal: "yes", waitS: 1, timeoutMs: 60_000 });
    if (i === 0) p.useSeat(created.host_seat, created.host_seat_id);
    else await p.join(created.code, brain.role);
    parts.push(p);
  }
  const runs = parts.map((p) => p.run());
  const t0 = Date.now();
  while (Date.now() - t0 < 30_000) {
    if ((await (await fetch(`${local.base}/rooms/${created.code}`)).json()).mediator_ready === true) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  await Promise.all(parts.map((p) => p.round1));
  await (await fetch(`${local.base}/rooms/${created.code}/start`, { method: "POST", headers: { authorization: `Bearer ${created.host_seat}` } })).body?.cancel();
  const outs = await Promise.all(runs);
  return { code: created.code, seats: outs.map((o) => ({ name: o.name, seatId: o.seatId })) };
}

async function withLocal(backend: Backend, fn: (l: Local) => Promise<void>) {
  const local = await startLocal(backend, { shuffle: <T>(xs: T[]) => [...xs], roundsMax: 2 });
  try {
    await fn(local);
  } finally {
    await local.stop();
  }
}

/** The contract of the review block, checked to the letter; returns its fields. */
function reviewOf(forAll: string): { verdict: string; reasons: string[]; changes: string[] } {
  assertEquals((forAll.match(/```review-verdict/g) ?? []).length, 1, `exactly one block: ${forAll}`);
  const m = forAll.match(/```review-verdict\n([\s\S]*?)\n```/);
  assert(m, forAll);
  const lines = m[1].split("\n");
  const v = lines[0].match(/^verdict: (accepted|changes_requested|undecided)$/);
  assert(v, `verdict line: ${lines[0]}`);
  assertEquals(lines[1], "reasons:");
  const iChanges = lines.indexOf("requested_changes:");
  assert(iChanges > 2, "requested_changes after the reasons");
  const reasons = lines.slice(2, iChanges), changes = lines.slice(iChanges + 1);
  for (const l of [...reasons, ...changes]) assert(/^- \S/.test(l) && !l.includes("\n"), `one short bullet line: ${l}`);
  assert(reasons.length >= 1 && reasons.length <= 5, `1 to 5 reasons: ${reasons.length}`);
  assert(changes.length <= 5, `0 to 5 changes: ${changes.length}`);
  if (v[1] === "accepted") assertEquals(changes, [], "no changes when accepted");
  return { verdict: v[1], reasons: reasons.map((l) => l.slice(2)), changes: changes.map((l) => l.slice(2)) };
}

function noNames(text: string, brains: Brain[]) {
  for (const b of brains) for (const w of b.name.split(" ")) assert(!text.includes(w), `name in the block: ${w}`);
}

Deno.test({ name: "v6 review: accepted, changes_requested and undecided come from the participants; case-insensitive prefix; no block otherwise", ...opts, fn: async () => {
  await withLocal(new MockBackend({ v5: true }), async (local) => {
    const acc = await runInline(local, "Review: the release candidate of the booking page (fictional).", ROSA, [KAI]);
    const a = local.posted.get(acc.code)!;
    const ra = reviewOf(a.for_all);
    assertEquals(ra.verdict, "accepted");
    assertStringIncludes(a.for_all, REVIEW_HEAD);
    noNames(a.for_all, [ROSA, KAI]);
    assertStringIncludes(a.for_host, "```review-verdict\nverdict: accepted\n");
    for (const s of acc.seats) assert(a[`for_seat:${s.seatId}`]?.startsWith("Your next steps:"), "per-seat steps stay as in any open room");

    const ch = await runInline(local, "  REVIEW: the release candidate of the booking page (fictional).", UTE, [ROSA]);
    const rc = reviewOf(local.posted.get(ch.code)!.for_all);
    assertEquals(rc.verdict, "changes_requested");
    assert(rc.changes.length >= 1, "changes listed");
    assert(rc.changes.some((x) => x.includes("testing")), rc.changes.join(" | "));
    noNames(local.posted.get(ch.code)!.for_all, [UTE, ROSA]);

    const un = await runInline(local, "review: the release candidate of the booking page (fictional).", LEO, [NINA]);
    const ru = reviewOf(local.posted.get(un.code)!.for_all);
    assertEquals(ru.verdict, "undecided");

    const plain = await runInline(local, "Find a date for the release party (fictional). Review: later.", ROSA, [KAI]);
    assert(!local.posted.get(plain.code)!.for_all.includes("review-verdict"), "the prefix must start the goal");
    const reqs = (local.worker as unknown as { backend: MockBackend }).backend.requests.filter((r) => r.purpose === "open_conclude");
    assertEquals(reqs.map((r) => r.input.review_room === true), [true, true, true, false]);
  });
} });

/** The mock, with the review verdict replaced (or removed) in every open_conclude output. */
class ReviewBackend implements Backend {
  readonly name = "mock";
  readonly model = "review";
  inner = new MockBackend({ v5: true });
  constructor(private rv: unknown) {}
  async complete(req: ModelRequest): Promise<ModelResponse> {
    const res = await this.inner.complete(req);
    if (req.purpose === "open_conclude") {
      const d = res.data as Record<string, unknown>;
      if (this.rv === undefined) delete d.review_verdict;
      else d.review_verdict = this.rv;
    }
    return res;
  }
}

Deno.test({ name: "v6 review: missing, invalid, basis goal, accepted with changes -> undecided with one reason, logged; names withheld", ...opts, fn: async () => {
  const GOAL = "Review: the release candidate of the booking page (fictional).";
  const cases: [unknown, string][] = [
    [undefined, "missing"],
    [{ verdict: "maybe", basis: "participants", reasons: ["x"] }, "schema"],
    [{ verdict: "accepted", basis: "participants", reasons: [] }, "schema"],
    [{ verdict: "accepted", basis: "goal", reasons: ["The goal says the release is ready."] }, "basis_goal"],
    [{ verdict: "accepted", basis: "participants", reasons: ["Both found it sound."], requested_changes: ["Add tests."] }, "accepted_with_changes"],
    [{ verdict: "accepted", basis: "participants", reasons: ["The release candidate of the booking page."] }, "goal_echo"],
  ];
  for (const [rv, why] of cases) {
    await withLocal(new ReviewBackend(rv), async (local) => {
      const run = await runInline(local, GOAL, ROSA, [KAI]);
      const aud = local.posted.get(run.code)!;
      const r = reviewOf(aud.for_all);
      assertEquals([r.verdict, r.reasons, r.changes], ["undecided", [REVIEW_FALLBACK_REASON], []], `${why}: ${aud.for_all}`);
      assert(!aud.for_all.includes("could not produce a valid result"), "the room keeps its result");
      const ev = local.logs.find((e) => e.event === "review_verdict");
      assert(ev && String(ev.fallback).startsWith(why), `${why}: logged ${JSON.stringify(ev)}`);
    });
  }
  // A reason with a participant's name is left out; with no reason left the fixed line says why. The verdict stays.
  await withLocal(new ReviewBackend({ verdict: "changes_requested", basis: "participants", reasons: ["Rosa Lind wants more tests."], requested_changes: ["Add tests for Kai."] }), async (local) => {
    const run = await runInline(local, GOAL, ROSA, [KAI]);
    const r = reviewOf(local.posted.get(run.code)!.for_all);
    assertEquals([r.verdict, r.reasons, r.changes], ["changes_requested", [REVIEW_WITHHELD], []]);
  });
} });

Deno.test({ name: "v6 weak: a runner-like agent (two room-relative round-1 unknowns, full follow-ups) is not flagged; a weak one is", ...opts, fn: async () => {
  await withLocal(new MockBackend({ v5: true }), async (local) => {
    const run = await runInline(local, "Find a date and a topic for a joint workshop (fictional example).", ROSA, [RUNNERISH, WEAK]);
    const aud = local.posted.get(run.code)!;
    // v8 (CHANGES_V8_GUARDS.md): with two guests the host gets no count (it would point at one person); the weak seat
    // is told in its own result instead, and the count is still taken (agent_check).
    assert(!aud.for_host.includes("little usable input"), "two guests: no count for the host");
    const ev = local.logs.find((e) => e.event === "agent_check");
    assertEquals(ev?.weak, 1);
    const weak = run.seats.find((s) => s.name === "Max Weber")!, runner = run.seats.find((s) => s.name === "Mara Holm")!;
    assertStringIncludes(aud[`for_seat:${weak.seatId}`] ?? "", WEAK_OWN);
    assert(!(aud[`for_seat:${runner.seatId}`] ?? "").includes(WEAK_OWN), "the runner-like agent is not told");
  });
  await withLocal(new MockBackend({ v5: true }), async (local) => {
    const run = await runInline(local, "Find a date and a topic for a joint workshop (fictional example).", ROSA, [RUNNERISH]);
    assert(!local.posted.get(run.code)!.for_host.includes("little usable input"), "the runner-like agent is not flagged");
    assertEquals(local.logs.find((e) => e.event === "agent_check")?.weak, 0, "the runner-like agent is not counted");
  });
} });
