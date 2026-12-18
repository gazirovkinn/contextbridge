// Shared by the demo and the e2e tests: start the server in-process with a mediator worker, and run a fixture room
// with scripted participants against any base URL. Only 127.0.0.1 is used locally; no model is called with mock backends.
import { createApp } from "../deploy/functions/rooms/app.ts";
import type { MemoryStore } from "../deploy/functions/rooms/store_memory.ts";
import { MediatorApi } from "../mediator/api.ts";
import { MediatorWorker, type WorkerOptions } from "../mediator/worker.ts";
import type { Backend } from "../mediator/backends/types.ts";
import { type Brain, Participant, type ParticipantOutcome } from "../agents/participant.ts";

const FIX = new URL("../fixtures/", import.meta.url);

export type SeatPlan = {
  brain: string; role?: string; consent?: "yes" | "no" | "silent"; share_refs?: "yes" | "no"; bare_consent?: boolean; seal?: "yes" | "no"; inject?: boolean;
  leave?: "before_answer" | "after_result";
};
export type RoomFixture = { title: string; goal: string; template: string; host: SeatPlan; guests: SeatPlan[] };

export async function loadBrain(name: string): Promise<Brain> {
  return JSON.parse(await Deno.readTextFile(new URL(`brains/${name}.json`, FIX)));
}
export async function loadRoom(name: string): Promise<RoomFixture> {
  return JSON.parse(await Deno.readTextFile(new URL(`rooms/${name}.json`, FIX)));
}

export type SeatRecord = { name: string; brain: Brain; seatId: string; role: string; isHost: boolean; bodies: string[]; outcome: ParticipantOutcome };
export type RoomRun = { code: string; seats: SeatRecord[] };

async function sha256Hex(s: string): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export type Local = {
  base: string;
  store: MemoryStore;
  worker: MediatorWorker;
  /** Every audiences object the mediator posted, by room code (captured on the mediator's side of the wire). */
  posted: Map<string, Record<string, string>>;
  logs: Record<string, unknown>[];
  mediatorKey: string;
  /** The app's request handler (a second listener can serve the same store, as after a mediator restart). */
  handler: (req: Request) => Promise<Response>;
  stop(): Promise<void>;
};

/** Server on 127.0.0.1:<free port> plus one mediator worker on the given backend. */
export async function startLocal(backend: Backend, wopts: WorkerOptions = {}, lopts: { wrapFetch?: (f: typeof fetch) => typeof fetch } = {}): Promise<Local> {
  const raw = crypto.getRandomValues(new Uint8Array(32));
  const mediatorKey = btoa(String.fromCharCode(...raw)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const app = createApp({ mediatorKeyHash: await sha256Hex(mediatorKey) });
  const server = Deno.serve({ hostname: "127.0.0.1", port: 0, onListen() {} }, app.handler);
  const base = `http://127.0.0.1:${server.addr.port}`;
  const posted = new Map<string, Record<string, string>>();
  const mfetch: typeof fetch = async (input, init) => {
    const url = String(input);
    const m = url.match(/\/mediator\/rooms\/([^/]+)\/result$/);
    if (m && init?.body) posted.set(m[1], JSON.parse(String(init.body)).audiences);
    return await fetch(input, init);
  };
  const wfetch = lopts.wrapFetch ? lopts.wrapFetch(mfetch) : mfetch;
  const logs: Record<string, unknown>[] = [];
  const worker = new MediatorWorker(new MediatorApi(base, mediatorKey, wfetch), backend, {
    pollWaitS: 1, roundWaitMs: 15_000, sealWaitMs: 15_000, consentWaitMs: 15_000, log: (e) => logs.push(e), ...wopts,
  });
  const ac = new AbortController();
  const running = worker.run(ac.signal);
  return {
    base, store: app.store as MemoryStore, worker, posted, logs, mediatorKey, handler: app.handler,
    async stop() {
      ac.abort();
      worker.stop();
      await running.catch(() => {});
      await server.shutdown();
    },
  };
}

async function waitFor(cond: () => Promise<boolean>, timeoutMs: number, what: string) {
  const until = Date.now() + timeoutMs;
  while (Date.now() < until) {
    if (await cond()) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`timeout waiting for ${what}`);
}

/** Create the room as its host, let every scripted participant join and answer, start, and wait for the end. */
export async function runRoom(
  base: string,
  fx: RoomFixture,
  opts: { goal?: string; timeoutMs?: number; f?: typeof fetch; onCreated?: (code: string) => void } = {},
): Promise<RoomRun> {
  const f = opts.f ?? fetch;
  const timeoutMs = opts.timeoutMs ?? 90_000;
  const hostBrain = await loadBrain(fx.host.brain);
  const cr = await f(`${base}/rooms`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ title: fx.title, goal: opts.goal ?? fx.goal, template: fx.template, host_name: hostBrain.name }),
  });
  const crText = await cr.text();
  if (cr.status !== 200) throw new Error(`create failed ${cr.status} ${crText.slice(0, 200)}`);
  const created = JSON.parse(crText);
  const code = created.code as string;
  opts.onCreated?.(code); // before any join: a filtering worker may serve the room from now on
  const seats: SeatRecord[] = [];
  const parts: Participant[] = [];
  const add = async (plan: SeatPlan, isHost: boolean) => {
    const brain = await loadBrain(plan.brain);
    const bodies: string[] = isHost ? [crText] : [];
    const p = new Participant({
      base, brain, consent: plan.consent ?? "no", shareRefs: plan.share_refs ?? "no", bareConsent: plan.bare_consent, seal: plan.seal ?? "yes",
      inject: plan.inject, leave: plan.leave, fetch: f, onBody: (b) => bodies.push(b),
      waitS: 1, timeoutMs,
    });
    if (isHost) p.useSeat(created.host_seat, created.host_seat_id);
    else await p.join(code, plan.role);
    parts.push(p);
    seats.push({ name: brain.name, brain, seatId: p.seatId, role: plan.role ?? brain.role ?? "", isHost, bodies, outcome: undefined as unknown as ParticipantOutcome });
  };
  await add(fx.host, true);
  for (const g of fx.guests) await add(g, false);
  const runs = parts.map((p) => p.run());
  await waitFor(async () => {
    const r = await f(`${base}/rooms/${code}`);
    const j = await r.json();
    return j.mediator_ready === true;
  }, timeoutMs, "mediator_ready");
  let timer: ReturnType<typeof setTimeout> | undefined;
  await Promise.race([Promise.all(parts.map((p) => p.round1)), new Promise((r) => (timer = setTimeout(r, timeoutMs)))]);
  clearTimeout(timer);
  const st = await f(`${base}/rooms/${code}/start`, { method: "POST", headers: { authorization: `Bearer ${created.host_seat}` } });
  seats[0].bodies.push(await st.text());
  const outcomes = await Promise.all(runs);
  outcomes.forEach((o, i) => (seats[i].outcome = o));
  return { code, seats };
}
