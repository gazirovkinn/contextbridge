// Mediator CLI (DESIGN 7): `deno task mediator -- [--server BASE] [--backend mock|mock-hostile|claude-cli|xai|anthropic] ...`
// anthropic: the Claude API key comes only from env ROOMS_ANTHROPIC_API_KEY (read once at start, then removed from the
// process environment). See rooms/ops/RUNBOOK.md for --model-map, --max-usd, --usage-file and --runs-file.
// Key: env ROOMS_MEDIATOR_KEY, or --key-file <path>, or --local (rooms/.dev/mediator.key). The key is never an
// argument value and never logged. Logs are state changes and counts only, never answer text.
import { MediatorApi } from "./api.ts";
import { MediatorWorker, ROOM_CALLS_BASE, ROOM_CALLS_PER_SEAT, type WorkerOptions } from "./worker.ts";
import type { Backend } from "./backends/types.ts";
import { MockBackend } from "./backends/mock.ts";
import { MockHostileBackend } from "./backends/mock_hostile.ts";
import { ClaudeCliBackend } from "./backends/claude_cli.ts";
import { XaiBackend } from "./backends/xai.ts";
import { AnthropicBackend, DEFAULT_MODEL_MAP, KEY_ENV, parseModelMap, UsageMeter } from "./backends/anthropic.ts";
import { RunLog } from "./backends/runlog.ts";
import { schemaHint } from "./prompts.ts";
import { LogFile } from "./logfile.ts";
import { type GuardProfile, parseGuardProfile, profileLabel, profileTable } from "./guards.ts";
import { TranscriptWriter } from "./transcript.ts";

export type CliOptions = {
  server: string;
  backend: "mock" | "mock-hostile" | "claude-cli" | "xai" | "anthropic";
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
  /** v6: --log-file <path>: every log event is also appended there as one masked JSON line, written at once. */
  logFile?: string;
  /** anthropic: --model-map purpose=model,...,default=model (aliases haiku, sonnet, opus); unset = DEFAULT_MODEL_MAP. */
  modelMap: Record<string, string>;
  /**
   * anthropic: --max-usd N. When the estimated spend (this month, or since start without --usage-file) reaches N, the
   * worker takes no new room; rooms it already holds finish. At HARD_FACTOR x N no request is sent at all.
   */
  maxUsd: number;
  /** anthropic: --usage-file <path>: running totals (numbers only) kept across restarts, reset each calendar month. */
  usageFile?: string;
  /** --runs-file <path>: where the per-call run log is appended (default rooms/runs.jsonl). */
  runsFile?: string;
  /** v11: --guard strict|shadow|open plus --guards name=on|shadow|off,... (guards.ts). Default strict. */
  guards: GuardProfile;
  /** v11 (testing phase): --transcript-dir DIR: one plaintext JSONL file per room. Off by default. */
  transcriptDir?: string;
  /** v11: --transcript-summaries: a summary of at most 20 words per question and answer in the transcript. */
  transcriptSummaries: boolean;
};

/** Default of --max-usd: the owner's budget is about 15 USD; new rooms stop at 12, every request at 12 x 1.25 = 15. */
export const DEFAULT_MAX_USD = 12;
export const HARD_FACTOR = 1.25;

const BACKENDS = ["mock", "mock-hostile", "claude-cli", "xai", "anthropic"] as const;

export function parseArgs(argv: string[]): CliOptions {
  const o: CliOptions = {
    server: "http://127.0.0.1:8787", backend: "mock", followupRounds: 2, questionsMax: 8, roundWaitS: 180, sealWaitS: 90,
    consentWaitS: 300, topK: 5, once: false, local: false, maxCalls: 20, totalCalls: 0, modelMap: { ...DEFAULT_MODEL_MAP },
    maxUsd: DEFAULT_MAX_USD, guards: parseGuardProfile("strict"), transcriptSummaries: false,
  };
  let guardName = "strict", guardOverrides = "";
  const path = (name: string, p: string | undefined) => {
    if (!p || p.startsWith("--")) throw new Error(`${name} needs a path`);
    return p;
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
      case "--log-file": {
        const p = v();
        if (!p || p.startsWith("--")) throw new Error("--log-file needs a path");
        o.logFile = p;
        break;
      }
      case "--model-map": o.modelMap = parseModelMap(v() ?? ""); break;
      case "--max-usd": {
        const n = Number(v());
        if (!Number.isFinite(n) || n <= 0 || n > 10000) throw new Error("--max-usd needs a number above 0 and at most 10000");
        o.maxUsd = n;
        break;
      }
      case "--usage-file": o.usageFile = path(a, v()); break;
      case "--runs-file": o.runsFile = path(a, v()); break;
      case "--guard": guardName = v() ?? ""; break;
      case "--guards": guardOverrides = v() ?? ""; break;
      case "--transcript-dir": o.transcriptDir = path(a, v()); break;
      case "--transcript-summaries": o.transcriptSummaries = true; break;
      case "--key":
        throw new Error("The mediator key is never an argument: use env ROOMS_MEDIATOR_KEY, --key-file or --local.");
      case "--": break;
      default:
        throw new Error(`Unknown argument ${a.startsWith("--") ? a : "(value)"}`);
    }
  }
  o.guards = parseGuardProfile(guardName, guardOverrides);
  if (o.transcriptSummaries && !o.transcriptDir) throw new Error("--transcript-summaries needs --transcript-dir");
  const host = new URL(o.server).hostname;
  if (o.local && host !== "127.0.0.1" && host !== "localhost") throw new Error("--local works only with a 127.0.0.1 server");
  return o;
}

/** v6: the worker's log sink: stderr as before, plus the log file (masked, one line per event) when one is given. */
export function logSink(file?: LogFile): (e: Record<string, unknown>) => void {
  return (e) => {
    const line = { ts: new Date().toISOString(), ...e };
    console.error(JSON.stringify(line));
    file?.write(line);
  };
}

export function workerOptions(o: CliOptions, file?: LogFile, allowRoom?: (code: string) => boolean): WorkerOptions {
  return {
    log: logSink(file), ...(allowRoom ? { allowRoom } : {}),
    roundsMax: 1 + o.followupRounds, questionsMax: o.questionsMax, roundWaitMs: o.roundWaitS * 1000, sealWaitMs: o.sealWaitS * 1000,
    consentWaitMs: o.consentWaitS * 1000, topK: o.topK, ...(o.roomCalls !== undefined ? { roomCallsMax: o.roomCalls } : {}),
    guards: o.guards, ...(o.transcriptDir ? { transcript: new TranscriptWriter(o.transcriptDir), summaries: o.transcriptSummaries } : {}),
  };
}

export type AnthropicSetup = { apiKey: string; modelMap?: Record<string, string>; meter?: UsageMeter; hardUsd?: number; onUsage?: (e: Record<string, unknown>) => void };

export function makeBackend(name: CliOptions["backend"], maxCalls = 20, runlog?: RunLog, totalCalls = 0, extra: { runsFile?: string; anthropic?: AnthropicSetup } = {}): Backend {
  // With --total-calls the operator's own number is the cap and the development cap of runs.jsonl is off; without it
  // the development caps stay as they were (a call is still appended to runs.jsonl in both cases).
  const log = runlog ?? (totalCalls > 0 ? new RunLog(extra.runsFile, totalCalls, Infinity) : new RunLog(extra.runsFile, maxCalls));
  switch (name) {
    case "mock": return new MockBackend();
    case "mock-hostile": return new MockHostileBackend();
    case "claude-cli": return new ClaudeCliBackend("sonnet", { runlog: log, schemaHint });
    case "xai": return new XaiBackend("grok-4", { runlog: log, schemaHint });
    case "anthropic": {
      if (!extra.anthropic) throw new Error(`The anthropic backend needs a key: set env ${KEY_ENV}.`);
      return new AnthropicBackend({ ...extra.anthropic, runlog: log, schemaHint });
    }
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
  // The Claude API key is checked first, so a missing key is the first and only error the operator sees.
  let apiKey: string | undefined;
  if (o.backend === "anthropic") {
    apiKey = Deno.env.get(KEY_ENV);
    if (!apiKey || apiKey.trim().length < 16) {
      console.error(`mediator: the anthropic backend needs the Claude API key in env ${KEY_ENV} (it is never an argument). Nothing was started.`);
      Deno.exit(2);
    }
    apiKey = apiKey.trim();
    Deno.env.delete(KEY_ENV); // nothing started later by this process inherits it
  }
  const key = await readKey(o);
  const file = o.logFile ? LogFile.open(o.logFile) : undefined;
  // The three lines of main itself go to stderr exactly as before; the file gets them with a time stamp.
  const log = (e: Record<string, unknown>) => {
    console.error(JSON.stringify(e));
    file?.write({ ts: new Date().toISOString(), ...e });
  };
  let allowRoom: ((code: string) => boolean) | undefined;
  let anthropic: AnthropicSetup | undefined;
  if (apiKey) {
    const meter = new UsageMeter(o.usageFile);
    let capLogged = false;
    // The soft stop: no new room once the estimate reaches --max-usd (rooms already held finish).
    allowRoom = () => {
      const below = meter.usd < o.maxUsd;
      if (!below && !capLogged) log({ event: "spend_cap_reached", usd_total: Math.round(meter.usd * 100) / 100, max_usd: o.maxUsd });
      capLogged = !below;
      return below;
    };
    anthropic = { apiKey, modelMap: o.modelMap, meter, hardUsd: o.maxUsd * HARD_FACTOR, onUsage: logSink(file) };
  }
  const backend = makeBackend(o.backend, o.maxCalls, undefined, o.totalCalls, { runsFile: o.runsFile, anthropic });
  const worker = new MediatorWorker(new MediatorApi(o.server, key), backend, workerOptions(o, file, allowRoom));
  const ac = new AbortController();
  Deno.addSignalListener("SIGINT", () => ac.abort());
  console.error(profileTable(o.guards));
  if (o.transcriptDir) console.error(`TRANSCRIPT ON: every participant's answers are written in plaintext to ${o.transcriptDir} (testing only; tell the testers).`);
  log({ event: "mediator_start", guard_profile: profileLabel(o.guards), guards: o.guards.modes, transcript: !!o.transcriptDir, transcript_summaries: o.transcriptSummaries, server: o.server, backend: o.backend, follow_up_rounds: o.followupRounds, once: o.once, room_calls: o.roomCalls ?? `${ROOM_CALLS_BASE} + ${ROOM_CALLS_PER_SEAT} per seat`, total_calls: o.totalCalls || null, ...(apiKey ? { model_map: o.modelMap, max_usd: o.maxUsd, hard_usd: o.maxUsd * HARD_FACTOR, usage_file: !!o.usageFile } : {}) });
  if (o.once) {
    // Work until no room this worker holds is left open (after at least one room was seen).
    let seen = false;
    while (!ac.signal.aborted) {
      try {
        await worker.tick(ac.signal);
      } catch (e) {
        log({ event: "poll_error", kind: e instanceof Error ? e.name : "error" });
        await new Promise((r) => setTimeout(r, 1000));
      }
      if (worker.openRooms() > 0) seen = true;
      if (seen && worker.openRooms() === 0) break;
    }
    await worker.drain();
  } else {
    await worker.run(ac.signal);
  }
  log({ event: "mediator_stop", ...worker.stats, keys_held: worker.vault.size() });
  file?.close();
}

if (import.meta.main) await main();
