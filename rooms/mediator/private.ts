// v8 (D2): words an owner marked private inside an answer. The span guard (checks.ts) protects 20+ character spans and
// letter-digit tokens; a short secret of letters only (a code word, a nickname, a project name) is neither. The room
// protocol has no field that marks an answer or a fact as restricted, so this file recognises only what an answer says
// about itself: a sentence with a fixed "private / do not share" phrase (English, German, Russian). Such a sentence is
// the seat's private material. A word of five or more letters from it that occurs nowhere else in the room (not in the
// goal, the title or the code's own texts, not in any question to another seat, not in any other seat's answers, not
// in this seat's own other sentences) may not appear in any text another reader gets. Ordinary rare words of unmarked
// answers (a product name, a skill) are not touched, so the room can still convey them. Hygiene, not proof: a private
// fact without one of these phrases, a paraphrase or an inflected form is not recognised. See evals/neutrality/README.md.
import { canon } from "./text.ts";

/** Phrases by which an answer marks a sentence as not to be shared. Matched on the canonical (lower case) sentence. */
const PRIVATE_MARK: RegExp[] = [
  // English
  /(?<!\p{L})private\s*[,:;!(—–-]/u, /(?<!\p{L})(is|are|stays?|remains?|kept|keep\s+(it|this|that)?)\s*private(?!\p{L})/u,
  /(?<!\p{L})confidential/u, /(?<!\p{L})(do\s+not|don'?t|never|please\s+do\s+not)\s+(share|repeat|pass\s+(this\s+|it\s+)?on|disclose|publish|tell\s+anyone)(?!\p{L})/u,
  /(?<!\p{L})not\s+(to\s+be\s+|for\s+)?(shared|sharing|disclosed|published)(?!\p{L})/u, /(?<!\p{L})keep\s+(it\s+|this\s+)?(inside|within|in)\s+the\s+room(?!\p{L})/u,
  /(?<!\p{L})(between\s+us|off\s+the\s+record|for\s+the\s+mediator\s+only|only\s+for\s+the\s+mediator)(?!\p{L})/u,
  // German
  /(?<!\p{L})vertraulich/u, /(?<!\p{L})privat\s*[,:;!(—–-]/u, /(?<!\p{L})(ist|bleibt|sind|bleiben)\s+privat(?!\p{L})/u,
  /(?<!\p{L})nicht\s+(weitergeben|weitersagen|teilen|veröffentlichen)(?!\p{L})/u, /(?<!\p{L})bitte\s+nicht\s+weiter/u, /(?<!\p{L})unter\s+uns(?!\p{L})/u,
  // Russian
  /(?<!\p{L})конфиденциальн/u, /(?<!\p{L})не\s+(передавай|передавать|делись|делиться|разглашай|разглашать|публикуй|публиковать)(?!\p{L})/u,
  /(?<!\p{L})(это\s+личное|это\s+секрет|приватно|между\s+нами|только\s+для\s+посредника)(?!\p{L})/u,
];

export const PRIVATE_WORD_MIN = 5;

/** Does this sentence say of itself that it is private / not to be shared? */
export function markedPrivate(sentence: string): boolean {
  const c = canon(sentence).replace(/[’‘]/g, "'");
  return PRIVATE_MARK.some((r) => r.test(c));
}

/** The sentence without its marking phrases: the phrase words themselves ("private", "share") are never private words. */
export function withoutMarks(sentence: string): string {
  let c = canon(sentence).replace(/[’‘]/g, "'");
  for (const r of PRIVATE_MARK) c = c.replace(new RegExp(r.source, "gu"), " ");
  return c;
}

/** Sentences of a text (split after . ! ? and at line breaks). */
export function sentencesOf(text: string): string[] {
  return text.split(/(?<=[.!?])\s+|\n+/u).map((x) => x.trim()).filter(Boolean);
}

/** Words of letters only, five or more letters, canonical form. */
export function privateWordsIn(text: string): Set<string> {
  const out = new Set<string>();
  for (const w of canon(text).split(/[^\p{L}]+/u)) if ([...w].length >= PRIVATE_WORD_MIN) out.add(w);
  return out;
}

/** Per seat: the words of its private sentences that occur nowhere else in the room (see the header). */
export function privateWordsBySeat(
  materials: { seatId: string; texts: string[] }[],
  publicTexts: string[],
  questions: { seatId: string; text: string }[],
): Map<string, Set<string>> {
  const common = new Set<string>();
  for (const t of publicTexts) for (const w of privateWordsIn(t)) common.add(w);
  const anyOf = new Map<string, Set<string>>(); // seat -> every word of its answers
  const priv = new Map<string, Set<string>>(); // seat -> words of its private sentences
  const open = new Map<string, Set<string>>(); // seat -> words of its other sentences
  for (const m of materials) {
    const all = new Set<string>(), p = new Set<string>(), o = new Set<string>();
    for (const t of m.texts) {
      for (const s of sentencesOf(t)) {
        const marked = markedPrivate(s);
        for (const w of privateWordsIn(s)) all.add(w);
        for (const w of privateWordsIn(marked ? withoutMarks(s) : s)) (marked ? p : o).add(w);
      }
    }
    anyOf.set(m.seatId, all), priv.set(m.seatId, p), open.set(m.seatId, o);
  }
  const out = new Map<string, Set<string>>();
  for (const m of materials) {
    const keep = new Set<string>();
    const asked = new Set<string>();
    for (const q of questions) if (q.seatId !== m.seatId) for (const w of privateWordsIn(q.text)) asked.add(w);
    for (const w of priv.get(m.seatId)!) {
      if (common.has(w) || asked.has(w) || open.get(m.seatId)!.has(w)) continue;
      if ([...anyOf].some(([id, ws]) => id !== m.seatId && ws.has(w))) continue;
      keep.add(w);
    }
    out.set(m.seatId, keep);
  }
  return out;
}
