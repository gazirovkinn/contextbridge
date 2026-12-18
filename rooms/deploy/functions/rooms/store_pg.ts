// Postgres Store for the Supabase Edge Function: a thin layer over PostgREST with plain fetch.
// Tables and functions: deploy/migration.sql. Every write that takes a number from the global sequence
// goes through an RPC function holding one advisory lock, so numbers commit in order (see the migration).
// Errors: a failure becomes StoreError whose message holds the operation, the HTTP status and at most a
// Postgres/PostgREST error code. Never SQL, row content, URLs with values, or the key. Nothing is logged.
import type { AnswerRow, NewAnswer, RoomDoc, RoomRow, Store } from "./core.ts";

export type FetchFn = (input: string, init: RequestInit) => Promise<Response>;
export interface PgStoreOptions {
  url: string; // SUPABASE_URL, e.g. https://<ref>.supabase.co
  key: string; // SUPABASE_SERVICE_ROLE_KEY (legacy JWT) or a secret key (sb_secret_...)
  fetch?: FetchFn;
  timeoutMs?: number;
  /** getConfig is read on every request; cache it this long (default 5 s; 0 = no cache). */
  configCacheMs?: number;
}

export class StoreError extends Error {
  constructor(op: string, status: number | "unreachable" | "bad_response", code?: string) {
    super(`store ${op} failed (${status}${code ? " " + code : ""})`);
    this.name = "StoreError";
  }
}

const SAFE_CODE = /^(?:[0-9A-Z]{5}|PGRST\d{3})$/;
const q = (v: string) => encodeURIComponent(v);

export class PgStore implements Store {
  private base: string;
  private headers: Record<string, string>;
  private f: FetchFn;
  private timeoutMs: number;
  private configCacheMs: number;
  private configCache: { at: number; value: Record<string, string> } | null = null;

  constructor(o: PgStoreOptions) {
    if (!o.url || !o.key) throw new StoreError("init", "bad_response", "CONFIG");
    this.base = o.url.replace(/\/+$/, "") + "/rest/v1";
    // A legacy service-role JWT goes in both headers; a new secret key (sb_secret_...) only as apikey.
    this.headers = o.key.startsWith("sb_")
      ? { apikey: o.key }
      : { apikey: o.key, authorization: `Bearer ${o.key}` };
    this.f = o.fetch ?? ((i, init) => fetch(i, init));
    this.timeoutMs = o.timeoutMs ?? 10_000;
    this.configCacheMs = o.configCacheMs ?? 5_000;
  }

  /** From the Edge runtime environment. */
  static fromEnv(): PgStore {
    return new PgStore({
      url: Deno.env.get("SUPABASE_URL") ?? "",
      key: Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "",
    });
  }

  private async call(op: string, method: string, path: string, body?: unknown, prefer?: string): Promise<{ status: number; data: unknown }> {
    const headers: Record<string, string> = { ...this.headers, accept: "application/json" };
    if (body !== undefined) headers["content-type"] = "application/json";
    if (prefer) headers.prefer = prefer;
    let res: Response;
    try {
      res = await this.f(this.base + path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: AbortSignal.timeout(this.timeoutMs),
      });
    } catch {
      throw new StoreError(op, "unreachable");
    }
    const text = await res.text().catch(() => "");
    let data: unknown = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        if (res.ok) throw new StoreError(op, "bad_response");
      }
    }
    if (!res.ok) {
      const code = typeof (data as { code?: unknown })?.code === "string" ? (data as { code: string }).code : "";
      return { status: res.status, data: { code: SAFE_CODE.test(code) ? code : "" } };
    }
    return { status: res.status, data };
  }

  private fail(op: string, r: { status: number; data: unknown }): never {
    throw new StoreError(op, r.status, (r.data as { code?: string })?.code || undefined);
  }

  private static row(op: string, v: unknown): RoomRow {
    const r = v as RoomRow;
    if (!r || typeof r.code !== "string" || typeof r.version !== "number" || typeof r.seq !== "number" || typeof r.doc !== "object") {
      throw new StoreError(op, "bad_response");
    }
    return { code: r.code, version: r.version, seq: r.seq, doc: r.doc };
  }
  private static answer(op: string, v: unknown): AnswerRow {
    const a = v as AnswerRow;
    if (!a || typeof a.seq !== "number" || typeof a.code !== "string" || typeof a.question_id !== "string") {
      throw new StoreError(op, "bad_response");
    }
    return { seq: a.seq, code: a.code, seat_id: a.seat_id, question_id: a.question_id, envelope: a.envelope, received_at: a.received_at };
  }

  async getRoom(code: string): Promise<RoomRow | null> {
    const r = await this.call("getRoom", "GET", `/cbr_rooms?code=eq.${q(code)}&select=code,version,seq,doc&limit=1`);
    if (r.status !== 200) this.fail("getRoom", r);
    if (!Array.isArray(r.data)) throw new StoreError("getRoom", "bad_response");
    return r.data.length ? PgStore.row("getRoom", r.data[0]) : null;
  }

  async createRoom(doc: RoomDoc): Promise<RoomRow | null> {
    const r = await this.call("createRoom", "POST", "/rpc/cbr_create_room", { p_doc: doc });
    if (r.status !== 200) this.fail("createRoom", r);
    return r.data === null ? null : PgStore.row("createRoom", r.data);
  }

  async updateRoom(code: string, version: number, doc: RoomDoc): Promise<RoomRow | null> {
    const r = await this.call("updateRoom", "POST", "/rpc/cbr_update_room", { p_code: code, p_version: version, p_doc: doc });
    if (r.status !== 200) this.fail("updateRoom", r);
    return r.data === null ? null : PgStore.row("updateRoom", r.data);
  }

  async listActiveRooms(): Promise<RoomRow[]> {
    const r = await this.call("listActiveRooms", "GET", "/cbr_rooms?state=neq.closed&select=code,version,seq,doc&order=seq.asc");
    if (r.status !== 200) this.fail("listActiveRooms", r);
    if (!Array.isArray(r.data)) throw new StoreError("listActiveRooms", "bad_response");
    return r.data.map((x) => PgStore.row("listActiveRooms", x));
  }

  async changes(since: number, closedAfter: number): Promise<{ rooms: RoomRow[]; answers: AnswerRow[]; cursor: number }> {
    const r = await this.call("changes", "POST", "/rpc/cbr_changes", { p_since: since, p_closed_after: Math.floor(closedAfter) });
    if (r.status !== 200) this.fail("changes", r);
    const d = r.data as { rooms?: unknown; answers?: unknown; cursor?: unknown };
    if (!d || !Array.isArray(d.rooms) || !Array.isArray(d.answers) || typeof d.cursor !== "number") {
      throw new StoreError("changes", "bad_response");
    }
    return {
      rooms: d.rooms.map((x) => PgStore.row("changes", x)),
      answers: d.answers.map((x) => PgStore.answer("changes", x)),
      cursor: d.cursor,
    };
  }

  async insertSeat(tokenHash: string, code: string, seatId: string): Promise<boolean> {
    const r = await this.call("insertSeat", "POST", "/cbr_seats", { token_hash: tokenHash, code, seat_id: seatId }, "return=minimal");
    if (r.status === 201 || r.status === 204) return true;
    if (r.status === 409 && (r.data as { code?: string })?.code === "23505") return false;
    this.fail("insertSeat", r);
  }

  async findSeat(tokenHash: string): Promise<{ code: string; seat_id: string } | null> {
    const r = await this.call("findSeat", "GET", `/cbr_seats?token_hash=eq.${q(tokenHash)}&select=code,seat_id&limit=1`);
    if (r.status !== 200) this.fail("findSeat", r);
    if (!Array.isArray(r.data)) throw new StoreError("findSeat", "bad_response");
    const s = r.data[0] as { code?: unknown; seat_id?: unknown } | undefined;
    if (!s) return null;
    if (typeof s.code !== "string" || typeof s.seat_id !== "string") throw new StoreError("findSeat", "bad_response");
    return { code: s.code, seat_id: s.seat_id };
  }

  async insertAnswers(rows: NewAnswer[]): Promise<AnswerRow[] | null> {
    if (rows.length === 0) return [];
    const r = await this.call("insertAnswers", "POST", "/rpc/cbr_insert_answers", { p_rows: rows });
    if (r.status !== 200) this.fail("insertAnswers", r);
    if (r.data === null) return null;
    if (!Array.isArray(r.data) || r.data.length !== rows.length) throw new StoreError("insertAnswers", "bad_response");
    return r.data.map((x) => PgStore.answer("insertAnswers", x));
  }

  // ---------- SEC: functions and table of deploy/migration_v2.sql ----------
  async deleteAnswers(code: string): Promise<void> {
    const r = await this.call("deleteAnswers", "DELETE", `/cbr_answers?code=eq.${q(code)}`, undefined, "return=minimal");
    if (r.status !== 200 && r.status !== 204) this.fail("deleteAnswers", r);
  }

  async listPurgeDue(closedBefore: number): Promise<RoomRow[]> {
    const r = await this.call(
      "listPurgeDue",
      "GET",
      `/cbr_rooms?state=eq.closed&closed_at=lt.${Math.floor(closedBefore)}&doc->>purged_at=is.null&select=code,version,seq,doc&order=seq.asc&limit=50`,
    );
    if (r.status !== 200) this.fail("listPurgeDue", r);
    if (!Array.isArray(r.data)) throw new StoreError("listPurgeDue", "bad_response");
    return r.data.map((x) => PgStore.row("listPurgeDue", x));
  }

  /** Fails closed: without migration_v2.sql the call is an error, so a server without limits cannot go unnoticed. */
  async rateHit(bucket: string, windowStart: number, limit: number): Promise<boolean> {
    const r = await this.call("rateHit", "POST", "/rpc/cbr_rate_hit", { p_bucket: bucket, p_window: Math.floor(windowStart), p_limit: limit });
    if (r.status !== 200) this.fail("rateHit", r);
    if (typeof r.data !== "boolean") throw new StoreError("rateHit", "bad_response");
    return r.data;
  }

  async getConfig(): Promise<Record<string, string>> {
    const hit = this.configCache;
    if (hit && Date.now() - hit.at < this.configCacheMs) return { ...hit.value };
    const r = await this.call("getConfig", "GET", "/cbr_config?select=key,value");
    if (r.status !== 200) this.fail("getConfig", r);
    if (!Array.isArray(r.data)) throw new StoreError("getConfig", "bad_response");
    const out: Record<string, string> = {};
    for (const x of r.data as { key?: unknown; value?: unknown }[]) {
      if (typeof x?.key === "string" && typeof x.value === "string") out[x.key] = x.value;
    }
    this.configCache = { at: Date.now(), value: out };
    return { ...out };
  }
}
