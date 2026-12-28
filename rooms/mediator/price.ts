// v7: deal rooms. The two private price questions and the code (never the model) that reads and compares the answers.
// Neither number is ever shown, logged or given to a model: the room only learns overlap | no_overlap | unknown.
import type { PlannedQuestion } from "./templates.ts";

export const PRICE_NOTE = "Nobody is shown this number: the room only says whether the two sides' ranges overlap.";
/** Asked in round 1 to the buyer's seat (the side with the need: role company). */
export const PRICE_Q_BUYER: PlannedQuestion = {
  key: "deal.price_max",
  text: `What is the highest total price your owner would accept for this work? Answer with one number and its currency, or say unknown. ${PRICE_NOTE}`,
};
/** Asked in round 1 to the seller's seat (the side that offers the service: role service). */
export const PRICE_Q_SELLER: PlannedQuestion = {
  key: "deal.price_min",
  text: `What is the lowest total price your owner would accept for this work? Answer with one number and its currency, or say unknown. ${PRICE_NOTE}`,
};
export const PRICE_KEYS = new Set([PRICE_Q_BUYER.key, PRICE_Q_SELLER.key]);
/** True for the key of a price question (also with a round suffix): such answers feed nothing but the price comparison. */
export function isPriceKey(key: string): boolean {
  return PRICE_KEYS.has(key) || key.startsWith("deal.");
}

export type PriceOutcome = "overlap" | "no_overlap" | "unknown";
export type Price = { ok: true; amount: number; currency: string } | { ok: false; reason: string };

// Symbols, longest first; each match is blanked out before the next pattern runs (so "US$" is not also read as "$").
const SYMBOLS: [RegExp, string][] = [
  [/\bUS\$/gi, "USD"], [/\b(?:CA|C)\$/g, "CAD"], [/\b(?:AU|A)\$/g, "AUD"], [/\bNZ\$/g, "NZD"], [/\$/g, "USD"],
  [/€/g, "EUR"], [/£/g, "GBP"], [/¥/g, "JPY"], [/₽/g, "RUB"], [/₹/g, "INR"], [/₴/g, "UAH"], [/₩/g, "KRW"], [/₪/g, "ILS"], [/₺/g, "TRY"],
];
const CODES = new Set([
  "USD", "EUR", "GBP", "CHF", "JPY", "CNY", "RUB", "INR", "CAD", "AUD", "NZD", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "UAH",
  "BRL", "MXN", "SGD", "HKD", "ZAR", "TRY", "KRW", "ILS", "AED", "RON", "BGN", "ISK",
]);
/** Lower-case codes that are not also English words. */
const LOWER_CODES = new Set(["usd", "eur", "gbp", "chf", "jpy", "cny", "rub", "inr", "cad", "aud", "sek", "nok", "dkk", "pln", "czk", "uah"]);
const WORDS: [RegExp, string][] = [
  [/\b(?:us )?dollars?\b/gi, "USD"], [/\beuros?\b/gi, "EUR"], [/\b(?:pounds?(?: sterling)?|sterling)\b/gi, "GBP"],
  [/\b(?:swiss )?francs?\b/gi, "CHF"], [/\b(?:rubles?|roubles?)\b/gi, "RUB"], [/\byen\b/gi, "JPY"],
];
/** One amount: digits with thousands groups (space, thin space, apostrophe, dot or comma) and up to two decimals. */
const NUMBER = /\d{1,3}(?:[ \u00a0\u202f\u2009'.,]\d{3})+(?:[.,]\d{1,2})?(?!\d)|\d+(?:[.,]\d{1,2})?(?!\d)/g;
/** Multiplier words and suffixes make the amount ambiguous: read as unknown, never guessed. */
const MULTIPLIER = /\b(?:thousand|million|billion|mio|mn|bn)\b|\d ?[kKmM]\b/;

/**
 * A minus sign (hyphen, U+2212 or en dash) right before the amount or its currency symbol, or the word minus or
 * negative before it. Not a list dash ("- 50"), not a separator or a range ("USD-50", "40-50").
 */
const NEGATIVE = /(?<![\p{L}\p{N}])[-\u2212\u2013](?=(?:US\$|[$€£¥₽₹₴₩₪₺])? ?\d)(?! )|\b(?:minus|negative) (?=(?:US\$|[$€£¥₽₹₴₩₪₺])? ?\d)/iu;

/**
 * Reads one price answer: exactly one number and exactly one currency, or it is not a price (reason code only, never
 * the text). "unknown", a range, two numbers, a negative amount, a multiplier word, no currency or two currencies are
 * all rejected.
 */
export function parsePrice(raw: string, unknown = false): Price {
  const whole = parseOne(raw, unknown);
  if (whole.ok || (whole.reason !== "several_numbers" && whole.reason !== "several_currencies")) return whole;
  // A live agent often answers in a sentence and then adds context ("... is 3 USD. The listed price is 4 USD.").
  // The question asks for one number, so the first sentence is the answer when it holds exactly one price.
  const first = String(raw ?? "").normalize("NFKC").replace(/\s+/g, " ").trim().split(/(?<=[.!?;])\s+(?=[A-ZА-ЯÄÖÜ])/)[0] ?? "";
  const one = first && first.length < String(raw ?? "").trim().length ? parseOne(first, false) : whole;
  return one.ok ? one : whole;
}

function parseOne(raw: string, unknown = false): Price {
  if (unknown) return { ok: false, reason: "unknown" };
  let s = String(raw ?? "").normalize("NFKC").replace(/\s+/g, " ").trim();
  if (!s) return { ok: false, reason: "unknown" };
  if (/\bunknown\b/i.test(s)) return { ok: false, reason: "unknown" };
  if (MULTIPLIER.test(s)) return { ok: false, reason: "multiplier" };
  const negative = NEGATIVE.test(s);
  const found = new Set<string>();
  for (const [re, code] of SYMBOLS) {
    re.lastIndex = 0;
    if (re.test(s)) found.add(code);
    re.lastIndex = 0;
    s = s.replace(re, " ");
  }
  for (const [re, code] of WORDS) {
    re.lastIndex = 0;
    if (re.test(s)) found.add(code);
    re.lastIndex = 0;
    s = s.replace(re, " ");
  }
  s = s.replace(/(?<![A-Za-z])[A-Za-z]{3}(?![A-Za-z])/g, (w) => {
    if (CODES.has(w)) return (found.add(w), " ");
    if (LOWER_CODES.has(w.toLowerCase()) && w === w.toLowerCase()) return (found.add(w.toUpperCase()), " ");
    return w;
  });
  const nums = s.match(NUMBER) ?? [];
  if (nums.length === 0) return { ok: false, reason: "no_number" };
  // The same amount said twice ("the ceiling is 6.00, so the highest price is 6.00") is still one price.
  if (nums.length > 1 && new Set(nums.map((n) => toNumber(n))).size > 1) return { ok: false, reason: "several_numbers" };
  if (found.size === 0) return { ok: false, reason: "no_currency" };
  if (found.size > 1) return { ok: false, reason: "several_currencies" };
  // The pattern for amounts has no sign, so "-50 USD" would read as 50: a negative limit is not a price.
  if (negative) return { ok: false, reason: "negative" };
  const amount = toNumber(nums[0]!);
  if (!Number.isFinite(amount) || amount < 0) return { ok: false, reason: "no_number" };
  return { ok: true, amount, currency: [...found][0] };
}

function toNumber(tok: string): number {
  const s = tok.replace(/[ \u00a0\u202f\u2009']/g, "");
  const dot = s.lastIndexOf("."), comma = s.lastIndexOf(",");
  let int = s, dec = "";
  if (dot >= 0 && comma >= 0) {
    const d = Math.max(dot, comma);
    int = s.slice(0, d), dec = s.slice(d + 1);
  } else if (dot >= 0 || comma >= 0) {
    const parts = s.split(dot >= 0 ? "." : ",");
    // one separator followed by exactly three digits is a thousands group (1,500 / 1.500); otherwise a decimal mark
    if (parts.length === 2 && parts[1].length !== 3) (int = parts[0]), (dec = parts[1]);
  }
  return Number(int.replace(/[.,]/g, "") + (dec ? `.${dec}` : ""));
}

/** overlap when the buyer's maximum is at least the seller's minimum, in the same currency; anything else unknown. */
export function comparePrices(buyer: Price, seller: Price): { outcome: PriceOutcome; reason?: string } {
  if (!buyer.ok) return { outcome: "unknown", reason: `buyer_${buyer.reason}` };
  if (!seller.ok) return { outcome: "unknown", reason: `seller_${seller.reason}` };
  if (buyer.currency !== seller.currency) return { outcome: "unknown", reason: "currency_mismatch" };
  return { outcome: Math.round(buyer.amount * 100) >= Math.round(seller.amount * 100) ? "overlap" : "no_overlap" };
}

/** Every amount written in a text (any separator style), for the check that keeps the two prices out of every item. */
export function amountsIn(text: string): number[] {
  return (String(text).normalize("NFKC").match(NUMBER) ?? []).map(toNumber).filter((n) => Number.isFinite(n));
}

/** A work-order line that talks about money (an amount with a currency, or price words) is not printed. */
export function mentionsMoney(text: string): boolean {
  const s = String(text).normalize("NFKC");
  if (/\b(?:price|prices|pricing|budget|budgets|cost|costs|fee|fees|cheap|cheaper|expensive|afford|discount)\b/i.test(s)) return true;
  if (!/\d/.test(s)) return false;
  if (SYMBOLS.some(([re]) => (re.lastIndex = 0, re.test(s)))) return true;
  if (WORDS.some(([re]) => (re.lastIndex = 0, re.test(s)))) return true;
  return [...s.matchAll(/(?<![A-Za-z])[A-Za-z]{3}(?![A-Za-z])/g)].some((m) => CODES.has(m[0]));
}
