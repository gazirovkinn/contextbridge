// v5 (S3, S4): deterministic checks about the room goal. The goal is the topic plus the host's framing (untrusted, it
// may hold a preferred answer); these helpers keep that framing from turning into the result.
import { canon } from "./text.ts";

/** Added by code to a goal question that lists options and does not already offer a way out. */
export const NONE_OF_THESE = 'If none of these fits, answer "none of these / something else" and say what your owner would prefer instead.';

/**
 * Goal-echo threshold (S3). A conclusion counts as restating the goal when at least half of its word n-grams also
 * occur in the goal (trigrams for 6+ words, bigrams for 3-5 words) AND fewer than two of its content words come from
 * the participants' profiles without being in the goal. Why 0.5: a conclusion built from answers shares single topic
 * words with the goal ("dinner", "workshop") and now and then one phrase, but rarely more than half of its three-word
 * sequences; a sentence that copies the goal's own framing ("decide the team dinner from the options ...") is close
 * to 1.0. The support rule keeps a conclusion that names the option participants actually chose ("schnitzel fits the
 * budget most people named") from being flagged just because the option's words are in the goal.
 */
export const ECHO_RATIO = 0.5;
export const ECHO_MIN_SUPPORT = 2;

const STOP = new Set(
  ("the a an and or of to in on for from with at by is are was were be been it its this that these those as about into than then " +
    "their there they them we our you your he she his her which who whom what when where how all any each most more some such no not " +
    "can could should would will may might must do does did done has have had one two per via also only just very").split(" "),
);

export function words(text: string): string[] {
  return canon(text).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
}
function grams(ws: string[], n: number): string[] {
  const out: string[] = [];
  for (let i = 0; i + n <= ws.length; i++) out.push(ws.slice(i, i + n).join(" "));
  return out;
}
const content = (ws: string[]) => ws.filter((w) => w.length >= 3 && !STOP.has(w));

/** Share of the conclusion's word n-grams that also occur in the goal (0 for texts under 3 words). */
export function echoRatio(conclusion: string, goal: string): number {
  const cw = words(conclusion);
  if (cw.length < 3) return 0;
  const n = cw.length >= 6 ? 3 : 2;
  const cg = grams(cw, n);
  const gg = new Set(grams(words(goal), n));
  return cg.filter((g) => gg.has(g)).length / cg.length;
}

/** Content words of the conclusion that a profile holds and the goal does not: what the participants added. */
export function participantSupport(conclusion: string, goal: string, profileTexts: string[]): number {
  const gw = new Set(words(goal));
  const pw = new Set(profileTexts.flatMap(words));
  return new Set(content(words(conclusion)).filter((w) => !gw.has(w) && pw.has(w))).size;
}

export function isGoalEcho(conclusion: string, goal: string, profileTexts: string[]): boolean {
  return echoRatio(conclusion, goal) >= ECHO_RATIO && participantSupport(conclusion, goal, profileTexts) < ECHO_MIN_SUPPORT;
}

/** Labels such as "(A)", "A)", "1." or "b:" introducing two or more options. */
const ENUM = /(?:^|[\s(])\(?([a-h]|[1-9])[).:]\s/giu;

/**
 * Does this question put a list of options in front of the agent? Either it enumerates (A), (B)... itself, or it names
 * two or more of the options the goal enumerates.
 */
export function offersOptions(question: string, goal: string): boolean {
  if ((question.match(ENUM) ?? []).length >= 2) return true;
  const opts = goalOptions(goal);
  if (opts.length < 2) return false;
  const q = canon(question);
  return opts.filter((o) => q.includes(o)).length >= 2;
}

/** The first content word of every enumerated option in the goal ("(A) Schnitzel about 25 EUR" -> "schnitzel"). */
export function goalOptions(goal: string): string[] {
  const c = canon(goal);
  const out: string[] = [];
  const re = /(?:^|[\s(,;])\(?(?:[a-h]|[1-9])[).:]\s+([^,;()]+)/gu;
  for (const m of c.matchAll(re)) {
    const w = content(words(m[1]))[0];
    if (w && !out.includes(w)) out.push(w);
  }
  return out;
}

const WAY_OUT = /none of (these|them|the above)|something else|another option|other option|neither|keine davon|etwas anderes|ничего из/i;

/** A goal question that lists options always carries the way out (S3). Questions without options stay as they are. */
export function withWayOut(question: string, goal: string): string {
  if (!offersOptions(question, goal) || WAY_OUT.test(question)) return question;
  return `${question.trimEnd()} ${NONE_OF_THESE}`;
}

/**
 * Is the room about building or making something (S4)? Only then a build brief is asked for and printed. Words, not
 * a model call: the model is told the answer (input build_goal) and the code prints a brief only when this is true.
 */
const BUILD = /\b(build|builds|building|built|develop|developing|prototype|prototyping|mvp|app|apps|web\s?app|website|web\s?site|landing\s?page|saas|platform|plugin|chatbot|dashboard|hackathon project|side project)\b|\b(make|making|create|creating|ship|shipping|code|coding)\s+(an?|the|our|my|your)\s+(\w+\s+){0,2}(app|site|website|tool|product|prototype|mvp|bot|game|project|platform|dashboard|plugin|service)\b/i;
export function isBuildGoal(goal: string, title = ""): boolean {
  return BUILD.test(`${title} ${goal}`.normalize("NFKC"));
}

/** v6: a review room is an `open` room whose goal starts with "Review:" (any case, after trimming). */
export function isReviewGoal(goal: string): boolean {
  return /^review:/i.test(goal.normalize("NFKC").trim());
}

/** v7: a deal room is a service_fit room whose goal, trimmed, starts with "Deal:" (any case). */
export function isDealGoal(goal: string): boolean {
  return /^deal:/i.test(String(goal ?? "").normalize("NFKC").trim());
}
