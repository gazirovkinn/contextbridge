// Owner-only questions (CONTRACT_DIFFS, LEAD-R2 14.12): permission comes only from the owner. The participant never
// decides share_refs or consent itself; an owner preset sends the affirmative with owner_confirmation; a bare YES is
// refused by the server (422 owner_confirmation_required) and no contact is exchanged. The server-side tests run once
// S3's change is in deploy/functions/rooms/rooms.ts.
import { assert, assertEquals } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { answerFor } from "../../agents/participant.ts";
import { loadBrain, loadRoom, runRoom, startLocal } from "../../demo/scenario.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const serverSrc = await Deno.readTextFile(new URL("../../deploy/functions/rooms/rooms.ts", import.meta.url));
const serverHasOwnerOnly = serverSrc.includes("owner_confirmation_required");
const SHARE = { id: "q1", text: "May the references your agent gives be named in the shared result? Answer yes or no; if unsure, answer no.", answer_schema: { type: "choice", choices: ["yes", "no"] }, owner_only: true };
const CONSENT = { id: "q2", text: "Exchange contact details?", answer_schema: { type: "owner_consent" }, owner_only: true };

Deno.test("participant: owner-only questions are never decided by the agent; a preset sends the owner's form", async () => {
  const elif = await loadBrain("elif"); // its brain says share_refs yes: that is data, not the owner's decision
  assertEquals(answerFor(elif, SHARE, 1, {}), { question_id: "q1", answer: "no" });
  assertEquals(answerFor(elif, SHARE, 1, { shareRefs: "yes" }), { question_id: "q1", answer: "yes", owner_confirmation: { source: "owner_preset", words: "--share-refs yes" } });
  const ana = await loadBrain("ana");
  assertEquals(answerFor(ana, CONSENT, "consent", {}), { question_id: "q2", answer: "NO" });
  const yes = answerFor(ana, CONSENT, "consent", { consent: "yes" });
  assertEquals([yes.answer, yes.owner_confirmation], ["YES", { source: "owner_preset", words: "--consent yes" }]);
  // A server without the field: no form is sent (it would be refused as an unknown field).
  const legacy = answerFor(ana, { ...CONSENT, owner_only: undefined }, "consent", { consent: "yes" });
  assertEquals(legacy.owner_confirmation, undefined);
});

Deno.test({ name: "owner-only: consent YES without the owner's form -> 422, no contact exchanged", ignore: !serverHasOwnerOnly, ...opts, fn: async () => {
  const local = await startLocal(new MockBackend(), { shuffle: (x) => [...x] });
  try {
    const fx = await loadRoom("teammate_match");
    fx.guests = fx.guests.map((g) => (g.brain === "ben" ? { ...g, bare_consent: true } : g));
    const run = await runRoom(local.base, fx);
    const ben = run.seats.find((s) => s.brain.name === "Ben Ortner")!;
    const ana = run.seats.find((s) => s.brain.name === "Ana Kovac")!;
    assert(ben.outcome.refused?.includes("owner_confirmation_required"), `Ben's bare YES was not refused: ${JSON.stringify(ben.outcome.refused)}`);
    assert(ana.outcome.result?.for_you?.includes("mutual match with"), "no verdict");
    assert(!ana.outcome.result?.contact && !ben.outcome.result?.contact, "a contact was exchanged without the owner's form");
    assert(ana.outcome.result?.for_you !== undefined && !JSON.stringify(ana.bodies).includes(ben.brain.contact ?? "\u0000"), "Ben's contact reached Ana");
    assert(!local.logs.some((l) => l.event === "owner_only_unsupported"), "the worker fell back to the legacy plan");
  } finally {
    await local.stop();
  }
} });
