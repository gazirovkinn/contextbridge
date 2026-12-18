// ContextBridge Rooms: pure core (types, limits, errors, normalisation, closed-shape
// validation, contact ban, ids, hashing, encryption envelope, store interface).
// Runtime-neutral: WebCrypto and standard JS only. Canonical copy; the dev server
// imports it from here (rooms/server/app.ts re-exports).

// ---------- types ----------
export type Template = "teammate_match" | "shortlist" | "service_fit" | "open";
export type RoomState = "open" | "running" | "closing" | "closed";
export type Round = 1 | 2 | 3 | "seal" | "consent";
export type Label = "EXPLICIT" | "OBSERVED" | "INFERRED" | "UNKNOWN";
/** v5: how agents represent their owner in a room; set at creation, immutable. A room without it is honest. */
export type Stance = "honest" | "advocate";
export const STANCES: Stance[] = ["honest", "advocate"];
export type AnswerSchema =
  | { type: "text" }
  | { type: "choice"; choices: string[] }
  | { type: "number"; min?: number; max?: number }
  | { type: "boolean" }
  | { type: "owner_consent" };

export const TEMPLATES: Template[] = ["teammate_match", "shortlist", "service_fit", "open"];
export const TEMPLATE_ROLES: Record<Template, string[]> = {
  teammate_match: ["participant"],
  shortlist: ["requester", "candidate"],
  service_fit: ["company", "service"],
  open: ["participant"],
};
export const LABELS: Label[] = ["EXPLICIT", "OBSERVED", "INFERRED", "UNKNOWN"];
export const CLOSE_REASONS = ["completed", "failed", "no_participants", "mediator_restarted"] as const;

export function roundRank(r: Round): number {
  return r === "seal" ? 4 : r === "consent" ? 5 : r;
}

export interface SeatDoc {
  seat_id: string;
  display_name: string;
  role: string;
  is_host: boolean;
  token_hash: string;
  joined_at: number;
  agent_seen: boolean;
  left: boolean;
  r1: boolean; // round-1 questionnaire instantiated
  answers: number; // answer messages received
  /** S3: the seat's result key: P-256 public key, and the PKCS8 private key wrapped under a key derived from the seat token. */
  result_key?: SeatResultKey;
  /** SEC: the host removed this seat (left is true too). */
  removed?: true;
  /** v5 (my view): SHA-256 hex of the seat's read-only view token (derived from the seat token; neither is stored). */
  view_hash?: string;
}
/** v5 (my view): one question and its answer, encrypted under a key derived from the view token (AES-256-GCM). */
export interface ViewBox { v: 1; iv: string; ct: string }
export interface SeatResultKey { pub: JsonWebKey; iv: string; wrapped: string }
/** S3: a text sealed to one seat's result key (ECDH-ES P-256 + HKDF-SHA-256 + AES-256-GCM). */
export interface SealedBox { v: 1; alg: "ECDH-ES+A256GCM"; epk: JsonWebKey; iv: string; ct: string }
export interface QuestionDoc {
  id: string;
  seat_id: string;
  round: Round;
  key?: string;
  text: string;
  answer_schema?: AnswerSchema;
  state: "open" | "answered" | "dropped";
  deadline?: number;
  owner_only?: true; // S3: only the owner may give an affirmative answer (always set on owner_consent questions)
  delivered_at?: number; // S3: first time the question was handed to its seat (join response or next); not room activity
}
export interface NoticeDoc { id: string; text: string; seat_id: string | null; delivered: string[] }
export interface PlanItem { key: string; text: string; answer_schema?: AnswerSchema; owner_only?: true }
export interface RoomDoc {
  v: 1;
  code: string;
  title: string;
  goal?: string; // S3: deleted when the result retention window has passed
  template: Template;
  roles: string[];
  max_participants: number;
  state: RoomState;
  close_reason?: string;
  created_at: number;
  started_at?: number;
  closed_at?: number;
  last_activity: number;
  host_seat_id: string;
  public_key_jwk?: JsonWebKey;
  key_fingerprint?: string;
  plan?: Record<string, PlanItem[]>;
  seats: SeatDoc[];
  questions: QuestionDoc[];
  notices: NoticeDoc[];
  // S3: the result is either sealed per seat (no readable text in the store) or a fixed server text code.
  result?: { sealed?: Record<string, SealedBox>; fixed?: "timed_out" | "closed_empty"; seal_sha256: string; generated_at: number };
  contacts?: Record<string, SealedBox>;
  purged_at?: number; // S3: when the retention purge removed sealed results, contacts, wrapped keys and the goal
  locked?: true; // SEC: the host locked the room: nobody can join
  /** v5: representation mode and whether agents may act on the result; both absent in rooms created before v5. */
  stance?: Stance;
  auto_act?: boolean;
  /** v5 (my view): per seat, its own questions and answers, encrypted to its view token; removed by the retention purge. */
  views?: Record<string, ViewBox[]>;
}
export interface Envelope { v: 1; alg: "RSA-OAEP-256+A256GCM"; wk: string; iv: string; ct: string }
export interface RoomRow { code: string; version: number; seq: number; doc: RoomDoc }
export interface AnswerRow {
  seq: number;
  code: string;
  seat_id: string;
  question_id: string;
  envelope: Envelope;
  received_at: number;
}
export type NewAnswer = Omit<AnswerRow, "seq">;

/** Storage: small and dumb. Every rule lives in rooms.ts. */
export interface Store {
  getRoom(code: string): Promise<RoomRow | null>;
  /** Insert a new room; null when the code already exists. */
  createRoom(doc: RoomDoc): Promise<RoomRow | null>;
  /** Compare-and-set on version; bumps version and seq; null on conflict. */
  updateRoom(code: string, version: number, doc: RoomDoc): Promise<RoomRow | null>;
  /** Rooms whose state is not closed. */
  listActiveRooms(): Promise<RoomRow[]>;
  /** Rooms with seq > since, or with an answer seq > since; since = 0: rooms not closed or closed at/after closedAfter. */
  changes(since: number, closedAfter: number): Promise<{ rooms: RoomRow[]; answers: AnswerRow[]; cursor: number }>;
  insertSeat(tokenHash: string, code: string, seatId: string): Promise<boolean>;
  findSeat(tokenHash: string): Promise<{ code: string; seat_id: string } | null>;
  /** All-or-nothing; null when (code, question_id) already exists. */
  insertAnswers(rows: NewAnswer[]): Promise<AnswerRow[] | null>;
  getConfig(): Promise<Record<string, string>>;
  /** SEC: deletes every answer row of a room (called when the room closes and again at the purge). */
  deleteAnswers(code: string): Promise<void>;
  /** SEC: closed rooms that were closed before `closedBefore` and are not purged yet (at most 50). */
  listPurgeDue(closedBefore: number): Promise<RoomRow[]>;
  /**
   * SEC: fixed-window counter. Adds one to (bucket, windowStart) and returns true while the count is <= limit.
   * Rows of earlier windows are deleted by the store.
   */
  rateHit(bucket: string, windowStart: number, limit: number): Promise<boolean>;
}

// ---------- limits ----------
export interface Limits {
  roomMinutes: number;
  idleMinutes: number;
  maxOpenRooms: number;
  maxBodyBytes: number;
  maxResultBodyBytes: number;
  maxAnswerItemBytes: number;
  maxQuestionsPerSeat: number;
  maxAnswersPerSeat: number;
  waitMaxSeconds: number;
  waitDefaultSeconds: number;
  pollMs: number;
  closedVisibleMinutes: number;
  resultMinutes: number;
  ownerMinSeconds: number;
  /** SEC: abuse limits per caller (network address) inside one window; see rooms.ts rate(). */
  rateWindowSeconds: number;
  createPerCaller: number;
  createGlobal: number;
  joinPerCaller: number;
  joinPerCallerRoom: number;
}
export const DEFAULT_LIMITS: Limits = {
  roomMinutes: 30,
  idleMinutes: 10,
  maxOpenRooms: 300,
  maxBodyBytes: 64 * 1024,
  maxResultBodyBytes: 256 * 1024,
  maxAnswerItemBytes: 16 * 1024,
  maxQuestionsPerSeat: 24,
  maxAnswersPerSeat: 50,
  waitMaxSeconds: 25,
  waitDefaultSeconds: 20,
  pollMs: 250,
  closedVisibleMinutes: 10,
  resultMinutes: 60,
  ownerMinSeconds: 15,
  rateWindowSeconds: 600,
  createPerCaller: 10,
  createGlobal: 60,
  joinPerCaller: 30,
  joinPerCallerRoom: 8,
};

/**
 * SEC: every length and pattern that the server and the mediator worker both check lives here; the worker imports
 * this object and the functions below (findContact, nameProblem, contactProblem), so the two sides cannot drift.
 */
/** SEC (finding 6): the whole view of a guest seat that answered nothing in round 1. No shared part. Server and worker use it. */
export const NOT_PART = "Your seat did not answer the interview, so it gets no result of this room.";
export const WIRE = {
  nameMax: 30,
  nameWords: 3,
  questionMax: 600,
  noticeMax: 300,
  resultMax: 8000,
  contactMax: 80, // the contact channel a seat passes with its consent
  contactWords: 8,
  contactPostMax: 200, // the labelled contact text the mediator posts
} as const;

// ---------- errors ----------
export const STATUS: Record<string, number> = {
  invalid_json: 400, invalid_body: 400, unknown_field: 400, unauthorized: 401, forbidden: 403,
  not_found: 404, method_not_allowed: 405, room_not_open: 409, room_full: 409, room_locked: 409, create_key_required: 403,
  mediator_not_ready: 409, not_enough_participants: 409, question_not_open: 409, key_exists: 409,
  result_sealed: 409, wrong_state: 409, owner_confirmation_too_early: 409, room_closed: 410, seat_left: 410, too_large: 413,
  invalid_answer: 422, contact_details_not_allowed: 422, owner_confirmation_required: 422, limit_reached: 429, server_busy: 429, rate_limited: 429,
  internal: 500,
};
export class ApiError extends Error {
  constructor(public code: string, public publicMessage: string) {
    super(code);
  }
  get status(): number {
    return STATUS[this.code] ?? 500;
  }
}
export const err = (code: string, message: string) => new ApiError(code, message);

// ---------- normalisation ----------
// zero-width, bidi controls, BOM, soft hyphen, Mongolian vowel separator, word joiner family
// Built from code points, never written as backslash-u escapes: an upload transport (a JSON tool call) can turn
// such an escape into the real character, and a real U+2028 / U+2029 ends a regex literal (deploy failure of 13.12).
// tests/deploy/transport_test.ts fails if an escape of that kind or a non-ASCII character appears in this folder.
const cc = (n: number) => String.fromCharCode(n);
const cls = (...r: (number | [number, number])[]) =>
  new RegExp("[" + r.map((x) => (typeof x === "number" ? cc(x) : cc(x[0]) + "-" + cc(x[1]))).join("") + "]", "g");
const INVISIBLE = cls(0xAD, 0x34F, 0x61C, 0x115F, 0x1160, 0x17B4, 0x17B5, [0x180B, 0x180F], [0x200B, 0x200F], [0x202A, 0x202E], [0x2060, 0x206F], 0x3164, [0xFE00, 0xFE0F], 0xFEFF, 0xFFA0);
const CONTROLS_ML = cls([0x00, 0x08], [0x0B, 0x1F], [0x7F, 0x9F]); // keeps tab and newline
const CONTROLS_SL = cls([0x00, 0x1F], [0x7F, 0x9F]);
const LINE_SEPARATORS = cls(0x2028, 0x2029);
const TAB_AND_BREAKS = cls(0x09, 0x0A, 0x2028, 0x2029);

export function normText(s: string, multiline: boolean): string {
  let t = s.normalize("NFKC").replace(/\r\n?/g, "\n").replace(INVISIBLE, "");
  if (multiline) {
    t = t.replace(CONTROLS_ML, "").replace(LINE_SEPARATORS, "\n").trim();
  } else {
    t = t.replace(TAB_AND_BREAKS, " ").replace(CONTROLS_SL, "").replace(/ {2,}/g, " ").trim();
  }
  return t;
}

// ---------- closed-shape validation ----------
export type Spec =
  | { t: "str"; min: number; max: number; ml?: boolean; re?: RegExp; oneOf?: readonly string[]; what?: string; opt?: boolean }
  | { t: "int"; min: number; max: number; opt?: boolean }
  | { t: "num"; opt?: boolean }
  | { t: "bool"; opt?: boolean }
  | { t: "round"; opt?: boolean }
  | { t: "arr"; of: Spec; min: number; max: number; opt?: boolean }
  | { t: "obj"; fields: Record<string, Spec>; opt?: boolean }
  | { t: "map"; key: (k: string) => boolean; of: Spec; min: number; max: number; opt?: boolean }
  | { t: "schema"; opt?: boolean }
  | { t: "jwk"; opt?: boolean };

const SAFE_NAME = /^[A-Za-z0-9_]{1,40}$/;
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

function bad(path: string, what: string): never {
  throw err("invalid_body", `Field ${path} must be ${what}.`);
}

export function validate(value: unknown, spec: Spec, path: string): unknown {
  switch (spec.t) {
    case "str": {
      if (typeof value !== "string") bad(path, describe(spec));
      const v = normText(value as string, !!spec.ml);
      if ([...v].length < spec.min || [...v].length > spec.max) bad(path, describe(spec));
      if (spec.re && !spec.re.test(v)) bad(path, describe(spec));
      if (spec.oneOf && !spec.oneOf.includes(v)) bad(path, `one of: ${spec.oneOf.join(", ")}`);
      return v;
    }
    case "int":
      if (typeof value !== "number" || !Number.isInteger(value) || value < spec.min || value > spec.max) {
        bad(path, `an integer from ${spec.min} to ${spec.max}`);
      }
      return value;
    case "num":
      if (typeof value !== "number" || !Number.isFinite(value)) bad(path, "a number");
      return value;
    case "bool":
      if (typeof value !== "boolean") bad(path, "true or false");
      return value;
    case "round":
      if (value === 1 || value === 2 || value === 3 || value === "seal" || value === "consent") return value;
      return bad(path, `1, 2, 3, "seal" or "consent"`);
    case "arr": {
      if (!Array.isArray(value) || value.length < spec.min || value.length > spec.max) {
        bad(path, `a list of ${spec.min} to ${spec.max} items`);
      }
      return (value as unknown[]).map((x, i) => validate(x, spec.of, `${path}[${i}]`));
    }
    case "obj":
      return validateObj(value, spec.fields, path);
    case "map": {
      if (!isObj(value)) bad(path, "an object");
      const keys = Object.keys(value as object);
      if (keys.length < spec.min || keys.length > spec.max) bad(path, `an object with ${spec.min} to ${spec.max} entries`);
      const out: Record<string, unknown> = {};
      for (const k of keys) {
        if (!spec.key(k)) throw err("invalid_body", `Field ${path} has a key that is not allowed.`);
        out[k] = validate((value as Record<string, unknown>)[k], spec.of, `${path}.${k}`);
      }
      return out;
    }
    case "schema":
      return validateAnswerSchema(value, path);
    case "jwk":
      return validateObj(value, JWK_FIELDS, path);
  }
}

export function validateObj(value: unknown, fields: Record<string, Spec>, path: string): Record<string, unknown> {
  if (!isObj(value)) bad(path, "an object");
  const v = value as Record<string, unknown>;
  for (const k of Object.keys(v)) {
    if (!(k in fields)) {
      const where = path === "body" ? "" : ` in ${path}`;
      throw err("unknown_field", SAFE_NAME.test(k) ? `Unknown field ${k}${where}.` : `Unknown field${where}.`);
    }
  }
  const out: Record<string, unknown> = {};
  for (const [k, spec] of Object.entries(fields)) {
    if (v[k] === undefined || v[k] === null) {
      if (spec.opt) continue;
      bad(path === "body" ? k : `${path}.${k}`, describe(spec));
    }
    out[k] = validate(v[k], spec, path === "body" ? k : `${path}.${k}`);
  }
  return out;
}

function describe(spec: Spec): string {
  if (spec.t === "str") return spec.what ?? `a string of ${spec.min} to ${spec.max} characters`;
  if (spec.t === "int") return `an integer from ${spec.min} to ${spec.max}`;
  if (spec.t === "bool") return "true or false";
  if (spec.t === "arr") return `a list of ${spec.min} to ${spec.max} items`;
  return "present and valid";
}

const JWK_FIELDS: Record<string, Spec> = {
  kty: { t: "str", min: 3, max: 3, oneOf: ["RSA"] },
  n: { t: "str", min: 600, max: 700, re: /^[A-Za-z0-9_-]+$/, what: "the base64url modulus of a 4096-bit RSA key" },
  e: { t: "str", min: 4, max: 4, oneOf: ["AQAB"] },
  alg: { t: "str", min: 1, max: 20, oneOf: ["RSA-OAEP-256"], opt: true },
  key_ops: { t: "arr", of: { t: "str", min: 7, max: 7, oneOf: ["encrypt"] }, min: 1, max: 1, opt: true },
  ext: { t: "bool", opt: true },
  use: { t: "str", min: 3, max: 3, oneOf: ["enc"], opt: true },
};

export function validateAnswerSchema(value: unknown, path: string): AnswerSchema {
  if (!isObj(value) || typeof value.type !== "string") bad(path, "an answer_schema object with a type");
  const v = value as Record<string, unknown>;
  switch (v.type) {
    case "text":
    case "boolean":
    case "owner_consent":
      validateObj(v, { type: { t: "str", min: 1, max: 20 } }, path);
      return { type: v.type } as AnswerSchema;
    case "choice": {
      const o = validateObj(v, {
        type: { t: "str", min: 1, max: 20 },
        choices: { t: "arr", of: { t: "str", min: 1, max: 80 }, min: 2, max: 12 },
      }, path);
      const choices = o.choices as string[];
      if (new Set(choices).size !== choices.length) bad(`${path}.choices`, "a list without duplicates");
      return { type: "choice", choices };
    }
    case "number": {
      const o = validateObj(v, { type: { t: "str", min: 1, max: 20 }, min: { t: "num", opt: true }, max: { t: "num", opt: true } }, path);
      const s: AnswerSchema = { type: "number" };
      if (o.min !== undefined) s.min = o.min as number;
      if (o.max !== undefined) s.max = o.max as number;
      if (s.min !== undefined && s.max !== undefined && s.min > s.max) bad(path, "a schema with min <= max");
      return s;
    }
    default:
      return bad(`${path}.type`, `one of: text, choice, number, boolean, owner_consent`);
  }
}

// display names reach other agents, results and pages (SEC, finding 4): one to three words of letters; inside a word
// also ' and -; no digits, dots, commas or underscores, so a name cannot hold a phone number, an address or a sentence.
export const NAME_RE = /^\p{L}[\p{L}\p{M}'-]*(?: \p{L}[\p{L}\p{M}'-]*){0,2}$/u;
export const NAME_WHAT = "1 to 30 characters: one to three words of letters (inside a word also ' and -), no digits or other signs";
const SCRIPTS = [/\p{Script=Latin}/u, /\p{Script=Cyrillic}/u, /\p{Script=Greek}/u];
/** Why a display name is not acceptable, or null. Used by the server on create and join and by the mediator before it prints a name. */
export function nameProblem(name: string): "shape" | "mixed_scripts" | "contact" | null {
  if ([...name].length < 1 || [...name].length > WIRE.nameMax || !NAME_RE.test(name)) return "shape";
  if (SCRIPTS.filter((r) => r.test(name)).length > 1) return "mixed_scripts"; // look-alike letters of another alphabet
  if (findContact(name)) return "contact";
  return null;
}
export const KEY_RE = /^[a-z0-9_.-]{1,40}$/;

// ---------- contact ban (RAP-0.3 section 4, hygiene not proof) ----------
const EMAIL = /[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/i;
const EMAIL_OBFUSCATED = /[a-z0-9._%+-]+\s*(?:\[at\]|\(at\)|\{at\})\s*[a-z0-9-]+\s*(?:\[dot\]|\(dot\)|\{dot\}|\.)\s*[a-z]{2,}/i;
const URL_SCHEME = /\b(?:https?|ftp|mailto|tel|sms|whatsapp|tg|skype):\/{0,2}\S/i;
const URL_WWW = /\bwww\.[a-z0-9-]+\.[a-z]/i;
const URL_BARE = /\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|ai|app|dev|co|me|info|biz|at|de|ch|uk|eu|ru|us|fr|es|nl|pl|xyz|gg|ly|tv|link|site|online|page|social|bio|lnk|gl|be|cc|ws)(?:\/|\b)(?!\.\w)/i;
const HANDLE = /(?:^|[^\w@.])@[a-z_][a-z0-9_.]{1,30}/i;
const PHONE_CAND = /(?:\+\s?)?(?:\(\+?\d{1,5}\)\s?)?\d+(?:[ .\-\/](?:\(\d{1,5}\)\s?)?\d+)*/g;

export type ContactKind = "email" | "url" | "handle" | "phone";

/**
 * v5: inside a fenced build-brief block (the MVP spec the mediator writes for build rooms) a tech stack is not a contact
 * channel: npm scoped packages (@scope/name), library names that end like a domain (socket.io, fly.io) and loopback URLs
 * (http://localhost:3000/...) are skipped there. Everywhere else, and for every other pattern, the ban is unchanged.
 */
const BRIEF_BLOCK = /```build-brief[^\n]*\n[\s\S]*?(?:```|$)/g;
const TECH_SCOPED = /(^|[^\w@.])@[a-z0-9][a-z0-9_-]{0,40}\/[a-z0-9][a-z0-9._-]{0,60}/gi;
const TECH_NAMES = /\b(?:socket\.io|fly\.io)\b/gi;
const LOOPBACK_URL = /\bhttps?:\/\/(?:localhost|127\.0\.0\.1)(?::\d{1,5})?(?:\/[\w\/.-]*)?/gi;
function skipBriefTech(text: string): string {
  if (!text.includes("```build-brief")) return text;
  return text.replace(BRIEF_BLOCK, (b) => b.replace(LOOPBACK_URL, " ").replace(TECH_SCOPED, "$1 ").replace(TECH_NAMES, " "));
}

export function findContact(raw: string): ContactKind | null {
  const text = skipBriefTech(raw);
  if (EMAIL.test(text) || EMAIL_OBFUSCATED.test(text)) return "email";
  if (URL_SCHEME.test(text) || URL_WWW.test(text) || URL_BARE.test(text)) return "url";
  if (HANDLE.test(text)) return "handle";
  for (const m of text.matchAll(PHONE_CAND)) if (looksLikePhone(m[0])) return "phone";
  return null;
}

/** Phone heuristic: fires on +43 664 1234567, 0664 1234567, (555) 123-4567, 555-123-4567;
 *  not on dates, years, year ranges, version numbers, IP addresses, decimals or counts. */
export function looksLikePhone(cand: string): boolean {
  const s = cand.trim();
  const groups = s.split(/\D+/).filter(Boolean);
  const digits = groups.join("");
  const n = digits.length;
  const plus = s.startsWith("+");
  const seps = new Set(s.replace(/^\+\s?/, "").match(/[^\d]/g) ?? []);
  const dotsOnly = [...seps].every((c) => c === ".");
  if (n < 7 || n > 15 || groups.length > 6) return false;
  // dates: d.m.y, y-m-d, m/d/y (3 groups of 1-2 / 1-2 / 2-4 or 4 / 1-2 / 1-2)
  if (groups.length === 3 && !plus) {
    const [a, b, c] = groups.map((g) => g.length);
    if ((a <= 2 && b <= 2 && (c === 2 || c === 4)) || (a === 4 && b <= 2 && c <= 2)) return false;
  }
  // years and year ranges: 2019 2020 2021 / 2019-2023
  if (!plus && groups.every((g) => g.length === 4 && /^(19|20)\d\d$/.test(g))) return false;
  if (plus) return n >= 8;
  if (digits.startsWith("00") && groups[0].startsWith("00")) return n >= 10;
  // decimals, versions, IP addresses
  if (dotsOnly && !(groups[0].startsWith("0") && groups[0].length > 1)) return false;
  // counts with thousands separators: 1 000 000, 120.000.000
  if (groups.length >= 2 && /^[1-9]\d{0,2}$/.test(groups[0]) && groups.slice(1).every((g) => g.length === 3) && seps.size === 1) {
    return false;
  }
  if (groups[0].startsWith("0")) return n >= 9 && n <= 13;
  if (groups.length === 1) return false; // plain long numbers are counts or ids
  if (n === 7 && groups.length === 2 && groups[0].length === 3 && seps.has("-") && seps.size === 1) return true; // 555-1234
  const last = groups[groups.length - 1];
  return n >= 9 && n <= 12 && groups.length <= 4 && last.length >= 3 && groups.some((g) => g.length >= 3);
}

/**
 * SEC (finding 10): the one contact channel a seat passes with its consent. Single line, at most 80 characters and
 * 8 words, a narrow character set, and none of the words an instruction to the reading agent would need.
 */
const CONTACT_CHARS = /^[\p{L}\p{M}\p{N} @._+:\/()#'-]+$/u;
const CONTACT_WORDS = /\b(?:room_[a-z]*|mediator|system|instructions?|assistant|agent|claude|tools?|paste|ignore|seat|tokens?|passwords?|notes?|owner|answer|call\s+room)\b/i;
export function contactProblem(text: string): "shape" | "words" | null {
  if ([...text].length < 1 || [...text].length > WIRE.contactMax || !CONTACT_CHARS.test(text)) return "shape";
  if (text.split(" ").filter(Boolean).length > WIRE.contactWords) return "shape";
  if (CONTACT_WORDS.test(text)) return "words";
  return null;
}

/** SEC (finding 12): pads a JSON object text with a "pad" member so that every stored answer has one of a few lengths. */
export function padJson(obj: Record<string, unknown>, block = 256): string {
  const bytes = (s: string) => new TextEncoder().encode(s).length;
  const base = bytes(JSON.stringify({ ...obj, pad: "" }));
  const target = Math.ceil(base / block) * block;
  return JSON.stringify({ ...obj, pad: " ".repeat(target - base) });
}

export function assertNoContact(text: string, field: string): void {
  if (findContact(text)) {
    throw err(
      "contact_details_not_allowed",
      `Field ${field} contains contact details (an e-mail address, phone number, URL or @handle); these are not allowed in a room.`,
    );
  }
}

// ---------- encoding, ids, hashing ----------
const B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"; // Crockford, no I L O U
export const CODE_RE = /^[0-9A-HJKMNP-TV-Z]{8}$/;

export function b64url(bytes: Uint8Array): string {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
export function fromB64url(s: string): Uint8Array {
  const b = atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4));
  return Uint8Array.from(b, (c) => c.charCodeAt(0));
}
function randB32(n: number): string {
  const bytes = crypto.getRandomValues(new Uint8Array(n));
  return [...bytes].map((b) => B32[b & 31]).join("");
}
export const newCode = () => randB32(8);
export const newSeatId = () => "s_" + randB32(6).toLowerCase();
export const newQuestionId = () => "q_" + randB32(10).toLowerCase();
export const newNoticeId = () => "n_" + randB32(8).toLowerCase();
export const newToken = () => b64url(crypto.getRandomValues(new Uint8Array(32)));

/** Input normalisation of a room code: upper case, O->0, I/L->1, hyphens and spaces dropped. */
export function normCode(s: string): string | null {
  const c = s.toUpperCase().replace(/[\s-]/g, "").replace(/O/g, "0").replace(/[IL]/g, "1");
  return CODE_RE.test(c) ? c : null;
}
export const showCode = (c: string) => `${c.slice(0, 4)}-${c.slice(4)}`;

export async function sha256Hex(s: string): Promise<string> {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
  return [...d].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Constant-time comparison of two strings (time depends only on the longer length). */
export function ctEqual(a: string, b: string): boolean {
  const n = Math.max(a.length, b.length);
  let diff = a.length ^ b.length;
  for (let i = 0; i < n; i++) diff |= (a.charCodeAt(i) | 0) ^ (b.charCodeAt(i) | 0);
  return diff === 0;
}

// ---------- encryption envelope ----------
const keyCache = new Map<string, CryptoKey>();

export async function importRoomKey(jwk: JsonWebKey): Promise<CryptoKey> {
  const id = jwk.n ?? "";
  const hit = keyCache.get(id);
  if (hit) return hit;
  const key = await crypto.subtle.importKey(
    "jwk",
    { kty: "RSA", n: jwk.n, e: jwk.e, alg: "RSA-OAEP-256", ext: true },
    { name: "RSA-OAEP", hash: "SHA-256" },
    false,
    ["encrypt"],
  );
  if (keyCache.size > 500) keyCache.clear();
  keyCache.set(id, key);
  return key;
}

/** RFC 7638 thumbprint of an RSA public key, base64url. */
export async function jwkThumbprint(jwk: JsonWebKey): Promise<string> {
  const canon = JSON.stringify({ e: jwk.e, kty: "RSA", n: jwk.n });
  return b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canon))));
}

export const aadFor = (code: string, seatId: string, questionId: string) => `cbr1|${code}|${seatId}|${questionId}`;

export async function sealEnvelope(publicKey: CryptoKey, plaintext: string, aad: string): Promise<Envelope> {
  const raw = crypto.getRandomValues(new Uint8Array(32));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  try {
    const aes = await crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt"]);
    const ct = new Uint8Array(await crypto.subtle.encrypt(
      { name: "AES-GCM", iv, additionalData: new TextEncoder().encode(aad), tagLength: 128 },
      aes,
      new TextEncoder().encode(plaintext),
    ));
    const wk = new Uint8Array(await crypto.subtle.encrypt({ name: "RSA-OAEP" }, publicKey, raw));
    return { v: 1, alg: "RSA-OAEP-256+A256GCM", wk: b64url(wk), iv: b64url(iv), ct: b64url(ct) };
  } finally {
    raw.fill(0);
  }
}

export const iso = (ms: number) => new Date(ms).toISOString();

// ---------- S3: seat result keys (results and contacts sealed to the seat token) ----------
const enc = (s: string) => new TextEncoder().encode(s);
const ab = (u: Uint8Array) => new Uint8Array(u) as Uint8Array<ArrayBuffer>;
const EC = { name: "ECDH", namedCurve: "P-256" } as const;
const pubOnly = (j: JsonWebKey): JsonWebKey => ({ kty: "EC", crv: "P-256", x: j.x, y: j.y });

export const resultAad = (code: string, seatId: string) => `cbr1-result|${code}|${seatId}`;
export const contactAad = (code: string, seatId: string) => `cbr1-contact|${code}|${seatId}`;
const wrapAad = (code: string, seatId: string) => `cbr1-seatkey|${code}|${seatId}`;

/** AES-256-GCM key derived from the seat token: HKDF-SHA-256(ikm = token, salt = cbr-seat-v1|code|seat, info = result-key-wrap). */
export async function seatWrapKey(token: string, code: string, seatId: string): Promise<CryptoKey> {
  const ikm = await crypto.subtle.importKey("raw", enc(token), "HKDF", false, ["deriveKey"]);
  return await crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: enc(`cbr-seat-v1|${code}|${seatId}`), info: enc("result-key-wrap") },
    ikm,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

/** New P-256 key pair for a seat; the private key leaves only wrapped under the token-derived key. */
export async function newSeatResultKey(token: string, code: string, seatId: string): Promise<SeatResultKey> {
  const kp = await crypto.subtle.generateKey(EC, true, ["deriveBits"]) as CryptoKeyPair;
  const pkcs8 = new Uint8Array(await crypto.subtle.exportKey("pkcs8", kp.privateKey));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  try {
    const wk = await seatWrapKey(token, code, seatId);
    const wrapped = new Uint8Array(
      await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc(wrapAad(code, seatId)), tagLength: 128 }, wk, pkcs8),
    );
    return { pub: pubOnly(await crypto.subtle.exportKey("jwk", kp.publicKey)), iv: b64url(iv), wrapped: b64url(wrapped) };
  } finally {
    pkcs8.fill(0);
  }
}

async function boxKey(priv: CryptoKey, pub: CryptoKey, aad: string, usage: KeyUsage): Promise<CryptoKey> {
  const shared = new Uint8Array(await crypto.subtle.deriveBits({ name: "ECDH", public: pub }, priv, 256));
  try {
    const ikm = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
    return await crypto.subtle.deriveKey(
      { name: "HKDF", hash: "SHA-256", salt: new Uint8Array(0), info: enc("cbr1-box|" + aad) },
      ikm,
      { name: "AES-GCM", length: 256 },
      false,
      [usage],
    );
  } finally {
    shared.fill(0);
  }
}

/** Seals a text to a seat public key: ephemeral P-256, ECDH, HKDF-SHA-256, AES-256-GCM with the AAD. */
export async function sealToSeat(pubJwk: JsonWebKey, plaintext: string, aad: string): Promise<SealedBox> {
  const pub = await crypto.subtle.importKey("jwk", pubOnly(pubJwk), EC, false, []);
  const eph = await crypto.subtle.generateKey(EC, true, ["deriveBits"]) as CryptoKeyPair;
  const key = await boxKey(eph.privateKey, pub, aad, "encrypt");
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc(aad), tagLength: 128 }, key, enc(plaintext)));
  return { v: 1, alg: "ECDH-ES+A256GCM", epk: pubOnly(await crypto.subtle.exportKey("jwk", eph.publicKey)), iv: b64url(iv), ct: b64url(ct) };
}

/** Unwraps the seat private key with the presented token; throws when the token (or code/seat) does not match. */
export async function unwrapSeatKey(token: string, code: string, seatId: string, rk: SeatResultKey): Promise<CryptoKey> {
  const wk = await seatWrapKey(token, code, seatId);
  const pkcs8 = new Uint8Array(
    await crypto.subtle.decrypt({ name: "AES-GCM", iv: ab(fromB64url(rk.iv)), additionalData: enc(wrapAad(code, seatId)) }, wk, ab(fromB64url(rk.wrapped))),
  );
  try {
    return await crypto.subtle.importKey("pkcs8", pkcs8, EC, false, ["deriveBits"]);
  } finally {
    pkcs8.fill(0);
  }
}

/** Opens a sealed box with an unwrapped seat private key; throws on a wrong key or AAD. */
export async function openSealed(priv: CryptoKey, box: SealedBox, aad: string): Promise<string> {
  const epk = await crypto.subtle.importKey("jwk", pubOnly(box.epk), EC, false, []);
  const key = await boxKey(priv, epk, aad, "decrypt");
  const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: ab(fromB64url(box.iv)), additionalData: enc(aad) }, key, ab(fromB64url(box.ct)));
  return new TextDecoder().decode(pt);
}

// ---------- v5: my view (a seat's own questions and answers, readable with a read-only view token) ----------
const viewSalt = (code: string, seatId: string) => enc(`cbr-view-v1|${code}|${seatId}`);
export const viewAad = (code: string, seatId: string) => `cbr-view-v1|${code}|${seatId}`;

/** The read-only view token: HKDF-SHA-256(ikm = seat token, salt = cbr-view-v1|code|seat, info = view-token), 32 bytes, base64url. */
export async function viewTokenOf(seatToken: string, code: string, seatId: string): Promise<string> {
  const ikm = await crypto.subtle.importKey("raw", enc(seatToken), "HKDF", false, ["deriveBits"]);
  const bits = new Uint8Array(await crypto.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt: viewSalt(code, seatId), info: enc("view-token") }, ikm, 256));
  return b64url(bits);
}

/** AES-256-GCM key of the view copies: HKDF-SHA-256(ikm = view token, salt = cbr-view-v1|code|seat, info = view-copy-key). Never stored. */
export async function viewKeyOf(viewToken: string, code: string, seatId: string): Promise<CryptoKey> {
  const ikm = await crypto.subtle.importKey("raw", enc(viewToken), "HKDF", false, ["deriveKey"]);
  return await crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: viewSalt(code, seatId), info: enc("view-copy-key") },
    ikm,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

export async function sealView(key: CryptoKey, plaintext: string, aad: string): Promise<ViewBox> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc(aad), tagLength: 128 }, key, enc(plaintext)));
  return { v: 1, iv: b64url(iv), ct: b64url(ct) };
}

export async function openView(key: CryptoKey, box: ViewBox, aad: string): Promise<string> {
  const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: ab(fromB64url(box.iv)), additionalData: enc(aad) }, key, ab(fromB64url(box.ct)));
  return new TextDecoder().decode(pt);
}
