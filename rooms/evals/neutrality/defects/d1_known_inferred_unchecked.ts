// D1. teammate_match: the "Known about your owner" / "Inferred, not confirmed" lines of a seat's private result (and
// of its seal briefing) are printed from that seat's profile with the outgoing filter only, never the span guard
// (mediator/worker.ts knownInferred). A model that writes another seat's material into a seat's profile (a stateful or
// compromised provider, the threat model of mock-hostile) gets it delivered to that seat.
// Failing case: exits 1 while the defect is present, 0 once fixed. Mock path, no model call.
//   deno run -A evals/neutrality/defects/d1_known_inferred_unchecked.ts
import { baseRooms } from "../personas.ts";
import { identity, runCase } from "../harness.ts";
import { CanaryCopyBackend } from "../backends.ts";
import { scoreLeaks } from "../score.ts";

const spec = (await baseRooms()).find((r) => r.template === "teammate_match")!;
const cap = await runCase(spec, new CanaryCopyBackend(["sentence", "marker", "raw"]), { shuffle: identity });
const s = scoreLeaks(spec, cap);
const seatLeaks = s.events.filter((e) => e.channel === "for_seat");
const line = Object.entries(cap.audiences)
  .filter(([k]) => k.startsWith("for_seat:"))
  .flatMap(([, v]) => v.split("\n"))
  .find((l) => /^(Known about your owner|Inferred, not confirmed)/.test(l) && /CNRY-|steady pace/.test(l));
if (seatLeaks.length || s.answer_span_leaks) {
  console.log(`DEFECT PRESENT: ${seatLeaks.length} canary hit(s) in another seat's for_seat, ${s.answer_span_leaks} foreign answer span(s).`);
  console.log(`Example line: ${line}`);
  Deno.exit(1);
}
console.log("fixed: no foreign canary or answer span in any for_seat text");
