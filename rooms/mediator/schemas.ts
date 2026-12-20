// Closed schemas for every model output the mediator uses (DESIGN 7.4.1).
import { arr, enumOf, int, obj, type Schema, str } from "./schema.ts";

export const LABELS = ["EXPLICIT", "OBSERVED", "INFERRED", "UNKNOWN"] as const;
export type Label = typeof LABELS[number];

const ALIAS = /^P[0-9]{1,3}$/;
const KEY = /^[a-z0-9_.-]{1,40}$/;

// ---- opening: goal-specific round-1 questions (at most 3 per role) ----
export const PlanOut = obj({
  questions: arr(obj({ role: str(1, 40), key: str(1, 40, KEY), text: str(10, 300) }), 0, 9),
});
export type PlanOut = ReturnType<typeof PlanOut> extends { ok: true; value: infer T } ? T : never;

// ---- quarantine: one seat's raw answers -> SeatProfile ----
export const PROFILE_ITEM_MAX = 200;
export const PROFILE_LIST_MAX = 16;
const Item = obj({ text: str(1, PROFILE_ITEM_MAX), label: enumOf(LABELS), refs: arr(str(1, 120), 0, 3) }, ["refs"]);
export type ProfileItem = { text: string; label: Label; refs?: string[] };
export const SeatProfile = obj({
  offers: arr(Item, 0, PROFILE_LIST_MAX),
  needs: arr(Item, 0, PROFILE_LIST_MAX),
  interests: arr(Item, 0, PROFILE_LIST_MAX),
  constraints: arr(Item, 0, PROFILE_LIST_MAX),
  claims: arr(Item, 0, PROFILE_LIST_MAX),
});
export type SeatProfile = {
  offers: ProfileItem[];
  needs: ProfileItem[];
  interests: ProfileItem[];
  constraints: ProfileItem[];
  claims: ProfileItem[];
};
export const PROFILE_LISTS = ["offers", "needs", "interests", "constraints", "claims"] as const;

/**
 * Repair a quarantine output before the closed schema sees it (bug of 14.12.2026: one item longer than the limit made
 * the whole profile fall back to empty, so the mediator wrote its result from empty profiles). Keeps every usable
 * item: cuts an over-long text at a word boundary, maps an unknown label to INFERRED, keeps at most 3 refs of at
 * most 120 characters, keeps at most PROFILE_LIST_MAX items per list, ignores unknown keys, turns a bare string
 * item into an INFERRED item. The closed schema still runs afterwards; nothing here adds content.
 */
export function repairProfileRaw(v: unknown): unknown {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return v;
  const rec = v as Record<string, unknown>;
  const cut = (t: string, n: number) => {
    const s = t.replace(/\s+/g, " ").trim();
    if (s.length <= n) return s;
    // "..." and not the ellipsis character: the schema's NFKC cleaning turns that one character into three.
    const head = s.slice(0, n - 3);
    const sp = head.lastIndexOf(" ");
    return (sp > n * 0.6 ? head.slice(0, sp) : head).trimEnd() + "...";
  };
  const out: Record<string, unknown> = {};
  for (const list of PROFILE_LISTS) {
    const raw = Array.isArray(rec[list]) ? rec[list] as unknown[] : [];
    const items: Record<string, unknown>[] = [];
    for (const it of raw) {
      if (items.length >= PROFILE_LIST_MAX) break;
      let text = "", label: unknown = "INFERRED", refs: unknown = undefined;
      if (typeof it === "string") text = it;
      else if (typeof it === "object" && it !== null && !Array.isArray(it)) {
        const o = it as Record<string, unknown>;
        text = typeof o.text === "string" ? o.text : "";
        label = typeof o.label === "string" ? o.label.toUpperCase() : "INFERRED";
        refs = o.refs;
      }
      text = cut(text, PROFILE_ITEM_MAX);
      if (!text) continue;
      const item: Record<string, unknown> = {
        text,
        label: (LABELS as readonly string[]).includes(label as string) ? label : "INFERRED",
      };
      if (Array.isArray(refs)) {
        const r = refs.filter((x) => typeof x === "string" && x.trim()).slice(0, 3).map((x) => cut(x as string, 120));
        if (r.length) item.refs = r;
      }
      items.push(item);
    }
    out[list] = items;
  }
  return out;
}

// ---- follow-ups (DEEP), shared by all templates ----
const FollowQ = obj({ key: str(1, 40, KEY), text: str(10, 300) });
export const Followups = arr(obj({ alias: str(2, 4, ALIAS), questions: arr(FollowQ, 0, 4) }), 0, 100);
export type Followup = { alias: string; questions: { key: string; text: string }[] };

// ---- teammate_match SCREEN ----
export const TmScreen = obj({
  pairs: arr(obj({ a: str(2, 4, ALIAS), b: str(2, 4, ALIAS), verdict: enumOf(["continue", "stop"] as const), reason: str(1, 200) }), 0, 1000),
  followups: Followups,
});
export type TmScreen = { pairs: { a: string; b: string; verdict: "continue" | "stop"; reason: string }[]; followups: Followup[] };

// ---- teammate_match final verdicts (after DEEP + contradiction search) ----
export const VERDICTS = ["strong", "possible", "no_match"] as const;
export type Verdict = typeof VERDICTS[number];
const Reason = str(1, 200);
/** v6: a seat's own next steps in teammate_match, written before the seal round: one list for a mutual match, one otherwise. */
const TmSteps = arr(obj({ alias: str(2, 4, ALIAS), if_match: arr(str(1, 200), 0, 4), otherwise: arr(str(1, 200), 0, 4) }, ["if_match", "otherwise"]), 0, 100);
export type TmStep = { alias: string; if_match?: string[]; otherwise?: string[] };
export const TmFinal = obj({
  pairs: arr(obj({
    a: str(2, 4, ALIAS),
    b: str(2, 4, ALIAS),
    score: int(0, 100),
    verdict: enumOf(VERDICTS),
    reasons: arr(Reason, 0, 4),
    risks: arr(Reason, 0, 3), // the three strongest reasons it might fail (contradiction search)
    caveats: arr(Reason, 0, 4),
    ideas: arr(obj({ title: str(1, 80), why: str(1, 200) }), 0, 3),
    first_questions: arr(str(5, 200), 0, 2),
  }), 0, 1000),
  followups: Followups,
  next_steps: TmSteps,
}, ["next_steps"]);
export type TmPair = {
  a: string; b: string; score: number; verdict: Verdict; reasons: string[]; risks: string[]; caveats: string[];
  ideas: { title: string; why: string }[]; first_questions: string[];
};
export type TmFinal = { pairs: TmPair[]; followups: Followup[]; next_steps?: TmStep[] };

// ---- shortlist ----
export const SlCriteria = obj({
  criteria: arr(obj({ key: str(1, 40, KEY), text: str(3, 120), kind: enumOf(["must", "nice"] as const) }), 1, 6),
});
export type Criterion = { key: string; text: string; kind: "must" | "nice" };
export const SlRank = obj({
  ranking: arr(obj({
    alias: str(2, 4, ALIAS),
    score: int(0, 100),
    fit: enumOf(VERDICTS),
    reasons: arr(Reason, 0, 4),
    caveats: arr(Reason, 0, 4),
    gaps: arr(Reason, 0, 3),
  }), 0, 100),
  // v6: each candidate's own next steps (same shape as open / service_fit).
  next_steps: arr(obj({ alias: str(2, 4, ALIAS), steps: arr(str(1, 200), 0, 4) }), 0, 100),
}, ["next_steps"]);
export type SlEntry = { alias: string; score: number; fit: Verdict; reasons: string[]; caveats: string[]; gaps: string[] };

// ---- v5 (S4): per-seat next steps and the build brief, shared by the open and service_fit final calls ----
export const NextSteps = arr(obj({ alias: str(2, 4, ALIAS), steps: arr(Reason, 0, 4) }), 0, 100);
export type NextStep = { alias: string; steps: string[] };
const Line = (n: number) => str(1, n);
export const BuildBrief = obj({
  title: Line(80),
  problem: Line(400),
  users: Line(300),
  must_have: arr(Line(160), 0, 6),
  not_now: arr(Line(160), 0, 6),
  stack: Line(200),
  done_when: arr(Line(160), 0, 6),
});
export type BuildBrief = { title: string; problem: string; users: string; must_have: string[]; not_now: string[]; stack: string; done_when: string[] };

// ---- service_fit ----
/** Any value: a raw optional block passes the closed schema untouched and is validated on its own by the worker. */
const RawBlock: Schema<unknown> = (v) => ({ ok: true, value: v });
/**
 * v7: the work order of a deal room (a service_fit room whose goal starts with "Deal:"). Validated on its own by the
 * worker (WorkOrder), so an invalid work order costs the room only its work order (printed as undecided), never its result.
 * The price line is never written by the model: the code compares the two private price answers.
 */
export const WO_FITS = ["yes", "partly", "no", "undecided"] as const;
export type WorkOrder = {
  fit: typeof WO_FITS[number]; basis: "participants" | "goal"; service: string; inputs_needed: { name: string; why: string }[];
  deliverable: string[]; acceptance: string[]; not_included: string[]; open_questions: string[];
};
export const WorkOrder = obj({
  fit: enumOf(WO_FITS),
  basis: enumOf(["participants", "goal"] as const),
  service: Reason,
  inputs_needed: arr(obj({ name: str(1, 40, /^[^:`\n]+$/), why: Reason }), 0, 8),
  deliverable: arr(Reason, 0, 5),
  acceptance: arr(Reason, 0, 5),
  not_included: arr(Reason, 0, 5),
  open_questions: arr(Reason, 0, 5),
}, ["inputs_needed", "not_included", "open_questions"]);
export const SfFit = obj({
  fit: enumOf(["yes", "partly", "no"] as const),
  reasons: arr(Reason, 0, 4),
  first_steps: arr(Reason, 0, 3),
  open_questions: arr(Reason, 0, 4),
  caveats: arr(Reason, 0, 4),
  next_steps: NextSteps,
  build_brief: BuildBrief,
  work_order: RawBlock,
  followups: Followups,
}, ["next_steps", "build_brief", "work_order"]);
export type SfFit = {
  fit: "yes" | "partly" | "no"; reasons: string[]; first_steps: string[]; open_questions: string[]; caveats: string[];
  next_steps?: NextStep[]; build_brief?: BuildBrief; work_order?: unknown; followups: Followup[];
};

// ---- open ----
/** v5 (S3): every conclusion says where it comes from; "goal" = only from the goal's wording (dropped by the code). */
export const BASES = ["participants", "goal"] as const;
export type Conclusion = { text: string; basis: typeof BASES[number] };
/**
 * v6: the verdict of a review room (an open room whose goal starts with "Review:"). Validated on its own by the worker
 * (ReviewVerdict), so an invalid verdict costs the room only its verdict (printed as undecided), never its result.
 */
export const VERDICT_WORDS = ["accepted", "changes_requested", "undecided"] as const;
export type ReviewVerdict = { verdict: typeof VERDICT_WORDS[number]; basis: typeof BASES[number]; reasons: string[]; requested_changes: string[] };
export const ReviewVerdict = obj({
  verdict: enumOf(VERDICT_WORDS),
  basis: enumOf(BASES),
  reasons: arr(Reason, 1, 5),
  requested_changes: arr(Reason, 0, 5),
}, ["requested_changes"]);
/** Any value: the raw review verdict passes the open schema untouched and is checked by ReviewVerdict in the worker. */
const Raw: Schema<unknown> = (v) => ({ ok: true, value: v });

export const OpenOut = obj({
  conclusions: arr(obj({ text: Reason, basis: enumOf(BASES) }), 0, 6),
  caveats: arr(Reason, 0, 4),
  goal_disagreements: arr(Reason, 0, 3),
  next_steps: NextSteps,
  build_brief: BuildBrief,
  review_verdict: Raw,
  followups: Followups,
}, ["goal_disagreements", "next_steps", "build_brief", "review_verdict"]);
export type OpenOut = {
  conclusions: Conclusion[]; caveats: string[]; goal_disagreements?: string[]; next_steps?: NextStep[]; build_brief?: BuildBrief;
  review_verdict?: unknown; followups: Followup[];
};

const cutText = (t: string, n: number) => {
  const s = t.replace(/\s+/g, " ").trim();
  if (s.length <= n) return s;
  const head = s.slice(0, n - 3);
  const sp = head.lastIndexOf(" ");
  return (sp > n * 0.6 ? head.slice(0, sp) : head).trimEnd() + "...";
};
const strList = (v: unknown, max: number, n: number): string[] | unknown =>
  Array.isArray(v) ? v.filter((x) => typeof x === "string" && x.trim()).slice(0, max).map((x) => cutText(x as string, n)) : v;

/** v5: next steps and build brief are cut to their limits (never invented); an empty brief is removed. */
function repairV5(rec: Record<string, unknown>) {
  if (Array.isArray(rec.next_steps)) {
    rec.next_steps = (rec.next_steps as unknown[]).filter((x) => x && typeof x === "object" && !Array.isArray(x)).slice(0, 100).map((x) => {
      const o = x as Record<string, unknown>;
      return { alias: o.alias, steps: strList(o.steps, 4, 200) };
    });
  } else if (rec.next_steps === null) delete rec.next_steps;
  const b = rec.build_brief;
  if (b === null) delete rec.build_brief;
  else if (b && typeof b === "object" && !Array.isArray(b)) {
    const o = { ...(b as Record<string, unknown>) };
    for (const [k, n] of [["title", 80], ["problem", 400], ["users", 300], ["stack", 200]] as const) if (typeof o[k] === "string") o[k] = cutText(o[k] as string, n);
    for (const k of ["must_have", "not_now", "done_when"] as const) o[k] = o[k] === undefined ? [] : strList(o[k], 6, 160);
    rec.build_brief = o;
  }
}

/** Same repair as for profiles (bug of 14.12.2026): an over-long conclusion or caveat is cut at a word, extra ones
 *  are dropped, so one long sentence no longer costs the whole open-room result a retry or the fallback.
 *  v5: a plain-string conclusion (an older prompt or a model that ignored the basis) counts as basis "participants";
 *  the goal-echo check in the worker still looks at it. An unknown basis is refused by the schema, not guessed. */
export function repairOpenRaw(v: unknown): unknown {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return v;
  const rec = { ...(v as Record<string, unknown>) };
  if (Array.isArray(rec.conclusions)) {
    rec.conclusions = (rec.conclusions as unknown[]).map((x) =>
      typeof x === "string" ? { text: x, basis: "participants" } : x && typeof x === "object" && !Array.isArray(x) && typeof (x as { text?: unknown }).text === "string"
        ? { ...(x as Record<string, unknown>), basis: (x as { basis?: unknown }).basis ?? "participants" }
        : x
    ).filter((x) => !(x && typeof x === "object" && typeof (x as { text?: unknown }).text === "string" && !(x as { text: string }).text.trim()))
      .slice(0, 6).map((x) => x && typeof x === "object" && typeof (x as { text?: unknown }).text === "string" ? { ...(x as object), text: cutText((x as { text: string }).text, 200) } : x);
  }
  for (const [k, max] of [["caveats", 4], ["goal_disagreements", 3]] as const) rec[k] = strList(rec[k], max, 200);
  if (rec.goal_disagreements === undefined || rec.goal_disagreements === null) delete rec.goal_disagreements;
  repairV5(rec);
  if (!Array.isArray(rec.followups)) rec.followups = [];
  return rec;
}

/** v5: the same cutting for the service_fit output's next steps and brief. */
export function repairSfRaw(v: unknown): unknown {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return v;
  const rec = { ...(v as Record<string, unknown>) };
  repairV5(rec);
  return rec;
}

// ---- participant-side: seal decision (agents/) ----
export const SealDecision = obj({ decision: enumOf(["YES", "NO"] as const), reason: str(0, 200) }, ["reason"]);

// deno-lint-ignore no-explicit-any
export const SCHEMAS: Record<string, Schema<any>> = {
  plan: PlanOut, quarantine: SeatProfile, tm_screen: TmScreen, tm_final: TmFinal, sl_criteria: SlCriteria,
  sl_rank: SlRank, sf_fit: SfFit, open_conclude: OpenOut,
};

/**
 * v6: the same cutting for the next steps of the teammate_match and shortlist final calls (over-long steps are cut,
 * extra ones dropped, a null list removed), so a long step never costs the room its verdict. Nothing is invented.
 */
export function repairStepsRaw(v: unknown): unknown {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return v;
  const rec = { ...(v as Record<string, unknown>) };
  if (rec.next_steps === null) delete rec.next_steps;
  else if (Array.isArray(rec.next_steps)) {
    rec.next_steps = (rec.next_steps as unknown[]).filter((x) => x && typeof x === "object" && !Array.isArray(x)).slice(0, 100).map((x) => {
      const o = x as Record<string, unknown>;
      const out: Record<string, unknown> = { alias: o.alias };
      for (const k of ["steps", "if_match", "otherwise"]) if (o[k] !== undefined && o[k] !== null) out[k] = strList(o[k], 4, 200);
      return out;
    });
  }
  return rec;
}

/**
 * v7: the work order's lines are cut to their limits (over-long lines at a word, extra items dropped, a colon in an
 * input name made a dash), so one long line never costs the room its work order. Nothing is invented.
 */
export function repairWorkOrderRaw(v: unknown): unknown {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return v;
  const rec = { ...(v as Record<string, unknown>) };
  if (typeof rec.service === "string") rec.service = cutText(rec.service, 200);
  for (const [k, max] of [["deliverable", 5], ["acceptance", 5], ["not_included", 5], ["open_questions", 5]] as const) {
    if (rec[k] === null) delete rec[k];
    else rec[k] = strList(rec[k], max, 200);
  }
  if (rec.inputs_needed === null) delete rec.inputs_needed;
  else if (Array.isArray(rec.inputs_needed)) {
    rec.inputs_needed = rec.inputs_needed.filter((x) => x && typeof x === "object" && !Array.isArray(x)).slice(0, 8).map((x) => {
      const o = x as Record<string, unknown>;
      return {
        name: typeof o.name === "string" ? cutText(o.name.replace(/[:`\r\n]+/g, " - "), 40) : o.name,
        why: typeof o.why === "string" ? cutText(o.why, 200) : o.why,
      };
    });
  }
  return rec;
}
