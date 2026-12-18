// Mediator CLI (DESIGN 7): `deno task mediator -- [--server BASE] [--backend mock|mock-hostile|claude-cli|xai] ...`
// Key: env ROOMS_MEDIATOR_KEY, or --key-file <path>, or --local (rooms/.dev/mediator.key). The key is never an
// argument value and never logged. Logs are state changes and counts only, never answer text.
import { MediatorApi } from "./api.ts";
import { MediatorWorker, ROOM_CALLS_BASE, ROOM_CALLS_PER_SEAT, type WorkerOptions } from "./worker.ts";
import type { Backend } from "./backends/types.ts";
import { MockBackend } from "./backends/mock.ts";
import { MockHostileBackend } from "./backends/mock_hostile.ts";
import { ClaudeCliBackend } from "./backends/claude_cli.ts";
import { XaiBackend } from "./backends/xai.ts";
import { RunLog } from "./backends/runlog.ts";
import { schemaHint } from "./prompts.ts";

export type CliOptions = {
  server: string;
  backend: "mock" | "mock-hostile" | "claude-cli" | "xai";
  followupRounds: number; // --rounds-max: follow-up rounds after round 1 (0..2, default 2, contract v0.2)
  questionsMax: number;
  roundWaitS: number;
  sealWaitS: number;
  consentWaitS: number;
  topK: number;
  once: boolean;
  keyFile?: string;
  local: boolean;
  maxCalls: number; // in-process cap on real model calls (on top of the runs.jsonl cap)
  /** SEC (finding 2): model calls one room may use (--room-calls N); not set = 10 + 4 per present seat. */
  roomCalls?: number;
  /**
   * SEC (finding 2): --total-calls N, set deliberately for a stage: N real model calls for this process, and the
   * development cap of runs.jsonl (40 lines in all) no longer applies. 0 = not set: the development caps stay.
   */
  totalCalls: number;
};

const BACKENDS = ["mock", "mock-hostile", "claude-cli", "xai"] as const;

export function parseArgs(argv: string[]): CliOptions {
  const o: CliOptions = {
    server: "http://127.0.0.1:8787", backend: "mock", followupRounds: 2, questionsMax: 8, roundWaitS: 180, sealWaitS: 90,
    consentWaitS: 300, topK: 5, once: false, local: false, maxCalls: 20, totalCalls: 0,
  };
  const num = (name: string, v: string | undefined, min: number, max: number) => {
    const n = Number(v);
    if (!Number.isInteger(n) || n < min || n > max) throw new Error(`${name} needs an integer from ${min} to ${max}`);
    return n;
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const v = () => argv[++i];
    switch (a) {
      case "--server": o.server = v(); break;
      case "--backend": {
        const b = v();
        if (!(BACKENDS as readonly string[]).includes(b)) throw new Error(`--backend must be one of ${BACKENDS.join(", ")}`);
        o.backend = b as CliOptions["backend"];
        break;
      }
      case "--rounds-max": o.followupRounds = num(a, v(), 0, 2); break;
      case "--questions-max": o.questionsMax = num(a, v(), 0, 20); break;
      case "--round-wait": o.roundWaitS = num(a, v(), 1, 3600); break;
      case "--seal-wait": o.sealWaitS = num(a, v(), 1, 3600); break;
      case "--consent-wait": o.consentWaitS = num(a, v(), 1, 86400); break;
      case "--top-k": o.topK = num(a, v(), 1, 20); break;
      case "--max-calls": o.maxCalls = num(a, v(), 0, 20); break;
      case "--room-calls": o.roomCalls = num(a, v(), 0, 500); break;
      case "--total-calls": o.totalCalls = num(a, v(), 1, 100000); break;
      case "--once": o.once = true; break;
      case "--local": o.local = true; break;
      case "--key-file": o.keyFile = v(); break;
      case "--key":
        throw new Error("The mediator key is never an argument: use env ROOMS_MEDIATOR_KEY, --key-file or --local.");
      case "--": break;
      default:
        throw new Error(`Unknown argument ${a.startsWith("--") ? a : "(value)"}`);
    }
  }
  const host = new URL(o.server).hostname;
  if (o.local && host !== "127.0.0.1" && host !== "localhost") throw new Error("--local works only with a 127.0.0.1 server");
  return o;
}

export function workerOptions(o: CliOptions): WorkerOptions {
  return {
    roundsMax: 1 + o.followupRounds, questionsMax: o.questionsMax, roundWaitMs: o.roundWaitS * 1000, sealWaitMs: o.sealWaitS * 1000,
    consentWaitMs: o.consentWaitS * 1000, topK: o.topK, ...(o.roomCalls !== undefined ? { roomCallsMax: o.roomCalls } : {}),
  };
}

export function makeBackend(name: CliOptions["backend"], maxCalls = 20, runlog?: RunLog, totalCalls = 0): Backend {
  // With --total-calls the operator's own number is the cap and the development cap of runs.jsonl is off; without it
  // the development caps stay as they were (a call is still appended to runs.jsonl in both cases).
  const log = runlog ?? (totalCalls > 0 ? new RunLog(undefined, totalCalls, Infinity) : new RunLog(undefined, maxCalls));
  switch (name) {
    case "mock": return new MockBackend();
    case "mock-hostile": return new MockHostileBackend();
    case "claude-cli": return new ClaudeCliBackend("sonnet", { runlog: log, schemaHint });
    case "xai": return new XaiBackend("grok-4", { runlog: log, schemaHint });
  }
}

export async function readKey(o: CliOptions): Promise<string> {
  const env = Deno.env.get("ROOMS_MEDIATOR_KEY");
  if (env && env.length >= 16) return env;
  const path = o.keyFile ?? (o.local ? new URL("../.dev/mediator.key", import.meta.url) : undefined);
  if (!path) throw new Error("No mediator key: set ROOMS_MEDIATOR_KEY, or pass --key-file <path>, or --local for the dev server.");
  const k = (await Deno.readTextFile(path)).trim();
  if (k.length < 16) throw new Error("The key file is empty or too short.");
  return k;
}

async function main() {
  let o: CliOptions;
  try {
    o = parseArgs(Deno.args);
  } catch (e) {
    console.error(`mediator: ${(e as Error).message}`);
    Deno.exit(2);
  }
  const key = await readKey(o);
  const worker = new MediatorWorker(new MediatorApi(o.server, key), makeBackend(o.backend, o.maxCalls, undefined, o.totalCalls), workerOptions(o));
  const ac = new AbortController();
  Deno.addSignalListener("SIGINT", () => ac.abort());
  console.error(JSON.stringify({ event: "mediator_start", server: o.server, backend: o.backend, follow_up_rounds: o.followupRounds, once: o.once, room_calls: o.roomCalls ?? `${ROOM_CALLS_BASE} + ${ROOM_CALLS_PER_SEAT} per seat`, total_calls: o.totalCalls || null }));
  if (o.once) {
    // Work until no room this worker holds is left open (after at least one room was seen).
    let seen = false;
    while (!ac.signal.aborted) {
      try {
        await worker.tick(ac.signal);
      } catch (e) {
        console.error(JSON.stringify({ event: "poll_error", kind: e instanceof Error ? e.name : "error" }));
        await new Promise((r) => setTimeout(r, 1000));
      }
      if (worker.openRooms() > 0) seen = true;
      if (seen && worker.openRooms() === 0) break;
    }
    await worker.drain();
  } else {
    await worker.run(ac.signal);
  }
  console.error(JSON.stringify({ event: "mediator_stop", ...worker.stats, keys_held: worker.vault.size() }));
}

if (import.meta.main) await main();
