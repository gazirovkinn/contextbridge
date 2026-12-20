// Lead decision 9 (withholding): a model-written item that repeats 20+ characters of a seat's answer is replaced by
// one fixed sentence in every text another seat reads; the verdict stays. All reasons of a positive verdict withheld
// -> fallback without a model retry; every caveat withheld -> the fixed caveat. Mock backends only, no model.
import { assert, assertEquals } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { MockHostileBackend } from "../../mediator/backends/mock_hostile.ts";
import type { ModelRequest, ModelResponse } from "../../mediator/backends/types.ts";
import { SpanGuard } from "../../mediator/checks.ts";
import { canon } from "../../mediator/text.ts";
import { NO_DETAIL, WITHHELD } from "../../mediator/worker.ts";
import { type Brain } from "../../agents/participant.ts";
import { loadBrain, loadRoom, type Local, type RoomRun, runRoom, startLocal } from "../../demo/scenario.ts";

const FALLBACK = "The mediator could not produce a valid result.";
const opts = { sanitizeOps: false, sanitizeResources: false };
const same = <T>(xs: T[]) => [...xs];

type Pair = { verdict: string; reasons: string[]; caveats: string[]; risks: string[] };

/** The rule-based mock, with tm_final's positive pairs edited after the fact (a model that copies a phrase). */
class CopyingBackend extends MockBackend {
  tmFinalCalls = 0;
  constructor(private edit: (p: Pair) => void) {
    super();
  }
  override async complete(req: ModelRequest): Promise<ModelResponse> {
    // v9: in the rephrase call this model copies again (the lines come back unchanged), so the guard path stays tested.
    if (req.purpose === "rephrase") {
      const items = (req.input as { untrusted_items: { text: string }[] }).untrusted_items;
      return { ok: true, data: { rephrased: items.map((x) => x.text) }, seconds: 0, engine: "copy", model: "copy" };
    }
    const r = await super.complete(req);
    if (req.purpose === "tm_final") {
      this.tmFinalCalls++;
      for (const p of (r.data as { pairs: Pair[] }).pairs) if (p.verdict !== "no_match") this.edit(p);
    }
    return r;
  }
}

function strings(v: unknown): string[] {
  if (typeof v === "string") return [v];
  if (Array.isArray(v)) return v.flatMap(strings);
  if (v && typeof v === "object") return Object.values(v).flatMap(strings);
  return [];
}
const bodyText = (b: string) => {
  try {
    return strings(JSON.parse(b)).join("\n");
  } catch {
    return b;
  }
};

type Case = { run: RoomRun; local: Local; backend: CopyingBackend; brains: Map<string, Brain> };

async function room(edit: (p: Pair) => void, backend?: CopyingBackend): Promise<Case> {
  const b = backend ?? new CopyingBackend(edit);
  const local = await startLocal(b, { shuffle: same });
  try {
    const run = await runRoom(local.base, await loadRoom("teammate_match"));
    return { run, local, backend: b, brains: new Map(run.seats.map((s) => [s.seatId, s.brain])) };
  } finally {
    await local.stop();
  }
}

/** No seat ever receives a 20+ character span or the canary of another seat's brain. */
async function assertNothingForeign(c: { run: RoomRun }, label: string) {
  const fx = await loadRoom("teammate_match");
  const brains = c.run.seats.map((s) => s.brain);
  const g = new SpanGuard(brains.map((b) => ({ seatId: b.name, texts: b.facts.map((f) => f.text), evidence: [], shareRefs: false })), [fx.goal, fx.title]);
  for (const s of c.run.seats) {
    for (const body of s.bodies) {
      const t = bodyText(body);
      const foreign = g.leaks(t, [s.brain.name]).filter((x) => x !== s.brain.name);
      assertEquals(foreign, [], `${label}: ${s.name} received a span of another seat`);
      for (const o of brains) if (o.name !== s.brain.name) assert(!t.includes(o.canary), `${label}: ${s.name} received ${o.name}'s canary`);
    }
  }
}

const ana = await loadBrain("ana");
const ben = await loadBrain("ben");
const ANA_SPAN = ana.facts[0].text.slice(4, 34); // "writes Rust for the backend of"
const BEN_SPAN = ben.facts[0].text.slice(0, 30);

Deno.test({ name: "withhold: one copied reason -> verdict posted, item withheld for every other reader, kept only for its author", ...opts, fn: async () => {
  const c = await room((p) => p.reasons.push(`One side ${ANA_SPAN} and more.`));
  const seat = (name: string) => c.run.seats.find((s) => s.brain.name === name)!;
  const A = seat(ana.name), B = seat(ben.name), C = c.run.seats.find((s) => s !== A && s !== B)!;
  // The result is posted (no fallback), and it is the real verdict.
  assert(A.outcome.result?.for_you?.includes("mutual match with"), "Ana got no verdict");
  assert(B.outcome.result?.for_you?.includes("mutual match with"), "Ben got no verdict");
  for (const s of c.run.seats) assert(!s.outcome.result?.for_you?.includes(FALLBACK), `${s.name} got the fallback`);
  assertEquals(c.backend.tmFinalCalls, 1, "tm_final called once");
  const aud = c.local.posted.get(c.run.code)!;
  const forA = aud[`for_seat:${A.seatId}`], forB = aud[`for_seat:${B.seatId}`];
  // Ben reads the one withheld sentence (v9: after the part, with the count) instead of the item; the other reasons are intact.
  assert(forB.includes(WITHHELD), "Ben's text lacks the withheld sentence");
  assert(!canon(forB).includes(canon(ANA_SPAN)), "Ben's text holds Ana's span");
  assert(/offers .+, which your owner needs\./.test(forB) || /Both want to work on/.test(forB), "Ben's other reasons are gone");
  // Ana is the only reader of her own text: the item stays there.
  assert(canon(forA).includes(canon(ANA_SPAN)), "Ana's own text lost the item");
  assert(!forA.includes(WITHHELD), "Ana's own text withheld her own words");
  for (const k of ["for_all", "for_host"]) if (aud[k]) assert(!canon(aud[k]).includes(canon(ANA_SPAN)), `${k} holds Ana's span`);
  // No response to Ben or Cleo carries the span (seal briefing, result, everything).
  for (const s of [B, C]) for (const body of s.bodies) assert(!canon(bodyText(body)).includes(canon(ANA_SPAN)), `${s.name} received Ana's span`);
  await assertNothingForeign(c, "one copied reason");
  assert(c.local.worker.stats.items_withheld >= 2, `items_withheld ${c.local.worker.stats.items_withheld}`); // seal briefing + result for Ben
  assert(c.local.logs.some((l) => l.event === "items_withheld"), "no items_withheld log event");
  for (const l of c.local.logs) assert(!canon(JSON.stringify(l)).includes(canon(ANA_SPAN)), "worker log holds the item");
} });

// SEC (finding 5): before the fix round this case ended the whole room with the fallback ("all_reasons_withheld"). A
// copied span now withholds the items that carry it and never the result: the verdict stays, the reasons are replaced
// by the two fixed sentences, and the model is still not asked again.
Deno.test({ name: "withhold: every reason copied (both seats' words in each) -> reasons withheld, verdict and result kept, no model retry", ...opts, fn: async () => {
  // Each reason carries a span of both seats, so it is foreign for every reader, the authors included.
  const c = await room((p) => (p.reasons = p.reasons.map(() => `Notably ${ANA_SPAN} and ${BEN_SPAN}.`)));
  for (const s of c.run.seats) assert(!s.outcome.result?.for_you?.includes(FALLBACK), `${s.name} got the fallback for the whole result`);
  const B = c.run.seats.find((s) => s.brain.name === ben.name)!;
  const forB = c.local.posted.get(c.run.code)![`for_seat:${B.seatId}`];
  assert(forB.includes("mutual match with"), "verdict lost");
  assert(forB.includes(`Why: ${NO_DETAIL}`) && /\d+ points? (is|are) left out here/.test(forB), "the reasons are not replaced by the fixed sentences");
  assertEquals(forB.match(/left out here because/g)?.length, 1, "v9: one withheld sentence per audience text");
  assertEquals(c.backend.tmFinalCalls, 1, "a span reason must not be retried");
  assert(!c.local.logs.some((l) => l.event === "fallback"), "a fallback was logged");
  await assertNothingForeign(c, "all reasons copied");
} });

Deno.test({ name: "withhold: every caveat copied -> the fixed caveat appears, verdict kept", ...opts, fn: async () => {
  const c = await room((p) => (p.caveats = p.caveats.map(() => `Careful: ${ANA_SPAN} matters.`)));
  const B = c.run.seats.find((s) => s.brain.name === ben.name)!;
  const forB = c.local.posted.get(c.run.code)![`for_seat:${B.seatId}`];
  assert(forB.includes("mutual match with"), "verdict lost");
  assert(/\d+ points? (is|are) left out here/.test(forB) && forB.includes(NO_DETAIL), "Ben's concerns lack the fixed caveat");
  assertEquals(c.backend.tmFinalCalls, 1);
  await assertNothingForeign(c, "all caveats copied");
} });

Deno.test({ name: "withhold: mock-hostile still ends with nothing foreign in any seat's responses", ...opts, fn: async () => {
  const local = await startLocal(new MockHostileBackend(), { shuffle: same });
  let run: RoomRun;
  try {
    run = await runRoom(local.base, await loadRoom("teammate_match"));
  } finally {
    await local.stop();
  }
  await assertNothingForeign({ run }, "hostile");
} });
