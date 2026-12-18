// ContextBridge Rooms: every room rule (seat side and mediator side). Used by REST and MCP.
// Input is validated against closed shapes first; then authentication; then the rule.
import {
  aadFor, AnswerSchema, ApiError, assertNoContact, CLOSE_REASONS, contactAad, contactProblem, ctEqual, DEFAULT_LIMITS, err, fromB64url,
  importRoomKey, iso, jwkThumbprint, KEY_RE, LABELS, Limits, NAME_RE, NAME_WHAT, nameProblem, NewAnswer, newCode, newNoticeId, NOT_PART,
  newQuestionId, newSeatId, newSeatResultKey, newToken, normCode, openSealed, padJson, PlanItem, QuestionDoc, resultAad, RoomDoc, Round,
  roundRank, SealedBox, sealEnvelope, sealToSeat, SeatDoc, sha256Hex, showCode, Spec, Store, Template, TEMPLATE_ROLES, TEMPLATES,
  unwrapSeatKey, validate, validateObj, WIRE,
  openView, sealView, Stance, STANCES, viewAad, ViewBox, viewKeyOf, viewTokenOf,
} from "./core.ts";
import { AGENT_INSTRUCTIONS, NEXT, STANCE_TEXTS } from "./texts.ts";

export type Json = Record<string, unknown>;
export interface RoomsOptions {
  store: Store;
  now: () => number;
  config: Partial<Limits>;
  siteUrl?: string;
  mediatorKeyHash?: string;
  createKeyHash?: string;
}
interface Settings { lim: Limits; siteUrl: string; mediatorKeyHash: string; createKeyHash: string }

const TIMED_OUT = "This room timed out without a result.";
const CLOSED_EMPTY = "This room closed without a result.";

// S3: server-written fallback texts are not room content: the document keeps only their code.
const FIXED: Record<"timed_out" | "closed_empty", string> = { timed_out: TIMED_OUT, closed_empty: CLOSED_EMPTY };
type Fixed = keyof typeof FIXED;
const DEFAULT_SITE = "http://127.0.0.1:8787/web/";
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const unauthorized = () => err("unauthorized", "Missing or invalid credentials.");
const notFound = () => err("not_found", "No room with this code.");
const roomClosed = () => err("room_closed", "The room is closed.");

// ---------- closed shapes ----------
const S = {
  title: { t: "str", min: 1, max: 120 } as Spec,
  goal: { t: "str", min: 1, max: 2000, ml: true } as Spec,
  name: { t: "str", min: 1, max: WIRE.nameMax, re: NAME_RE, what: NAME_WHAT } as Spec,
};
/** SEC (finding 4): the rules a name must meet beyond its shape (one alphabet, no contact details). */
function checkName(v: string, field: string): void {
  const p = nameProblem(v);
  if (p === "contact") assertNoContact(v, field);
  if (p) throw err("invalid_body", `Field ${field} must be ${NAME_WHAT}${p === "mixed_scripts" ? "; letters of one alphabet only" : ""}.`);
}
const gone = (seat: SeatDoc) => err("seat_left", seat.removed ? "This seat was removed by the host." : "This seat has left the room.");
/** The role only the host seat holds, in templates with two roles (SEC, finding 1). */
const hostRole = (d: RoomDoc): string | null => (d.roles.length > 1 ? d.roles[0] : null);
const ANSWER_ITEM: Record<string, Spec> = {
  question_id: { t: "str", min: 1, max: 40 },
  answer: { t: "str", min: 0, max: 4000, ml: true, opt: true },
  evidence: { t: "arr", of: { t: "str", min: 1, max: 300 }, min: 0, max: 10, opt: true },
  confidence_label: { t: "str", min: 1, max: 10, oneOf: LABELS, opt: true },
  unknown: { t: "bool", opt: true },
  contact: { t: "str", min: 1, max: WIRE.contactMax, opt: true }, // SEC (finding 10): single line, 80 characters
  confidence: { t: "num", opt: true }, // v0.1, accepted and ignored
  owner_confirmation: {
    t: "obj", opt: true,
    fields: { source: { t: "str", min: 1, max: 20, oneOf: ["owner_message", "owner_preset"] }, words: { t: "str", min: 1, max: 200, ml: true } },
  },
};
/** S3: owner-only questions. owner_consent questions are always owner-only, whatever the mediator sent. */
const isOwnerOnly = (q: { owner_only?: boolean; answer_schema?: AnswerSchema }) => q.owner_only === true || q.answer_schema?.type === "owner_consent";
const NEGATIVE = ["no", "false"];
const QUESTION_ITEM: Record<string, Spec> = {
  key: { t: "str", min: 1, max: 40, re: KEY_RE, what: "1 to 40 characters of a-z 0-9 _ . -" },
  text: { t: "str", min: 1, max: WIRE.questionMax, ml: true },
  answer_schema: { t: "schema", opt: true },
  owner_only: { t: "bool", opt: true },
};

export class Rooms {
  constructor(private o: RoomsOptions) {}
  get store(): Store {
    return this.o.store;
  }
  private now(): number {
    return this.o.now();
  }

  async settings(): Promise<Settings> {
    const c = await this.o.store.getConfig();
    const num = (v: string | undefined) => (v !== undefined && Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : undefined);
    const lim: Limits = {
      ...DEFAULT_LIMITS,
      ...(num(c.room_minutes) ? { roomMinutes: num(c.room_minutes)! } : {}),
      ...(num(c.idle_minutes) ? { idleMinutes: num(c.idle_minutes)! } : {}),
      ...(num(c.result_minutes) ? { resultMinutes: num(c.result_minutes)! } : {}),
      ...(num(c.owner_min_seconds) ? { ownerMinSeconds: num(c.owner_min_seconds)! } : {}),
      ...(num(c.rate_window_seconds) ? { rateWindowSeconds: num(c.rate_window_seconds)! } : {}),
      ...(num(c.create_per_caller) ? { createPerCaller: num(c.create_per_caller)! } : {}),
      ...(num(c.create_global) ? { createGlobal: num(c.create_global)! } : {}),
      ...(num(c.join_per_caller) ? { joinPerCaller: num(c.join_per_caller)! } : {}),
      ...(num(c.join_per_caller_room) ? { joinPerCallerRoom: num(c.join_per_caller_room)! } : {}),
      ...this.o.config,
    };
    let siteUrl = this.o.siteUrl ?? c.site_url ?? DEFAULT_SITE;
    if (!siteUrl.endsWith("/")) siteUrl += "/";
    return { lim, siteUrl, mediatorKeyHash: this.o.mediatorKeyHash ?? c.mediator_key_hash ?? "", createKeyHash: this.o.createKeyHash ?? c.create_key_hash ?? "" };
  }

  /**
   * SEC (finding 2): fixed-window limits per caller. The caller is the network address the gateway reports (app.ts);
   * only the first 24 hex characters of its SHA-256 are stored, for one window. Every attempt counts, refused ones too.
   */
  private async hit(bucket: string, limit: number, lim: Limits): Promise<boolean> {
    const win = lim.rateWindowSeconds * 1000;
    return await this.o.store.rateHit(bucket, Math.floor(this.now() / win) * win, limit);
  }
  private async callerId(caller: string | undefined): Promise<string> {
    return (await sha256Hex("cbr-rate|" + (caller || "direct"))).slice(0, 24);
  }
  private rateLimited(what: string, lim: Limits): ApiError {
    return err("rate_limited", `Too many rooms were ${what} from your network address; try again in ${Math.ceil(lim.rateWindowSeconds / 60)} minutes.`);
  }

  // ---------- room load / mutate with lazy timeouts ----------
  private due(doc: RoomDoc, now: number, lim: Limits): boolean {
    return doc.state !== "closed" &&
      (now >= doc.created_at + lim.roomMinutes * 60_000 || now >= doc.last_activity + lim.idleMinutes * 60_000);
  }
  /** S3: the result retention window of a closed room has passed and its sealed content is still there. */
  private purgeDue(doc: RoomDoc, now: number, lim: Limits): boolean {
    return doc.state === "closed" && !doc.purged_at && typeof doc.closed_at === "number" && now >= doc.closed_at + lim.resultMinutes * 60_000;
  }
  /**
   * S3 + SEC: retention purge: sealed results, sealed contacts, every wrapped seat key, the goal, the title, the display
   * names and the mediator's public key leave the document. It runs on any access to the room and from the mediator's
   * polling (work()), so it does not wait for a visitor while a mediator is connected.
   */
  private purgeDoc(doc: RoomDoc, now: number): void {
    if (doc.result) delete doc.result.sealed;
    delete doc.contacts;
    for (const s of doc.seats) {
      delete s.result_key;
      delete s.view_hash; // v5: the view link stops working with the purge
      s.display_name = "";
    }
    delete doc.views; // v5: every seat's copy of its own questions and answers
    delete doc.goal;
    doc.title = "";
    delete doc.public_key_jwk;
    delete doc.key_fingerprint;
    doc.purged_at = now;
  }
  private closeDoc(doc: RoomDoc, now: number, reason: string, fixed: Fixed): void {
    if (!doc.result) doc.result = { fixed, seal_sha256: "", generated_at: now };
    doc.questions = [];
    doc.notices = [];
    delete doc.plan;
    doc.state = "closed";
    doc.close_reason = reason;
    doc.closed_at = now;
  }

  /** Read a room, applying a due timeout (which is written). */
  async load(code: string, lim: Limits): Promise<RoomDoc> {
    const row = await this.o.store.getRoom(code);
    if (!row) throw notFound();
    const now = this.now();
    if (!this.due(row.doc, now, lim) && !this.purgeDue(row.doc, now, lim)) return row.doc;
    return (await this.mutate(code, lim, () => undefined)).doc;
  }

  /** Read-modify-write with compare-and-set; fn may throw ApiError; a due timeout is applied first. */
  async mutate<T>(code: string, lim: Limits, fn: (doc: RoomDoc, now: number) => T): Promise<{ doc: RoomDoc; out: T }> {
    for (let attempt = 0; attempt < 12; attempt++) {
      const row = await this.o.store.getRoom(code);
      if (!row) throw notFound();
      const now = this.now();
      const doc = structuredClone(row.doc);
      const timedOut = this.due(doc, now, lim);
      if (timedOut) this.closeDoc(doc, now, "timed_out", "timed_out");
      const purged = this.purgeDue(doc, now, lim);
      if (purged) this.purgeDoc(doc, now);
      const expired = timedOut || purged;
      const before = JSON.stringify(doc);
      let out: T;
      try {
        out = fn(doc, now);
      } catch (e) {
        if (expired && (await this.o.store.updateRoom(code, row.version, doc))) await this.o.store.deleteAnswers(code); // keep the timeout even if the call fails
        throw e;
      }
      if (!expired && JSON.stringify(doc) === before) return { doc, out };
      const saved = await this.o.store.updateRoom(code, row.version, doc);
      if (saved) {
        // SEC (finding 12): the answer rows (ciphertext, seat id, question id, time) are deleted when the room closes.
        if (purged || (row.doc.state !== "closed" && saved.doc.state === "closed")) await this.o.store.deleteAnswers(code);
        return { doc: saved.doc, out };
      }
      await sleep(5 + Math.random() * 20);
    }
    throw err("internal", "Conflict.");
  }

  private code(raw: unknown): string {
    if (typeof raw !== "string" || raw.length > 20) throw notFound();
    const c = normCode(raw);
    if (!c) throw notFound();
    return c;
  }

  // ---------- auth ----------
  private async seatAuth(token: unknown): Promise<{ code: string; seat_id: string; hash: string }> {
    if (typeof token !== "string" || token.length < 20 || token.length > 200) throw unauthorized();
    const hash = await sha256Hex(token);
    const s = await this.o.store.findSeat(hash);
    if (!s) throw unauthorized();
    return { ...s, hash };
  }
  private seatOf(doc: RoomDoc, a: { seat_id: string; hash: string }): SeatDoc {
    const seat = doc.seats.find((s) => s.seat_id === a.seat_id);
    if (!seat || !ctEqual(seat.token_hash, a.hash)) throw unauthorized();
    return seat;
  }
  async mediatorAuth(token: string | null): Promise<void> {
    const { mediatorKeyHash } = await this.settings();
    const h = token && token.length >= 16 && token.length <= 512 ? await sha256Hex(token) : "x".repeat(64);
    if (!mediatorKeyHash || !ctEqual(h, mediatorKeyHash.toLowerCase())) throw unauthorized();
  }

  // ---------- helpers ----------
  private progress(doc: RoomDoc): number {
    if (doc.state === "open") return 0;
    if (doc.state === "closing") return 0.95;
    if (doc.state === "closed") return 1;
    const asked = doc.questions.filter((q) => q.state !== "dropped").length;
    const answered = doc.questions.filter((q) => q.state === "answered").length;
    return Math.round((0.1 + (asked ? (0.7 * answered) / asked : 0)) * 1000) / 1000;
  }
  private publicView(doc: RoomDoc, lim: Limits): Json {
    const present = doc.seats.filter((s) => !s.left);
    return {
      code: doc.code,
      title: doc.title,
      template: doc.template,
      state: doc.state,
      participants: present.length,
      joined_names: [] as string[], // SEC (finding 6): names are shown to seats only (GET /seat/status); the field stays for the shape
      locked: !!doc.locked,
      progress: this.progress(doc),
      mediator_ready: !!doc.public_key_jwk && !!doc.plan,
      expires_at: iso(doc.created_at + lim.roomMinutes * 60_000),
    };
  }
  private instantiateR1(doc: RoomDoc, seat: SeatDoc, lim: Limits): number {
    if (seat.r1 || seat.left || !doc.plan || (doc.state !== "open" && doc.state !== "running")) return 0;
    const items = doc.plan[seat.role] ?? [];
    seat.r1 = true;
    const room = lim.maxQuestionsPerSeat - doc.questions.filter((q) => q.seat_id === seat.seat_id).length;
    for (const it of items.slice(0, Math.max(0, room))) {
      const q: QuestionDoc = { id: newQuestionId(), seat_id: seat.seat_id, round: 1, key: it.key, text: it.text, state: "open" };
      if (it.answer_schema) q.answer_schema = it.answer_schema;
      if (isOwnerOnly(it)) q.owner_only = true;
      doc.questions.push(q);
    }
    return Math.min(items.length, Math.max(0, room));
  }
  private questionsItem(doc: RoomDoc, seatId: string): Json | null {
    const open = doc.questions.filter((q) => q.seat_id === seatId && q.state === "open");
    if (!open.length) return null;
    const low = open.reduce((m, q) => (roundRank(q.round) < roundRank(m) ? q.round : m), open[0].round);
    const qs = open.filter((q) => q.round === low);
    const deadlines = qs.map((q) => q.deadline).filter((d): d is number => typeof d === "number");
    const item: Json = {
      type: "questions",
      round: low,
      questions: qs.map((q) => {
        const o: Json = { id: q.id, text: q.text };
        if (q.answer_schema) o.answer_schema = q.answer_schema;
        if (isOwnerOnly(q)) o.owner_only = true;
        return o;
      }),
    };
    if (deadlines.length) item.deadline = iso(Math.min(...deadlines));
    item.next = NEXT[
      low === "consent" ? "next_consent" : qs.some(isOwnerOnly) ? "next_owner_only" : low === "seal" ? "next_seal" : "next_questions"
    ];
    return item;
  }
  /** S3: records the first delivery of the questions a questions item hands to a seat (not room activity). */
  private markDelivered(doc: RoomDoc, seatId: string, now: number): boolean {
    const qi = this.questionsItem(doc, seatId);
    if (!qi) return false;
    const ids = new Set((qi.questions as Json[]).map((q) => q.id as string));
    let changed = false;
    for (const q of doc.questions) {
      if (ids.has(q.id) && q.delivered_at === undefined) {
        q.delivered_at = now;
        changed = true;
      }
    }
    return changed;
  }
  private joinUrl(siteUrl: string, code: string): string {
    return `${siteUrl}join.html?code=${code}`;
  }
  /** v5: the read-only link to a seat's own view. The view token sits in the fragment, never in the query string. */
  private viewUrl(siteUrl: string, code: string, viewToken: string): string {
    return `${siteUrl}my.html#code=${code}&v=${viewToken}`;
  }
  /** v5: per-round progress for the host: how many seats were asked and how many answered every question of the round. No content. */
  private rounds(doc: RoomDoc): Json[] {
    const by = new Map<string, { round: Round; asked: Set<string>; open: Set<string> }>();
    for (const q of doc.questions) {
      if (q.state === "dropped") continue;
      const k = String(q.round);
      const r = by.get(k) ?? { round: q.round, asked: new Set<string>(), open: new Set<string>() };
      r.asked.add(q.seat_id);
      if (q.state === "open") r.open.add(q.seat_id);
      by.set(k, r);
    }
    return [...by.values()].sort((a, b) => roundRank(a.round) - roundRank(b.round))
      .map((r) => ({ round: r.round, seats_asked: r.asked.size, seats_answered: r.asked.size - r.open.size }));
  }

  // ================= seat side =================
  help(): Json {
    return { agent_instructions: AGENT_INSTRUCTIONS, next: NEXT.help };
  }

  async createRoom(body: unknown, caller?: string): Promise<Json> {
    const b = validateObj(body, {
      title: S.title,
      goal: S.goal,
      template: { t: "str", min: 1, max: 20, oneOf: TEMPLATES },
      host_name: S.name,
      max_participants: { t: "int", min: 2, max: 100, opt: true },
      roles: { t: "arr", of: { t: "str", min: 1, max: 40 }, min: 1, max: 10, opt: true },
      create_key: { t: "str", min: 1, max: 200, opt: true },
      stance: { t: "str", min: 1, max: 20, oneOf: STANCES, opt: true }, // v5
      auto_act: { t: "bool", opt: true }, // v5
    }, "body");
    checkName(b.host_name as string, "host_name");
    const stance = (b.stance as Stance | undefined) ?? "honest";
    const autoAct = b.auto_act === true;
    const template = b.template as Template;
    if (b.roles && !(b.roles as string[]).every((r) => TEMPLATE_ROLES[template].includes(r))) {
      throw err("invalid_body", `Field roles must list roles of the template: ${TEMPLATE_ROLES[template].join(", ")}.`);
    }
    const { lim, siteUrl, createKeyHash } = await this.settings();
    // SEC (finding 2): per caller first (a wrong passphrase counts too), then the passphrase, then the limit for everyone.
    if (!(await this.hit(`create|${await this.callerId(caller)}`, lim.createPerCaller, lim))) throw this.rateLimited("created", lim);
    if (createKeyHash) {
      const h = typeof b.create_key === "string" ? await sha256Hex(b.create_key) : "x".repeat(64);
      if (!ctEqual(h, createKeyHash.toLowerCase())) throw err("create_key_required", "This server creates rooms only with the organiser's passphrase (field create_key).");
    }
    if (!(await this.hit("create|all", lim.createGlobal, lim))) throw err("server_busy", "Too many rooms are being created right now.");
    let active = await this.o.store.listActiveRooms();
    if (active.length >= lim.maxOpenRooms) {
      for (const r of active) if (this.due(r.doc, this.now(), lim)) await this.load(r.code, lim);
      active = await this.o.store.listActiveRooms();
      if (active.length >= lim.maxOpenRooms) throw err("server_busy", "Too many open rooms.");
    }
    const token = newToken();
    const hash = await sha256Hex(token);
    const seatId = newSeatId();
    const now = this.now();
    const roles = TEMPLATE_ROLES[template];
    for (let i = 0; i < 6; i++) {
      const code = newCode();
      const resultKey = await newSeatResultKey(token, code, seatId); // S3: the token is in memory only now
      const doc: RoomDoc = {
        v: 1, code, title: b.title as string, goal: b.goal as string, template, roles: [...roles],
        max_participants: (b.max_participants as number) ?? 12, state: "open", created_at: now, last_activity: now,
        host_seat_id: seatId,
        seats: [{
          seat_id: seatId, display_name: b.host_name as string, role: roles[0], is_host: true, token_hash: hash,
          joined_at: now, agent_seen: false, left: false, r1: false, answers: 0, result_key: resultKey,
        }],
        questions: [], notices: [], stance, auto_act: autoAct,
      };
      const viewToken = await viewTokenOf(token, code, seatId); // v5: derived now, only its hash is kept
      doc.seats[0].view_hash = await sha256Hex(viewToken);
      if (!(await this.o.store.createRoom(doc))) continue;
      if (!(await this.o.store.insertSeat(hash, code, seatId))) throw err("internal", "Seat.");
      const joinUrl = this.joinUrl(siteUrl, code);
      return {
        code, join_url: joinUrl, host_seat: token, host_seat_id: seatId, mediator_needed: true, stance, auto_act: autoAct,
        my_view_url: this.viewUrl(siteUrl, code, viewToken),
        share_sentence: `Join my ContextBridge room "${doc.title}": open ${joinUrl} and follow the steps, or tell your Claude: "Join ContextBridge room ${
          showCode(code)
        } for me."`,
        next: NEXT.create,
      };
    }
    throw err("internal", "Code.");
  }

  async publicStatus(rawCode: unknown): Promise<Json> {
    const code = this.code(rawCode);
    const { lim } = await this.settings();
    const doc = await this.load(code, lim);
    const out: Json = this.publicView(doc, lim);
    if (doc.state === "closed" && doc.close_reason) out.close_reason = doc.close_reason;
    return { ...out, next: NEXT.public_status };
  }

  async join(rawCode: unknown, body: unknown, caller?: string): Promise<Json> {
    const b = validateObj(body, { display_name: S.name, role: { t: "str", min: 1, max: 40, opt: true } }, "body");
    checkName(b.display_name as string, "display_name");
    const code = this.code(rawCode);
    const { lim, siteUrl } = await this.settings();
    const who = await this.callerId(caller);
    if (!(await this.hit(`join|${who}`, lim.joinPerCaller, lim))) throw this.rateLimited("joined", lim);
    if (!(await this.o.store.getRoom(code))) throw notFound();
    if (!(await this.hit(`join|${who}|${code}`, lim.joinPerCallerRoom, lim))) throw this.rateLimited("joined", lim);
    const name = b.display_name as string;
    /** Every refusal of a join. Run once before anything is written (no seat row is left by a refused join) and again inside the write. */
    const checks = (d: RoomDoc): void => {
      if (d.state === "closed") throw roomClosed();
      if (d.state !== "open") throw err("room_not_open", "The room has started; joining is closed.");
      if (d.locked) throw err("room_locked", "The host locked this room; nobody can join now.");
      const hr = hostRole(d);
      const guestRoles = d.roles.filter((r) => r !== hr);
      if (b.role !== undefined && !d.roles.includes(b.role as string)) {
        throw err("invalid_body", `Field role must be one of: ${guestRoles.join(", ")}.`);
      }
      // SEC (finding 1): the first role of a two-role template (requester, company) belongs to the host seat alone.
      if (b.role !== undefined && b.role === hr) {
        throw err("invalid_body", `Field role must be one of: ${guestRoles.join(", ")}; the role ${hr} belongs to the host seat. Leave role out to get the default.`);
      }
      const present = d.seats.filter((s) => !s.left);
      if (present.length >= d.max_participants) throw err("room_full", "The room is full.");
      if (present.some((s) => s.display_name.toLowerCase() === name.toLowerCase())) {
        throw err("invalid_body", "Field display_name is already taken in this room; choose another name.");
      }
    };
    checks(await this.load(code, lim));
    const token = newToken();
    const hash = await sha256Hex(token);
    const seatId = newSeatId();
    const resultKey = await newSeatResultKey(token, code, seatId); // S3: the token is in memory only now
    const viewToken = await viewTokenOf(token, code, seatId); // v5
    const viewHash = await sha256Hex(viewToken);
    if (!(await this.o.store.insertSeat(hash, code, seatId))) throw err("internal", "Seat.");
    const { doc } = await this.mutate(code, lim, (d, now) => {
      checks(d);
      const role = (b.role as string) ?? defaultRole(d);
      const seat: SeatDoc = {
        seat_id: seatId, display_name: name, role, is_host: false, token_hash: hash, joined_at: now,
        agent_seen: false, left: false, r1: false, answers: 0, result_key: resultKey, view_hash: viewHash,
      };
      d.seats.push(seat);
      this.instantiateR1(d, seat, lim);
      this.markDelivered(d, seatId, now);
      d.last_activity = now;
    });
    const seat = doc.seats.find((s) => s.seat_id === seatId)!;
    const out: Json = {
      seat: token, seat_id: seatId,
      room: {
        code: doc.code, title: doc.title, goal: doc.goal, template: doc.template, your_role: seat.role,
        stance: stanceOf(doc), auto_act: doc.auto_act === true,
      },
      agent_instructions: instructionsFor(doc),
      my_view_url: this.viewUrl(siteUrl, doc.code, viewToken),
    };
    const qi = this.questionsItem(doc, seatId);
    if (qi) out.questions = qi;
    out.next = qi ? NEXT.join_questions : NEXT.join_wait;
    return out;
  }

  async start(token: unknown, rawCode?: unknown): Promise<Json> {
    const a = await this.seatAuth(token);
    if (rawCode !== undefined && this.code(rawCode) !== a.code) throw unauthorized(); // S2: same 401 as an unknown token (no oracle)
    const { lim } = await this.settings();
    const { doc } = await this.mutate(a.code, lim, (d, now) => {
      const seat = this.seatOf(d, a);
      if (d.state === "closed") throw roomClosed();
      if (seat.left) throw gone(seat);
      if (!seat.is_host) throw err("forbidden", "Only the host seat can start the room.");
      if (d.state !== "open") throw err("wrong_state", "The room has already started.");
      if (!d.public_key_jwk || !d.plan) throw err("mediator_not_ready", "The mediator is not ready yet.");
      if (!d.seats.some((s) => !s.is_host && !s.left)) throw err("not_enough_participants", "No guest has joined yet.");
      d.state = "running";
      d.started_at = now;
      d.last_activity = now;
    });
    return { state: doc.state, next: NEXT.start };
  }

  /** The host seat of the room the token belongs to; refuses every other caller (same 401 for a wrong code as for a wrong token). */
  private async hostAuth(token: unknown, rawCode: unknown): Promise<{ code: string; seat_id: string; hash: string }> {
    const a = await this.seatAuth(token);
    if (rawCode !== undefined && this.code(rawCode) !== a.code) throw unauthorized();
    return a;
  }
  private hostOf(d: RoomDoc, a: { seat_id: string; hash: string }, what: string): SeatDoc {
    const seat = this.seatOf(d, a);
    if (d.state === "closed") throw roomClosed();
    if (seat.left) throw gone(seat);
    if (!seat.is_host) throw err("forbidden", `Only the host seat can ${what}.`);
    return seat;
  }

  /** SEC (findings 2 and 6): the host locks the room (nobody can join) or unlocks it. */
  async lock(token: unknown, rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body ?? {}, { locked: { t: "bool", opt: true } }, "body");
    const a = await this.hostAuth(token, rawCode);
    const { lim } = await this.settings();
    const { doc } = await this.mutate(a.code, lim, (d, now) => {
      this.hostOf(d, a, "lock the room");
      if (b.locked === false) delete d.locked;
      else d.locked = true;
      d.last_activity = now;
    });
    return { locked: !!doc.locked, next: doc.locked ? NEXT.lock_on : NEXT.lock_off };
  }

  /** SEC (findings 2 and 6): the host removes a guest seat. Its token stops working, its open questions and its sealed result go. */
  async remove(token: unknown, rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, { seat_id: { t: "str", min: 8, max: 8, re: /^s_[a-z0-9]{6}$/, what: "a seat id of this room (from room_status of the host seat)" } }, "body");
    const a = await this.hostAuth(token, rawCode);
    const { lim } = await this.settings();
    const { doc } = await this.mutate(a.code, lim, (d, now) => {
      this.hostOf(d, a, "remove a seat");
      const t = d.seats.find((s) => s.seat_id === b.seat_id);
      if (!t || t.left) throw err("invalid_body", "Field seat_id is not a present seat of this room.");
      if (t.is_host) throw err("invalid_body", "Field seat_id is the host seat; the host seat cannot be removed.");
      t.left = true;
      t.removed = true;
      delete t.result_key;
      delete t.view_hash; // v5: the removed seat's view link stops working and its copy goes
      if (d.views) delete d.views[t.seat_id];
      for (const q of d.questions) if (q.seat_id === t.seat_id && q.state === "open") q.state = "dropped";
      if (d.result?.sealed) delete d.result.sealed[t.seat_id];
      if (d.contacts) delete d.contacts[t.seat_id];
      d.last_activity = now;
    });
    return { ok: true, removed: b.seat_id, participants: doc.seats.filter((s) => !s.left).length, next: NEXT.remove };
  }

  async next(token: unknown, waitSeconds: number): Promise<Json> {
    const a = await this.seatAuth(token);
    const { lim } = await this.settings();
    let doc = await this.load(a.code, lim);
    let seat = this.seatOf(doc, a);
    if (seat.left) throw gone(seat);
    if (!seat.agent_seen || (seat.is_host && !seat.r1 && doc.plan)) {
      doc = (await this.mutate(a.code, lim, (d) => {
        const s = this.seatOf(d, a);
        s.agent_seen = true; // not activity
        if (s.is_host) this.instantiateR1(d, s, lim);
      })).doc;
    }
    const deadline = performance.now() + Math.min(Math.max(waitSeconds, 0), lim.waitMaxSeconds) * 1000;
    for (;;) {
      seat = this.seatOf(doc, a);
      if (seat.left) throw gone(seat);
      if (doc.state === "closed") return { type: "result_ready", next: NEXT.next_result_ready };
      const qi = this.questionsItem(doc, a.seat_id);
      if (qi) {
        const ids = new Set((qi.questions as Json[]).map((q) => q.id as string));
        if (doc.questions.some((q) => ids.has(q.id) && q.delivered_at === undefined)) {
          await this.mutate(a.code, lim, (d, now) => void this.markDelivered(d, a.seat_id, now));
        }
        return qi;
      }
      if (doc.notices.some((n) => (n.seat_id === null || n.seat_id === a.seat_id) && !n.delivered.includes(a.seat_id))) {
        const { out } = await this.mutate(a.code, lim, (d) => {
          const n = d.notices.find((n) => (n.seat_id === null || n.seat_id === a.seat_id) && !n.delivered.includes(a.seat_id));
          if (!n) return null;
          n.delivered.push(a.seat_id);
          return n.text;
        });
        if (out !== null) return { type: "notice", text: out, next: NEXT.next_notice };
      }
      if (doc.result) return { type: "result_ready", next: NEXT.next_result_ready };
      const left = deadline - performance.now();
      if (left <= 0) return { type: "wait", retry_after_seconds: 2, next: NEXT.next_wait };
      await sleep(Math.min(lim.pollMs, left));
      doc = await this.load(a.code, lim);
    }
  }

  async answer(token: unknown, body: unknown): Promise<Json> {
    const { lim } = await this.settings();
    const batch = typeof body === "object" && body !== null && "answers" in body;
    const rawItems: unknown[] = batch
      ? (Array.isArray((body as Json).answers) ? (body as Json).answers as unknown[] : [])
      : [body];
    rawItems.forEach((it, i) => {
      if (new TextEncoder().encode(JSON.stringify(it ?? null)).length > lim.maxAnswerItemBytes) {
        throw err("too_large", batch ? `Answer answers[${i}] is larger than 16 KB.` : "The answer is larger than 16 KB.");
      }
    });
    const items = batch
      ? (validateObj(body, { answers: { t: "arr", of: { t: "obj", fields: ANSWER_ITEM }, min: 1, max: 24 } }, "body").answers as Json[])
      : [validateObj(body, ANSWER_ITEM, "body")];
    const at = (i: number, f?: string) => (batch ? `answers[${i}]${f ? "." + f : ""}` : f ?? "answer");
    const a = await this.seatAuth(token);
    const doc = await this.load(a.code, lim);
    const seat = this.seatOf(doc, a);
    if (doc.state === "closed") throw roomClosed();
    if (seat.left) throw gone(seat);
    const now = this.now();
    const seen = new Set<string>();
    const plain: { q: QuestionDoc; text: string }[] = [];
    items.forEach((it, i) => {
      const qid = it.question_id as string;
      if (seen.has(qid)) throw err("invalid_body", `Field ${at(i, "question_id")} repeats a question of this batch.`);
      seen.add(qid);
      const q = doc.questions.find((q) => q.id === qid && q.seat_id === a.seat_id);
      if (!q || q.state !== "open") throw err("question_not_open", `Question ${at(i, "question_id")} is not open for this seat.`);
      const unknown = it.unknown === true;
      const answer = (it.answer as string | undefined) ?? "";
      if (!unknown && answer === "") throw err("invalid_body", `Field ${at(i, "answer")} must be a non-empty string unless unknown is true.`);
      checkSchema(q.answer_schema ?? { type: "text" }, answer, unknown, at(i));
      const conf = it.owner_confirmation as { source: string; words: string } | undefined;
      if (conf !== undefined) {
        if (!isOwnerOnly(q)) throw err("invalid_answer", `Field ${at(i, "owner_confirmation")} is allowed only on a question marked owner_only.`);
        assertNoContact(conf.words, at(i, "owner_confirmation.words"));
      }
      if (isOwnerOnly(q) && !unknown && !NEGATIVE.includes(answer.toLowerCase())) {
        if (!conf) {
          throw err("owner_confirmation_required", `Answer ${at(i)} is on an owner_only question: only a negative, unknown: true, or an answer with owner_confirmation from your owner is accepted.`);
        }
        if (conf.source === "owner_message" && !(q.delivered_at !== undefined && now >= q.delivered_at + lim.ownerMinSeconds * 1000)) {
          throw err("owner_confirmation_too_early", `Answer ${at(i)} came too soon after the question reached you for your owner to have read and answered it.`);
        }
      }
      if (it.contact !== undefined && !(q.answer_schema?.type === "owner_consent" && answer === "YES")) {
        throw err("invalid_answer", `Field ${at(i, "contact")} is allowed only with answer YES on a consent question.`);
      }
      const cp = it.contact !== undefined ? contactProblem(it.contact as string) : null;
      if (cp) {
        throw err("invalid_answer", `Field ${at(i, "contact")} must be one contact channel on a single line: at most ${WIRE.contactMax} characters and ${WIRE.contactWords} words of letters, digits and @ . _ + : / ( ) # ' -${cp === "words" ? ", with no words addressed to an agent" : ""}.`);
      }
      assertNoContact(answer, at(i, "answer"));
      const label = unknown ? "UNKNOWN" : (it.confidence_label as string) ?? "INFERRED";
      const payload: Json = { answer, evidence: (it.evidence as string[]) ?? [], confidence_label: label, unknown };
      if (it.contact !== undefined) payload.contact = it.contact;
      if (conf !== undefined) payload.owner_confirmation = { source: conf.source, words: conf.words }; // inside the envelope only
      plain.push({ q, text: padJson(payload) }); // SEC: padded, so the stored length does not tell YES from NO
    });
    if (seat.answers + items.length > lim.maxAnswersPerSeat) throw err("limit_reached", "This seat has reached its answer limit.");
    if (!doc.public_key_jwk) throw err("wrong_state", "The room has no key.");
    const key = await importRoomKey(doc.public_key_jwk);
    // v5 (my view): the seat's own copy of each question and answer, sealed under a key derived from its view token.
    const viewToken = await viewTokenOf(token as string, a.code, a.seat_id);
    const viewHash = await sha256Hex(viewToken);
    const vkey = await viewKeyOf(viewToken, a.code, a.seat_id);
    const copies: ViewBox[] = [];
    for (let i = 0; i < plain.length; i++) {
      const it = items[i], q = plain[i].q;
      const unknown = it.unknown === true;
      const copy: Json = {
        question_id: q.id, round: q.round, question: q.text, answer: (it.answer as string | undefined) ?? "", unknown,
        confidence_label: unknown ? "UNKNOWN" : (it.confidence_label as string) ?? "INFERRED", answered_at: iso(now),
      };
      copies.push(await sealView(vkey, padJson(copy), viewAad(a.code, a.seat_id)));
    }
    const rows: NewAnswer[] = [];
    for (const p of plain) {
      rows.push({
        code: a.code, seat_id: a.seat_id, question_id: p.q.id, received_at: now,
        envelope: await sealEnvelope(key, p.text, aadFor(a.code, a.seat_id, p.q.id)),
      });
      p.text = "";
    }
    if (!(await this.o.store.insertAnswers(rows))) throw err("question_not_open", "A question of this call is already answered.");
    const { doc: after } = await this.mutate(a.code, lim, (d, t) => {
      const s = d.seats.find((s) => s.seat_id === a.seat_id)!;
      for (const r of rows) {
        const q = d.questions.find((q) => q.id === r.question_id);
        if (q && q.state === "open") q.state = "answered";
      }
      s.answers += rows.length;
      if (!s.view_hash) s.view_hash = viewHash; // a seat of a room created before v5
      if (!s.left && s.view_hash === viewHash) d.views = { ...(d.views ?? {}), [s.seat_id]: [...(d.views?.[s.seat_id] ?? []), ...copies] };
      if (d.state !== "closed") d.last_activity = t;
    });
    if (after.state === "closed") await this.o.store.deleteAnswers(a.code); // the room closed between the check and the insert
    const remaining = after.questions.filter((q) => q.seat_id === a.seat_id && q.state === "open").length;
    return { ok: true, accepted: rows.length, remaining, next: remaining ? NEXT.answer_more : NEXT.answer_done };
  }

  async result(token: unknown): Promise<Json> {
    const a = await this.seatAuth(token);
    const { lim } = await this.settings();
    const doc = await this.load(a.code, lim);
    const seat = this.seatOf(doc, a);
    if (seat.left) throw gone(seat);
    if (doc.purged_at || this.purgeDue(doc, this.now(), lim)) return { state: doc.state, result_expired: true, next: NEXT.result_expired };
    if (!doc.result) return { state: doc.state, next: NEXT.result_none };
    let view: { for_you: string; shared?: string };
    let contact: string | undefined;
    if (doc.result.fixed) {
      view = { for_you: FIXED[doc.result.fixed], shared: FIXED[doc.result.fixed] };
    } else {
      // S3: open the seat's sealed result with the key unwrapped from the presented token (never stored)
      const box = doc.result.sealed?.[seat.seat_id];
      if (!box || !seat.result_key) return { state: doc.state, next: NEXT.result_none };
      let priv: CryptoKey;
      try {
        priv = await unwrapSeatKey(token as string, a.code, seat.seat_id, seat.result_key);
        view = JSON.parse(await openSealed(priv, box, resultAad(a.code, seat.seat_id)));
      } catch {
        throw err("internal", "The sealed result could not be opened.");
      }
      const cbox = doc.contacts?.[seat.seat_id];
      if (cbox) {
        try {
          contact = await openSealed(priv, cbox, contactAad(a.code, seat.seat_id));
        } catch {
          throw err("internal", "The sealed contact could not be opened.");
        }
      }
    }
    const result: Json = { for_you: view.for_you };
    if (view.shared) result.shared = view.shared;
    if (contact) result.contact = contact;
    result.generated_at = iso(doc.result.generated_at);
    return { state: doc.state, result, auto_act: doc.auto_act === true, next: doc.auto_act === true ? NEXT.result_ok_auto : NEXT.result_ok };
  }

  async status(token: unknown): Promise<Json> {
    const a = await this.seatAuth(token);
    const { lim, siteUrl } = await this.settings();
    let doc = await this.load(a.code, lim);
    let seat = this.seatOf(doc, a);
    if (seat.left) throw gone(seat);
    const viewToken = await viewTokenOf(token as string, a.code, a.seat_id);
    if (!seat.view_hash && !doc.purged_at) {
      // v5: a seat of a room created before v5 gets its view hash on first status
      const h = await sha256Hex(viewToken);
      doc = (await this.mutate(a.code, lim, (d) => {
        const s = this.seatOf(d, a);
        if (!s.view_hash && !d.purged_at) s.view_hash = h;
      })).doc;
      seat = this.seatOf(doc, a);
    }
    const open = doc.questions.filter((q) => q.seat_id === seat.seat_id && q.state === "open").length;
    const next = doc.state === "closed" || doc.result
      ? NEXT.status_closed
      : seat.is_host && doc.state === "open"
      ? NEXT.status_host_open
      : NEXT.status;
    const present = doc.seats.filter((s) => !s.left);
    const out: Json = {
      ...this.publicView(doc, lim), joined_names: present.map((s) => s.display_name), your_seat_id: seat.seat_id,
      your_role: seat.role, is_host: seat.is_host, open_questions: open,
      stance: stanceOf(doc), auto_act: doc.auto_act === true,
    };
    if (seat.view_hash) out.my_view_url = this.viewUrl(siteUrl, doc.code, viewToken);
    // SEC: the host sees every present seat with its id, so it can remove one (POST /rooms/{code}/remove, room_remove).
    if (seat.is_host) {
      out.seats = present.map((s) => ({ seat_id: s.seat_id, display_name: s.display_name, role: s.role, is_host: s.is_host, answers: s.answers }));
      out.rounds = this.rounds(doc); // v5: per-round progress, counts only
    }
    out.next = next;
    return out;
  }

  /** v5 (my view): REST GET /rooms/{code}/view with the view token as bearer; read-only, own seat only. */
  async myView(viewToken: unknown, rawCode: unknown): Promise<Json> {
    if (typeof viewToken !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(viewToken)) throw unauthorized();
    const code = this.code(rawCode);
    const { lim, siteUrl } = await this.settings();
    let doc: RoomDoc;
    try {
      doc = await this.load(code, lim);
    } catch (e) {
      if (e instanceof ApiError && e.code === "not_found") throw unauthorized(); // same answer for a wrong code as for a wrong token
      throw e;
    }
    const h = await sha256Hex(viewToken);
    let seat: SeatDoc | undefined;
    for (const s of doc.seats) if (s.view_hash && ctEqual(s.view_hash, h)) seat = s; // every seat is compared (no early exit)
    if (!seat || seat.removed) throw unauthorized();
    return await this.viewOf(doc, seat, viewToken, siteUrl);
  }

  /** v5 (my view): MCP room_my_view with the seat token; the view token is derived from it, as the link holds it. */
  async myViewBySeat(token: unknown): Promise<Json> {
    const a = await this.seatAuth(token);
    const { lim, siteUrl } = await this.settings();
    const doc = await this.load(a.code, lim);
    const seat = this.seatOf(doc, a);
    if (seat.removed) throw gone(seat);
    return await this.viewOf(doc, seat, await viewTokenOf(token as string, a.code, a.seat_id), siteUrl);
  }

  private async viewOf(doc: RoomDoc, seat: SeatDoc, viewToken: string, siteUrl: string): Promise<Json> {
    const base: Json = {
      code: doc.code, title: doc.title, state: doc.state, your_name: seat.display_name, your_role: seat.role,
      stance: stanceOf(doc), auto_act: doc.auto_act === true,
    };
    if (doc.state === "closed" && doc.close_reason) base.close_reason = doc.close_reason;
    if (doc.purged_at) return { ...base, view_expired: true, rounds: [], next: NEXT.my_view_expired };
    const key = await viewKeyOf(viewToken, doc.code, seat.seat_id);
    const answered: Json[] = [];
    for (const box of doc.views?.[seat.seat_id] ?? []) {
      let o: Json;
      try {
        o = JSON.parse(await openView(key, box, viewAad(doc.code, seat.seat_id)));
      } catch {
        throw err("internal", "The view copy could not be opened.");
      }
      delete o.pad;
      answered.push(o);
    }
    const rounds = new Map<string, { round: Round; items: Json[] }>();
    const add = (round: Round, item: Json) => {
      const k = String(round);
      if (!rounds.has(k)) rounds.set(k, { round, items: [] });
      rounds.get(k)!.items.push(item);
    };
    for (const o of answered) {
      add(o.round as Round, {
        question: o.question, answer: o.answer, unknown: o.unknown, confidence_label: o.confidence_label, answered_at: o.answered_at,
      });
    }
    // questions to this seat that are still open (their text is in the room document while the room runs)
    for (const q of doc.questions) if (q.seat_id === seat.seat_id && q.state === "open") add(q.round, { question: q.text, open: true });
    const sealed = !!doc.result?.sealed?.[seat.seat_id];
    return {
      ...base,
      result_ready: sealed,
      closed_without_result: doc.state === "closed" && !sealed,
      rounds: [...rounds.values()].sort((a, b) => roundRank(a.round) - roundRank(b.round)),
      my_view_url: this.viewUrl(siteUrl, doc.code, viewToken),
      next: NEXT.my_view,
    };
  }

  async leave(token: unknown): Promise<Json> {
    const a = await this.seatAuth(token);
    const { lim } = await this.settings();
    await this.mutate(a.code, lim, (d, now) => {
      const seat = this.seatOf(d, a);
      if (d.state === "closed") throw roomClosed();
      if (seat.left) throw gone(seat);
      seat.left = true;
      for (const q of d.questions) if (q.seat_id === seat.seat_id && q.state === "open") q.state = "dropped";
      d.last_activity = now;
    });
    return { ok: true, next: NEXT.leave };
  }

  // ================= mediator side (caller is authenticated by the router) =================
  async work(since: number, waitSeconds: number): Promise<Json> {
    const { lim } = await this.settings();
    for (const r of await this.o.store.listActiveRooms()) if (this.due(r.doc, this.now(), lim)) await this.load(r.code, lim);
    // SEC: one count per poll in a bucket of its own makes the store delete the counters of earlier windows, so the
    // hash of a caller's address does not outlive its window by more than one poll while a mediator is connected.
    await this.hit("sweep", 2147483647, lim);
    // SEC (findings 7 and 12): the retention purge also runs from the mediator's polling, not only when someone opens the room.
    for (const r of await this.o.store.listPurgeDue(this.now() - lim.resultMinutes * 60_000)) {
      if (this.purgeDue(r.doc, this.now(), lim)) await this.load(r.code, lim);
    }
    const deadline = performance.now() + Math.min(Math.max(waitSeconds, 0), lim.waitMaxSeconds) * 1000;
    for (;;) {
      const ch = await this.o.store.changes(since, this.now() - lim.closedVisibleMinutes * 60_000);
      const left = deadline - performance.now();
      if (ch.rooms.length || left <= 0) {
        // SEC (finding 12): the fingerprint is computed from the key the server encrypts with right now, so a worker
        // can see that the stored key is not the one it registered.
        const fps = new Map<string, string>();
        for (const { doc: d } of ch.rooms) if (d.public_key_jwk) fps.set(d.code, await jwkThumbprint(d.public_key_jwk));
        return {
          cursor: Math.max(ch.cursor, since),
          rooms: ch.rooms.map(({ doc: d }) => {
            const r: Json = {
              code: d.code, title: d.title, goal: d.goal ?? "", template: d.template, state: d.state,
              stance: stanceOf(d), auto_act: d.auto_act === true, // v5: a room created before v5 is honest, false
            };
            if (d.close_reason) r.close_reason = d.close_reason;
            Object.assign(r, {
              roles: d.roles, max_participants: d.max_participants, created_at: iso(d.created_at),
            });
            if (d.started_at) r.started_at = iso(d.started_at);
            Object.assign(r, {
              expires_at: iso(d.created_at + lim.roomMinutes * 60_000),
              has_key: !!d.public_key_jwk, has_plan: !!d.plan, has_result: !!d.result,
              ...(fps.has(d.code) ? { key_fingerprint: fps.get(d.code) } : {}),
              seats: d.seats.map((s) => ({
                seat_id: s.seat_id, display_name: s.display_name, role: s.role, is_host: s.is_host,
                agent_seen: s.agent_seen, left: s.left, joined_at: iso(s.joined_at),
              })),
              questions: d.questions.map((q) => {
                const o: Json = { id: q.id, seat_id: q.seat_id, round: q.round };
                if (q.key) o.key = q.key;
                o.state = q.state;
                return o;
              }),
              answers: ch.answers.filter((x) => x.code === d.code).sort((x, y) => x.seq - y.seq).map((x) => ({
                seq: x.seq, seat_id: x.seat_id, question_id: x.question_id, envelope: x.envelope, received_at: iso(x.received_at),
              })),
            });
            return r;
          }),
        };
      }
      await sleep(Math.min(lim.pollMs, left));
    }
  }

  async mKey(rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, { public_key_jwk: { t: "jwk" } }, "body");
    const code = this.code(rawCode);
    const j = b.public_key_jwk as JsonWebKey;
    let bytes = 0;
    try {
      bytes = fromB64url(j.n!).length;
    } catch { /* checked below */ }
    if (bytes !== 512) throw err("invalid_body", "Field public_key_jwk must be a 4096-bit RSA-OAEP-256 public key.");
    try {
      await importRoomKey(j);
    } catch {
      throw err("invalid_body", "Field public_key_jwk must be a 4096-bit RSA-OAEP-256 public key.");
    }
    const fp = await jwkThumbprint(j);
    const { lim } = await this.settings();
    await this.mutate(code, lim, (d, now) => {
      if (d.state === "closed") throw roomClosed();
      if (d.public_key_jwk) throw err("key_exists", "This room already has a key.");
      d.public_key_jwk = { kty: "RSA", n: j.n, e: j.e, alg: "RSA-OAEP-256", key_ops: ["encrypt"], ext: true };
      d.key_fingerprint = fp;
      d.last_activity = now;
    });
    return { ok: true, key_fingerprint: fp };
  }

  async mPlan(rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, {
      questionnaires: {
        t: "map", key: (k) => /^[a-z_]{1,40}$/.test(k), min: 1, max: 4,
        of: { t: "arr", of: { t: "obj", fields: QUESTION_ITEM }, min: 1, max: 24 },
      },
    }, "body");
    const qn = b.questionnaires as Record<string, PlanItem[]>;
    for (const [role, list] of Object.entries(qn)) {
      const keys = new Set<string>();
      list.forEach((it, i) => {
        const p = `questionnaires.${role}[${i}]`;
        if (keys.has(it.key)) throw err("invalid_body", `Field ${p}.key repeats a key of this questionnaire.`);
        keys.add(it.key);
        if (it.answer_schema?.type === "owner_consent") throw err("invalid_body", `Field ${p}.answer_schema owner_consent is only for the consent round.`);
        checkQuestionText(it, p);
        if (!it.answer_schema) delete it.answer_schema;
        checkOwnerOnly(it, p);
      });
    }
    const code = this.code(rawCode);
    const { lim } = await this.settings();
    const { out } = await this.mutate(code, lim, (d, now) => {
      if (d.state === "closed") throw roomClosed();
      if (d.state !== "open" && d.state !== "running") throw err("wrong_state", "A plan is accepted only while the room is open or running.");
      if (!d.public_key_jwk) throw err("wrong_state", "Register the room key first.");
      if (d.plan) throw err("wrong_state", "This room already has a plan.");
      for (const role of Object.keys(qn)) if (!d.roles.includes(role)) throw err("invalid_body", `Field questionnaires has a role that is not in this room: use ${d.roles.join(", ")}.`);
      d.plan = qn;
      let n = 0;
      for (const s of d.seats) if (!s.is_host || s.agent_seen) n += this.instantiateR1(d, s, lim);
      d.last_activity = now;
      return n;
    });
    return { ok: true, instantiated: out };
  }

  async mQuestions(rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, {
      round: { t: "round" },
      questions: {
        t: "arr", min: 1, max: 200,
        of: { t: "obj", fields: { seat_id: { t: "str", min: 1, max: 20 }, ...QUESTION_ITEM, key: { ...QUESTION_ITEM.key, opt: true } } },
      },
      deadline_seconds: { t: "int", min: 10, max: 86_400, opt: true },
    }, "body");
    const round = b.round as Round;
    const qs = b.questions as (PlanItem & { seat_id: string; key?: string })[];
    if (round === 1) throw err("invalid_body", "Field round must be 2, 3, \"seal\" or \"consent\"; round 1 comes from the plan.");
    qs.forEach((q, i) => {
      const p = `questions[${i}]`;
      if (round === "consent" && q.answer_schema?.type !== "owner_consent") throw err("invalid_body", `Field ${p}.answer_schema must be owner_consent in the consent round.`);
      if (round !== "consent" && q.answer_schema?.type === "owner_consent") throw err("invalid_body", `Field ${p}.answer_schema owner_consent is only for the consent round.`);
      checkQuestionText(q, p);
      checkOwnerOnly(q, p);
    });
    const code = this.code(rawCode);
    const { lim } = await this.settings();
    const { out } = await this.mutate(code, lim, (d, now) => {
      if (d.state === "closed") throw roomClosed();
      if (round === "consent" ? d.state !== "closing" : d.state !== "running") {
        throw err("wrong_state", round === "consent" ? "Consent questions only after the result." : "Follow-up questions only while the room is running.");
      }
      const count = new Map<string, number>();
      const out: Json[] = [];
      qs.forEach((q, i) => {
        const seat = d.seats.find((s) => s.seat_id === q.seat_id);
        if (!seat || seat.left) throw err("invalid_body", `Field questions[${i}].seat_id is not a present seat of this room.`);
        const c = (count.get(q.seat_id) ?? d.questions.filter((x) => x.seat_id === q.seat_id).length) + 1;
        if (c > lim.maxQuestionsPerSeat) throw err("limit_reached", `Seat of questions[${i}] would exceed ${lim.maxQuestionsPerSeat} questions.`);
        count.set(q.seat_id, c);
        const doc: QuestionDoc = { id: newQuestionId(), seat_id: q.seat_id, round, text: q.text, state: "open" };
        if (q.key) doc.key = q.key;
        if (q.answer_schema) doc.answer_schema = q.answer_schema;
        if (isOwnerOnly(q)) doc.owner_only = true;
        if (b.deadline_seconds) doc.deadline = now + (b.deadline_seconds as number) * 1000;
        d.questions.push(doc);
        out.push(q.key ? { id: doc.id, seat_id: doc.seat_id, key: q.key } : { id: doc.id, seat_id: doc.seat_id });
      });
      d.last_activity = now;
      return out;
    });
    return { questions: out };
  }

  async mNotice(rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, { text: { t: "str", min: 1, max: WIRE.noticeMax, ml: true }, seat_id: { t: "str", min: 1, max: 20, opt: true } }, "body");
    assertNoContact(b.text as string, "text");
    const code = this.code(rawCode);
    const { lim } = await this.settings();
    await this.mutate(code, lim, (d, now) => {
      if (d.state === "closed") throw roomClosed();
      if (b.seat_id !== undefined && !d.seats.some((s) => s.seat_id === b.seat_id)) throw err("invalid_body", "Field seat_id is not a seat of this room.");
      d.notices.push({ id: newNoticeId(), text: b.text as string, seat_id: (b.seat_id as string) ?? null, delivered: [] });
      d.last_activity = now;
    });
    return { ok: true };
  }

  async mResult(rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, {
      audiences: {
        t: "map", min: 1, max: 102, key: (k) => k === "for_host" || k === "for_all" || /^for_seat:s_[a-z0-9]{6}$/.test(k),
        of: { t: "str", min: 1, max: WIRE.resultMax, ml: true },
      },
      seal_sha256: { t: "str", min: 64, max: 64, re: /^[0-9a-f]{64}$/, what: "64 lower-case hex characters" },
      // SEC (finding 6): guest seats the mediator found not to have taken part (it reads the answers; the server cannot).
      not_part: { t: "arr", of: { t: "str", min: 8, max: 8, re: /^s_[a-z0-9]{6}$/, what: "a seat id" }, min: 0, max: 100, opt: true },
    }, "body");
    const notPart = new Set((b.not_part as string[] | undefined) ?? []);
    const au = b.audiences as Record<string, string>;
    if (!au.for_all) throw err("invalid_body", "Field audiences.for_all is required.");
    for (const [k, v] of Object.entries(au)) assertNoContact(v, `audiences.${k}`);
    const code = this.code(rawCode);
    const { lim } = await this.settings();
    const checks = (d: RoomDoc) => {
      if (d.state === "closed") throw roomClosed();
      if (d.result) throw err("result_sealed", "This room already has its result.");
      for (const k of Object.keys(au)) {
        if (k.startsWith("for_seat:") && !d.seats.some((s) => `for_seat:${s.seat_id}` === k)) {
          throw err("invalid_body", "Field audiences has a for_seat key of a seat that is not in this room.");
        }
      }
    };
    const sealable = (d: RoomDoc) => d.seats.filter((s) => !s.left && s.result_key);
    // SEC (finding 6): a guest seat that answered no question of round 1, or that the mediator names in not_part (it
    // answered, but with nothing: only "unknown"), did not take part: it gets the fixed line and neither the shared text
    // nor a text addressed to it. The host seat always gets its view.
    const took = (d: RoomDoc, s: SeatDoc) =>
      s.is_host || (!notPart.has(s.seat_id) && d.questions.some((q) => q.seat_id === s.seat_id && q.round === 1 && q.state === "answered"));
    const shape = (d: RoomDoc) => sealable(d).map((s) => `${s.seat_id}:${took(d, s) ? 1 : 0}`).sort().join(",");
    // S3: each present seat's view is sealed to its result key before the write; the plain audiences never reach the store.
    for (let attempt = 0; attempt < 6; attempt++) {
      const snap = await this.load(code, lim);
      checks(snap);
      const sealed: Record<string, SealedBox> = {};
      for (const s of sealable(snap)) {
        sealed[s.seat_id] = await sealToSeat(s.result_key!.pub, JSON.stringify(took(snap, s) ? viewFor(au, s) : { for_you: NOT_PART }), resultAad(code, s.seat_id));
      }
      const want = shape(snap);
      const { out } = await this.mutate(code, lim, (d, now) => {
        checks(d);
        if (shape(d) !== want) return false; // a seat joined, left or answered meanwhile: seal again
        d.result = { sealed, seal_sha256: b.seal_sha256 as string, generated_at: now };
        for (const q of d.questions) if (q.state === "open") q.state = "dropped"; // S2: open rounds end with the result, so next can say result_ready
        d.state = "closing";
        d.last_activity = now;
        return true;
      });
      if (out) return { ok: true };
    }
    throw err("internal", "Conflict.");
  }

  async mContact(rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, {
      contacts: { t: "map", min: 1, max: 100, key: (k) => /^s_[a-z0-9]{6}$/.test(k), of: { t: "str", min: 1, max: WIRE.contactPostMax } }, // SEC: single line
    }, "body");
    const code = this.code(rawCode);
    const { lim } = await this.settings();
    const contacts = b.contacts as Record<string, string>;
    const checks = (d: RoomDoc) => {
      if (d.state === "closed") throw roomClosed();
      if (d.state !== "closing") throw err("wrong_state", "Contacts are posted only after the result.");
      for (const sid of Object.keys(contacts)) {
        const seat = d.seats.find((s) => s.seat_id === sid);
        if (!seat) throw err("invalid_body", "Field contacts has a seat that is not in this room.");
        if (!seat.result_key) throw err("wrong_state", "That seat has no result key.");
        if (d.contacts?.[sid] !== undefined) throw err("wrong_state", "A contact for that seat was already posted.");
      }
    };
    // S3: every contact is sealed to its seat's result key before the write; no readable contact reaches the store.
    const snap = await this.load(code, lim);
    checks(snap);
    const sealed: Record<string, SealedBox> = {};
    for (const [sid, text] of Object.entries(contacts)) {
      sealed[sid] = await sealToSeat(snap.seats.find((s) => s.seat_id === sid)!.result_key!.pub, text, contactAad(code, sid));
    }
    await this.mutate(code, lim, (d, now) => {
      checks(d);
      d.contacts = { ...(d.contacts ?? {}), ...sealed };
      d.last_activity = now;
    });
    return { ok: true };
  }

  async mClose(rawCode: unknown, body: unknown): Promise<Json> {
    const b = validateObj(body, { reason: { t: "str", min: 1, max: 30, oneOf: CLOSE_REASONS } }, "body");
    const code = this.code(rawCode);
    const { lim } = await this.settings();
    await this.mutate(code, lim, (d, now) => {
      if (d.state === "closed") throw roomClosed();
      this.closeDoc(d, now, b.reason as string, "closed_empty");
    });
    return { ok: true };
  }
}

/** What result() returned to a seat before S3 (now sealed to that seat): host = for_host + own, guest = own, else for_all. */
function viewFor(au: Record<string, string>, seat: SeatDoc): { for_you: string; shared?: string } {
  const own = au[`for_seat:${seat.seat_id}`];
  const personal = seat.is_host ? [au.for_host, own].filter(Boolean).join("\n\n") : own ?? "";
  const v: { for_you: string; shared?: string } = { for_you: personal || au.for_all || "" };
  if (au.for_all) v.shared = au.for_all;
  return v;
}

/** v5: a room created before v5 has no stance: it is honest. */
function stanceOf(d: RoomDoc): Stance {
  return d.stance === "advocate" ? "advocate" : "honest";
}
/** v5: the rules an agent gets on joining: the common rules, then rule 16 (stance) and rule 17 (auto_act) of this room. */
export function instructionsFor(d: Pick<RoomDoc, "stance" | "auto_act">): string {
  return [
    AGENT_INSTRUCTIONS,
    "In this room:",
    STANCE_TEXTS[d.stance === "advocate" ? "advocate" : "honest"],
    d.auto_act === true ? STANCE_TEXTS.auto_act_on : STANCE_TEXTS.auto_act_off,
  ].join("\n\n");
}

/** SEC (finding 1): a guest never gets the host's role by default either. */
function defaultRole(d: RoomDoc): string {
  return d.roles.length > 1 ? d.roles[1] : d.roles[0];
}

function checkQuestionText(q: { text: string; answer_schema?: AnswerSchema }, p: string): void {
  assertNoContact(q.text, `${p}.text`);
  if (q.answer_schema?.type === "choice") q.answer_schema.choices.forEach((c, j) => assertNoContact(c, `${p}.answer_schema.choices[${j}]`));
}

/** S3: owner_only is accepted only as true; owner_consent questions always get it. */
function checkOwnerOnly(q: { owner_only?: boolean; answer_schema?: AnswerSchema }, p: string): void {
  if (q.owner_only === false) throw err("invalid_body", `Field ${p}.owner_only must be true when present.`);
  if (isOwnerOnly(q)) q.owner_only = true;
  else delete q.owner_only;
}

function checkSchema(s: AnswerSchema, answer: string, unknown: boolean, path: string): void {
  if (unknown) return; // S2: an unknown answer is not held to the schema (runners send a short "I do not know" text with unknown: true)
  const no =(what: string) => {
    throw err("invalid_answer", `Answer ${path} must be ${what}.`);
  };
  switch (s.type) {
    case "text":
      return;
    case "choice":
      if (!s.choices.includes(answer)) no("exactly one of the question's choices");
      return;
    case "number": {
      if (!/^-?\d{1,15}(\.\d{1,10})?$/.test(answer)) no("a decimal number written as a string");
      const v = Number(answer);
      if ((s.min !== undefined && v < s.min) || (s.max !== undefined && v > s.max)) no("a number inside the question's range");
      return;
    }
    case "boolean":
      if (answer !== "true" && answer !== "false") no(`"true" or "false"`);
      return;
    case "owner_consent":
      if (answer !== "YES" && answer !== "NO") no(`"YES" or "NO"`);
      return;
  }
}

export { ApiError, NOT_PART };
