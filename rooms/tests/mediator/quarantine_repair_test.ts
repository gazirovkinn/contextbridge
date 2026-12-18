// Bug of 14.12.2026: one over-long profile item made the closed schema refuse the whole quarantine output twice,
// the mediator fell back to an empty profile and wrote the room's result from empty profiles.
import { assert, assertEquals } from "jsr:@std/assert@1";
import { OpenOut, PROFILE_ITEM_MAX, PROFILE_LISTS, repairOpenRaw, repairProfileRaw, SeatProfile } from "../../mediator/schemas.ts";
import { validate } from "../../mediator/schema.ts";

const long = "Bachelor student at WU Vienna since 09/2024 who started the SBWLs Digital Marketing and Retail Marketing in December 2026, including R analysis, and keeps Consumer Research on a shortlist for next semester";

Deno.test("an over-long item no longer empties the profile", () => {
  const raw = {
    offers: [{ text: "R data analysis", label: "EXPLICIT" }],
    needs: [{ text: long, label: "EXPLICIT", refs: ["profile notes"] }],
    interests: ["growth marketing", { text: "AI agents", label: "observed", refs: ["a", "b", "c", "d", "e"] }],
    constraints: [],
    claims: [{ text: "x".repeat(400), label: "UNKNOWN" }, { text: "   ", label: "EXPLICIT" }],
    notes: "an extra key the model added",
  };
  assert(!validate(SeatProfile, raw).ok, "the raw output is refused by the closed schema, as on 14.12");
  const v = validate(SeatProfile, repairProfileRaw(raw));
  assert(v.ok, v.ok ? "" : v.error);
  const p = v.value;
  assertEquals(p.offers.length, 1);
  assertEquals(p.needs.length, 1);
  assert(p.needs[0].text.length <= PROFILE_ITEM_MAX && p.needs[0].text.startsWith("Bachelor student at WU Vienna"));
  assertEquals(p.interests.map((i) => i.label), ["INFERRED", "OBSERVED"]);
  assertEquals(p.interests[1].refs?.length, 3);
  assertEquals(p.claims.length, 1, "the empty item is dropped, the long one is cut");
  for (const l of PROFILE_LISTS) assert(Array.isArray(p[l]));
});

Deno.test("repair never invents content", () => {
  const v = validate(SeatProfile, repairProfileRaw({}));
  assert(v.ok);
  for (const l of PROFILE_LISTS) assertEquals(v.value[l].length, 0);
  assertEquals(repairProfileRaw("not an object"), "not an object");
});

Deno.test("an over-long open-room conclusion is cut, not refused (second refusal of 14.12)", () => {
  const raw = { conclusions: ["word ".repeat(80), "short one"], caveats: ["c"], followups: [] };
  assert(!validate(OpenOut, raw).ok);
  const v = validate(OpenOut, repairOpenRaw(raw));
  assert(v.ok, v.ok ? "" : v.error);
  assertEquals(v.value.conclusions.length, 2);
  assert(v.value.conclusions[0].text.length <= 200 && v.value.conclusions[0].text.endsWith("..."));
  assertEquals(v.value.conclusions.map((c) => c.basis), ["participants", "participants"], "v5: a plain string counts as basis participants");
});
