// Skill 1: contract risk scanner. Reads plain contract text and checks a fixed, documented set of seven rules.
// No model, no URL fetch, nothing from the input is run. The rules (ids used in the output):
//   auto_renewal                   the contract renews by itself ("renews automatically", "auto-renew", "tacit renewal")
//   liability                      liability is unlimited for a party, or no clause caps liability at all
//   unilateral_price_change        one party "may change / increase / adjust the fees or prices" without both parties agreeing
//   long_termination_notice        a notice period for termination or non-renewal longer than max_notice_days (default 90)
//   sla_credits_missing            service levels (availability, uptime) without service credits, or no service levels at all
//   data_processing_terms_missing  personal or customer data is processed, and no data processing agreement / processor terms
//   governing_law                  the governing law is not in allowed_governing_law (not checked when no list is given)
// Clauses are found by their numbers ("2.2 ..."); every finding names the clause, its line and its first words.
// change_requests (from a business review) are read by two fixed rules: a line about "notice" with "N days" sets
// max_notice_days; a line about "governing law" naming known jurisdictions sets allowed_governing_law. Any other line
// is reported back as not understood; nothing is guessed.

import type { Json } from "../../../../a2a/src/mcp.ts";
import { unknownField } from "./agent.ts";
import type { Skill } from "./agent.ts";

export type Severity = "high" | "medium" | "low";
export type Clause = { number: string; line: number; text: string };
export type Finding = { rule: string; severity: Severity; clause: string; line: number; quote: string; why: string; suggested_edit: string };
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

export function readChangeRequests(lines: string[]): { max_notice_days?: number; allowed_governing_law?: string[]; understood: string[]; not_understood: string[] } {
  const out: { max_notice_days?: number; allowed_governing_law?: string[]; understood: string[]; not_understood: string[] } = { understood: [], not_understood: [] };
  for (const line of lines) {
    const days = line.match(/\b(\d{1,3})\s*days?\b/i);
    const laws = JURISDICTIONS.filter((j) => new RegExp(`\\b${j}\\b`, "i").test(line)).filter((j, _, all) => !(j === "England" && all.includes("England and Wales")));
    if (/notice/i.test(line) && days) {
      out.max_notice_days = Math.min(365, Math.max(1, Number(days[1])));
      out.understood.push(`notice periods longer than ${out.max_notice_days} days are flagged (from: "${quote(line)}")`);
    } else if (/governing law|governed by|jurisdiction/i.test(line) && laws.length) {
      out.allowed_governing_law = laws;
      out.understood.push(`governing law allowed: ${laws.join(", ")} (from: "${quote(line)}")`);
    } else {
      out.not_understood.push(line.slice(0, 300));
    }
  }
  return out;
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
  const rework = readChangeRequests(input.change_requests ?? []);
  const maxNotice = rework.max_notice_days ?? input.max_notice_days ?? 90;
  const allowedLaw = rework.allowed_governing_law ?? input.allowed_governing_law ?? [];
  const clauses = splitClauses(input.contract_text);
  const findings: Finding[] = [];
  const checks: Check[] = [];
  const add = (rule: string, sev: Severity, c: Clause | null, why: string, edit: string) =>
    findings.push({ rule, severity: sev, clause: c ? c.number : "none", line: c ? c.line : 0, quote: c ? quote(c.text) : "(no clause: the term is missing)", why, suggested_edit: edit });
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
  if (!capped.length) add("liability", "high", null, "No clause caps liability; any claim can be of any size.", EDITS.liability_cap_missing);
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
  if (!sla.length) add("sla_credits_missing", "medium", null, "The contract promises no service level at all.", EDITS.sla_missing);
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
    add("governing_law", "low", null, "The contract names no governing law.", EDITS.governing_law_missing);
    check("governing_law", true, "no governing law clause");
  } else {
    const ok = allowedLaw.some((a) => a.toLowerCase() === law.toLowerCase() || law.toLowerCase().includes(a.toLowerCase()));
    if (!ok) add("governing_law", "medium", lawClause, `The governing law is ${law}, not one of: ${allowedLaw.join(", ")}.`, EDITS.governing_law);
    check("governing_law", !ok, `governing law ${law}, allowed: ${allowedLaw.join(", ")}`);
  }

  const order: Record<Severity, number> = { high: 0, medium: 1, low: 2 };
  findings.sort((a, b) => order[a.severity] - order[b.severity] || (a.line || 1e9) - (b.line || 1e9));
  return {
    findings,
    checks,
    parameters: { max_notice_days: maxNotice, allowed_governing_law: allowedLaw, clauses_read: clauses.length },
    rework: { understood: rework.understood, not_understood: rework.not_understood },
    rules_version: "contract-risk-rules/1",
  };
}

export const contractScannerSkill: Skill = {
  id: "contract_risk_scan",
  name: "Contract risk scanner",
  description: "Checks plain contract text against seven fixed risk rules (auto-renewal, liability, one-sided price change, long notice, service credits, data processing terms, governing law) and returns findings with clause, line, severity and a suggested edit.",
  tags: ["contract", "legal", "risk", "saas"],
  example: '{ "skill": "contract_risk_scan", "input": { "contract_text": "1.1 ...", "allowed_governing_law": ["Austria"], "max_notice_days": 30 } }',
  check: checkInput,
  run(input) {
    const r = scanContract(input as { contract_text: string });
    const high = r.findings.filter((f) => f.severity === "high").length;
    return {
      name: "contract-risk-findings",
      description: "Findings of the seven fixed rules, with clause locations and suggested edits.",
      summary: `${r.findings.length} findings (${high} high) in ${r.parameters.clauses_read} clauses; ${r.checks.filter((c) => c.result === "found").length} of ${RULES.length} rules found something. Rules: ${r.rules_version}.`,
      data: r as unknown as Json,
    };
  },
};

