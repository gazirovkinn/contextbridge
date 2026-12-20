// Skill 1: contract risk scanner. Reads plain contract text and checks a fixed, documented set of seven rules.
// No model, no URL fetch, nothing from the input is run. The rules (ids used in the output):
//   auto_renewal                   the contract renews by itself ("renews automatically", "auto-renew", "tacit renewal")
//   liability                      liability is unlimited for a party, or no clause caps liability at all
//   unilateral_price_change        one party "may change / increase / adjust the fees or prices" without both parties agreeing
//   long_termination_notice        a notice period for termination or non-renewal longer than max_notice_days (default 90)
//   sla_credits_missing            service levels (availability, uptime) without service credits, or no service levels at all
//   data_processing_terms_missing  personal or customer data is processed, and no data processing agreement / processor terms
//   governing_law                  the governing law is not in allowed_governing_law (not checked when no list is given)
// Findings come in two kinds. A "clause" finding points at a numbered clause: clause number, line, first words.
// A "missing_term" finding says a term is missing in the whole contract (no liability cap, no service level, no
// governing law): it has no clause and no line by design (both null) and says so in `where`. When the same rule also
// has a clause finding (liability unlimited in 5.1 AND no cap anywhere), the missing-term finding links to it in
// `related_clause`, so a reader sees one topic, not a duplicate.
// change_requests (from a business review) are read by fixed English word patterns, no model (see REWORK_KINDS).
// Every line gets an answer: "applied" with what was done, or "not_supported" with one sentence why.

import type { Json } from "../../../../a2a/src/mcp.ts";
import { unknownField } from "./agent.ts";
import type { Skill } from "./agent.ts";

export type Severity = "high" | "medium" | "low";
export type Clause = { number: string; line: number; text: string };
export type FindingKind = "clause" | "missing_term";
/** Closed shape: every finding has every field. A missing_term finding has clause, line and quote null by design. */
export type Finding = {
  kind: FindingKind; rule: string; severity: Severity; clause: string | null; line: number | null; where: string;
  quote: string | null; why: string; suggested_edit: string; related_clause: string | null; notes: string[];
};
export type ReworkAnswer = { request: string; status: "applied" | "not_supported"; kinds: string[]; detail: string };
export type Check = { rule: string; result: "found" | "not found" | "not checked"; detail: string };

export const RULES = ["auto_renewal", "liability", "unilateral_price_change", "long_termination_notice", "sla_credits_missing", "data_processing_terms_missing", "governing_law"] as const;
const MAX_TEXT = 100_000;
const MIN_TEXT = 50;
const ALLOWED = ["contract_text", "allowed_governing_law", "max_notice_days", "change_requests"];
export const JURISDICTIONS = ["Austria", "Germany", "Switzerland", "France", "Netherlands", "Ireland", "Belgium", "Spain", "Italy", "Sweden", "Denmark", "Poland", "England and Wales", "England", "Scotland", "Delaware", "New York", "California", "Ontario"];

export function checkInput(input: Json): string | null {
  const u = unknownField(input, ALLOWED);
  if (u) return u;
  const t = input.contract_text;
  if (typeof t !== "string" || t.length < MIN_TEXT || t.length > MAX_TEXT) return `contract_text is required: plain text of ${MIN_TEXT} to ${MAX_TEXT} characters.`;
  const law = input.allowed_governing_law;
  if (law !== undefined && (!Array.isArray(law) || law.length > 10 || law.some((x) => typeof x !== "string" || !x.trim() || x.length > 40))) return "allowed_governing_law: a list of up to 10 names of up to 40 characters.";
  const n = input.max_notice_days;
  if (n !== undefined && (!Number.isInteger(n) || (n as number) < 1 || (n as number) > 365)) return "max_notice_days: a whole number from 1 to 365.";
  const c = input.change_requests;
  if (c !== undefined && (!Array.isArray(c) || c.length > 5 || c.some((x) => typeof x !== "string" || x.length > 300))) return "change_requests: up to 5 lines of up to 300 characters.";
  return null;
}

/** Numbered clauses ("2.2 text"); unnumbered lines join the clause above; text before the first number is the preamble. */
export function splitClauses(text: string): Clause[] {
  const out: Clause[] = [];
  let cur: Clause = { number: "preamble", line: 1, text: "" };
  text.split(/\r?\n/).forEach((raw, i) => {
    const line = raw.trim();
    const m = line.match(/^(\d{1,3}(?:\.\d{1,3})+)\.?\s+(.+)$/);
    const heading = line.match(/^\d{1,3}\.\s+\S/);
    if (m) {
      if (cur.text) out.push(cur);
      cur = { number: m[1], line: i + 1, text: m[2] };
    } else if (heading) {
      if (cur.text) out.push(cur);
      cur = { number: "heading", line: i + 1, text: "" };
    } else if (line && cur.number !== "heading") {
      cur.text = cur.text ? `${cur.text} ${line}` : line;
    }
  });
  if (cur.text) out.push(cur);
  return out;
}

const quote = (s: string) => (s.length <= 90 ? s : `${s.slice(0, 87).trimEnd()}...`);
const WORD_NUM: Record<string, number> = { thirty: 30, sixty: 60, ninety: 90, fourteen: 14, seven: 7, one: 1, two: 2, three: 3, six: 6, twelve: 12 };

const MAX_FULL_QUOTE = 600;
export const RULES_VERSION = "contract-risk-rules/2";

/** The change kinds a rework understands, each found by fixed English word patterns. */
export const REWORK_KINDS = ["notice_limit", "governing_law_list", "missing_term_merge", "missing_term_note", "merge_duplicates", "min_severity", "full_clause_text", "confirm_checklist", "confirm_fields", "confirm_limits"] as const;
type Kind = (typeof REWORK_KINDS)[number];
const SUPPORTED_TEXT = "a notice limit in days, a governing-law list, dropping or merging findings without a clause, merging duplicate findings of a rule, only severity X or higher, the full clause text, or confirming the check list, severity and edits, or the limits used";

const NO_CLAUSE = /(without (?:a |any )?clause|no clause|clause-?less|missing[- ]term|lacks? (?:a |any )?clause|no (?:real |usable |valid )?(?:clause )?(?:locator|reference|number)|line 0|clause none|"none")/i;
const MERGE_VERB = /\b(drop|remove|leave out|omit|exclude|delete|merge|fold|combine|hide|consolidate)\b/i;
const DUPLICATE = /(duplicate|same rule|per rule|repeated|twice|two times|more than once)/i;
const SEVERITY = /\b(high|medium|low)\b/i;
const MIN_WORDS = /(\bonly\b|or higher|or above|and above|at least|or more severe|filter)/i;

export type ReworkPlan = { max_notice_days?: number; allowed_governing_law?: string[]; min_severity?: Severity; lines: { request: string; kinds: Kind[]; pre: string[] }[] };

/** Reads each change line by fixed word patterns. Parameter changes (notice, law) are taken here; the rest act on the findings. */
export function readChangeRequests(lines: string[]): ReworkPlan {
  const out: ReworkPlan = { lines: [] };
  for (const raw of lines) {
    const line = raw.slice(0, 300);
    const kinds: Kind[] = [];
    const pre: string[] = [];
    const days = line.match(/\b(\d{1,3})\s*-?\s*(?:calendar\s+)?days?\b/i);
    const laws = JURISDICTIONS.filter((j) => new RegExp(`\\b${j}\\b`, "i").test(line)).filter((j, _, all) => !(j === "England" && all.includes("England and Wales")));
    if (/notice/i.test(line) && days) {
      out.max_notice_days = Math.min(365, Math.max(1, Number(days[1])));
      kinds.push("notice_limit");
      pre.push(`notice periods longer than ${out.max_notice_days} days are flagged`);
    }
    if (/(governing law|governed by|jurisdiction)/i.test(line) && laws.length) {
      out.allowed_governing_law = laws;
      kinds.push("governing_law_list");
      pre.push(`governing law allowed: ${laws.join(", ")}`);
    }
    if (NO_CLAUSE.test(line) || (/\bclause\b/i.test(line) && /\b(missing|no cap|missing cap)\b/i.test(line) && /(locator|reference|number)/i.test(line))) {
      kinds.push(MERGE_VERB.test(line) ? "missing_term_merge" : "missing_term_note");
    }
    if ((MERGE_VERB.test(line) && DUPLICATE.test(line)) || /\bone (?:finding|status|entry) (?:per|for each) rule\b/i.test(line) && /finding/i.test(line)) kinds.push("merge_duplicates");
    const sev = line.match(SEVERITY);
    if (sev && MIN_WORDS.test(line) && /(severity|findings?|risks?|issues?)/i.test(line) && !/(label|each finding has|every finding has)/i.test(line)) {
      out.min_severity = sev[1].toLowerCase() as Severity;
      kinds.push("min_severity");
    }
    if (/(\bfull\b|\bwhole\b|complete|entire|longer|untruncated|not truncated|without truncation|truncated)/i.test(line) && /(clause text|clause|quote|wording|opening words|\btext\b)/i.test(line) && !/whole contract/i.test(line)) kinds.push("full_clause_text");
    if (/(check ?list|checklist|status)/i.test(line) && /\brules?\b/i.test(line)) kinds.push("confirm_checklist");
    if (/(suggested edit|severity label|a severity\b)/i.test(line) && !kinds.includes("min_severity")) kinds.push("confirm_fields");
    if (/(confirm|show|verify|prove|check)/i.test(line) && /(notice|jurisdiction|governing law)/i.test(line) && /(\bran\b|\brun\b|limits?|\bcap\b|checked|applied|used)/i.test(line) && !kinds.includes("notice_limit") && !kinds.includes("governing_law_list")) kinds.push("confirm_limits");
    out.lines.push({ request: line, kinds: [...new Set(kinds)], pre });
  }
  return out;
}

/** One sentence why a line is not supported. */
function whyNot(line: string): string {
  if (/(legal|lawyer|advice|advise|interpret|negotiat|enforceab|court would|redraft|rewrite the (?:contract|clause)|is it (?:fair|ok|safe)|recommend)/i.test(line)) return "This needs legal judgement; the scanner applies seven fixed rules only.";
  if (/(also check|add (?:a )?(?:new )?rule|new rule|another rule|check for|flag (?:the )?clause|cover clause|sub-?contract|indemn|confidential|intellectual property|warrant)/i.test(line)) return "The scanner checks seven fixed rules; a rework cannot add a rule or a topic outside them.";
  if (/(\bpdf\b|table|scanned|german|french|spanish|translat)/i.test(line)) return "The scanner reads English plain text only.";
  return `No fixed rule of the scanner matches this request; it understands: ${SUPPORTED_TEXT}.`;
}

const EDITS: Record<string, string> = {
  auto_renewal: "Renewal only by written agreement of both parties, or a reminder 60 days before renewal and the right to cancel at any time after it.",
  liability_unlimited: "Cap each party's liability at the fees paid in the 12 months before the claim; keep uncapped only intent and gross negligence.",
  liability_cap_missing: "Add a mutual cap: each party's total liability is limited to the fees paid in the 12 months before the claim.",
  unilateral_price_change: "Price changes need 90 days' written notice and give the customer the right to terminate before they apply.",
  long_termination_notice: "Shorten the notice period to the buyer's limit, or allow termination for convenience with 30 days' notice.",
  sla_credits_missing: "Add service credits: for example 10% of the monthly fee for each 0.5% of availability below the target.",
  sla_missing: "Add a service level (monthly availability target) with service credits when it is missed.",
  data_processing_terms_missing: "Attach a data processing agreement (GDPR Article 28): processor duties, sub-processor list and approval, deletion at the end.",
  governing_law: "Change the governing law and the courts to one of the allowed jurisdictions.",
  governing_law_missing: "Name the governing law and the courts, from the allowed jurisdictions.",
};

export function scanContract(input: { contract_text: string; allowed_governing_law?: string[]; max_notice_days?: number; change_requests?: string[] }) {
  const plan = readChangeRequests(input.change_requests ?? []);
  const maxNotice = plan.max_notice_days ?? input.max_notice_days ?? 90;
  const allowedLaw = plan.allowed_governing_law ?? input.allowed_governing_law ?? [];
  const clauses = splitClauses(input.contract_text);
  const findings: Finding[] = [];
  const checks: Check[] = [];
  const fullText = new Map<Finding, string>();
  const add = (rule: string, sev: Severity, c: Clause, why: string, edit: string) => {
    const f: Finding = { kind: "clause", rule, severity: sev, clause: c.number, line: c.line, where: `clause ${c.number}, line ${c.line}`, quote: quote(c.text), why, suggested_edit: edit, related_clause: null, notes: [] };
    fullText.set(f, c.text);
    findings.push(f);
  };
  /** A term missing in the whole contract: no clause, no line, by design. `related` is the clause finding of the same rule, if any. */
  const addMissing = (rule: string, sev: Severity, term: string, related: Clause | null, why: string, edit: string) =>
    findings.push({ kind: "missing_term", rule, severity: sev, clause: null, line: null, where: `the whole contract: no clause sets ${term}`, quote: null, why, suggested_edit: edit, related_clause: related ? related.number : null, notes: [] });
  const check = (rule: string, hit: boolean, detail: string, notChecked = false) => checks.push({ rule, result: notChecked ? "not checked" : hit ? "found" : "not found", detail });
  const find = (re: RegExp, extra?: (c: Clause) => boolean) => clauses.filter((c) => re.test(c.text) && (!extra || extra(c)));

  // 1. auto renewal
  const renew = find(/\b(renews?\s+automatically|automatic(?:ally)?\s+renew\w*|auto-?renew\w*|tacit(?:ly)?\s+renew\w*)/i);
  renew.forEach((c) => add("auto_renewal", "medium", c, "The contract renews by itself unless someone acts in time.", EDITS.auto_renewal));
  check("auto_renewal", renew.length > 0, renew.length ? `clause ${renew.map((c) => c.number).join(", ")}` : "no automatic renewal wording");

  // 2. liability: unlimited, or no cap anywhere
  const unlimited = find(/\bliabilit\w*\b[^.]*\b(unlimited|without (?:any )?limit\w*)|\bunlimited liability\b/i);
  const capped = find(/\bliabilit\w*\b/i, (c) => /(shall not exceed|limited to|\bcap(?:ped)?\b|in aggregate|maximum)/i.test(c.text));
  unlimited.forEach((c) => add("liability", "high", c, "A party's liability has no upper limit.", EDITS.liability_unlimited));
  if (!capped.length) addMissing("liability", "high", "a liability cap", unlimited[0] ?? null, "No clause caps liability; any claim can be of any size.", EDITS.liability_cap_missing);
  check("liability", unlimited.length > 0 || !capped.length, [unlimited.length ? `unlimited in clause ${unlimited.map((c) => c.number).join(", ")}` : "", capped.length ? `cap in clause ${capped.map((c) => c.number).join(", ")}` : "no liability cap"].filter(Boolean).join("; "));

  // 3. one-sided price change
  const price = find(/\b(may|can|reserves? the right to)\s+(?:\w+\s+){0,2}?(change|increase|raise|adjust|modify|amend)\s+(?:the\s+|its\s+|any\s+|all\s+)?(fees?|prices?|charges|rates)\b/i, (c) => !/(both parties|mutual(?:ly)?|written agreement of)/i.test(c.text));
  price.forEach((c) => add("unilateral_price_change", "high", c, "One party can change the price alone.", EDITS.unilateral_price_change));
  check("unilateral_price_change", price.length > 0, price.length ? `clause ${price.map((c) => c.number).join(", ")}` : "no one-sided price change wording");

  // 4. long termination notice
  const long: { c: Clause; days: number }[] = [];
  for (const c of find(/notice/i, (c) => /(terminat|non-renewal|cancel)/i.test(c.text))) {
    for (const m of c.text.matchAll(/\b(\d{1,3}|[a-z]+)(?:\s*\((\d{1,3})\))?\s*(days?|weeks?|months?)['’]?\s+(?:prior\s+)?(?:written\s+)?notice/gi)) {
      const n = Number(m[2] ?? (/^\d+$/.test(m[1]) ? m[1] : WORD_NUM[m[1].toLowerCase()] ?? NaN));
      if (!Number.isFinite(n)) continue;
      const days = /month/i.test(m[3]) ? n * 30 : /week/i.test(m[3]) ? n * 7 : n;
      if (days > maxNotice) long.push({ c, days });
    }
  }
  long.forEach(({ c, days }) => add("long_termination_notice", "medium", c, `A notice period of ${days} days is longer than the limit of ${maxNotice} days.`, EDITS.long_termination_notice));
  check("long_termination_notice", long.length > 0, long.length ? `clause ${long.map((x) => `${x.c.number} (${x.days} days)`).join(", ")}, limit ${maxNotice} days` : `no notice period above ${maxNotice} days`);

  // 5. service levels without credits
  const sla = find(/(service level|availability|uptime)/i);
  const credits = find(/(service credits?|\bcredits?\b|fee reduction|refund of (?:the )?fees)/i);
  if (sla.length && !credits.length) add("sla_credits_missing", "medium", sla[0], "A service level is promised, but nothing happens when it is missed.", EDITS.sla_credits_missing);
  if (!sla.length) addMissing("sla_credits_missing", "medium", "a service level", null, "The contract promises no service level at all.", EDITS.sla_missing);
  check("sla_credits_missing", !credits.length, sla.length ? (credits.length ? `service level in clause ${sla[0].number} with credits` : `service level in clause ${sla[0].number}, no credits`) : "no service level");

  // 6. data processing terms
  const data = find(/(personal data|customer data|end users?'? data|data of (?:the )?(?:customer|end users))/i);
  const dpa = find(/(data processing (?:agreement|addendum)|\bDPA\b|article 28|art\.\s*28|as (?:a |the )?processor\b)/i);
  if (data.length && !dpa.length) add("data_processing_terms_missing", "high", data[0], "Personal or customer data is processed, and the contract has no data processing terms.", EDITS.data_processing_terms_missing);
  check("data_processing_terms_missing", data.length > 0 && !dpa.length, data.length ? (dpa.length ? `data processing terms in clause ${dpa[0].number}` : `data in clause ${data.map((c) => c.number).join(", ")}, no processing terms`) : "no personal or customer data named");

  // 7. governing law
  const lawClause = clauses.find((c) => /governed by/i.test(c.text));
  const law = lawClause?.text.match(/governed by (?:and construed in accordance with )?(?:the )?laws? of (?:the )?(?:State of )?([A-Z][A-Za-z ]{1,40}?)(?=[.,;(]|$| and )/)?.[1]?.trim();
  if (!allowedLaw.length) check("governing_law", false, law ? `governing law ${law}; not checked: no allowed list given` : "not checked: no allowed list given", true);
  else if (!lawClause || !law) {
    addMissing("governing_law", "low", "the governing law", null, "The contract names no governing law.", EDITS.governing_law_missing);
    check("governing_law", true, "no governing law clause");
  } else {
    const ok = allowedLaw.some((a) => a.toLowerCase() === law.toLowerCase() || law.toLowerCase().includes(a.toLowerCase()));
    if (!ok) add("governing_law", "medium", lawClause, `The governing law is ${law}, not one of: ${allowedLaw.join(", ")}.`, EDITS.governing_law);
    check("governing_law", !ok, `governing law ${law}, allowed: ${allowedLaw.join(", ")}`);
  }

  const order: Record<Severity, number> = { high: 0, medium: 1, low: 2 };
  findings.sort((a, b) => order[a.severity] - order[b.severity] || (a.line ?? 1e9) - (b.line ?? 1e9));

  // rework: act on the findings in a fixed order (full text, missing-term merge, duplicates, severity), then answer each line
  const all = new Set(plan.lines.flatMap((l) => l.kinds));
  const done: Partial<Record<Kind, string>> = {};
  let list = findings;
  if (all.has("full_clause_text")) {
    let n = 0;
    for (const f of list) {
      const t = fullText.get(f);
      if (t && t !== f.quote) { f.quote = t.length <= MAX_FULL_QUOTE ? t : `${t.slice(0, MAX_FULL_QUOTE - 3).trimEnd()}...`; n++; }
    }
    done.full_clause_text = `each clause finding now quotes its whole clause text (up to ${MAX_FULL_QUOTE} characters; ${n} quote${n === 1 ? "" : "s"} got longer); missing-term findings have no clause to quote`;
  }
  if (all.has("missing_term_merge")) {
    const merged: string[] = [];
    const dropped: string[] = [];
    list = list.filter((f) => {
      if (f.kind !== "missing_term") return true;
      const host = f.related_clause ? list.find((x) => x.kind === "clause" && x.rule === f.rule && x.clause === f.related_clause) : undefined;
      if (host) { host.notes.push(`Also: ${f.where}. ${f.why} ${f.suggested_edit}`); merged.push(`${f.rule} into clause ${host.clause}`); }
      else dropped.push(`${f.rule} (${f.where})`);
      return false;
    });
    done.missing_term_merge = merged.length || dropped.length
      ? [merged.length ? `merged as a note: ${merged.join(", ")}` : "", dropped.length ? `dropped, no related clause finding: ${dropped.join(", ")}` : ""].filter(Boolean).join("; ")
      : "there was no finding without a clause; nothing changed";
  }
  if (all.has("missing_term_note")) {
    const m = list.filter((f) => f.kind === "missing_term");
    done.missing_term_note = m.length
      ? `each finding without a clause is marked kind missing_term with clause and line empty by design and says where: ${m.map((f) => `${f.rule}: "${f.where}"${f.related_clause ? ` (related clause ${f.related_clause})` : ""}`).join("; ")}. A clause number cannot be given: no clause of the contract sets the term`
      : done.missing_term_merge ? `the finding without a clause was merged or dropped: ${done.missing_term_merge}` : "every finding points to a clause; there is no finding without a clause";
  }
  if (all.has("merge_duplicates")) {
    const keep: Finding[] = [];
    const merged: string[] = [];
    for (const f of list) {
      const host = keep.find((x) => x.rule === f.rule);
      if (!host) { keep.push(f); continue; }
      host.notes.push(f.kind === "clause" ? `Also clause ${f.clause}, line ${f.line}: ${f.why}` : `Also: ${f.where}. ${f.why}`);
      merged.push(`${f.rule} (${f.clause ? `clause ${f.clause}` : "missing term"} into ${host.clause ? `clause ${host.clause}` : "the missing-term finding"})`);
    }
    list = keep;
    done.merge_duplicates = merged.length ? `one finding per rule now; merged as notes: ${merged.join(", ")}` : "every rule has at most one finding now; nothing more to merge";
  }
  if (all.has("min_severity") && plan.min_severity) {
    const min = order[plan.min_severity];
    const before = list.length;
    list = list.filter((f) => order[f.severity] <= min);
    done.min_severity = `only findings of severity ${plan.min_severity} or higher are listed; ${before - list.length} left out (the check list still shows all seven rules)`;
  }
  if (all.has("confirm_checklist")) done.confirm_checklist = `the checks list has all ${RULES.length} rules, one status each: ${checks.map((c) => `${c.rule} ${c.result}`).join(", ")}`;
  if (all.has("confirm_fields")) {
    const ok = list.filter((f) => f.severity && f.suggested_edit.trim()).length;
    done.confirm_fields = `${ok} of ${list.length} findings have a severity label and a non-empty suggested edit`;
  }
  if (all.has("confirm_limits")) {
    const st = (r: string) => checks.find((c) => c.rule === r);
    done.confirm_limits = `the run used max_notice_days ${maxNotice} and allowed governing law ${allowedLaw.length ? allowedLaw.join(", ") : "none given"}; long_termination_notice ${st("long_termination_notice")?.result} (${st("long_termination_notice")?.detail}); governing_law ${st("governing_law")?.result} (${st("governing_law")?.detail})`;
  }
  const answers: ReworkAnswer[] = plan.lines.map(({ request, kinds, pre }) => kinds.length
    ? { request, status: "applied", kinds, detail: [...pre, ...kinds.map((k) => done[k]).filter((x): x is string => !!x)].join("; ") }
    : { request, status: "not_supported", kinds: [], detail: whyNot(request) });

  return {
    findings: list,
    checks,
    parameters: { max_notice_days: maxNotice, allowed_governing_law: allowedLaw, clauses_read: clauses.length },
    rework: {
      requests: answers,
      // older readers: the same answers as two lists
      understood: answers.filter((a) => a.status === "applied").map((a) => `${a.detail} (from: "${quote(a.request)}")`),
      not_understood: answers.filter((a) => a.status === "not_supported").map((a) => `not supported: "${quote(a.request)}": ${a.detail}`),
    },
    rules_version: RULES_VERSION,
  };
}

export const contractScannerSkill: Skill = {
  id: "contract_risk_scan",
  name: "Contract risk scanner",
  description: "Checks plain contract text against seven fixed risk rules (auto-renewal, liability, one-sided price change, long notice, service credits, data processing terms, governing law) and returns findings with severity and a suggested edit: clause findings name clause, line and first words; missing-term findings name a term no clause sets.",
  tags: ["contract", "legal", "risk", "saas"],
  example: '{ "skill": "contract_risk_scan", "input": { "contract_text": "1.1 ...", "allowed_governing_law": ["Austria"], "max_notice_days": 30 } }',
  check: checkInput,
  run(input) {
    const r = scanContract(input as { contract_text: string });
    const high = r.findings.filter((f) => f.severity === "high").length;
    const clauseN = r.findings.filter((f) => f.kind === "clause").length;
    const missingN = r.findings.length - clauseN;
    const applied = r.rework.requests.filter((a) => a.status === "applied").length;
    return {
      name: "contract-risk-findings",
      description: "Findings of the seven fixed rules: clause findings with clause, line and first words; missing-term findings for a term no clause sets. Each has a severity and a suggested edit.",
      summary: `${clauseN} clause finding${clauseN === 1 ? "" : "s"} and ${missingN} missing-term finding${missingN === 1 ? "" : "s"} (${high} high) in ${r.parameters.clauses_read} clauses; ${r.checks.filter((c) => c.result === "found").length} of ${RULES.length} rules found something.${r.rework.requests.length ? ` Change requests: ${applied} applied, ${r.rework.requests.length - applied} not supported.` : ""} Rules: ${r.rules_version}.`,
      data: r as unknown as Json,
    };
  },
};

