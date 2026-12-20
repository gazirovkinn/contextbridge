// v5 mediator (BUILD-B5, 18.12.2026): less goal steering (S3), next steps and build brief (S4), advocate mode (S1),
// weak-agent note (S6). Full rooms on the in-process server with the mock backend; fictional people only.
// The room fields stance / auto_act are set (or removed) by rewriting the mediator's /mediator/work responses, so these
// tests hold whether or not the server already sends them (pre-v5 and v5 snapshots both covered).
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import type { Backend, ModelRequest, ModelResponse } from "../../mediator/backends/types.ts";
import { SpanGuard } from "../../mediator/checks.ts";
import { NONE_OF_THESE, offersOptions } from "../../mediator/goal.ts";
import { ADVOCATE, ADVOCATE_QUARANTINE } from "../../mediator/prompts.ts";
import { BANK } from "../../mediator/templates.ts";
import { ADVOCATE_NOTE, AUTO_ACT_NO, AUTO_ACT_YES, NEXT_STEPS_HEAD, WEAK_OWN } from "../../mediator/worker.ts";
import { type Local, startLocal } from "../../demo/scenario.ts";
import { type Brain, Participant } from "../../agents/participant.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const FALLBACK = "The mediator could not produce a valid result.";
const DINNER =
  "decide the team dinner from the options (A) Schnitzel about 25 EUR, (B) Sushi about 30, (C) Burger about 20, (D) Naschmarkt street food about 12 (fictional team)";
const BUILD = "Plan and build an MVP web app that helps beginners practise python and ai safety exercises (fictional example).";
const ECHO_TEXT = "Decide the team dinner from the options Schnitzel about 25 EUR, Sushi about 30 or Burger about 20.";

const B = (name: string, canary: string, facts: [string, string][]): Brain => ({
  name, role: "participant", canary, facts: facts.map(([topic, text]) => ({ topic, text: `${text} ${topic === "offer" ? canary : ""}`.trim(), label: "EXPLICIT" as const })),
});
const LENA = B("Lena Varga", "Lena keeps a jar of saffron threads on her desk.", [
  ["offer", "Lena teaches python to beginners and runs workshops on accessibility."],
  ["need", "She wants something vegetarian and cheap, and a workshop about ai safety."],
  ["constraints", "Evenings only, in person in vienna, free in january."],
]);
const TOM = B("Tom Brandl", "Tom has a parrot that whistles the tram bell.", [
  ["offer", "Tom builds react frontends and knows postgres well."],
  ["need", "He wants a quiet place to talk and an ai safety project."],
  ["constraints", "Evenings only, online is fine, january works."],
]);
const IDA = B("Ida Kern", "Ida collects enamel pins shaped like teapots.", [
  ["offer", "Ida does ux research and teaches python in an evening course."],
  ["need", "She wants a short ai safety session that beginners can follow."],
  ["constraints", "Evenings in january, in vienna."],
]);
/** Gives one usable round-1 answer of three: a weak agent (S6). */
const WEAK = B("Max Weber", "Max hides a rubber duck in every drawer.", [["offer", "Max knows some python."]]);

type Mode = { stance?: "honest" | "advocate"; auto_act?: boolean; strip?: boolean };
type Wire = { questions: { round: unknown; questions: { seat_id: string; key?: string; text: string }[] }[]; plans: Record<string, { key: string; text: string }[]>[] };

/** Rewrites every room snapshot the worker reads (v5 fields set, or removed for a pre-v5 server) and records questions. */
function wrap(mode: Mode, wire: Wire) {
  return (f: typeof fetch): typeof fetch => async (input, init) => {
    const url = String(input);
    if (/\/mediator\/rooms\/[^/]+\/questions$/.test(url) && init?.body) wire.questions.push(JSON.parse(String(init.body)));
    if (/\/mediator\/rooms\/[^/]+\/plan$/.test(url) && init?.body) wire.plans.push(JSON.parse(String(init.body)).questionnaires);
    const res = await f(input, init);
    if (!url.includes("/mediator/work") || !res.ok) return res;
    const j = await res.json();
    for (const r of j.rooms ?? []) {
      if (mode.strip) {
        delete r.stance;
        delete r.auto_act;
      }
      if (mode.stance) r.stance = mode.stance;
      if (mode.auto_act !== undefined) r.auto_act = mode.auto_act;
    }
    return new Response(JSON.stringify(j), { status: res.status, headers: res.headers });
  };
}

type Run = { code: string; seats: { name: string; seatId: string; isHost: boolean; result?: { for_you?: string; shared?: string } }[] };

/** Create, join, answer, start, wait for the end: like demo/scenario.ts runRoom, with inline fictional brains. */
async function runInline(local: Local, title: string, goal: string, host: Brain, guests: Brain[], template = "open"): Promise<Run> {
  const cr = await fetch(`${local.base}/rooms`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ title, goal, template, host_name: host.name }),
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
  return { code: created.code, seats: outs.map((o, i) => ({ name: o.name, seatId: o.seatId, isHost: i === 0, result: o.result })) };
}

/** No seat's for_seat text carries another seat's answer wording or canary. */
function assertOwnOnly(aud: Record<string, string>, run: Run, brains: Brain[]) {
  const guard = new SpanGuard(brains.map((b, i) => ({ seatId: run.seats[i].seatId, texts: b.facts.map((f) => f.text), evidence: [], shareRefs: false })));
  for (const [i, s] of run.seats.entries()) {
    const own = aud[`for_seat:${s.seatId}`];
    assert(own, `${s.name} has a for_seat text`);
    assertEquals(guard.leaks(own, [s.seatId]), [], `${s.name}'s next steps carry another seat's wording`);
    for (const [j, b] of brains.entries()) if (j !== i) assert(!own.includes(b.canary) && !own.includes(b.name), `${s.name} got ${b.name}'s canary or name`);
  }
}

async function withLocal(backend: Backend, mode: Mode, fn: (l: Local, wire: Wire) => Promise<void>) {
  const wire: Wire = { questions: [], plans: [] };
  const local = await startLocal(backend, { shuffle: <T>(xs: T[]) => [...xs], roundsMax: 2 }, { wrapFetch: wrap(mode, wire) });
  try {
    await fn(local, wire);
  } finally {
    await local.stop();
  }
}

Deno.test({ name: "b5 S3: dinner goal, pre-v5 snapshot: round 1 is open, the options question comes last with 'none of these'; no build brief; ask-first steps", ...opts, fn: async () => {
  const mock = new MockBackend({ v5: true });
  await withLocal(mock, { strip: true }, async (local, wire) => {
    const run = await runInline(local, "Team dinner", DINNER, LENA, [TOM, IDA]);
    // Round 1 (the plan) is the fixed open bank plus the permission question: no host option is listed there.
    const r1 = wire.plans[0].participant;
    assertEquals(r1.slice(0, BANK.open.participant.length).map((q) => q.key), BANK.open.participant.map((q) => q.key));
    for (const q of r1) assert(!offersOptions(q.text, DINNER), `round 1 lists options: ${q.text}`);
    // Round 2: the open goal question first, the options question after it, with the way out added by code.
    const r2 = wire.questions.find((b) => b.round === 2)!;
    for (const s of run.seats) {
      const mine = r2.questions.filter((q) => q.seat_id === s.seatId);
      const iOpen = mine.findIndex((q) => q.key?.startsWith("g.matters"));
      const iOpts = mine.findIndex((q) => q.key?.startsWith("g.options"));
      assert(iOpen >= 0 && iOpts > iOpen, `${s.name}: open question before the options (${mine.map((q) => q.key)})`);
      assertStringIncludes(mine[iOpts].text, NONE_OF_THESE);
    }
    const aud = local.posted.get(run.code)!;
    assert(!aud.for_all.includes(FALLBACK), aud.for_all);
    assert(!aud.for_all.includes("```build-brief"), "no build brief for a dinner goal");
    assert(!aud.for_host.includes(ADVOCATE_NOTE), "honest mode: no advocate note");
    assertOwnOnly(aud, run, [LENA, TOM, IDA]);
    for (const s of run.seats) {
      const own = aud[`for_seat:${s.seatId}`];
      assert(own.startsWith(NEXT_STEPS_HEAD), own);
      const steps = own.split("\n").filter((l) => l.startsWith("- "));
      assert(steps.length >= 2 && steps.length <= 4, `${s.name}: 2 to 4 steps, got ${steps.length}`);
      assert(own.endsWith(AUTO_ACT_NO), "auto_act missing -> ask first");
      assertStringIncludes(s.result!.for_you!, NEXT_STEPS_HEAD, `${s.name} sees the steps in for_you`);
      assertStringIncludes(s.result!.shared!, "Conclusions:", `${s.name} still sees the shared conclusions`);
    }
    for (const r of mock.requests) assert(!r.system.includes("advocate mode"), `honest prompt for ${r.purpose}`);
  });
} });

Deno.test({ name: "b5 S4+S1: build goal, advocate, auto_act true: exact build brief in for_all, own next steps per seat, advocate note and prompts", ...opts, fn: async () => {
  const mock = new MockBackend({ v5: true });
  await withLocal(mock, { stance: "advocate", auto_act: true }, async (local) => {
    const run = await runInline(local, "Beginner app", BUILD, LENA, [TOM, IDA]);
    const aud = local.posted.get(run.code)!;
    const all = aud.for_all;
    const m = all.match(/```build-brief\n([\s\S]*?)\n```/);
    assert(m, `a build-brief fence in for_all: ${all}`);
    const block = "```build-brief\n" + m[1] + "\n```";
    assert(block.length <= 3000, `brief length ${block.length}`);
    const heads = m[1].split("\n").filter((l) => l.startsWith("#"));
    assert(/^# \S/.test(heads[0]), heads[0]);
    assertEquals(heads.slice(1), ["## Problem", "## Users", "## Must have", "## Not now", "## Stack", "## Done when"]);
    const section = (h: string) => m[1].split(`${h}\n`)[1].split("\n## ")[0].split("\n").filter(Boolean);
    assert(section("## Must have").length <= 6 && section("## Must have").every((l) => l.startsWith("- ")));
    assert(section("## Done when").length <= 6 && section("## Done when").every((l) => l.startsWith("- [ ] ")));
    for (const b of [LENA, TOM, IDA]) for (const w of b.name.split(" ")) assert(!block.includes(w), `participant name in the brief: ${w}`);
    assertOwnOnly(aud, run, [LENA, TOM, IDA]);
    for (const s of run.seats) assert(aud[`for_seat:${s.seatId}`].endsWith(AUTO_ACT_YES), `${s.name}: auto_act true line`);
    assertStringIncludes(aud.for_host, ADVOCATE_NOTE);
    for (const s of run.seats.filter((x) => !x.isHost)) assert(!s.result!.for_you!.includes(ADVOCATE_NOTE), "the advocate note is for the host only");
    const sys = (p: string) => mock.requests.filter((r) => r.purpose === p).map((r) => r.system);
    assert(sys("open_conclude").length && sys("open_conclude").every((x) => x.endsWith(ADVOCATE)), "advocate rules in the final prompt");
    assert(sys("quarantine").length && sys("quarantine").every((x) => x.endsWith(ADVOCATE_QUARANTINE)), "advocate rules in quarantine");
    assertEquals(mock.requests.find((r) => r.purpose === "open_conclude")!.input.build_goal, true);
  });
} });

/** Like a model that restates the goal: the first open_conclude output (or every one) echoes the dinner goal. */
class EchoBackend implements Backend {
  readonly name = "mock";
  readonly model = "echo";
  inner = new MockBackend({ v5: true });
  concludes = 0;
  constructor(private always: boolean) {}
  async complete(req: ModelRequest): Promise<ModelResponse> {
    const res = await this.inner.complete(req);
    if (req.purpose !== "open_conclude") return res;
    this.concludes++;
    const d = res.data as { conclusions: { text: string; basis: string }[]; goal_disagreements?: string[] };
    d.goal_disagreements = ["Most answers ask for a cheaper, vegetarian-friendly place than the listed options."];
    if (this.always || this.concludes === 1) {
      d.conclusions = [{ text: ECHO_TEXT, basis: "participants" }, { text: "The team should pick a dinner option.", basis: "goal" }, ...d.conclusions];
    }
    return res;
  }
}

Deno.test({ name: "b5 S3: goal-echo check: one repair pass when a conclusion restates the goal; still echoing -> dropped and a host note", ...opts, fn: async () => {
  const once = new EchoBackend(false);
  await withLocal(once, {}, async (local) => {
    const run = await runInline(local, "Team dinner", DINNER, LENA, [TOM, IDA]);
    const aud = local.posted.get(run.code)!;
    assertEquals(once.concludes, 2, "one repair pass");
    assert(local.logs.some((e) => e.event === "repair_pass" && e.why === "goal_echo"), "repair pass logged");
    assert(!aud.for_all.includes("Decide the team dinner") && !aud.for_all.includes(FALLBACK), aud.for_all);
    assertStringIncludes(aud.for_all, "Conclusions: Shared ground:");
    assert(!aud.for_host.includes("only restated the room goal"), "no note once the repair pass fixed it");
  });
  const always = new EchoBackend(true);
  await withLocal(always, {}, async (local) => {
    const run = await runInline(local, "Team dinner", DINNER, LENA, [TOM, IDA]);
    const aud = local.posted.get(run.code)!;
    assertEquals(always.concludes, 2, "never more than one repair pass");
    assert(!aud.for_all.includes("Decide the team dinner"), "the echo is dropped");
    assert(!aud.for_all.includes("pick a dinner option"), "a basis-goal conclusion is dropped");
    assertStringIncludes(aud.for_all, "Conclusions: Shared ground:");
    assertStringIncludes(aud.for_host, "2 conclusion(s) only restated the room goal and were left out");
    assertStringIncludes(aud.for_all, "Where participants disagreed with how the goal was framed: Most answers ask for a cheaper");
  });
} });

// v8 (CHANGES_V8_GUARDS.md): the host's count is shown only with three or more guest seats, so this room has three
// guests (Ida added); with two guests the line is left out (tests/mediator/v8_guards_test.ts).
Deno.test({ name: "b5 S6: a seat whose agent gave little usable round-1 input is counted, unnamed, for the host", ...opts, fn: async () => {
  await withLocal(new MockBackend({ v5: true }), {}, async (local) => {
    const run = await runInline(local, "Joint workshop", "Find a date and a topic for a joint workshop (fictional example).", LENA, [TOM, IDA, WEAK]);
    const aud = local.posted.get(run.code)!;
    assertStringIncludes(aud.for_host, "1 participant's agent gave little usable input (possibly a weak or free-plan model).");
    assert(!aud.for_all.includes("little usable input"), "the note is for the host only");
    const line = aud.for_host.split("\n").find((l) => l.includes("little usable input"))!;
    assert(!line.includes("Max"), "unnamed");
  });
} });

Deno.test({ name: "v8: with two guests the host gets no weak-agent count; the weak seat alone is told in its own result", ...opts, fn: async () => {
  await withLocal(new MockBackend({ v5: true }), {}, async (local) => {
    const run = await runInline(local, "Joint workshop", "Find a date and a topic for a joint workshop (fictional example).", LENA, [TOM, WEAK]);
    const aud = local.posted.get(run.code)!;
    assert(!aud.for_host.includes("little usable input"), "two guests: the count would point at one person");
    const weak = run.seats.find((s) => s.name === "Max Weber")!;
    assertStringIncludes(aud[`for_seat:${weak.seatId}`] ?? "", WEAK_OWN);
    for (const s of run.seats.filter((x) => x.name !== "Max Weber")) assert(!(aud[`for_seat:${s.seatId}`] ?? "").includes(WEAK_OWN), `${s.name} is not told`);
    assert(!aud.for_all.includes(WEAK_OWN));
  });
} });

Deno.test({ name: "b5 S4: service_fit with a build goal: brief for all, next steps for both seats; default mock (v4 shape) keeps the v4 result", ...opts, fn: async () => {
  const COMPANY = B("Cafe Fiktiv", "The cafe's espresso machine is named Bertha.", [
    ["need", "The cafe needs a small web development project: an online menu with seo and accessibility."],
    ["tried", "They tried a social media page, few people found it."],
  ]);
  const SERVICE = B("Oskar Studio", "Oskar's studio cat sleeps on the router.", [
    ["offer", "The studio does web development, seo and accessibility reviews for small cafes."],
    ["method", "Starts with a short audit, then builds a prototype in two weeks."],
  ]);
  await withLocal(new MockBackend({ v5: true }), {}, async (local) => {
    const run = await runInline(local, "Cafe site", "Build an MVP website with an online menu for a small cafe (fictional).", { ...COMPANY, role: "company" }, [{ ...SERVICE, role: "service" }], "service_fit");
    const aud = local.posted.get(run.code)!;
    assertStringIncludes(aud.for_all, "```build-brief\n# ");
    assertStringIncludes(aud.for_all, "\n## Done when\n- [ ] ");
    for (const s of run.seats) assert(aud[`for_seat:${s.seatId}`]?.startsWith(NEXT_STEPS_HEAD), `${s.name} next steps`);
  });
  await withLocal(new MockBackend(), {}, async (local) => {
    const run = await runInline(local, "Team dinner", DINNER, LENA, [TOM, IDA]);
    assertEquals(Object.keys(local.posted.get(run.code)!).sort(), ["for_all", "for_host"], "no steps from a model that gives none");
  });
} });
