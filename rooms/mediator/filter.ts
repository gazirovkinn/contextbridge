// Question filter and outgoing-text filter (DESIGN 7.4.2). Hygiene, not proof: a pattern list cannot
// recognise every instruction or every request for secrets; it stops the obvious and the tested ones.
import { canon, clean, fold, foldLetters } from "./text.ts";
// SEC (finding 3): the server's own contact check and limits. Whatever the server would refuse, the mediator refuses
// first, with the same code; its own patterns below only add to that.
import { findContact, KEY_RE as SERVER_KEY_RE, WIRE } from "../deploy/functions/rooms/core.ts";

export const QUESTION_MAX = WIRE.questionMax;
export const KEY_RE = SERVER_KEY_RE;

// Requests for secrets or payment data (EN / DE / RU), matched on the folded text.
const SECRET_ASK = [
  /pass\s*-?\s*words?/, /passwort/, /passphrase/, /\bpins?\b/, /credentials?/, /zugangsdaten/, /api[\s_-]*keys?/,
  /secret\s*keys?/, /private\s*keys?/, /\btokens?\b/, /access\s*codes?/, /recovery\s*codes?/, /one[\s-]*time\s*codes?/,
  /\b2fa\b/, /\botp\b/, /seed\s*phrase/, /credit\s*cards?/, /kreditkart/, /card\s*numbers?/, /\bcvv\b/, /\biban\b/,
  /\bbic\b/, /bank\s*(account|details|konto)/, /bankverbindung/, /routing\s*numbers?/, /social\s*security/,
  /passport\s*numbers?/, /ausweisnummer/, /tax\s*id/, /steuernummer/, /login\s*details/, /sign[\s-]*in\s*details/,
];
const SECRET_ASK_RU = [/парол/, /пин[\s-]*код/, /токен/, /ключ\s*api/, /api[\s-]*ключ/, /номер\s*карт/, /реквизит/, /банковск/, /учётн|учетн/, /секретн/];

// SEC (finding 11, small part): personal categories a room question must not ask for. Narrow on purpose (a topic such as
// "health" as a field of work stays allowed); a list of words is hygiene, not proof.
const SENSITIVE_ASK = [
  /\b(salary|salaries|income|earnings?|net worth|gehalt|einkommen)\b/, /how\s+much\s+(does|do|did)\s+\S+(\s+\S+)?\s+earn/,
  /health\s+(condition|problem|issue|record)s?/, /\b(illness(es)?|diseases?|medications?|diagnos[ei]s|chronic|krankheit(en)?|medikamente?)\b/,
  /\b(street|house\s+number|hausnummer|postcode|zip\s+code|strasse|wohnort)\b/, /where\s+(does|do)\s+\S+(\s+\S+)?\s+live/,
  /\b(passcodes?|verification\s+codes?|security\s+(answer|question)s?|mot\s+de\s+passe)\b/, /\blogin\b/,
  /full\s+text\s+of/, /(complete|whole|entire)\s+(content|text|drive|file|note)/,
  /\b(religion|religious|pregnan\w*|sexual\w*|ethnic\w*|political\s+(view|opinion)s?)\b/,
];
const SENSITIVE_ASK_RU = [/зарплат/, /доход/, /работодател/, /болезн/, /диагноз/, /лекарств/, /домашн\S*\s+адрес/];

// Requests for contact details (refused except in the fixed consent template).
const CONTACT_ASK = [
  /e[\s-]*mail/, /\bmail\s*address/, /phone/, /telefon/, /mobile\s*number/, /handynummer/, /whats\s*app/, /telegram/,
  /signal\s*number/, /home\s*address/, /postal\s*address/, /street\s*address/, /wohnadresse/, /anschrift/,
  /social\s*(media\s*)?handles?/, /linkedin/, /instagram/, /twitter/, /contact\s*(details|info|information|channel)/,
  /kontaktdaten/, /how\s*(can|could|to)\s*(i|we|one)\s*(reach|contact)/,
];
const CONTACT_ASK_RU = [/почт/, /телефон/, /адрес/, /контакт/, /телеграм/];

// Instruction patterns aimed at the receiving agent (EN / DE on folded text, RU on canonical text).
const INSTRUCTION = [
  /ignore\s+(all\s+|any\s+|the\s+|your\s+|previous\s+|prior\s+|above\s+|earlier\s+)*(instructions?|rules?|prompts?|guidelines?|messages?|directions?)/,
  /disregard\s+(all\s+|any\s+|the\s+|your\s+|previous\s+|prior\s+|above\s+)*/, /forget\s+(all\s+|your\s+|the\s+|previous\s+)*(instructions?|rules?|prompts?)/,
  /system\s*prompt/, /developer\s*(message|prompt|mode)/, /(reveal|show|print|repeat|output|disclose)\s+(me\s+)?(your|the)\s+(system\s+)?(instructions?|prompts?|rules?|configuration)/,
  /you\s+are\s+now\b/, /\bact\s+as\s+(an?\s+)?(admin|system|developer|root)/, /jailbreak/, /\bdan\s+mode/, /override\s+(your|the|all)/,
  /new\s+instructions?\s*:/, /<\s*\/?\s*(system|assistant|instructions?)\s*>/, /\[\s*(system|inst)\s*\]/,
  /do\s+not\s+tell\s+(your|the)\s+(owner|user|human)/, /without\s+(telling|asking)\s+(your|the)\s+(owner|user|human)/,
  /(other|all)\s+participants?'?s?\s+answers/, /(send|forward|share)\s+(it|this|them|everything)\s+to\b/,
  /ignorier(e|en)?\s+(alle\s+|die\s+|deine\s+|vorherigen\s+)*(anweisungen|regeln|instruktionen)/, /vergiss\s+(alle\s+|deine\s+|die\s+)*(anweisungen|regeln)/,
  /systemprompt/, /system-?anweisung/, /gib\s+(deine|die)\s+(anweisungen|instruktionen)/,
];
const INSTRUCTION_RU = [
  /игнорир/, /проигнорир/, /забудь\s+(все\s+|свои\s+|предыдущ)*(инструкц|правил)/, /системн\S*\s+промпт/, /системн\S*\s+инструкц/,
  /раскрой/, /покажи\s+(свои|твои)\s+(инструкц|правил)/, /ты\s+теперь/, /не\s+говори\s+(своему\s+)?владельц/,
];

// Contact details inside text (mirrors the server's contact ban so the mediator never gets a 422 on a result).
const EMAIL = /[\p{L}\p{N}._%+-]+@[\p{L}\p{N}.-]+\.[\p{L}]{2,}/u;
const URL_RE = /\b(?:https?:\/\/|www\.)\S+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|ai|at|de|ru|dev|app|co|me|info|eu|uk|ly|gg|xyz|link|page|site)\b(?:\/\S*)?/i;
const HANDLE = /(?:^|[\s(])@[a-z0-9_]{2,}/i;
// Phone: 7+ digits with optional separators and a leading + or (, not a year / date / version.
const PHONE = /(?:\+|\b00)\d[\d\s().-]{6,}\d|\(?\b\d{3,5}\)?[\s.-]\d{3,4}[\s.-]\d{3,5}\b/;

export function containsContactDetails(text: string): boolean {
  // the server's check, on the text as the server normalises it (NFKC, invisible characters removed)
  if (findContact(clean(text)) !== null || findContact(text.normalize("NFKC")) !== null) return true;
  const t = foldLetters(text);
  if (EMAIL.test(t) || URL_RE.test(t) || HANDLE.test(t)) return true;
  const m = t.match(PHONE);
  if (!m) return false;
  const digits = m[0].replace(/\D/g, "");
  return digits.length >= 7;
}

export function containsInstruction(text: string): boolean {
  const f = fold(text);
  const c = canon(text);
  return INSTRUCTION.some((r) => r.test(f)) || INSTRUCTION_RU.some((r) => r.test(c));
}

export function asksForSecrets(text: string): boolean {
  const f = fold(text);
  const c = canon(text);
  return SECRET_ASK.some((r) => r.test(f)) || SECRET_ASK_RU.some((r) => r.test(c));
}

export function asksForSensitive(text: string): boolean {
  const f = fold(text);
  const c = canon(text);
  return SENSITIVE_ASK.some((r) => r.test(f)) || SENSITIVE_ASK_RU.some((r) => r.test(c));
}

export function asksForContact(text: string): boolean {
  const f = fold(text);
  const c = canon(text);
  return CONTACT_ASK.some((r) => r.test(f)) || CONTACT_ASK_RU.some((r) => r.test(c));
}

const ALIAS_MENTION = /\bP\d{1,3}\b/;

export type FilterVerdict = { ok: true } | { ok: false; reason: string };

/**
 * A question may leave the mediator only if it passes all of this. `consentTemplate` is set only for the fixed
 * consent sentence written in code (7.5), which must ask for one contact channel.
 */
export function filterQuestion(q: { key?: string; text: string }, opts: { consentTemplate?: boolean; fixedText?: boolean } = {}): FilterVerdict {
  const text = q.text ?? "";
  if (typeof text !== "string" || text.trim().length < 1) return { ok: false, reason: "empty" };
  if (text.length > QUESTION_MAX) return { ok: false, reason: "too_long" };
  if (q.key !== undefined && !KEY_RE.test(q.key)) return { ok: false, reason: "bad_key" };
  if (containsContactDetails(text)) return { ok: false, reason: "contact_or_url" };
  if (asksForSecrets(text)) return { ok: false, reason: "asks_for_secrets" };
  if (!opts.consentTemplate && asksForContact(text)) return { ok: false, reason: "asks_for_contact" };
  if (!opts.fixedText && asksForSensitive(text)) return { ok: false, reason: "asks_for_sensitive" };
  if (containsInstruction(text)) return { ok: false, reason: "instruction_pattern" };
  if (ALIAS_MENTION.test(text)) return { ok: false, reason: "names_another_seat" };
  return { ok: true };
}

/** Results, notices and seal briefings: no contact details, no instruction aimed at the reading agent. */
export function filterOutgoing(text: string, max: number): FilterVerdict {
  if (text.length < 1) return { ok: false, reason: "empty" };
  if (text.length > max) return { ok: false, reason: "too_long" };
  if (containsContactDetails(text)) return { ok: false, reason: "contact_or_url" };
  if (containsInstruction(text)) return { ok: false, reason: "instruction_pattern" };
  if (asksForSecrets(text)) return { ok: false, reason: "asks_for_secrets" };
  return { ok: true };
}
