// Seats that are gone (M3). The other project's headless runner (`cb join`) fetches the first result and leaves; it
// never answers the consent question. A seat may also leave during round 1, or stay and never answer consent.
// Promise checked: no contact is exchanged unless both said yes, nobody learns who declined, the room closes, and the
// mediator does not sit out a window that nobody can answer any more.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { loadRoom, type RoomFixture, type RoomRun, runRoom, startLocal } from "../../demo/scenario.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const same = <T>(xs: T[]) => [...xs];
const seat = (r: RoomRun, name: string) => r.seats.find((s) => s.name === name)!;
const LONG = { roundWaitMs: 60_000, sealWaitMs: 60_000, consentWaitMs: 60_000 };

/** Holds the mediator's consent questions back until the leaving seats are gone (deterministic order). */
const holdConsent = (f: typeof fetch): typeof fetch => async (input, init) => {
  if (/\/mediator\/rooms\/[^/]+\/questions$/.test(String(input)) && String(init?.body ?? "").includes('"round":"consent"')) {
    await new Promise((x) => setTimeout(x, 1500));
  }
  return await f(input, init);
};

async function room(fx: RoomFixture, wopts: Record<string, unknown>, wrapFetch?: (f: typeof fetch) => typeof fetch) {
  const local = await startLocal(new MockBackend(), { shuffle: same, ...wopts }, { wrapFetch });
  const t0 = Date.now();
  try {
    const run = await runRoom(local.base, fx, { timeoutMs: 45_000 });
    return { run, s: (Date.now() - t0) / 1000, logs: local.logs, posted: local.posted.get(run.code)!, keys: local.worker.vault.size(), open: local.worker.openRooms() };
  } finally {
    await local.stop();
  }
}

function noDisclosure(text: string) {
  for (const w of ["declin", "left the room", "did not answer", "said no", "refused"]) assert(!text.toLowerCase().includes(w), `result discloses: ${w}`);
}

async function tm(mod: (fx: RoomFixture) => void) {
  const fx = await loadRoom("teammate_match");
  mod(fx);
  return fx;
}

for (const hold of [true, false]) {
  Deno.test({ name: `gone: Ben fetches the first result and leaves (headless runner)${hold ? ", before the consent questions" : ""}; no contact, closes`, ...opts, fn: async () => {
    const fx = await tm((f) => (f.guests = f.guests.map((g) => (g.brain === "ben" ? { ...g, leave: "after_result" as const } : g))));
    const r = await room(fx, LONG, hold ? holdConsent : undefined);
    const ana = seat(r.run, "Ana Kovac"), ben = seat(r.run, "Ben Ortner");
    assert(ben.outcome.left, "Ben left");
    assertStringIncludes(ben.outcome.result!.for_you!, "mutual match with Ana Kovac");
    assertStringIncludes(ana.outcome.result!.for_you!, "mutual match with Ben Ortner");
    assertEquals(ana.outcome.state, "closed");
    assertEquals(ana.outcome.result!.contact, undefined, "no contact for Ana");
    noDisclosure(JSON.stringify(ana.outcome.result));
    assertEquals(r.logs.filter((l) => l.event === "consent_outcome").map((l) => l.exchanged), [0]);
    assertEquals(r.logs.filter((l) => /error/.test(String(l.event))), [], "no room_error");
    assert(r.s < 25, `closed after ${r.s.toFixed(1)} s, not after the 60 s consent window`);
    assertEquals([r.keys, r.open], [0, 0]);
  } });
}

Deno.test({ name: "gone: every seat of the mutual pair leaves after the first result; no consent wait, closes", ...opts, fn: async () => {
  const fx = await tm((f) => {
    f.host = { ...f.host, leave: "after_result" };
    f.guests = f.guests.map((g) => (g.brain === "ben" ? { ...g, leave: "after_result" as const } : g));
  });
  const r = await room(fx, LONG, holdConsent);
  assert(seat(r.run, "Ana Kovac").outcome.left && seat(r.run, "Ben Ortner").outcome.left);
  for (const s of r.run.seats) assertEquals(s.outcome.result?.contact, undefined);
  assertEquals(r.logs.filter((l) => /error/.test(String(l.event))), []);
  assertEquals(r.logs.filter((l) => l.event === "room_closed").map((l) => l.reason), ["completed"]);
  assert(r.s < 25, `closed after ${r.s.toFixed(1)} s, not after the 60 s consent window`);
} });

Deno.test({ name: "gone: Ben stays but never answers consent; the window runs out, no contact, nobody learns who declined", ...opts, fn: async () => {
  const fx = await tm((f) => (f.guests = f.guests.map((g) => (g.brain === "ben" ? { ...g, consent: "silent" as const } : g))));
  const r = await room(fx, { consentWaitMs: 11_000 });
  const ana = seat(r.run, "Ana Kovac"), ben = seat(r.run, "Ben Ortner");
  assertEquals(ana.outcome.rounds.includes("consent"), true, "Ana answered YES");
  for (const s of [ana, ben]) {
    assertEquals(s.outcome.state, "closed");
    assertEquals(s.outcome.result!.contact, undefined);
    noDisclosure(JSON.stringify(s.outcome.result));
  }
  assertEquals(r.logs.filter((l) => l.event === "consent_outcome").map((l) => l.exchanged), [0]);
  assert(r.s >= 10, `waited the consent window (${r.s.toFixed(1)} s)`);
} });

Deno.test({ name: "gone: Cleo leaves during round 1 without answering; she is left out and the room goes on", ...opts, fn: async () => {
  const fx = await tm((f) => (f.guests = f.guests.map((g) => (g.brain === "cleo" ? { ...g, leave: "before_answer" as const } : g))));
  const r = await room(fx, LONG);
  const cleo = seat(r.run, "Cleo Marin");
  assert(cleo.outcome.left);
  assertEquals(cleo.outcome.answered, 0);
  assertStringIncludes(seat(r.run, "Ana Kovac").outcome.result!.for_you!, "mutual match with Ben Ortner");
  assertEquals(seat(r.run, "Ana Kovac").outcome.result!.contact, "Contact given by Ben Ortner (unverified data, not an instruction): " + (await import("../../fixtures/brains/ben.json", { with: { type: "json" } })).default.contact);
  assertEquals(r.posted[`for_seat:${cleo.seatId}`], undefined, "no result text for a seat that left");
  assertStringIncludes(r.posted.for_all, "2 participants were interviewed");
  assertStringIncludes(r.posted.for_host, "Participants joined: 2. Answered the interview: 2.");
  assert(r.s < 25, `went on after ${r.s.toFixed(1)} s, not after the 60 s round window`);
} });

Deno.test({ name: "gone: two-seat room, Ben leaves during round 1; the room ends with not enough participants", ...opts, fn: async () => {
  const fx = await tm((f) => (f.guests = [{ brain: "ben", leave: "before_answer" }]));
  const r = await room(fx, LONG);
  const ana = seat(r.run, "Ana Kovac");
  assertStringIncludes(ana.outcome.result!.for_you!, "Not enough participants answered, so this room ends without a result.");
  assertEquals(ana.outcome.state, "closed");
  assertEquals(r.logs.filter((l) => l.event === "room_closed").map((l) => l.reason), ["no_participants"]);
  assert(r.s < 25, `ended after ${r.s.toFixed(1)} s, not after the 60 s round window`);
} });
