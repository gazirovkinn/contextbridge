// Test helper: the REAL server core (createApp) plus the static pages of rooms/web/ on one 127.0.0.1 port,
// and a scripted mediator that drives a room through its states with the mediator REST calls (DESIGN section 6).
// No model call, no request beyond 127.0.0.1.
//
// In tests:   const s = await startRealServer();  ...  await s.close();
// By hand (browser check):
//   deno run --allow-net=127.0.0.1 --allow-read=web tests/web/real_server.ts --port 8788
//   then, from 127.0.0.1 only, the control routes (POST) that play the mediator and a guest:
//     /_test/<code>/ready            register an RSA-OAEP 4096 key and the round-1 plan → mediator_ready
//     /_test/<code>/join?name=Ana    join a guest through the real POST /rooms/{code}/join
//     /_test/<code>/result           post { audiences: { for_host, for_all }, seal_sha256 } → closing
//     /_test/<code>/close            post { reason: "completed" } → closed
//   The mediator key is random per run and stays in this process; it is never printed.
import { createApp } from "../../deploy/functions/rooms/app.ts";
import { sha256Hex } from "../../deploy/functions/rooms/core.ts";

const WEB = new URL("../../web/", import.meta.url);
const TYPES: Record<string, string> = {
  html: "text/html; charset=utf-8",
  js: "text/javascript; charset=utf-8",
  css: "text/css; charset=utf-8",
};

/** Roles per template (DESIGN section 2, C-3). */
export const ROLES: Record<string, string[]> = {
  teammate_match: ["participant"],
  shortlist: ["requester", "candidate"],
  service_fit: ["company", "service"],
  open: ["participant"],
};

export const RESULT_FOR_HOST = "Two people joined. One good fit for the study (fictional demo).\nNext step: talk to each other.";
export const RESULT_FOR_ALL = "Shared part: the room found one pair that fits.\n<b>not bold</b> <script>alert(1)</script>";

async function staticFile(pathname: string): Promise<Response | null> {
  let rel: string;
  try {
    rel = decodeURIComponent(pathname.slice("/web/".length));
  } catch {
    return null;
  }
  if (rel === "") rel = "index.html";
  const parts = rel.split("/");
  if (rel.includes("\\") || rel.includes("\0") || parts.some((p) => p === "" || p === "." || p === ".." || p.startsWith("."))) return null;
  try {
    const body = await Deno.readFile(new URL(parts.map(encodeURIComponent).join("/"), WEB));
    const ext = (parts[parts.length - 1].split(".").pop() ?? "").toLowerCase();
    return new Response(body, { headers: { "content-type": TYPES[ext] ?? "application/octet-stream", "cache-control": "no-store" } });
  } catch {
    return null;
  }
}

/** The scripted mediator. Talks to the real handler in process (same objects the HTTP route would get). */
export class ScriptedMediator {
  constructor(private origin: string, private key: string, private call: (req: Request) => Promise<Response>) {}

  async post(code: string, action: string, body: unknown): Promise<{ status: number; data: Record<string, unknown> }> {
    const res = await this.call(
      new Request(`${this.origin}/mediator/rooms/${code}/${action}`, {
        method: "POST",
        headers: { authorization: "Bearer " + this.key, "content-type": "application/json" },
        body: JSON.stringify(body),
      }),
    );
    return { status: res.status, data: await res.json() };
  }

  async registerKey(code: string) {
    const pair = await crypto.subtle.generateKey(
      { name: "RSA-OAEP", modulusLength: 4096, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
      true,
      ["encrypt", "decrypt"],
    );
    const jwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
    return this.post(code, "key", { public_key_jwk: { kty: jwk.kty, n: jwk.n, e: jwk.e, alg: "RSA-OAEP-256", key_ops: ["encrypt"], ext: true } });
  }

  plan(code: string, template: string) {
    const questionnaires: Record<string, unknown[]> = {};
    for (const role of ROLES[template] ?? ["participant"]) {
      questionnaires[role] = [{ key: "skills", text: "Which skills does your owner bring to this goal?" }];
    }
    return this.post(code, "plan", { questionnaires });
  }

  async ready(code: string, template: string) {
    const k = await this.registerKey(code);
    if (k.status !== 200) return k;
    return this.plan(code, template);
  }

  result(code: string, forHost = RESULT_FOR_HOST, forAll = RESULT_FOR_ALL) {
    return this.post(code, "result", { audiences: { for_host: forHost, for_all: forAll }, seal_sha256: "a".repeat(64) });
  }

  close(code: string, reason = "completed") {
    return this.post(code, "close", { reason });
  }
}

export interface RealServer {
  origin: string;
  port: number;
  mediator: ScriptedMediator;
  handler: (req: Request) => Promise<Response>;
  /** Moves the server clock forward (timeouts). */
  advance(ms: number): void;
  close(): Promise<void>;
}

export async function startRealServer(opts: { port?: number; control?: boolean } = {}): Promise<RealServer> {
  const key = crypto.randomUUID() + crypto.randomUUID();
  const keyHash = await sha256Hex(key);
  let offset = 0;
  let handler: ((req: Request) => Promise<Response>) | null = null;
  let mediator: ScriptedMediator | null = null;
  const templates = new Map<string, string>();
  let origin = "";

  const ready = Promise.withResolvers<void>();
  const server = Deno.serve({
    hostname: "127.0.0.1",
    port: opts.port ?? 0,
    onListen: ({ port }) => {
      origin = `http://127.0.0.1:${port}`;
      handler = createApp({ mediatorKeyHash: keyHash, siteUrl: `${origin}/web/`, now: () => Date.now() + offset }).handler;
      mediator = new ScriptedMediator(origin, key, (r) => handler!(r));
      ready.resolve();
    },
  }, async (req) => {
    const url = new URL(req.url);
    if (url.pathname.startsWith("/web/")) return (await staticFile(url.pathname)) ?? new Response("not found", { status: 404 });
    const ctl = opts.control ? url.pathname.match(/^\/_test\/([0-9A-Z]{8})\/(ready|join|result|close)$/) : null;
    if (ctl && req.method === "POST") {
      const [, code, step] = ctl;
      let out: unknown;
      if (step === "ready") {
        const st = await (await handler!(new Request(`${origin}/rooms/${code}`))).json();
        out = await mediator!.ready(code, templates.get(code) ?? st.template);
      } else if (step === "join") {
        const res = await handler!(
          new Request(`${origin}/rooms/${code}/join`, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ display_name: url.searchParams.get("name") || "Ana Guest" }),
          }),
        );
        const d = await res.json();
        out = { status: res.status, seat_id: d.seat_id, error: d.error }; // the seat token is not echoed
      } else if (step === "result") out = await mediator!.result(code);
      else out = await mediator!.close(code);
      return new Response(JSON.stringify(out), { headers: { "content-type": "application/json" } });
    }
    return handler!(req);
  });
  await ready.promise;
  const port = Number(new URL(origin).port);
  return {
    origin,
    port,
    mediator: mediator!,
    handler: (r) => handler!(r),
    advance: (ms) => (offset += ms),
    close: () => server.shutdown(),
  };
}

if (import.meta.main) {
  const i = Deno.args.indexOf("--port");
  const s = await startRealServer({ port: i >= 0 ? Number(Deno.args[i + 1]) : 8788, control: true });
  console.log(`real core + web on ${s.origin}/web/index.html (pid ${Deno.pid})`);
}
