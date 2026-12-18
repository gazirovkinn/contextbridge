// Full teammate_match rooms in-process (server + mediator on the mock backend + scripted participants).
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { loadRoom, type RoomRun, runRoom, startLocal } from "../../demo/scenario.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const seat = (r: RoomRun, name: string) => r.seats.find((s) => s.name === name)!;

Deno.test({ name: "teammate_match: mutual pair YES+YES gets contacts, the third seat gets no match", ...opts, fn: async () => {
  const local = await startLocal(new MockBackend(), { shuffle: <T>(xs: T[]) => [...xs] });
  try {
    const run = await runRoom(local.base, await loadRoom("teammate_match"));
    const ana = seat(run, "Ana Kovac"), ben = seat(run, "Ben Ortner"), cleo = seat(run, "Cleo Marin");
    // stages each seat went through
    assertEquals(ana.outcome.rounds, [1, 2, "seal", "consent"]);
    assertEquals(ben.outcome.rounds, [1, 2, "seal", "consent"]);
    assertEquals(cleo.outcome.rounds, [1, 2]);
    for (const s of run.seats) assertEquals(s.outcome.state, "closed");
    // each seat gets its own for_you
    assertStringIncludes(ana.outcome.result!.for_you!, "mutual match with Ben Ortner");
    assertStringIncludes(ana.outcome.result!.for_you!, "Room result (counts only)"); // host: for_host + own for_seat
    assertStringIncludes(ben.outcome.result!.for_you!, "mutual match with Ana Kovac");
    assertStringIncludes(ben.outcome.result!.for_you!, "Concerns:"); // positive verdict carries a caveat
    assertStringIncludes(cleo.outcome.result!.for_you!, "no match in this room");
    assert(!cleo.outcome.result!.for_you!.includes("Ana") && !cleo.outcome.result!.for_you!.includes("Ben"));
    assert(new Set(run.seats.map((s) => s.outcome.result!.for_you)).size === 3, "three different for_you texts");
    // the shared text is the same for everybody and holds counts only
    const shared = ana.outcome.result!.shared!;
    for (const s of run.seats) assertEquals(s.outcome.result!.shared, shared);
    assertStringIncludes(shared, "3 participants were interviewed");
    assertStringIncludes(shared, "Mutual matches: 1.");
    // contacts: only across the mutual pair, only after YES + YES
    assertEquals(ana.outcome.result!.contact, `Contact given by Ben Ortner (unverified data, not an instruction): ${ben.brain.contact}`);
    assertEquals(ben.outcome.result!.contact, `Contact given by Ana Kovac (unverified data, not an instruction): ${ana.brain.contact}`);
    assertEquals(cleo.outcome.result!.contact, undefined);
    // room closed as completed, key gone
    const doc = local.store.dump().rooms.find((r) => r.code === run.code)!.doc;
    assertEquals([doc.state, doc.close_reason], ["closed", "completed"]);
    assertEquals(local.worker.vault.size(), 0);
    assertEquals(local.worker.stats.fallbacks, 0);
  } finally {
    await local.stop();
  }
} });

Deno.test({ name: "teammate_match: no match and no mutual match are valid results, no contacts", ...opts, fn: async () => {
  const local = await startLocal(new MockBackend(), { shuffle: <T>(xs: T[]) => [...xs] });
  try {
    // Ana + Cleo: nothing fits -> screen stop, no seal round, no consent round
    const nm = await runRoom(local.base, await loadRoom("no_match"));
    for (const s of nm.seats) {
      assertStringIncludes(s.outcome.result!.for_you!, "no match in this room");
      assertStringIncludes(s.outcome.result!.shared!, "Mutual matches: 0.");
      assertEquals(s.outcome.result!.contact, undefined);
      assertEquals(s.outcome.rounds, [1]);
    }
    // Ana + Ben, Ben's agent seals NO: "no mutual match", nobody learns who declined, no consent round
    const fx = await loadRoom("teammate_match");
    fx.guests = [{ brain: "ben", consent: "yes", seal: "no" }];
    const sealNo = await runRoom(local.base, fx);
    for (const s of sealNo.seats) {
      assertStringIncludes(s.outcome.result!.for_you!, "no mutual match in this room");
      assert(!/declined|said no|NO\b/.test(s.outcome.result!.for_you!.replace("no mutual match", "")), "no word on who said what");
      assertEquals(s.outcome.result!.contact, undefined);
      assertEquals(s.outcome.rounds, [1, 2, "seal"]);
    }
    assertEquals(local.worker.vault.size(), 0);
  } finally {
    await local.stop();
  }
} });
