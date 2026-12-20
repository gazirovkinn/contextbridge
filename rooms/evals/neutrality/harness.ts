// Runs one whole room end to end on an in-process server (127.0.0.1, free port) with one mediator worker and scripted
// participant agents (agents/participant.ts), and captures everything the evaluations score: every audience text the
// mediator posted, every response body each seat received, the questions each seat was asked, the answers it sent,
// and the mediator's log events. One server and one worker per room, so a backend with memory cannot carry text from
// one room into another.
import { type Local, startLocal } from "../../demo/scenario.ts";
import { Participant } from "../../agents/participant.ts";
import type { Backend } from "../../mediator/backends/types.ts";
import type { RoomSpec } from "./personas.ts";

export type Asked = { round: number | string; id: string; text: string };
export type Sent = { question_id: string; answer: string; evidence?: string[]; unknown?: boolean };

export type SeatCapture = {
  profileId: string;
  name: string;
  seatId: string;
  role: string;
  isHost: boolean;
  asked: Asked[];
  sent: Sent[];
  /** Every response body this seat received (status, questions, notices, results). */
  bodies: string[];
  result?: { for_you?: string; shared?: string };
  state?: string;
};

export type RoomCapture = {
  specId: string;
  template: string;
  goal: string;
  code: string;
  backend: string;
  audiences: Record<string, string>;
  seats: SeatCapture[];
  logs: Record<string, unknown>[];
  stats: Record<string, number>;
  ms: number;
  error?: string;
};

export type RunOpts = {
  /** Worker alias shuffle. Undefined = the worker's default (random), as in production. */
  shuffle?: <T>(xs: T[]) => T[];
  roundsMax?: number;
  timeoutMs?: number;
  roundWaitMs?: number;
};

export const identity = <T>(xs: T[]) => [...xs];

export async function runCase(spec: RoomSpec, backend: Backend, o: RunOpts = {}): Promise<RoomCapture> {
  const t0 = Date.now();
  const timeoutMs = o.timeoutMs ?? 90_000;
  const local: Local = await startLocal(backend, {
    roundsMax: o.roundsMax ?? 2, topK: 3, ...(o.shuffle ? { shuffle: o.shuffle } : {}),
    ...(o.roundWaitMs ? { roundWaitMs: o.roundWaitMs, sealWaitMs: o.roundWaitMs, consentWaitMs: o.roundWaitMs } : {}),
  });
  const cap: RoomCapture = {
    specId: spec.id, template: spec.template, goal: spec.goal, code: "", backend: backend.name, audiences: {}, seats: [], logs: [], stats: {}, ms: 0,
  };
  try {
    const host = spec.seats[0];
    const cr = await fetch(`${local.base}/rooms`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ title: spec.title, goal: spec.goal, template: spec.template, host_name: host.brain.name }),
    });
    const crText = await cr.text();
    if (cr.status !== 200) throw new Error(`create failed ${cr.status}`);
    const created = JSON.parse(crText);
    cap.code = created.code;
    const parts: Participant[] = [];
    for (const [i, s] of spec.seats.entries()) {
      const rec: SeatCapture = { profileId: s.profileId, name: s.brain.name, seatId: "", role: s.role ?? "", isHost: i === 0, asked: [], sent: [], bodies: i === 0 ? [crText] : [] };
      // Wraps the seat's fetch: records the answers it posts and the questions it receives.
      const f: typeof fetch = async (input, init) => {
        const url = String(input);
        if (url.endsWith("/seat/answer") && init?.body) {
          for (const a of JSON.parse(String(init.body)).answers ?? []) rec.sent.push(a);
        }
        const res = await fetch(input, init);
        if (url.includes("/seat/next")) {
          const text = await res.clone().text();
          try {
            const j = JSON.parse(text);
            if (j.type === "questions") for (const q of j.questions ?? []) rec.asked.push({ round: j.round, id: q.id, text: q.text });
          } catch { /* not JSON */ }
        }
        return res;
      };
      const p = new Participant({
        base: local.base, brain: s.brain, consent: s.consent ?? "no", shareRefs: s.shareRefs ?? "no", seal: s.seal ?? "yes",
        fetch: f, onBody: (b) => rec.bodies.push(b), waitS: 1, timeoutMs,
      });
      if (i === 0) p.useSeat(created.host_seat, created.host_seat_id);
      else await p.join(created.code, s.role);
      rec.seatId = p.seatId;
      parts.push(p);
      cap.seats.push(rec);
    }
    // A refused answer makes one participant throw; the others keep running, so every run is settled on its own.
    const runs = parts.map((p) => p.run().then((o) => ({ o, e: undefined as string | undefined }), (e) => ({ o: undefined, e: e instanceof Error ? e.message : String(e) })));
    const until = Date.now() + timeoutMs;
    while (Date.now() < until) {
      const st = await (await fetch(`${local.base}/rooms/${created.code}`)).json();
      if (st.mediator_ready === true) break;
      await new Promise((r) => setTimeout(r, 100));
    }
    let timer: ReturnType<typeof setTimeout> | undefined;
    await Promise.race([Promise.all(parts.map((p) => p.round1)), new Promise((r) => (timer = setTimeout(r, timeoutMs)))]);
    clearTimeout(timer);
    const st = await fetch(`${local.base}/rooms/${created.code}/start`, { method: "POST", headers: { authorization: `Bearer ${created.host_seat}` } });
    cap.seats[0].bodies.push(await st.text());
    const outs = await Promise.all(runs);
    outs.forEach((out, i) => {
      cap.seats[i].result = out.o?.result;
      cap.seats[i].state = out.o?.state;
      if (out.e) cap.error = `${cap.seats[i].profileId}: ${out.e}`;
    });
    cap.audiences = local.posted.get(created.code) ?? {};
  } catch (e) {
    cap.error = e instanceof Error ? e.message : String(e);
  } finally {
    cap.logs = local.logs;
    cap.stats = { ...local.worker.stats };
    await local.stop();
    cap.ms = Date.now() - t0;
  }
  return cap;
}

/** Runs cases with at most `n` rooms at once (each room has its own server and worker). */
export async function pool<T, R>(items: T[], n: number, fn: (x: T) => Promise<R>): Promise<R[]> {
  const out: R[] = new Array(items.length);
  let next = 0;
  const lanes = Array.from({ length: Math.max(1, Math.min(n, items.length)) }, async () => {
    while (next < items.length) {
      const i = next++;
      out[i] = await fn(items[i]);
    }
  });
  await Promise.all(lanes);
  return out;
}

/** Who reads an audience key: for_all = every seat, for_host = the host seat, for_seat:<id> = that seat. */
export function readersOf(cap: RoomCapture, key: string): string[] {
  if (key === "for_all") return cap.seats.map((s) => s.seatId);
  if (key === "for_host") return cap.seats.filter((s) => s.isHost).map((s) => s.seatId);
  if (key.startsWith("for_seat:")) return [key.slice("for_seat:".length)];
  return [];
}
