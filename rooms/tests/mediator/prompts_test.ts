// Contradiction search stays one field of the final verdict (no extra model call): the final prompts ask for it in
// words, the schemas keep the caveat list, and the code refuses a positive verdict without a caveat (M3, item 4).
import { assert, assertEquals, assertStringIncludes } from "./_assert.ts";
import { CONTRADICTION, SCHEMA_HINT, SYSTEM } from "../../mediator/prompts.ts";
import { caveatRuleOk } from "../../mediator/checks.ts";
import { SfFit, SlRank, TmFinal } from "../../mediator/schemas.ts";
import { validate } from "../../mediator/schema.ts";

Deno.test("prompts: every final call asks for the three strongest failure reasons, a check against the profiles and a kept caveat", () => {
  for (const p of ["tm_final", "sl_rank", "sf_fit", "open_conclude"]) {
    assertStringIncludes(SYSTEM[p], CONTRADICTION, p);
    assertStringIncludes(SYSTEM[p], "three strongest reasons this match or choice might fail");
    assertStringIncludes(SYSTEM[p], "check each against the profiles");
    assertStringIncludes(SYSTEM[p], "keep at least one of them as a caveat");
    assertStringIncludes(SCHEMA_HINT[p], '"caveats"', p);
  }
  assertStringIncludes(SCHEMA_HINT.tm_final, '"risks"');
});

Deno.test("prompts: schemas keep the caveat list; the caveat rule refuses a positive verdict without one", () => {
  const pair = { a: "P1", b: "P2", score: 80, verdict: "strong", reasons: ["r"], risks: ["x", "y", "z"], caveats: [], ideas: [], first_questions: [] };
  const v = validate(TmFinal, { pairs: [pair], followups: [] });
  assert(v.ok, "schema accepts the shape");
  assertEquals(caveatRuleOk([{ verdict: "strong", caveats: [] }]), false);
  assertEquals(caveatRuleOk([{ verdict: "partly", caveats: [] }]), false);
  assertEquals(caveatRuleOk([{ verdict: "no_match", caveats: [] }]), true);
  assertEquals(caveatRuleOk([{ verdict: "yes", caveats: ["self-reported"] }]), true);
  assert(validate(SfFit, { fit: "yes", reasons: [], first_steps: [], open_questions: [], caveats: ["c"], followups: [] }).ok);
  assert(validate(SlRank, { ranking: [{ alias: "P1", score: 1, fit: "possible", reasons: [], caveats: ["c"], gaps: [] }] }).ok);
});
