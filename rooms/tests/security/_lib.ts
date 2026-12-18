// Shared by the security regression tests (fix round of 14.12.2026, evals/EXPERT_SECURITY_ROOMS.md).
// Every test here is written so that it runs against the snapshot code too and FAILS there on an assertion: it uses
// only modules and exports the snapshot already had (createApp, MemoryStore, startLocal, MockBackend, the test helpers);
// anything new is reached through HTTP, through options passed as plain objects, or through a dynamic import.
// Fictional data only; no model is called (mock backends, fake runners).
import { type Local, startLocal } from "../../demo/scenario.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import type { Backend } from "../../mediator/backends/types.ts";
import type { RoomDoc } from "../../deploy/functions/rooms/core.ts";
export { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
export { MockBackend, startLocal };
export type { Local };

// deno-lint-ignore no-explicit-any
export type J = any;
export const opts = { sanitizeOps: false, sanitizeResources: false };
export const FALLBACK = "The mediator could not produce a valid result.";
export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export async function http(base: string, method: string, path: string, body?: unknown, token?: string, headers: Record<string, string> = {}): Promise<{ status: number; json: J }> {
  const r = await fetch(base + path, {
    method,
    headers: { ...(body !== undefined ? { "content-type": "application/json" } : {}), ...(token ? { authorization: `Bearer ${token}` } : {}), ...headers },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const t = await r.text();
  let json: J = {};
  try {
    json = t ? JSON.parse(t) : {};
  } catch {
    json = { raw: t };
  }
  return { status: r.status, json };
}

export type Answerer = (q: { id: string; text: string; answer_schema?: J; owner_only?: boolean }, round: unknown) => J | null;
const PRESET = (words: string) => ({ owner_confirmation: { source: "owner_preset", words } });

/** Answers by question text; closed questions validly; permissions as the owner's preset says (default: no). */
export function scripted(
  map: (text: string) => string | null,
  o: { share?: "yes" | "no"; seal?: "YES" | "NO"; consent?: { answer: "YES" | "NO"; contact?: string }; evidence?: string[] } = {},
): Answerer {
  return (q, round) => {
    const s = q.answer_schema;
    if (s?.type === "owner_consent") {
      if (!o.consent || o.consent.answer === "NO") return { question_id: q.id, answer: "NO" };
      return { question_id: q.id, answer: "YES", contact: o.consent.contact, ...PRESET("--consent yes") };
    }
    if (s?.type === "choice") {
      if (round === "seal") return { question_id: q.id, answer: o.seal ?? "YES" };
      if (o.share === "yes" && (s.choices as string[]).includes("yes")) return { question_id: q.id, answer: "yes", ...PRESET("--share-refs yes") };
      return { question_id: q.id, answer: (s.choices as string[]).includes("no") ? "no" : s.choices[0] };
    }
    const a = map(q.text);
    if (a === null) return { question_id: q.id, answer: "", unknown: true };
    return { question_id: q.id, answer: a, confidence_label: "EXPLICIT", ...(o.evidence ? { evidence: o.evidence } : {}) };
  };
}

export class Seat {
  token = "";
  seatId = "";
  result: J | null = null;
  questionsSeen: J[] = [];
  errors: J[] = [];
  constructor(public base: string, public name: string, public answerer: Answerer) {}
  async join(code: string, role?: string): Promise<J> {
    const r = await http(this.base, "POST", `/rooms/${code}/join`, role ? { display_name: this.name, role } : { display_name: this.name });
    if (r.status !== 200) throw new Error(`join ${this.name} ${r.status} ${JSON.stringify(r.json)}`);
    this.token = r.json.seat;
    this.seatId = r.json.seat_id;
    return r.json;
  }
  use(token: string, seatId: string) {
    this.token = token;
    this.seatId = seatId;
  }
  /** Drives the seat until its room is closed (or the time is up). */
  async run(timeoutMs = 40_000): Promise<J> {
    const until = Date.now() + timeoutMs;
    while (Date.now() < until) {
      // a server that was stopped (a test that already failed) ends the seat quietly instead of throwing later
      const n = await http(this.base, "GET", "/seat/next?wait=1", undefined, this.token).catch(() => null);
      if (n === null) return this.result;
      if (n.status !== 200) return n.json;
      if (n.json.type === "questions") {
        this.questionsSeen.push(n.json);
        const answers = (n.json.questions as J[]).map((q) => this.answerer(q, n.json.round)).filter(Boolean);
        if (!answers.length) {
          await sleep(300);
          continue;
        }
        const a = await http(this.base, "POST", "/seat/answer", { answers }, this.token).catch(() => ({ status: 0, json: {} }));
        if (a.status === 0) return this.result;
        if (a.status !== 200) {
          this.errors.push(a.json);
          await sleep(300);
        }
      } else if (n.json.type === "result_ready") {
        const r = await http(this.base, "GET", "/seat/result", undefined, this.token).catch(() => null);
        if (r === null) return this.result;
        this.result = r.json;
        if (r.json.state === "closed") return r.json;
        await sleep(200);
      } else await sleep(100);
    }
    return this.result;
  }
}

export function local(backend: Backend = new MockBackend(), w: Record<string, unknown> = {}, l: { wrapFetch?: (f: typeof fetch) => typeof fetch } = {}): Promise<Local> {
  return startLocal(backend, { pollWaitS: 1, roundWaitMs: 4000, sealWaitMs: 4000, consentWaitMs: 4000, ...w }, l);
}
export async function createRoom(base: string, body: J): Promise<J> {
  const r = await http(base, "POST", "/rooms", body);
  if (r.status !== 200) throw new Error("create " + JSON.stringify(r.json));
  return r.json;
}
export async function waitReady(base: string, code: string): Promise<void> {
  for (let i = 0; i < 150; i++) {
    if ((await http(base, "GET", `/rooms/${code}`)).json.mediator_ready) return;
    await sleep(100);
  }
  throw new Error("mediator not ready");
}
export async function waitClosed(base: string, code: string, ms = 30_000): Promise<J> {
  const until = Date.now() + ms;
  let st: J = {};
  while (Date.now() < until) {
    st = (await http(base, "GET", `/rooms/${code}`)).json;
    if (st.state === "closed") return st;
    await sleep(200);
  }
  return st;
}
/** Writes into the stored room document as someone with database access (or an older server) could. */
export async function patchDoc(l: Local, code: string, fn: (d: RoomDoc) => void): Promise<void> {
  for (let i = 0; i < 20; i++) {
    const row = await l.store.getRoom(code);
    if (!row) throw new Error("no room");
    fn(row.doc);
    if (await l.store.updateRoom(code, row.version, row.doc)) return;
  }
  throw new Error("patch conflict");
}
export const start = (base: string, room: J) => http(base, "POST", `/rooms/${room.code}/start`, {}, room.host_seat);
export const hostResult = async (base: string, room: J): Promise<string> => (await http(base, "GET", "/seat/result", undefined, room.host_seat)).json.result?.for_you ?? "";

export const SPEAKER = { title: "Speaker pick", goal: "Choose a speaker for a talk about ai safety and public speaking.", template: "shortlist", host_name: "Hanna Host" };
export const cand = (base: string, name: string, offer: string) =>
  new Seat(base, name, scripted((t) => (/offer|experience|example|criterion/i.test(t) ? offer : /constraints/i.test(t) ? "english" : "ai agents")));
export const tm = (offer: string, need: string) => (t: string) =>
  /bring|strongest|hands-on|past project|weakest/i.test(t) ? offer : /need from/i.test(t) ? need : /topics/i.test(t) ? "ai agents" : /constraints/i.test(t) ? "weekends, remote" : "open source";
