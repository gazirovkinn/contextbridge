// Pure helpers: read the A2A message, answer room questions only from the context it carried,
// and turn the result text into next steps. No model call anywhere: matching is by keyword.

import type { Json } from "./mcp.ts";

export type AnswerSchema = { type: string; choices?: string[]; min?: number; max?: number };
export type Question = { id: string; text: string; answer_schema?: AnswerSchema; owner_only?: boolean };
export type AnswerItem = {
  question_id: string;
  answer: string;
  unknown?: boolean;
  confidence_label?: string;
  contact?: string;
  owner_confirmation?: { source: "owner_message"; words: string };
};
export type Part = { text?: unknown; data?: unknown };

export type Instruction =
  | { action: "join"; code: string; displayName: string; facts: string[]; summary: string }
  | { action: "create"; title: string; goal: string; template: string; hostName: string; maxParticipants?: number; facts: string[]; summary: string }
  | { action: "unknown"; reason: string };

export const TEMPLATES = ["teammate_match", "shortlist", "service_fit", "open"];
const CODE = "[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}";
const CONTEXT_MARK = /(?:here is what you know about (?:me|them|him|her)|what you know about me|context)\s*:/i;

export const textOf = (parts: Part[]) => parts.filter((p) => typeof p.text === "string").map((p) => p.text as string).join("\n");
export const dataOf = (parts: Part[]): Json | undefined => {
  const d = parts.find((p) => typeof p.data === "object" && p.data !== null && !Array.isArray(p.data));
  return d?.data as Json | undefined;
};

/** The room service wants one to three words of letters, up to 30 characters. */
export function validDisplayName(name: string): boolean {
  return name.length <= 30 && /^[\p{L}'-]+(?: [\p{L}'-]+){0,2}$/u.test(name);
}

export function splitFacts(text: string): string[] {
  return text
    .split(/\n+/)
    .flatMap((line) => line.split(/(?<=[.!?;])\s+/))
    .map((s) => s.replace(/^\s*(?:[-*\u2022]|\d+[.)])\s*/, "").trim())
    .filter((s) => s.length >= 3)
    .slice(0, 200);
}

function factsFrom(context: unknown): string[] {
  if (Array.isArray(context)) return context.filter((c): c is string => typeof c === "string").flatMap(splitFacts);
  return typeof context === "string" ? splitFacts(context) : [];
}

export function parseInstruction(parts: Part[]): Instruction {
  const data = dataOf(parts);
  const text = textOf(parts);
  if (data && typeof data.action === "string") {
    const facts = [...factsFrom(data.context), ...(text ? splitFacts(text.split(CONTEXT_MARK).slice(1).join(" ")) : [])];
    if (data.action === "join") {
      const code = String(data.code ?? "");
      const displayName = String(data.display_name ?? "").trim();
      if (!new RegExp(`^${CODE}$`).test(code)) return { action: "unknown", reason: "The room code must have 8 characters." };
      if (!validDisplayName(displayName)) return { action: "unknown", reason: "The display name must be one to three words of letters, up to 30 characters." };
      return { action: "join", code: code.toUpperCase(), displayName, facts, summary: `Join room ${code.toUpperCase()} as ${displayName}. [context withheld: ${facts.length} facts]` };
    }
    if (data.action === "create") {
      const title = String(data.title ?? "").trim();
      const goal = String(data.goal ?? "").trim();
      const template = String(data.template ?? "open");
      const hostName = String(data.host_name ?? "").trim();
      if (!title || !goal) return { action: "unknown", reason: "A room needs a title and a goal." };
      if (!TEMPLATES.includes(template)) return { action: "unknown", reason: `The template must be one of: ${TEMPLATES.join(", ")}.` };
      if (!validDisplayName(hostName)) return { action: "unknown", reason: "The host name must be one to three words of letters, up to 30 characters." };
      const max = typeof data.max_participants === "number" ? data.max_participants : undefined;
      return { action: "create", title, goal, template, hostName, maxParticipants: max, facts, summary: `Create room "${title}" (${template}) as ${hostName}. [context withheld: ${facts.length} facts]` };
    }
  }
  const [head, ...rest] = text.split(CONTEXT_MARK);
  const facts = splitFacts(rest.join(" "));
  const join = head.match(new RegExp(`join\\s+(?:the\\s+)?(?:contextbridge\\s+)?room\\s+(${CODE})\\s+as\\s+([^;:.,\\n]+)`, "i"));
  if (join) {
    const displayName = join[2].trim();
    if (!validDisplayName(displayName)) return { action: "unknown", reason: "The display name must be one to three words of letters, up to 30 characters." };
    const code = join[1].toUpperCase();
    return { action: "join", code, displayName, facts, summary: `Join room ${code} as ${displayName}. [context withheld: ${facts.length} facts]` };
  }
  return { action: "unknown", reason: "No instruction found." };
}

const STOP = new Set(
  ("about also another been could describe does each from give have having into just kind kinds know known like more most much "
    + "need needs other over owner owners person please relevant room should some such tell than that their them then there these they "
    + "thing things this those what when where which will with would your yours important detail details").split(" "),
);
const stem = (w: string) => (w.length > 4 && w.endsWith("s") ? w.slice(0, -1) : w);
export const keywords = (s: string) =>
  [...new Set(s.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [])].filter((w) => w.length >= 4 && !STOP.has(w)).map(stem);

/** A question the bridge must not decide: permissions, consent, the final yes or no, and closed answer shapes. */
export function needsOwner(q: Question, round: number | string): boolean {
  const t = q.answer_schema?.type ?? "text";
  return q.owner_only === true || round === "consent" || round === "seal" || t !== "text";
}

/** Answers a free-text question from the given facts only. No matching fact: unknown, never a guess. */
export function answerFromContext(q: Question, facts: string[]): AnswerItem {
  const keys = keywords(q.text);
  const scored = facts
    .map((f) => ({ f, n: keywords(f).filter((k) => keys.includes(k)).length }))
    .filter((x) => x.n > 0)
    .sort((a, b) => b.n - a.n)
    .slice(0, 3);
  if (!scored.length) return { question_id: q.id, answer: "", unknown: true };
  return { question_id: q.id, answer: scored.map((x) => x.f).join(" ").slice(0, 4000), confidence_label: "EXPLICIT" };
}

export function describeQuestion(q: Question, round: number | string): string {
  const s = q.answer_schema;
  let hint = "";
  if (round === "consent" || s?.type === "owner_consent") hint = ' Reply "NO", or "YES" followed by the one contact channel to share.';
  else if (s?.type === "choice") hint = ` Reply with one of: ${(s.choices ?? []).join(" | ")}.`;
  else if (s?.type === "boolean") hint = " Reply yes or no.";
  else if (s?.type === "number") hint = " Reply with a number.";
  return `[${q.id}] ${q.text}${hint}`;
}

export type OwnerReply = { ok: true; answers: AnswerItem[] } | { ok: false; problem: string };

/** Maps the person's own reply onto the open owner questions. One question: the whole reply. Several: one line each, in order, or "id: answer". */
export function ownerAnswers(questions: Question[], round: number | string, text: string, data?: Json): OwnerReply {
  const byId = new Map<string, string>();
  const given = data && typeof data.answers === "object" && data.answers !== null ? (data.answers as Json) : undefined;
  if (given) {
    for (const [k, v] of Object.entries(given)) if (typeof v === "string") byId.set(k, v.trim());
  } else if (questions.length === 1) {
    byId.set(questions[0].id, text.trim());
  } else {
    const lines = text.split(/\n+/).map((l) => l.trim()).filter(Boolean);
    const tagged = lines.map((l) => l.match(/^\[?([\w-]+)\]?\s*:\s*(.+)$/)).filter((m): m is RegExpMatchArray => !!m && questions.some((q) => q.id === m[1]));
    if (tagged.length) for (const m of tagged) byId.set(m[1], m[2].trim());
    else if (lines.length === questions.length) questions.forEach((q, i) => byId.set(q.id, lines[i]));
  }
  const answers: AnswerItem[] = [];
  for (const q of questions) {
    const reply = byId.get(q.id);
    if (!reply) return { ok: false, problem: `No reply for question ${q.id}.` };
    const confirm = { owner_confirmation: { source: "owner_message" as const, words: reply.slice(0, 200) } };
    const t = q.answer_schema?.type ?? "text";
    if (round === "consent" || t === "owner_consent") {
      if (/^no\b/i.test(reply)) answers.push({ question_id: q.id, answer: "NO" });
      else if (/^yes\b/i.test(reply)) {
        const contact = reply.replace(/^yes\b[\s,;:.-]*/i, "").replace(/^contact\s*:\s*/i, "").trim();
        if (!contact) return { ok: false, problem: `Question ${q.id}: after YES name the one contact channel to share.` };
        answers.push({ question_id: q.id, answer: "YES", contact: contact.slice(0, 80), ...confirm });
      } else return { ok: false, problem: `Question ${q.id}: reply YES or NO.` };
    } else if (t === "choice") {
      const pick = (q.answer_schema?.choices ?? []).find((c) => c.toLowerCase() === reply.toLowerCase());
      if (!pick) return { ok: false, problem: `Question ${q.id}: reply with one of ${(q.answer_schema?.choices ?? []).join(" | ")}.` };
      answers.push({ question_id: q.id, answer: pick, ...(q.owner_only ? confirm : {}) });
    } else if (t === "boolean") {
      if (!/^(yes|no|true|false)$/i.test(reply)) return { ok: false, problem: `Question ${q.id}: reply yes or no.` };
      answers.push({ question_id: q.id, answer: /^(yes|true)$/i.test(reply) ? "true" : "false", ...(q.owner_only ? confirm : {}) });
    } else if (t === "number") {
      if (!Number.isFinite(Number(reply))) return { ok: false, problem: `Question ${q.id}: reply with a number.` };
      answers.push({ question_id: q.id, answer: String(Number(reply)), ...(q.owner_only ? confirm : {}) });
    } else {
      answers.push({ question_id: q.id, answer: reply.slice(0, 4000), confidence_label: "EXPLICIT", ...(q.owner_only ? confirm : {}) });
    }
  }
  return { ok: true, answers };
}

/** Lines under a "Your next steps" heading in a result text. Bullets or numbers if there are any, else plain lines up to the first blank line. */
export function extractNextSteps(text: string): string[] {
  const lines = text.split(/\r?\n/);
  const at = lines.findIndex((l) => /^\s*(?:#+\s*)?\**\s*your next steps\b[\s:*]*$/i.test(l));
  if (at < 0) return [];
  const steps: string[] = [];
  let plain = true;
  for (const line of lines.slice(at + 1)) {
    const bullet = line.match(/^\s*(?:[-*\u2022]|\d+[.)])\s+(.+)$/);
    if (bullet) {
      if (plain && steps.length) steps.length = 0;
      plain = false;
      steps.push(bullet[1].trim());
    } else if (!line.trim()) {
      if (steps.length) break;
    } else if (/^\s*#+\s/.test(line) || !plain) {
      break;
    } else {
      steps.push(line.trim());
    }
  }
  return steps.slice(0, 20);
}
