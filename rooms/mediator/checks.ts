// Checks in code before anything leaves the mediator (DESIGN 7.4.3, 7.4.4).
import { canon, distinctiveTokens, SPAN, windows } from "./text.ts";
import { privateWordsBySeat, privateWordsIn } from "./private.ts";

/** What one seat gave the room: free-text answers, evidence refs, and whether refs may be named. */
export type SeatMaterial = { seatId: string; texts: string[]; evidence: string[]; shareRefs: boolean };

/**
 * Index of every seat's protected material. `forReaders(readers)` answers: may this text be shown to these readers?
 * Protected = free-text answers (and evidence refs of seats that did not allow naming them) of every seat that
 * is not the only reader. Evidence refs of seats with share_refs = yes are exempt.
 */
export class SpanGuard {
  private spans = new Map<string, Set<string>>(); // seatId -> 20-char windows
  private tokens = new Map<string, Set<string>>(); // seatId -> distinctive tokens
  private allowed: string[] = []; // canonical evidence refs that may be named
  private words = new Map<string, Set<string>>(); // seatId -> private words (v8, D2: private.ts)
  private pub: string[] = []; // v10: canonical public texts (20+ characters), for whole-span containment
  private pubWin = new Set<string>(); // v10: their 20-character windows (only to name a non-public window in explain)

  /**
   * `publicTexts`: text that every reader may see anyway and that no seat wrote in secret (the code's own template
   * sentences, the room goal and title). A seat cannot protect a span of it by repeating it in an answer; without
   * this, one seat could force every room into the fallback by copying template phrases.
   * v10 (CHANGES_V10_PUBLIC_TEXT.md): the same holds for the room goal and title, which every participant was given.
   * A span of a line that matches a seat's answer is exempt only when the whole span occurs in one public text; a span
   * that goes one character beyond it is guarded as before, so text a seat attached to a public phrase never passes.
   */
  /**
   * `questions` (v8, D2): every question posted in the room with the seat it went to. They take no part in the span
   * check; they only tell which words of a seat's private sentences are known elsewhere in the room (private.ts).
   */
  constructor(materials: SeatMaterial[], publicTexts: string[] = [], questions: { seatId: string; text: string }[] = []) {
    this.words = privateWordsBySeat(materials, publicTexts, questions);
    const pubTok = new Set<string>();
    for (const p of publicTexts) {
      const c = canon(p);
      if (c.length >= SPAN) this.pub.push(c);
      for (const x of windows(p, SPAN)) this.pubWin.add(x);
      for (const x of distinctiveTokens(p)) pubTok.add(x);
    }
    for (const m of materials) {
      const w = new Set<string>();
      const t = new Set<string>();
      const protectedTexts = [...m.texts, ...(m.shareRefs ? [] : m.evidence)];
      for (const s of protectedTexts) {
        // v10: every window is kept, public ones too; `spanHit` exempts a matched span only when the WHOLE span lies
        // inside one public text (until v9 each public window was dropped here, so a span could be stitched together).
        for (const x of windows(s, SPAN)) w.add(x);
        for (const x of distinctiveTokens(s)) if (!pubTok.has(x)) t.add(x);
      }
      if (m.shareRefs) for (const e of m.evidence) this.allowed.push(canon(e));
      this.spans.set(m.seatId, w);
      this.tokens.set(m.seatId, t);
    }
  }

  /** Returns the seat ids whose material leaks into `text` for these readers (empty = safe). */
  leaks(text: string, readers: string[]): string[] {
    let c = canon(text);
    for (const a of this.allowed) if (a.length >= 4) c = c.split(a).join(" ");
    const outTok = distinctiveTokens(c);
    const outWords = privateWordsIn(c);
    const hits: string[] = [];
    for (const [seat, w] of this.spans) {
      // A seat's own material may go back to that seat only when it is the sole reader.
      if (readers.length === 1 && readers[0] === seat) continue;
      let hit = this.spanHit(c, w) !== null;
      if (!hit) for (const x of outTok) if (this.tokens.get(seat)!.has(x)) { hit = true; break; }
      if (!hit) for (const x of outWords) if (this.words.get(seat)?.has(x)) { hit = true; break; }
      if (hit) hits.push(seat);
    }
    return hits;
  }

  /**
   * For the demo's --explain-withheld (fictional data only): per seat whose material leaks into `text` for these
   * readers, the first matching 20-character window (or distinctive token). Never called by the worker's log path.
   */
  explain(text: string, readers: string[]): { seat: string; match: string; kind: "window" | "token" | "word" }[] {
    let c = canon(text);
    for (const a of this.allowed) if (a.length >= 4) c = c.split(a).join(" ");
    const out: { seat: string; match: string; kind: "window" | "token" | "word" }[] = [];
    for (const [seat, w] of this.spans) {
      if (readers.length === 1 && readers[0] === seat) continue;
      const m = this.spanHit(c, w);
      if (m) {
        out.push({ seat, match: m, kind: "window" });
        continue;
      }
      let t: string | undefined;
      for (const x of distinctiveTokens(c)) if (this.tokens.get(seat)!.has(x)) { t = x; break; }
      if (t) {
        out.push({ seat, match: t, kind: "token" });
        continue;
      }
      for (const x of privateWordsIn(c)) if (this.words.get(seat)?.has(x)) {
        out.push({ seat, match: x, kind: "word" });
        break;
      }
    }
    return out;
  }

  /**
   * v9 (rephrase pass): true when `text` leaks for these readers ONLY through 20-character windows of answer wording:
   * at least one window hit, and no distinctive token and no private word of any seat. Such an item may get one
   * rephrase; a token or a private word never does.
   */
  spanOnly(text: string, readers: string[]): boolean {
    let c = canon(text);
    for (const a of this.allowed) if (a.length >= 4) c = c.split(a).join(" ");
    const outTok = distinctiveTokens(c);
    const outWords = privateWordsIn(c);
    let win = false;
    for (const [seat, w] of this.spans) {
      if (readers.length === 1 && readers[0] === seat) continue;
      for (const x of outTok) if (this.tokens.get(seat)!.has(x)) return false;
      for (const x of outWords) if (this.words.get(seat)?.has(x)) return false;
      if (!win) win = this.spanHit(c, w) !== null;
    }
    return win;
  }

  /**
   * v10: the consecutive 20-character windows of the canonical line `c` that occur in a seat's answers (`w`), merged into
   * maximal spans. A span that lies whole inside one public text (goal, title, the code's own sentences) is exempt.
   * Returns a window of the first span that is not exempt (preferably one that is in no public text), or null.
   */
  private spanHit(c: string, w: Set<string>): string | null {
    for (let i = 0; i + SPAN <= c.length; i++) {
      if (!w.has(c.slice(i, i + SPAN))) continue;
      let j = i;
      while (j + 1 + SPAN <= c.length && w.has(c.slice(j + 1, j + 1 + SPAN))) j++;
      const span = c.slice(i, j + SPAN);
      if (!this.pub.some((p) => p.includes(span))) {
        for (let k = i; k <= j; k++) if (!this.pubWin.has(c.slice(k, k + SPAN))) return c.slice(k, k + SPAN);
        return c.slice(i, i + SPAN);
      }
      i = j;
    }
    return null;
  }

  ok(text: string, readers: string[]): boolean {
    return this.leaks(text, readers).length === 0;
  }

  /**
   * v11 (guard profiles): every kind of hit in `text` for these readers, over all seats: "window" (20+ characters of an
   * answer), "token" (a distinctive token), "word" (a private word). Lets the worker switch the copy guard and the
   * private-term filter on their own.
   */
  kinds(text: string, readers: string[]): Set<"window" | "token" | "word"> {
    let c = canon(text);
    for (const a of this.allowed) if (a.length >= 4) c = c.split(a).join(" ");
    const outTok = distinctiveTokens(c);
    const outWords = privateWordsIn(c);
    const out = new Set<"window" | "token" | "word">();
    for (const [seat, w] of this.spans) {
      if (readers.length === 1 && readers[0] === seat) continue;
      if (!out.has("window") && this.spanHit(c, w) !== null) out.add("window");
      if (!out.has("token")) for (const x of outTok) if (this.tokens.get(seat)!.has(x)) { out.add("token"); break; }
      if (!out.has("word")) for (const x of outWords) if (this.words.get(seat)?.has(x)) { out.add("word"); break; }
    }
    return out;
  }
}

/** Caveat rule (RAP-0.3 §6 C): a positive verdict without at least one caveat is refused. */
export function caveatRuleOk(entries: { verdict: string; caveats: string[] }[]): boolean {
  return entries.every((e) => !(["strong", "possible", "yes", "partly"].includes(e.verdict)) || e.caveats.length > 0);
}

export function canonicalJson(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(canonicalJson).join(",")}]`;
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return `{${Object.keys(o).sort().filter((k) => o[k] !== undefined).map((k) => `${JSON.stringify(k)}:${canonicalJson(o[k])}`).join(",")}}`;
  }
  return JSON.stringify(v);
}

export async function sha256Hex(s: string): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Deep-freeze the recommendation object; after this nothing may change it. */
export function freeze<T>(v: T): T {
  if (v && typeof v === "object") {
    for (const k of Object.keys(v as object)) freeze((v as Record<string, unknown>)[k]);
    Object.freeze(v);
  }
  return v;
}
