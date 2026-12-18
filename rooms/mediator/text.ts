// Text normalisation shared by the question filter and the verbatim-span check.
// NFKC, zero-width / bidi / control characters removed, lower case, whitespace collapsed,
// and (for pattern matching only) homoglyph folding of common Cyrillic/Greek look-alikes to Latin.

const INVISIBLE = /[​-‏‪-‮⁠-⁤⁦-⁩﻿­]/g;
// C0/C1 controls except tab and newline
// deno-lint-ignore no-control-regex
const CONTROLS = /[\u0000-\u0008\u000B-\u001F\u007F-\u009F]/g;

export function clean(s: string): string {
  return s.normalize("NFKC").replace(INVISIBLE, "").replace(CONTROLS, "");
}

/** Canonical form for span comparison: NFKC, invisible removed, lower case, whitespace collapsed. */
export function canon(s: string): string {
  return clean(s).toLowerCase().replace(/\s+/g, " ").trim();
}

const HOMOGLYPHS: Record<string, string> = {
  // Cyrillic
  "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o", "р": "p", "с": "c",
  "т": "t", "у": "y", "х": "x", "і": "i", "ї": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w",
  // Greek
  "α": "a", "β": "b", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p", "τ": "t", "υ": "u",
  "χ": "x", "γ": "y",
  // digits often used as letters
  "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s",
};

/** Fold look-alikes to Latin, for matching English/German instruction patterns. */
export function fold(s: string): string {
  let out = "";
  for (const ch of canon(s)) out += HOMOGLYPHS[ch] ?? ch;
  return out;
}

/** Fold for matching while keeping digits (used for URL / number patterns). */
export function foldLetters(s: string): string {
  let out = "";
  for (const ch of canon(s)) out += /[0-9@$]/.test(ch) ? ch : (HOMOGLYPHS[ch] ?? ch);
  return out;
}

export const SPAN = 20;

/** Every window of `n` characters of the canonical form of `s`. */
export function windows(s: string, n = SPAN): Set<string> {
  const c = canon(s);
  const out = new Set<string>();
  for (let i = 0; i + n <= c.length; i++) out.add(c.slice(i, i + n));
  return out;
}

/**
 * Distinctive tokens: identifiers, codenames, numbers with letters. A span shorter than 20 characters can
 * still carry a secret ("ZEPHYR-4417"), so tokens of 8+ characters that mix letters and digits are guarded too.
 */
export function distinctiveTokens(s: string): Set<string> {
  const out = new Set<string>();
  for (const t of canon(s).split(/[^\p{L}\p{N}_-]+/u)) {
    const tok = t.replace(/^[-_]+|[-_]+$/g, "");
    if (tok.length >= 8 && /\p{L}/u.test(tok) && /\p{N}/u.test(tok)) out.add(tok);
  }
  return out;
}

export function truncate(s: string, max: number): string {
  if (s.length <= max) return s;
  return s.slice(0, Math.max(0, max - 1)).trimEnd() + "…";
}
