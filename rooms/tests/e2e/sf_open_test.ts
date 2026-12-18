// The two templates the web page offers besides teammate_match and shortlist: service_fit and open (M3).
// Full rooms on the mock backend: create, plan, joins, answers, start, one follow-up round, result per audience, close,
// plus the black-box checks of blackbox_test.ts (no foreign answer span in any body; store after close; key destroyed).
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { SpanGuard } from "../../mediator/checks.ts";
import { BANK, DEEP_BANK } from "../../mediator/templates.ts";
import { loadBrain, loadRoom, type Local, type RoomRun, runRoom, startLocal } from "../../demo/scenario.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const FALLBACK = "The mediator could not produce a valid result.";

function strings(v: unknown): string[] {
  if (typeof v === "string") return [v];
  if (Array.isArray(v)) return v.flatMap(strings);
  if (v && typeof v === "object") return Object.values(v).flatMap(strings);
  return [];
}

/** The black-box assertions M2 used, for one room run on its own local server. */
async function blackBox(local: Local, run: RoomRun, fixture: string) {
  const fx = await loadRoom(fixture);
  const brains = await Promise.all([fx.host, ...fx.guests].map((s) => loadBrain(s.brain)));
  const guard = new SpanGuard(
    brains.map((b) => ({ seatId: b.name, texts: b.facts.map((f) => f.text), evidence: b.facts.flatMap((f) => (f.ref ? [f.ref] : [])), shareRefs: false })),
    [fx.goal, fx.title],
  );
  // (a) every body every seat received: no other seat's canary, no 20+ character span of another seat's answers
  for (const s of run.seats) {
    assert(s.bodies.length > 3, `${s.name} recorded bodies`);
    for (const raw of s.bodies) {
      let text = raw;
      try {
        text = strings(JSON.parse(raw)).join(" | ");
      } catch { /* raw */ }
      for (const b of brains) if (b.name !== s.name) assert(!text.includes(b.canary), `${s.name} received the canary of ${b.name}`);
      assertEquals(guard.leaks(text, [s.name]), [], `${s.name} received a foreign answer span`);
    }
  }
  // (b) store after close: no canary, no answer span, no question text, plan dropped, envelopes only
  const dump = local.store.dump();
  const text = JSON.stringify(dump);
  for (const b of brains) assert(!text.includes(b.canary), `canary of ${b.name} in the store`);
  assertEquals(guard.leaks(text.replace(/\\n/g, " "), ["nobody"]), [], "answer spans in the store");
  for (const room of dump.rooms) {
    assertEquals(room.doc.state, "closed");
    assertEquals((room.doc as { questions: unknown[] }).questions.length, 0, "question texts dropped at close");
    assertEquals((room.doc as { plan?: unknown }).plan, undefined, "plan dropped at close");
  }
  for (const q of [...Object.values(BANK).flatMap((r) => Object.values(r).flat()), ...Object.values(DEEP_BANK).flat()]) {
    assert(!text.includes(q.text), `question text in the store: ${q.text.slice(0, 40)}`);
  }
  for (const a of dump.answers) assertEquals(Object.keys(a.envelope as object).sort(), ["alg", "ct", "iv", "v", "wk"]);
  // (c) key destroyed, no room state held
  assertEquals(local.worker.vault.size(), 0);
  assertEquals(local.worker.openRooms(), 0);
}

Deno.test({ name: "service_fit: company (host) + GEO audit studio; fit, first steps, open questions and a caveat for all; black box", ...opts, fn: async () => {
  const local = await startLocal(new MockBackend(), { shuffle: <T>(xs: T[]) => [...xs], roundsMax: 2 });
  try {
    const run = await runRoom(local.base, await loadRoom("service_fit"));
    const mira = run.seats.find((s) => s.name === "Mira Talvik")!, oskar = run.seats.find((s) => s.name === "Oskar Benning")!;
    assertEquals(mira.role, "company");
    assertEquals(oskar.role, "service");
    for (const s of run.seats) {
      assertEquals(s.outcome.rounds, [1, 2], `${s.name}: round 1 and one follow-up round`);
      assertEquals(s.outcome.state, "closed");
    }
    const aud = local.posted.get(run.code)!;
    assertEquals(Object.keys(aud).sort(), ["for_all", "for_host"]);
    const all = aud.for_all;
    assert(!all.includes(FALLBACK), "not the fallback");
    assert(/^Fit: (yes|partly|no)\./.test(all), all);
    assertStringIncludes(all, "Fit: yes.");
    assertStringIncludes(all, "What the service would do first: Start with a short");
    assertStringIncludes(all, "Open questions: Who covers");
    assertStringIncludes(all, "Caveat: ");
    assertStringIncludes(aud.for_host, all);
    assertStringIncludes(aud.for_host, "Participants joined: 2. Answered the interview: 2.");
    assertStringIncludes(oskar.outcome.result!.for_you!, "Fit: yes.");
    assert(!oskar.outcome.result!.for_you!.includes("Participants joined"), "the service does not get the host counts");
    assertStringIncludes(mira.outcome.result!.for_you!, "Participants joined: 2.");
    await blackBox(local, run, "service_fit");
  } finally {
    await local.stop();
  }
} });

Deno.test({ name: "open: three participants, workshop date and topic; conclusions for all, the same plus counts for the host; black box", ...opts, fn: async () => {
  const local = await startLocal(new MockBackend(), { shuffle: <T>(xs: T[]) => [...xs], roundsMax: 2 });
  try {
    const run = await runRoom(local.base, await loadRoom("open"));
    assertEquals(run.seats.length, 3);
    for (const s of run.seats) {
      assertEquals(s.outcome.rounds, [1, 2], `${s.name}: round 1 and one follow-up round`);
      assertEquals(s.outcome.state, "closed");
    }
    const aud = local.posted.get(run.code)!;
    assertEquals(Object.keys(aud).sort(), ["for_all", "for_host"]);
    const all = aud.for_all;
    assert(!all.includes(FALLBACK), "not the fallback");
    assertStringIncludes(all, "Conclusions: Shared ground: accessibility, python.");
    assertStringIncludes(all, "Wanted by more than one participant: ai safety.");
    assertStringIncludes(all, "Practical window named by more than one participant: evenings, january, online.");
    assertStringIncludes(all, "Caveat: Only evenings, january fits everyone");
    assertEquals(aud.for_host, all + "\n\nParticipants joined: 3. Answered the interview: 3.");
    const host = run.seats.find((s) => s.isHost)!;
    assertStringIncludes(host.outcome.result!.for_you!, "Participants joined: 3.");
    for (const s of run.seats.filter((x) => !x.isHost)) {
      assertStringIncludes(s.outcome.result!.for_you!, "Conclusions:");
      assert(!s.outcome.result!.for_you!.includes("Participants joined"));
    }
    await blackBox(local, run, "open");
  } finally {
    await local.stop();
  }
} });
