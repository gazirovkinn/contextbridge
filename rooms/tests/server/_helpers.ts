// Shared helpers for the server tests: in-process requests (no port), a scripted mediator with WebCrypto,
// tiny assertions (no remote imports: the tests run offline).
import { type App, type AppOptions, createApp } from "../../deploy/functions/rooms/app.ts";
import { aadFor, fromB64url, sha256Hex } from "../../deploy/functions/rooms/core.ts";
import type { MemoryStore } from "../../deploy/functions/rooms/store_memory.ts";

// deno-lint-ignore no-explicit-any
export type J = any;
export const BASE = "http://rooms.test";
export const MKEY = "test-mediator-key-for-s2-only-0123456789";

export function ok(cond: unknown, msg = "assertion failed"): asserts cond {
  if (!cond) throw new Error(msg);
}
export function eq(actual: unknown, expected: unknown, msg = ""): void {
  const a = JSON.stringify(actual), e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${msg ? msg + ": " : ""}expected ${e}, got ${a}`);
}

export async function newApp(opts: AppOptions = {}): Promise<App> {
  return createApp({ mediatorKeyHash: await sha256Hex(MKEY), ...opts });
}
export const dumpOf = (app: App) => (app.store as MemoryStore).dump();

export interface Res {
  status: number;
  json: J;
  text: string;
  headers: Headers;
}
export interface ReqOpts {
  body?: unknown;
  raw?: string;
  token?: string;
  headers?: Record<string, string>;
  log?: string[]; // every response body is appended (black-box recorder)
  prefix?: string;
}
export async function req(app: App, method: string, path: string, o: ReqOpts = {}): Promise<Res> {
  const headers = new Headers(o.headers ?? {});
  if (o.token !== undefined) headers.set("authorization", `Bearer ${o.token}`);
  let body: string | undefined;
  if (o.raw !== undefined) body = o.raw;
  else if (o.body !== undefined) {
    body = JSON.stringify(o.body);
    headers.set("content-type", "application/json");
  }
  const res = await app.handler(new Request(BASE + (o.prefix ?? "") + path, { method, headers, body }));
  const text = await res.text();
  let json: J = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch { /* not JSON */ }
  o.log?.push(text);
  return { status: res.status, json, text, headers: res.headers };
}

export const ROOM = { title: "Field study pairing", goal: "Pair people for a small field study in spring.", template: "open", host_name: "Mira Host" };

export async function createRoom(app: App, over: Record<string, unknown> = {}, log?: string[]): Promise<J> {
  const r = await req(app, "POST", "/rooms", { body: { ...ROOM, ...over }, log });
  eq(r.status, 200, "create " + r.text);
  return r.json;
}
export async function join(app: App, code: string, name: string, log?: string[], role?: string): Promise<J> {
  const r = await req(app, "POST", `/rooms/${code}/join`, { body: role ? { display_name: name, role } : { display_name: name }, log });
  eq(r.status, 200, "join " + r.text);
  return r.json;
}

// ---------- MCP ----------
let rpcId = 0;
export async function rpc(app: App, method: string, params?: unknown, headers: Record<string, string> = {}, log?: string[]): Promise<Res> {
  const body: J = { jsonrpc: "2.0", id: ++rpcId, method };
  if (params !== undefined) body.params = params;
  return await req(app, "POST", "/mcp", { body, headers, log });
}
export async function tool(app: App, name: string, args: Record<string, unknown>, log?: string[]): Promise<{ out: J; isError: boolean; res: Res }> {
  const res = await rpc(app, "tools/call", { name, arguments: args }, {}, log);
  eq(res.status, 200, "tools/call " + name);
  const r = res.json.result;
  eq(JSON.parse(r.content[0].text), r.structuredContent, "text and structuredContent agree");
  return { out: r.structuredContent, isError: r.isError === true, res };
}

// ---------- scripted mediator ----------
let pair: Promise<CryptoKeyPair> | null = null;
/** RSA-OAEP 4096 / SHA-256; generated once per test file (slow). */
export function keyPair(): Promise<CryptoKeyPair> {
  pair ??= crypto.subtle.generateKey(
    { name: "RSA-OAEP", modulusLength: 4096, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
    true,
    ["encrypt", "decrypt"],
  ) as Promise<CryptoKeyPair>;
  return pair;
}

export class TestMediator {
  constructor(public app: App, private priv: CryptoKey, public jwk: JsonWebKey, public key = MKEY) {}
  static async make(app: App, key = MKEY): Promise<TestMediator> {
    const kp = await keyPair();
    return new TestMediator(app, kp.privateKey, await crypto.subtle.exportKey("jwk", kp.publicKey), key);
  }
  post(code: string, action: string, body: unknown): Promise<Res> {
    return req(this.app, "POST", `/mediator/rooms/${code}/${action}`, { body, token: this.key });
  }
  work(since = 0, wait = 0): Promise<Res> {
    return req(this.app, "GET", `/mediator/work?since=${since}&wait=${wait}`, { token: this.key });
  }
  async ready(code: string, questionnaires: Record<string, unknown>): Promise<void> {
    const k = await this.post(code, "key", { public_key_jwk: this.jwk });
    eq(k.status, 200, "key " + k.text);
    const p = await this.post(code, "plan", { questionnaires });
    eq(p.status, 200, "plan " + p.text);
  }
  questions(code: string, round: unknown, questions: unknown[]): Promise<Res> {
    return this.post(code, "questions", { round, questions });
  }
  async result(code: string, audiences: Record<string, string>): Promise<Res> {
    return this.post(code, "result", { audiences, seal_sha256: await sha256Hex(JSON.stringify(audiences)) });
  }
  close(code: string, reason = "completed"): Promise<Res> {
    return this.post(code, "close", { reason });
  }
  /** Decrypts an envelope; throws when the AAD (code, seat, question) does not match. */
  async decrypt(env: J, code: string, seatId: string, questionId: string): Promise<J> {
    const raw = await crypto.subtle.decrypt({ name: "RSA-OAEP" }, this.priv, u8(env.wk));
    const aes = await crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["decrypt"]);
    const pt = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: u8(env.iv), additionalData: new TextEncoder().encode(aadFor(code, seatId, questionId)) },
      aes,
      u8(env.ct),
    );
    const o = JSON.parse(new TextDecoder().decode(pt));
    delete o.pad; // SEC: the server pads every stored answer to a multiple of 256 bytes; the padding is not content
    return o;
  }
}

const u8 = (s: string) => new Uint8Array(fromB64url(s)) as Uint8Array<ArrayBuffer>;

export const PLAN = {
  participant: [
    { key: "focus", text: "What does your owner want to work on in this study?" },
    { key: "pace", text: "Which pace suits your owner?", answer_schema: { type: "choice", choices: ["slow", "fast"] } },
  ],
};
