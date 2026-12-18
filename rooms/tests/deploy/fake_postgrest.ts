// In-memory emulation of exactly the PostgREST endpoints and RPC functions PgStore calls, with the
// semantics of deploy/migration.sql: primary keys, unique (code, question_id), foreign keys to cbr_rooms,
// compare-and-set on version, one global sequence, all-or-nothing answer batches, jsonb round trip.
// Unknown paths, filters or a wrong key fail the way PostgREST would, so a PgStore drift shows up.
import type { AnswerRow, RoomRow } from "../../deploy/functions/rooms/core.ts";

type Json = Record<string, unknown>;
const jsonb = <T>(v: T): T => JSON.parse(JSON.stringify(v));

export class FakePostgrest {
  seq = 0;
  rooms = new Map<string, RoomRow & { state: string; closed_at: number | null }>();
  seats = new Map<string, { code: string; seat_id: string }>();
  answers: AnswerRow[] = [];
  config = new Map<string, string>();
  rates = new Map<string, { window: number; n: number }>();
  calls: { method: string; path: string; body: string }[] = [];
  /** When set, the next request answers with this status and a body full of SQL and row content. */
  failNext: number | null = null;

  constructor(readonly key: string, seed: Record<string, string> = {}) {
    for (const [k, v] of Object.entries(seed)) this.config.set(k, v);
  }

  fetch = (input: string, init: RequestInit): Promise<Response> => Promise.resolve(this.handle(input, init));

  private res(status: number, body?: unknown): Response {
    return new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    });
  }
  private pgErr(status: number, code: string, message: string): Response {
    return this.res(status, { code, details: message, hint: null, message });
  }

  private handle(input: string, init: RequestInit): Response {
    const url = new URL(input);
    const method = init.method ?? "GET";
    const h = new Headers(init.headers);
    const body = typeof init.body === "string" ? init.body : "";
    this.calls.push({ method, path: url.pathname + url.search, body });
    if (h.get("apikey") !== this.key) return this.pgErr(401, "PGRST301", "No suitable key or wrong key type");
    if (this.failNext !== null) {
      const s = this.failNext;
      this.failNext = null;
      return this.pgErr(s, "XX000", `update public.cbr_rooms set doc = '{"goal":"secret goal"}' where code = 'X'; key ${this.key}`);
    }
    if (!url.pathname.startsWith("/rest/v1/")) return this.pgErr(404, "PGRST125", "Invalid path");
    const path = url.pathname.slice("/rest/v1".length);
    const p = url.searchParams;
    const args = body ? JSON.parse(body) as Json : {};

    if (method === "GET" && path === "/cbr_rooms") {
      const sel = p.get("select");
      if (sel !== "code,version,seq,doc") return this.pgErr(400, "PGRST100", "bad select");
      let rows = [...this.rooms.values()];
      const code = p.get("code");
      const state = p.get("state");
      if (code !== null) rows = rows.filter((r) => "eq." + r.code === code);
      if (state === "eq.closed") {
        // SEC: the purge sweep of PgStore.listPurgeDue (closed before a time, not purged yet)
        const lt = p.get("closed_at") ?? "";
        if (!/^lt\.\d+$/.test(lt) || p.get("doc->>purged_at") !== "is.null") return this.pgErr(400, "PGRST100", "bad filter");
        rows = rows.filter((r) => r.state === "closed" && (r.closed_at ?? 0) < Number(lt.slice(3)) && (r.doc as { purged_at?: number }).purged_at === undefined);
      } else if (state !== null) {
        if (state !== "neq.closed") return this.pgErr(400, "PGRST100", "bad filter");
        rows = rows.filter((r) => r.state !== "closed");
      }
      if (p.get("order") === "seq.asc") rows.sort((a, b) => a.seq - b.seq);
      if (p.get("limit")) rows = rows.slice(0, Number(p.get("limit")));
      return this.res(200, rows.map((r) => ({ code: r.code, version: r.version, seq: r.seq, doc: jsonb(r.doc) })));
    }
    if (method === "GET" && path === "/cbr_seats") {
      if (p.get("select") !== "code,seat_id") return this.pgErr(400, "PGRST100", "bad select");
      const th = p.get("token_hash") ?? "";
      const s = th.startsWith("eq.") ? this.seats.get(th.slice(3)) : undefined;
      return this.res(200, s ? [{ ...s }] : []);
    }
    if (method === "POST" && path === "/cbr_seats") {
      const { token_hash, code, seat_id } = args as { token_hash: string; code: string; seat_id: string };
      if (this.seats.has(token_hash)) {
        return this.pgErr(409, "23505", `duplicate key value violates unique constraint "cbr_seats_pkey" Key (token_hash)=(${token_hash}) already exists.`);
      }
      if (!this.rooms.has(code)) return this.pgErr(409, "23503", `insert or update on table "cbr_seats" violates foreign key constraint Key (code)=(${code})`);
      this.seats.set(token_hash, { code, seat_id });
      return this.res(201);
    }
    if (method === "DELETE" && path === "/cbr_answers") {
      const code = p.get("code") ?? "";
      if (!code.startsWith("eq.") || [...p.keys()].length !== 1) return this.pgErr(400, "PGRST100", "bad filter"); // never an unfiltered delete
      this.answers = this.answers.filter((x) => x.code !== code.slice(3));
      return this.res(204);
    }
    if (method === "GET" && path === "/cbr_config") {
      if (p.get("select") !== "key,value") return this.pgErr(400, "PGRST100", "bad select");
      return this.res(200, [...this.config.entries()].map(([key, value]) => ({ key, value })));
    }
    if (method === "POST" && path.startsWith("/rpc/")) return this.rpc(path.slice(5), args);
    return this.pgErr(404, "PGRST205", "Could not find the table in the schema cache");
  }

  private rowOut(r: RoomRow) {
    return { code: r.code, version: r.version, seq: r.seq, doc: jsonb(r.doc) };
  }

  private rpc(name: string, a: Json): Response {
    const keys = Object.keys(a).sort().join(",");
    switch (name) {
      case "cbr_create_room": {
        if (keys !== "p_doc") break;
        const doc = jsonb(a.p_doc) as RoomRow["doc"];
        if (this.rooms.has(doc.code)) return this.res(200, null);
        const row = { code: doc.code, version: 1, seq: ++this.seq, doc, state: doc.state ?? "open", closed_at: doc.closed_at ?? null };
        this.rooms.set(doc.code, row);
        return this.res(200, this.rowOut(row));
      }
      case "cbr_update_room": {
        if (keys !== "p_code,p_doc,p_version") break;
        const cur = this.rooms.get(a.p_code as string);
        if (!cur || cur.version !== a.p_version) return this.res(200, null);
        const doc = jsonb(a.p_doc) as RoomRow["doc"];
        const row = { code: cur.code, version: cur.version + 1, seq: ++this.seq, doc, state: doc.state ?? cur.state, closed_at: doc.closed_at ?? null };
        this.rooms.set(cur.code, row);
        return this.res(200, this.rowOut(row));
      }
      case "cbr_insert_answers": {
        if (keys !== "p_rows" || !Array.isArray(a.p_rows)) break;
        const rows = jsonb(a.p_rows) as Omit<AnswerRow, "seq">[];
        const taken = new Set(this.answers.map((x) => `${x.code}|${x.question_id}`));
        for (const r of rows) {
          if (!this.rooms.has(r.code)) return this.pgErr(409, "23503", `foreign key violation Key (code)=(${r.code})`);
        }
        const ks = rows.map((r) => `${r.code}|${r.question_id}`);
        if (ks.some((k) => taken.has(k)) || new Set(ks).size !== ks.length) {
          this.seq += 1; // the real function burns numbers in a rolled-back batch; gaps must be harmless
          return this.res(200, null);
        }
        const out = rows.map((r) => ({ seq: ++this.seq, code: r.code, seat_id: r.seat_id, question_id: r.question_id, envelope: r.envelope, received_at: r.received_at }));
        this.answers.push(...jsonb(out));
        return this.res(200, out);
      }
      case "cbr_rate_hit": {
        if (keys !== "p_bucket,p_limit,p_window") break;
        const w = a.p_window as number;
        if (!Number.isInteger(w) || !Number.isInteger(a.p_limit)) return this.pgErr(400, "22P02", "invalid input syntax for type bigint");
        for (const [k, v] of this.rates) if (v.window < w) this.rates.delete(k);
        const k = `${a.p_bucket}|${w}`;
        const n = (this.rates.get(k)?.n ?? 0) + 1;
        this.rates.set(k, { window: w, n });
        return this.res(200, n <= (a.p_limit as number));
      }
      case "cbr_changes": {
        if (keys !== "p_closed_after,p_since") break;
        const since = a.p_since as number;
        const closedAfter = a.p_closed_after as number;
        if (!Number.isInteger(since) || !Number.isInteger(closedAfter)) return this.pgErr(400, "22P02", "invalid input syntax for type bigint");
        const codes = new Set<string>();
        for (const r of this.rooms.values()) {
          if (since === 0 ? r.state !== "closed" || (r.closed_at ?? 0) >= closedAfter : r.seq > since) codes.add(r.code);
        }
        if (since !== 0) for (const x of this.answers) if (x.seq > since) codes.add(x.code);
        const rooms = [...this.rooms.values()].filter((r) => codes.has(r.code)).sort((x, y) => x.seq - y.seq).map((r) => this.rowOut(r));
        const answers = this.answers.filter((x) => x.seq > since && codes.has(x.code)).sort((x, y) => x.seq - y.seq);
        const cursor = Math.max(0, ...[...this.rooms.values()].map((r) => r.seq), ...this.answers.map((x) => x.seq));
        return this.res(200, { rooms, answers: jsonb(answers), cursor });
      }
    }
    return this.pgErr(404, "PGRST202", "Could not find the function with the given arguments in the schema cache");
  }
}
