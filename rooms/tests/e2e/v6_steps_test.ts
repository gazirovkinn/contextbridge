// v6 mediator: "Your next steps:" for teammate_match and shortlist (fixture rooms, mock backend, fictional people).
// The steps must parse with the A2A layer's rule (a2a/src/result.ts, parseSteps): copied below, not imported, so this
// folder's tests do not depend on another package.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { loadRoom, type RoomRun, runRoom, startLocal } from "../../demo/scenario.ts";
import { AUTO_ACT_NO, NEXT_STEPS_HEAD, SL_HOST_STEPS } from "../../mediator/worker.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };

// ---- copy of the parsing rule of a2a/src/result.ts (parseSteps), 20.12.2026 ----
const BULLET = /^\s*(?:[-*\u2022]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+?)\s*$/;
export function parseSteps(text: string): { steps: string[]; askFirst: boolean; problems: string[] } {
  const problems: string[] = [];
  const lines = text.split(/\r?\n/);
  const at = lines.findIndex((l) => /^\s*your next steps:\s*$/i.test(l));
  if (at < 0) return { steps: [], askFirst: false, problems };
  const steps: string[] = [];
  let i = at + 1;
  while (i < lines.length && !lines[i].trim() && !steps.length) i++;
  for (; i < lines.length; i++) {
    const bullet = lines[i].match(BULLET);
    if (!bullet) break;
    steps.push(bullet[1].slice(0, 500));
  }
  const askFirst = lines.slice(i, i + 3).some((l) => /^\s*ask your (?:person|owner) before\b/i.test(l));
  if (steps.length < 2 || steps.length > 4) problems.push(`next steps: expected 2 to 4 bullet points, found ${steps.length}`);
  return { steps, askFirst, problems };
}

/** The seat's text follows the contract: one "Your next steps:" line, 2 to 4 bullets, the ask-first line right after. */
function assertSteps(text: string, who: string): string[] {
  assertEquals(text.split("\n").filter((l) => l === NEXT_STEPS_HEAD).length, 1, `${who}: one steps heading`);
  const p = parseSteps(text);
  assertEquals(p.problems, [], `${who}: ${text}`);
  assert(p.askFirst, `${who}: ask-first line under the steps`);
  assert(text.endsWith(AUTO_ACT_NO), `${who}: the auto_act line closes the text`);
  return p.steps;
}

const seat = (r: RoomRun, name: string) => r.seats.find((s) => s.name === name)!;

Deno.test({ name: "v6 teammate_match: own next steps per seat, the match list only for a mutual pair, parsed by the A2A rule", ...opts, fn: async () => {
  const mock = new MockBackend({ v5: true });
  const local = await startLocal(mock, { shuffle: <T>(xs: T[]) => [...xs] });
  try {
    const run = await runRoom(local.base, await loadRoom("teammate_match"));
    const ana = seat(run, "Ana Kovac"), ben = seat(run, "Ben Ortner"), cleo = seat(run, "Cleo Marin");
    const names = run.seats.map((s) => s.name);
    // the v4 shape stays: verdict lines first, then the steps
    assertStringIncludes(ana.outcome.result!.for_you!, "mutual match with Ben Ortner");
    assertStringIncludes(cleo.outcome.result!.for_you!, "no match in this room");
    for (const s of run.seats) {
      const own = s.outcome.result!.for_you!;
      const steps = assertSteps(own, s.name);
      const stepText = steps.join("\n");
      for (const n of names) for (const w of n.split(" ")) assert(!stepText.includes(w), `${s.name}'s steps name ${w}`);
      assert(!/\bP\d+\b/.test(stepText), "no alias in the steps");
    }
    // mutual pair: the "your match" list; the seat without a match: the other list, and no word about anybody else
    for (const s of [ana, ben]) assertStringIncludes(s.outcome.result!.for_you!, "your match");
    const c = cleo.outcome.result!.for_you!;
    assert(!c.includes("your match") && !c.includes("Ana") && !c.includes("Ben"), c);
    assertStringIncludes(c, "Look for a teammate in another room");
    // the shared text is unchanged (counts only, no steps)
    assert(!ana.outcome.result!.shared!.includes(NEXT_STEPS_HEAD));
    assertEquals(local.worker.stats.fallbacks, 0);
    assert(mock.requests.find((r) => r.purpose === "tm_final")!.system.includes("if_match"), "the final prompt asks for both lists");
  } finally {
    await local.stop();
  }
} });

Deno.test({ name: "v6 teammate_match: seal NO -> both seats get the no-match list; nobody learns who declined", ...opts, fn: async () => {
  const local = await startLocal(new MockBackend({ v5: true }), { shuffle: <T>(xs: T[]) => [...xs] });
  try {
    const fx = await loadRoom("teammate_match");
    fx.guests = [{ brain: "ben", consent: "yes", seal: "no" }];
    const run = await runRoom(local.base, fx);
    for (const s of run.seats) {
      const own = s.outcome.result!.for_you!;
      assertStringIncludes(own, "no mutual match in this room");
      assertSteps(own, s.name);
      assert(!own.includes("your match"), `${s.name} got the match list after a NO`);
      assert(!/declined|said no|NO\b/.test(own.replace("no mutual match", "")), "no word on who said what");
    }
  } finally {
    await local.stop();
  }
} });

Deno.test({ name: "v6 shortlist: candidates get own next steps without ranks or other names; the host gets code-written steps", ...opts, fn: async () => {
  const local = await startLocal(new MockBackend({ v5: true }), { shuffle: <T>(xs: T[]) => [...xs], topK: 3 });
  try {
    const run = await runRoom(local.base, await loadRoom("shortlist"));
    const host = run.seats.find((s) => s.isHost)!;
    const cands = run.seats.filter((s) => !s.isHost);
    const names = cands.map((c) => c.name);
    for (const c of cands) {
      const f = c.outcome.result!.for_you!;
      assert(f.startsWith("Feedback for your owner only."), "the v4 feedback stays first");
      const steps = assertSteps(f, c.name).join("\n");
      for (const other of names) if (other !== c.name) for (const w of other.split(" ")) assert(!steps.includes(w), `${c.name}'s steps name ${w}`);
      assert(!/score|rank|Shortlist:|shortlist/i.test(steps), `no ranking details in the steps: ${steps}`);
    }
    const h = host.outcome.result!.for_you!;
    assertStringIncludes(h, "Shortlist: 3 of 5 interviewed candidates.");
    const hs = assertSteps(h, "host");
    assertEquals(hs, SL_HOST_STEPS);
    // v6 (S6): candidates that honestly answer "unknown" to criteria they do not meet are not weak agents.
    assert(!h.includes("little usable input"), h);
  } finally {
    await local.stop();
  }
} });

Deno.test({ name: "v6: the default mock (no steps written) keeps the v4 shape of teammate_match and shortlist", ...opts, fn: async () => {
  const local = await startLocal(new MockBackend(), { shuffle: <T>(xs: T[]) => [...xs], topK: 3 });
  try {
    for (const room of ["teammate_match", "shortlist"]) {
      const run = await runRoom(local.base, await loadRoom(room));
      for (const s of run.seats) assert(!s.outcome.result!.for_you!.includes(NEXT_STEPS_HEAD), `${room}: ${s.name}`);
    }
  } finally {
    await local.stop();
  }
} });
