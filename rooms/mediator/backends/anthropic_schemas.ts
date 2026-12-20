// JSON Schemas for the Claude API's structured outputs (`output_config.format`), one per mediator purpose. They mirror
// the closed schemas in ../schemas.ts in shape only: keys, types, enums, required and optional keys.
//
// Verified 20.12.2026 on "Structured outputs schema rules" (platform.claude.com/docs/en/build-with-claude/structured-
// outputs/schema-rules): every object needs additionalProperties false; minLength/maxLength, minimum/maximum and array
// limits other than minItems 0 or 1 are refused with a 400; at most 24 optional parameters per request. So the length,
// count and number limits are NOT here: the worker's own validator and repair functions still enforce them, unchanged.
// Patterns are left out too (the docs warn that complex patterns can cause a 400); the worker checks them.

type J = Record<string, unknown>;

const s = (): J => ({ type: "string" });
const i = (): J => ({ type: "integer" });
const e = (values: readonly string[]): J => ({ type: "string", enum: [...values] });
const a = (items: J): J => ({ type: "array", items });
/** Closed object: every key listed; `optional` keys may be left out. */
function o(props: Record<string, J>, optional: string[] = []): J {
  return { type: "object", properties: props, required: Object.keys(props).filter((k) => !optional.includes(k)), additionalProperties: false };
}

const LABELS = ["EXPLICIT", "OBSERVED", "INFERRED", "UNKNOWN"] as const;
const VERDICTS = ["strong", "possible", "no_match"] as const;
const BASES = ["participants", "goal"] as const;

const ITEM = o({ text: s(), label: e(LABELS), refs: a(s()) }, ["refs"]);
const FOLLOWUPS = a(o({ alias: s(), questions: a(o({ key: s(), text: s() })) }));
const NEXT_STEPS = a(o({ alias: s(), steps: a(s()) }));
const BUILD_BRIEF = o({ title: s(), problem: s(), users: s(), must_have: a(s()), not_now: a(s()), stack: s(), done_when: a(s()) });
const REVIEW_VERDICT = o({ verdict: e(["accepted", "changes_requested", "undecided"]), basis: e(BASES), reasons: a(s()), requested_changes: a(s()) }, [
  "requested_changes",
]);

export const JSON_SCHEMAS: Record<string, J> = {
  plan: o({ questions: a(o({ role: s(), key: s(), text: s() })) }),
  quarantine: o({ offers: a(ITEM), needs: a(ITEM), interests: a(ITEM), constraints: a(ITEM), claims: a(ITEM) }),
  tm_screen: o({ pairs: a(o({ a: s(), b: s(), verdict: e(["continue", "stop"]), reason: s() })), followups: FOLLOWUPS }),
  tm_final: o({
    pairs: a(o({
      a: s(),
      b: s(),
      score: i(),
      verdict: e(VERDICTS),
      reasons: a(s()),
      risks: a(s()),
      caveats: a(s()),
      ideas: a(o({ title: s(), why: s() })),
      first_questions: a(s()),
    })),
    followups: FOLLOWUPS,
    next_steps: a(o({ alias: s(), if_match: a(s()), otherwise: a(s()) }, ["if_match", "otherwise"])),
  }, ["next_steps"]),
  sl_criteria: o({ criteria: a(o({ key: s(), text: s(), kind: e(["must", "nice"]) })) }),
  sl_rank: o({
    ranking: a(o({ alias: s(), score: i(), fit: e(VERDICTS), reasons: a(s()), caveats: a(s()), gaps: a(s()) })),
    next_steps: NEXT_STEPS,
  }, ["next_steps"]),
  sf_fit: o({
    fit: e(["yes", "partly", "no"]),
    reasons: a(s()),
    first_steps: a(s()),
    open_questions: a(s()),
    caveats: a(s()),
    next_steps: NEXT_STEPS,
    build_brief: BUILD_BRIEF,
    followups: FOLLOWUPS,
  }, ["next_steps", "build_brief"]),
  open_conclude: o({
    conclusions: a(o({ text: s(), basis: e(BASES) })),
    caveats: a(s()),
    goal_disagreements: a(s()),
    next_steps: NEXT_STEPS,
    build_brief: BUILD_BRIEF,
    review_verdict: REVIEW_VERDICT,
    followups: FOLLOWUPS,
  }, ["goal_disagreements", "next_steps", "build_brief", "review_verdict"]),
};

export function jsonSchemaFor(purpose: string): J | undefined {
  return JSON_SCHEMAS[purpose];
}

/** Count of optional keys in a schema (the API allows 24 per request). */
export function optionalCount(schema: unknown): number {
  if (!schema || typeof schema !== "object") return 0;
  const sch = schema as J;
  let n = 0;
  if (sch.type === "object" && sch.properties) {
    const req = new Set((sch.required as string[]) ?? []);
    for (const [k, v] of Object.entries(sch.properties as Record<string, unknown>)) {
      if (!req.has(k)) n++;
      n += optionalCount(v);
    }
  }
  if (sch.type === "array") n += optionalCount(sch.items);
  return n;
}
