// Deterministic rule-based backend: no network, no model. It abstracts answers to a fixed vocabulary
// (the "data abstraction" half of the firewall, in its simplest form) and scores by set overlap.
import type { Backend, ModelRequest, ModelResponse } from "./types.ts";
import type { Criterion, ProfileItem, SeatProfile, TmPair } from "../schemas.ts";
import { canon } from "../text.ts";
import { goalOptions } from "../goal.ts";

export const VOCAB = [
  // skills and fields
  "rust", "python", "typescript", "react", "frontend", "backend", "machine learning", "data engineering", "ux research",
  "user research", "interaction design", "ui design", "product management", "devops", "kubernetes", "postgres", "sql",
  "llm evaluation", "prompt engineering", "marketing", "sales", "event management", "social media", "copywriting",
  "public speaking", "privacy engineering", "cryptography", "security", "data protection", "gdpr", "ai agents",
  "ai safety", "teaching", "workshops", "seo", "generative engine optimization", "content strategy", "analytics",
  "web development", "mobile apps", "pitching", "fundraising", "accessibility", "testing", "open source",
  "community building", "storytelling", "video", "photography", "e-commerce", "retail", "coffee", "climate",
  "education", "health", "hardware", "embedded", "research", "structured data", "schema markup", "brand",
  "competitor analysis", "local search", "reviews", "customer support", "logistics", "cafe", "catering",
  // constraints
  "weekends only", "weekends", "weekdays", "evenings", "remote", "on-site", "vienna", "english", "german",
  "part-time", "full-time", "paid only", "unpaid", "december", "january", "february", "hackathon", "30 minutes",
  "45 minutes", "in person", "online",
] as const;

const CONFLICTS: [string, string][] = [["weekends only", "weekdays"], ["paid only", "unpaid"], ["remote", "on-site"]];

export function terms(text: string): string[] {
  const c = canon(text);
  const out: string[] = [];
  for (const v of VOCAB) {
    const re = new RegExp(`(^|[^\\p{L}\\p{N}])${v.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}($|[^\\p{L}\\p{N}])`, "u");
    if (re.test(c)) out.push(v);
  }
  return out;
}

type Ans = { key: string; hint: string; answer: string; evidence?: string[]; confidence_label?: string; unknown?: boolean };
type Prof = { alias: string; role?: string; profile: SeatProfile };

function set(items: ProfileItem[]): Set<string> {
  return new Set(items.map((i) => i.text));
}
function inter(a: Set<string>, b: Set<string>): string[] {
  return [...a].filter((x) => b.has(x)).sort();
}

export function mockQuarantine(answers: Ans[]): SeatProfile {
  const p: SeatProfile = { offers: [], needs: [], interests: [], constraints: [], claims: [] };
  const seen = new Set<string>();
  for (const a of answers) {
    if (a.unknown || !a.answer) continue;
    const list = (["offers", "needs", "interests", "constraints", "claims"] as const).includes(a.hint as never)
      ? (a.hint as keyof SeatProfile)
      : "claims";
    const label = (["EXPLICIT", "OBSERVED", "INFERRED"].includes(a.confidence_label ?? "") ? a.confidence_label : "INFERRED") as ProfileItem["label"];
    for (const t of terms(a.answer)) {
      const id = `${list}:${t}`;
      if (seen.has(id) || p[list].length >= 12) continue;
      seen.add(id);
      const item: ProfileItem = { text: t, label };
      const refs = (a.evidence ?? []).filter((r) => r.length <= 120).slice(0, 3);
      if (refs.length) item.refs = refs;
      p[list].push(item);
    }
  }
  return p;
}

function abilities(p: SeatProfile): Set<string> {
  return new Set([...p.offers, ...p.claims].map((i) => i.text));
}

export function pairScore(a: SeatProfile, b: SeatProfile): { score: number; aGivesB: string[]; bGivesA: string[]; shared: string[]; conflicts: string[]; overlap: string[] } {
  const aGivesB = inter(abilities(a), set(b.needs));
  const bGivesA = inter(abilities(b), set(a.needs));
  const shared = inter(set(a.interests), set(b.interests));
  const ca = set(a.constraints), cb = set(b.constraints);
  const conflicts = CONFLICTS.filter(([x, y]) => (ca.has(x) && cb.has(y)) || (ca.has(y) && cb.has(x))).map(([x, y]) => `${x} / ${y}`);
  const overlap = inter(set(a.offers), set(b.offers));
  const score = Math.max(0, Math.min(100, 15 * (aGivesB.length + bGivesA.length) + 10 * shared.length - 30 * conflicts.length + (aGivesB.length && bGivesA.length ? 10 : 0)));
  return { score, aGivesB, bGivesA, shared, conflicts, overlap };
}

function unknownCount(p: SeatProfile): number {
  return [...p.offers, ...p.claims].filter((i) => i.label === "INFERRED").length;
}

function tmPair(a: Prof, b: Prof): TmPair {
  const s = pairScore(a.profile, b.profile);
  const verdict = s.score >= 60 ? "strong" : s.score >= 30 ? "possible" : "no_match";
  const reasons: string[] = [];
  if (s.aGivesB.length) reasons.push(`${a.alias} offers ${s.aGivesB.slice(0, 3).join(", ")}, which ${b.alias} needs.`);
  if (s.bGivesA.length) reasons.push(`${b.alias} offers ${s.bGivesA.slice(0, 3).join(", ")}, which ${a.alias} needs.`);
  if (s.shared.length) reasons.push(`Both want to work on ${s.shared.slice(0, 3).join(", ")}.`);
  if (!reasons.length) reasons.push("No skill one side needs is offered by the other, and no shared topic was found.");
  const risks: string[] = [];
  for (const c of s.conflicts) risks.push(`Practical constraints clash (${c}).`);
  if (s.overlap.length) risks.push(`Both offer ${s.overlap.slice(0, 2).join(", ")}; roles may overlap.`);
  if (unknownCount(a.profile) + unknownCount(b.profile) > 0) risks.push("Some skills are inferred, not stated or observed.");
  risks.push("Skills are self-reported by the agents; depth is not verified.");
  const caveats = verdict === "no_match" ? [] : [risks[0], "The fit rests on what the agents reported; check depth in a first conversation."];
  const ideas = s.shared.slice(0, 3).map((t) => ({
    title: `A ${t} project`,
    why: `Joins ${(s.aGivesB[0] ?? "the skills")} from one side with ${(s.bGivesA[0] ?? "the skills")} from the other.`,
  }));
  const topic = s.shared[0] ?? s.aGivesB[0] ?? "a first project";
  return {
    a: a.alias, b: b.alias, score: s.score, verdict, reasons: reasons.slice(0, 4), risks: risks.slice(0, 3),
    caveats: caveats.slice(0, 4), ideas,
    first_questions: verdict === "no_match" ? [] : [`Which part of a ${topic} project would each of you own?`, "How many hours per week can each of you commit, and when?"],
  };
}

function pairs(ps: Prof[]): [Prof, Prof][] {
  const out: [Prof, Prof][] = [];
  for (let i = 0; i < ps.length; i++) for (let j = i + 1; j < ps.length; j++) out.push([ps[i], ps[j]]);
  return out;
}

/** v5 (S4): the alias's own next steps, from its own profile only (vocabulary terms, never another alias's items). */
function mockSteps(p: Prof, conclusion: string): { alias: string; steps: string[] } {
  const own = (l: keyof SeatProfile) => p.profile[l].map((i) => i.text);
  const steps = [`Check with your owner whether the group's conclusion (${conclusion}) suits them.`];
  if (own("offers")[0]) steps.push(`Offer what your owner brings: ${own("offers").slice(0, 2).join(", ")}.`);
  if (own("constraints")[0]) steps.push(`Hold your owner's window in the calendar: ${own("constraints").slice(0, 2).join(", ")}.`);
  if (own("needs")[0]) steps.push(`Write down what your owner still needs: ${own("needs").slice(0, 2).join(", ")}.`);
  return { alias: p.alias, steps: steps.slice(0, 4) };
}

/** v6: teammate_match steps for both outcomes, from the alias's own profile only. */
function mockTmSteps(p: Prof): { alias: string; if_match: string[]; otherwise: string[] } {
  const own = (l: keyof SeatProfile) => p.profile[l].map((i) => i.text);
  const if_match = ["Set up a first call with your match and agree who owns which part."];
  if (own("offers")[0]) if_match.push(`Prepare a short example of your owner's work in ${own("offers")[0]} to show your match.`);
  if (own("constraints")[0]) if_match.push(`Share your owner's working window with your match: ${own("constraints").slice(0, 2).join(", ")}.`);
  const otherwise = [`Look for a teammate in another room who brings ${own("needs")[0] ?? "the skills your owner lacks"}.`];
  if (own("interests")[0]) otherwise.push(`Keep a short project idea on ${own("interests")[0]} ready for the next room.`);
  return { alias: p.alias, if_match: if_match.slice(0, 4), otherwise: otherwise.slice(0, 4) };
}

/** v6: a candidate's own steps, from its own profile and its own gaps (criteria are public inside the room). */
function mockSlSteps(p: Prof, missing: string[]): { alias: string; steps: string[] } {
  const own = (l: keyof SeatProfile) => p.profile[l].map((i) => i.text);
  const steps: string[] = [];
  if (missing[0]) steps.push(`Collect one piece of evidence for ${missing[0]} before the host gets in touch.`);
  if (own("offers")[0]) steps.push(`Prepare a short example that shows your owner's ${own("offers")[0]}.`);
  if (own("constraints")[0]) steps.push(`Confirm your owner's availability: ${own("constraints").slice(0, 2).join(", ")}.`);
  return { alias: p.alias, steps: steps.slice(0, 4) };
}

/** v6: a review verdict from the profiles: needs named by participants are requested changes; none -> accepted. */
function mockReview(ps: Prof[]): Record<string, unknown> {
  const needs = [...new Set(ps.flatMap((p) => p.profile.needs.map((i) => i.text)))].sort();
  const offers = [...new Set(ps.flatMap((p) => p.profile.offers.map((i) => i.text)))].sort();
  if (!needs.length && !offers.length) {
    return { verdict: "undecided", basis: "participants", reasons: ["The participants gave too little to decide."], requested_changes: [] };
  }
  if (!needs.length) return { verdict: "accepted", basis: "participants", reasons: [`The participants found the work sound on ${offers.slice(0, 3).join(", ")}.`], requested_changes: [] };
  return {
    verdict: "changes_requested",
    basis: "participants",
    reasons: [`The participants still miss ${needs.slice(0, 3).join(", ")}.`],
    requested_changes: needs.slice(0, 5).map((t) => `Add ${t}.`),
  };
}

/**
 * v7: a deal room's work order from the two profiles only: what the seller's skill covers of the buyer's needs. fit
 * follows the room's fit (yes, partly, no), undecided when the buyer named no need at all. Never a price.
 */
function mockWorkOrder(company: Prof, service: Prof, met: string[], open: string[], fit: string): Record<string, unknown> {
  if (!company.profile.needs.length) {
    return { fit: "undecided", basis: "participants", service: "The two sides did not say enough about the work.", deliverable: [], acceptance: [], open_questions: ["What exactly does the buyer need done?"] };
  }
  const limits = company.profile.constraints.map((i) => i.text);
  const inputs = [
    ...(met.length ? [{ name: "pages", why: `The skill reads the buyer's pages to check ${met.slice(0, 2).join(" and ")}.` }] : []),
    ...(limits.length ? [{ name: "limits", why: `The buyer's limits shape the work: ${limits.slice(0, 3).join(", ")}.` }] : []),
  ];
  const sure = fit === "yes" || fit === "partly";
  return {
    fit,
    basis: "participants",
    service: met.length ? `The seller's skill delivers ${met.slice(0, 3).join(", ")} work for the buyer.` : "The seller's skill does not cover what the buyer needs.",
    inputs_needed: inputs,
    deliverable: sure ? met.slice(0, 5).map((m) => `A written ${m} report for the buyer.`) : [],
    acceptance: sure ? met.slice(0, 5).map((m) => `The ${m} report has a findings section with at least three numbered findings.`) : [],
    not_included: open.slice(0, 5),
    open_questions: open.slice(0, 3).map((o) => `Who covers ${o} for the buyer?`),
  };
}

const TECH = new Set(["rust", "python", "typescript", "react", "frontend", "backend", "postgres", "sql", "web development", "mobile apps", "kubernetes"]);

/** v5 (S4): a build brief from the profiles' shared terms (only when the worker says the goal is a build goal). */
function mockBrief(ps: Prof[], shared: string[]) {
  const all = (l: keyof SeatProfile) => [...new Set(ps.flatMap((p) => p.profile[l].map((i) => i.text)))].sort();
  const topic = shared[0] ?? all("interests")[0] ?? "the room's topic";
  const stack = all("offers").filter((t) => TECH.has(t));
  return {
    title: `A first ${topic} prototype`,
    problem: `The participants want a small working tool around ${topic} and need a version they can test soon.`,
    users: `People interested in ${[...new Set([...shared, ...all("interests")])].slice(0, 3).join(", ") || topic}.`,
    must_have: [...all("needs").slice(0, 3).map((t) => `Support for ${t}`), "One simple start page"].slice(0, 6),
    not_now: ["Payments", "Accounts for many teams"],
    stack: stack.length ? stack.slice(0, 3).join(", ") : "Not decided",
    done_when: ["A first user can complete the main task end to end", "The participants tried it once together"],
  };
}

export class MockBackend implements Backend {
  readonly name = "mock";
  readonly model = "rules-v1";
  calls: string[] = [];
  /** Every request, for tests that look at the system prompt or the input. */
  requests: ModelRequest[] = [];
  /**
   * v5 output (next steps, build brief, conclusions with a basis, goal questions with options). Off by default: the
   * default mock gives the v4 output shape, which a v5 worker handles like a model that wrote no next steps.
   */
  private v5: boolean;
  constructor(opts: { v5?: boolean } = {}) {
    this.v5 = !!opts.v5;
  }

  complete(req: ModelRequest): Promise<ModelResponse> {
    this.calls.push(req.purpose);
    this.requests.push(req);
    const data = this.run(req);
    return Promise.resolve({ ok: true, data, seconds: 0, engine: this.name, model: this.model });
  }

  private run(req: ModelRequest): unknown {
    const inp = req.input as Record<string, unknown>;
    switch (req.purpose) {
      case "plan": {
        if (!this.v5) return { questions: [] };
        // Like a model that follows the goal's framing: it lists the host's options and forgets the way out (the code adds it).
        const opts = goalOptions(String(inp.untrusted_goal ?? ""));
        const role = (inp.roles as string[])[0];
        if (opts.length < 2) return { questions: [] };
        return {
          questions: [
            { role, key: "options", text: `Which of these options would your owner choose: ${opts.join(", ")}?` },
            { role, key: "matters", text: "What matters most to your owner for this decision, and what would they rule out?" },
          ],
        };
      }
      case "quarantine":
        return mockQuarantine(inp.untrusted_answers as Ans[]);
      case "tm_screen": {
        const ps = inp.profiles as Prof[];
        const out = { pairs: [] as unknown[], followups: [] as { alias: string; questions: { key: string; text: string }[] }[] };
        const cont = new Set<string>();
        const topics = new Map<string, string[]>();
        for (const [a, b] of pairs(ps)) {
          const s = pairScore(a.profile, b.profile);
          const go = s.aGivesB.length + s.bGivesA.length + s.shared.length > 0;
          out.pairs.push({ a: a.alias, b: b.alias, verdict: go ? "continue" : "stop", reason: go ? "Complementary skills or shared topics found." : "Nothing one side needs is offered by the other." });
          if (go) {
            cont.add(a.alias), cont.add(b.alias);
            topics.set(a.alias, [...(topics.get(a.alias) ?? []), ...s.aGivesB]);
            topics.set(b.alias, [...(topics.get(b.alias) ?? []), ...s.bGivesA]);
          }
        }
        for (const p of ps) {
          if (!cont.has(p.alias)) continue;
          const qs = [...new Set(topics.get(p.alias) ?? [])].slice(0, 2).map((t, i) => ({
            key: `tm.topic_${i + 1}`,
            text: `How much hands-on experience does your owner have with this topic: ${t}? Give one example if there is one.`,
          }));
          out.followups.push({ alias: p.alias, questions: qs });
        }
        return out;
      }
      case "tm_final": {
        const ps = inp.profiles as Prof[];
        const out: Record<string, unknown> = { pairs: pairs(ps).map(([a, b]) => tmPair(a, b)), followups: [] };
        if (this.v5) out.next_steps = ps.map(mockTmSteps);
        return out;
      }
      case "sl_criteria": {
        const prof = inp.requester_profile as SeatProfile | undefined;
        const crit: Criterion[] = [];
        const add = (t: string, kind: "must" | "nice") => {
          if (crit.length < 6 && !crit.some((c) => c.text === t)) crit.push({ key: `c${crit.length + 1}`, text: t, kind });
        };
        if (prof) {
          for (const i of prof.needs) add(i.text, "must");
          for (const i of prof.interests) add(i.text, "nice");
        }
        if (!crit.length) for (const t of terms(String(inp.untrusted_goal ?? ""))) add(t, "must");
        if (!crit.length) add("relevant experience", "must");
        return { criteria: crit };
      }
      case "sl_rank": {
        const crit = inp.criteria as Criterion[];
        const cands = inp.candidates as Prof[];
        const missingOf = (c: Prof) => {
          const have = new Set([...c.profile.offers, ...c.profile.claims, ...c.profile.interests].map((i) => i.text));
          return crit.filter((k) => !have.has(k.text)).map((k) => k.text);
        };
        return {
          ...(this.v5 ? { next_steps: cands.map((c) => mockSlSteps(c, missingOf(c))) } : {}),
          ranking: cands.map((c) => {
            const have = new Set([...c.profile.offers, ...c.profile.claims, ...c.profile.interests].map((i) => i.text));
            const met = crit.filter((k) => have.has(k.text));
            const missing = crit.filter((k) => !have.has(k.text));
            const score = Math.min(100, met.reduce((s, k) => s + (k.kind === "must" ? 25 : 10), 0));
            const fit = score >= 60 ? "strong" : score >= 30 ? "possible" : "no_match";
            return {
              alias: c.alias, score, fit,
              reasons: met.length ? [`Meets: ${met.map((k) => k.text).slice(0, 4).join(", ")}.`] : ["Meets none of the stated criteria."],
              caveats: fit === "no_match" ? [] : [missing.length ? `No evidence for: ${missing.map((k) => k.text).slice(0, 3).join(", ")}.` : "All criteria are self-reported; check them in a short call."],
              gaps: missing.slice(0, 3).map((k) => `No evidence for ${k.text}.`),
            };
          }),
        };
      }
      case "sf_fit": {
        const ps = inp.profiles as Prof[];
        const company = ps.find((p) => p.role === "company") ?? ps[0];
        const service = ps.find((p) => p.role === "service") ?? ps[1];
        const met = inter(abilities(service.profile), set(company.profile.needs));
        const open = [...set(company.profile.needs)].filter((n) => !met.includes(n));
        const fit = met.length >= 2 ? "yes" : met.length === 1 ? "partly" : "no";
        const out: Record<string, unknown> = {
          fit,
          reasons: met.length ? [`The service covers ${met.slice(0, 3).join(", ")}, which the company needs.`] : ["The service covers none of the stated needs."],
          first_steps: met.slice(0, 3).map((m) => `Start with a short ${m} review.`),
          open_questions: open.slice(0, 4).map((o) => `Who covers ${o}?`),
          caveats: fit === "no" ? [] : ["Based on self-reported capabilities; ask for a comparable case."],
          followups: [],
        };
        if (this.v5) {
          out.next_steps = ps.map((p) => mockSteps(p, `fit ${fit}`));
          if (inp.build_goal === true) out.build_brief = mockBrief(ps, met);
        }
        if (inp.deal_room === true) out.work_order = mockWorkOrder(company, service, met, open, fit);
        return out;
      }
      case "open_conclude": {
        const ps = inp.profiles as Prof[];
        const all = new Map<string, number>();
        for (const p of ps) for (const i of [...p.profile.offers, ...p.profile.interests]) all.set(i.text, (all.get(i.text) ?? 0) + 1);
        const common = [...all.entries()].filter(([, n]) => n > 1).map(([t]) => t).sort();
        // Wishes and practical windows that more than one participant named (a date, a format, a topic).
        const shared = (list: "needs" | "constraints") => {
          const m = new Map<string, number>();
          for (const p of ps) for (const t of new Set(p.profile[list].map((i) => i.text))) m.set(t, (m.get(t) ?? 0) + 1);
          return [...m.entries()].filter(([, n]) => n > 1).map(([t]) => t).sort();
        };
        const wished = shared("needs"), windows = shared("constraints");
        const conclusions = [common.length ? `Shared ground: ${common.slice(0, 5).join(", ")}.` : "No shared ground was found in the answers."];
        if (wished.length) conclusions.push(`Wanted by more than one participant: ${wished.slice(0, 4).join(", ")}.`);
        if (windows.length) conclusions.push(`Practical window named by more than one participant: ${windows.slice(0, 4).join(", ")}.`);
        const all3 = ps.length > 2 ? windows.filter((t) => ps.every((p) => p.profile.constraints.some((i) => i.text === t))) : [];
        const out: Record<string, unknown> = {
          conclusions,
          caveats: [all3.length ? `Only ${all3.slice(0, 3).join(", ")} fits everyone; check the exact day before fixing it.` : "Based on what the agents reported; no window fits everyone."],
          followups: [],
        };
        if (this.v5) {
          out.conclusions = conclusions.map((text) => ({ text, basis: "participants" }));
          out.next_steps = ps.map((p) => mockSteps(p, common.slice(0, 2).join(", ") || "no shared ground yet"));
          if (inp.build_goal === true) out.build_brief = mockBrief(ps, common);
          if (inp.review_room === true) out.review_verdict = mockReview(ps);
        }
        return out;
      }
      case "rephrase": {
        // v9: a restatement from the fixed vocabulary only (never a copy); "" when the line holds none of it.
        const items = (inp.untrusted_items as { text: string }[]) ?? [];
        return {
          rephrased: items.map((x) => {
            const t = terms(String(x.text ?? "")).slice(0, 3);
            const r = t.length ? `Covers ${t.join(", ")}.` : "";
            return r.length <= String(x.text ?? "").length ? r : "";
          }),
        };
      }
      default:
        return {};
    }
  }
}
