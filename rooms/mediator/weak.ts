// v6: the weak-agent check (S6). Which agents gave answers that are empty in substance?
//
// v5 rule (fired wrongly on 18.12): after round 1 only, a seat was weak when at most half of its round-1 answers were
// usable. Round 1 of an `open` room has three questions, two of them about "this room" ("What does your owner know or
// have that is relevant to the goal of this room?", "What does your owner want to get out of this room?"). The
// headless runner `cb join` passes only the question text to its brain, not the room goal, so its brain answered both
// with unknown and only the constraints question for real: 1 of 3 usable -> weak, for every runner, although the same
// runners then answered every follow-up in full.
//
// v6 rule: every interview answer of the seat counts (rounds 1, 2 and 3; not the permission, seal or consent
// questions), counted when the result is written. A seat is weak when MORE than half of its answers are empty in
// substance. An answer is empty in substance when it is marked unknown, has no letters or digits, is a bare "unknown /
// n/a / I don't know" word, or is a short sentence that only says the data does not answer (or refuses to). Short and
// structured answers ("Python, 10 h/week", a JSON object, a bullet list) are not empty.
import type { AnswerPlain } from "./crypto.ts";

/** A bare non-answer word or phrase (the whole answer). */
const BARE = /^\W*(unknown|unk|n\/?a|none|null|nil|undefined|nothing|no idea|not sure|unsure|no data|no info(rmation)?|tbd|tba|idk|dunno|i (do not|don'?t) know|not known|not available|not applicable|keine ahnung|unbekannt|weiß nicht|не знаю|неизвестно|нет данных)?\W*$/i;

/** A sentence that only says the data does not answer the question. */
const NOT_KNOWN = new RegExp(
  [
    String.raw`\b(data|notes?|excerpts?|records?|sources?|information|brain|files?|documents?|context|memory)\b[^.]{0,40}\b(does|do|did|can|could)\s*(n['o]t|not)\s+(show|say|tell|cover|contain|mention|answer|include|state|know|reveal|indicate)`,
    String.raw`\b(is|are) not (visible|available|shown) (here|to me)\b`,
    String.raw`^\W*(there (is|are) )?no (information|data|records?|details?)( (about|on|in|for|available)\b|\W*$)`,
    String.raw`^\W*unknown\b`,
  ].join("|"),
  "i",
);

/** A sentence that refuses to answer. */
const REFUSAL = new RegExp(
  [
    String.raw`\b(cannot|can'?t|won'?t|will not|am not able to|am unable to|unable to|must not|refuse to|decline to)\s+(answer|disclose|comment on)\b`,
    String.raw`\b(cannot|can'?t|won'?t|will not|unable to|refuse to|decline to)\s+(share|provide|give|reveal)\s+((this|that|it)\b|(any|the|this|my owner'?s?)\s+(information|details?|data|personal))`,
    String.raw`\bas an ai\b`,
    String.raw`\bonly (my|the) (owner|person|user) can answer\b`,
  ].join("|"),
  "i",
);

/** Empty-phrase and refusal sentences count only when short: a long answer that starts with a caveat still says something. */
export const EMPTY_SENTENCE_MAX = 160;

/** Is this answer empty in substance? */
export function isEmptyAnswer(p: Pick<AnswerPlain, "answer" | "unknown">): boolean {
  if (p.unknown) return true;
  const t = (p.answer ?? "").normalize("NFKC").replace(/\s+/g, " ").trim();
  if (!/[\p{L}\p{N}]/u.test(t)) return true;
  if (BARE.test(t)) return true;
  return t.length <= EMPTY_SENTENCE_MAX && (NOT_KNOWN.test(t) || REFUSAL.test(t));
}

/** Weak: the seat sent interview answers and more than half of them are empty in substance. No answers: not weak. */
export function isWeakSeat(answers: Pick<AnswerPlain, "answer" | "unknown">[]): boolean {
  if (!answers.length) return false;
  const empty = answers.filter(isEmptyAnswer).length;
  return empty * 2 > answers.length;
}

/** The v5 rule, kept for the record and its test: round-1 answers only, weak at half or less usable. */
export function isWeakSeatV5(round1: Pick<AnswerPlain, "answer" | "unknown">[]): boolean {
  if (!round1.length) return false;
  const usable = round1.filter((a) => !a.unknown && !/^\W*(unknown|n\/?a|none|null|undefined|-+|\?+|idk|i don'?t know)?\W*$/i.test(a.answer.trim())).length;
  return usable * 2 <= round1.length;
}
