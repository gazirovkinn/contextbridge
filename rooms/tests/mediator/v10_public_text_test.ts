// v10 (CHANGES_V10_PUBLIC_TEXT.md): a span of an answer that lies whole inside the room goal is public in that room.
// Fictional listing and answers only.
import { assert, assertEquals } from "./_assert.ts";
import { SpanGuard } from "../../mediator/checks.ts";

const goal = [
  "Deal: Check our vendor contract for risky clauses before we sign it.",
  "Candidate skill: Clause scanner by Example Tools (fictional). Reads a plain-text contract and flags risky clauses.",
  "It returns: A list of findings, each with rule, severity, clause number and a suggested edit.",
].join("\n");
const seller = "For one run the client receives a list of findings, each with rule, severity, clause number and a suggested edit, plus a weekly call with our in-house reviewer.";
const buyer = "We sign in two weeks and our lawyer has little time.";
const g = new SpanGuard([
  { seatId: "seller", texts: [seller], evidence: [], shareRefs: false },
  { seatId: "buyer", texts: [buyer], evidence: [], shareRefs: false },
], [goal, "Deal: Clause scanner"]);
const all = ["buyer", "seller"];

Deno.test("v10: a line whose only overlap with an answer lies inside the goal is released", () => {
  const line = "Service: a list of findings, each with rule, severity, clause number and a suggested edit.";
  assert(g.ok(line, all));
  assertEquals(g.explain(line, all), []);
  assert(!g.spanOnly(line, all)); // nothing to rephrase
});

Deno.test("v10: one more word of the answer beyond the goal's span is withheld, as before", () => {
  const line = "Service: a list of findings, each with rule, severity, clause number and a suggested edit, plus a weekly check.";
  assertEquals(g.leaks(line, all), ["seller"]);
  assertEquals(g.explain(line, all)[0].kind, "window");
  assert(g.spanOnly(line, all)); // still gets the one rephrase chance of v9
  // The seller's own wording outside the goal stays guarded on its own too.
  assertEquals(g.leaks("They add a weekly call with our in-house reviewer.", all), ["seller"]);
  // Back to the seller alone it may go (unchanged rule).
  assert(g.ok(line, ["seller"]));
});
