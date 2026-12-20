// A minimal HTTP client for the ContextBridge room service, for what an integrating marketplace needs:
// create a room as host, read its status, start it, read the host's result when it is ready.
// Written from docs/ROOMS_CONTRACT.md and rooms/DESIGN.md section 4:
//   POST /rooms {title, goal, template, host_name}            -> {code, join_url, host_seat, host_seat_id, share_sentence, next}
//   GET  /rooms/{code}                                        -> {code, title, template, state, participants, joined_names, progress, mediator_ready, expires_at}
//   POST /rooms/{code}/start            (Bearer host seat)    -> {state, next}
//   GET  /seat/result                   (Bearer host seat)    -> {state, result?: {for_you, shared?, generated_at}, next}
// The server base is a parameter with no default. The host seat token is kept in a private field of the object, in
// memory only: it is never returned, printed, logged or written to a file. Errors never carry it either.
// The one way it leaves the object: spawnWithSeat() puts it into the environment of ONE child process (the buyer's own
// headless agent, `cb join --seat-token-env`), which reads it once and removes it from its environment.

import { spawn } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { closeSync, openSync, readFileSync, writeFileSync } from "node:fs";

export type RoomStatus = { code: string; state: string; participants: number; joined_names: string[]; progress: number; mediator_ready: boolean };
export type RoomResult = { state: string; result: { for_you: string; shared: string; generated_at: string } | null };

export class RoomsError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const MAX = { title: 120, goal: 2000, host_name: 30 };
// The server's display-name rule (rooms/deploy/functions/rooms/core.ts NAME_RE, nameProblem): one to three words of
// letters, inside a word also ' and -, at most 30 characters, letters of one alphabet only, no digits or other signs.
const NAME_RE = /^\p{L}[\p{L}\p{M}'-]*(?: \p{L}[\p{L}\p{M}'-]*){0,2}$/u;
const SCRIPTS = [/\p{Script=Latin}/u, /\p{Script=Cyrillic}/u, /\p{Script=Greek}/u];
/** Why the room service would refuse this display name, or null. Checked before any call. */
export function nameProblem(name: string): string | null {
  if (typeof name !== "string" || [...name].length < 1 || [...name].length > MAX.host_name || !NAME_RE.test(name)) {
    return `"${String(name).slice(0, 40)}" is not a display name the room service accepts: one to three words of letters (inside a word also ' and -), at most ${MAX.host_name} characters, no digits, brackets or other signs`;
  }
  if (SCRIPTS.filter((r) => r.test(name)).length > 1) return `"${name}" mixes alphabets; the room service refuses that`;
  return null;
}
const ENV_RE = /^[A-Z_][A-Z0-9_]{0,63}$/;
const TEMPLATES = ["teammate_match", "shortlist", "service_fit", "open"];

export class RoomsHost {
  readonly base: string;
  code: string | null = null;
  joinUrl: string | null = null;
  shareSentence: string | null = null;
  #token: string | null = null;
  #fetch: typeof fetch;

  constructor(base: string, o: { fetch?: typeof fetch } = {}) {
    if (typeof base !== "string" || !/^https?:\/\/[^\s]+$/.test(base)) throw new Error("The room server base must be an http(s) URL; there is no default.");
    this.base = base.replace(/\/+$/, "");
    this.#fetch = o.fetch ?? fetch;
  }

  /** Whether this object holds a host seat. The token itself is never exposed. */
  get hasHostSeat() {
    return this.#token !== null;
  }

  private async call(method: string, path: string, body?: unknown, auth = false): Promise<Record<string, unknown>> {
    const headers: Record<string, string> = { accept: "application/json" };
    if (body !== undefined) headers["content-type"] = "application/json";
    if (auth) {
      if (!this.#token) throw new Error("No host seat: create the room first.");
      headers.authorization = `Bearer ${this.#token}`;
    }
    const res = await this.#fetch(this.base + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    let data: Record<string, unknown> = {};
    try {
      data = (await res.json()) as Record<string, unknown>;
    } catch {
      // not JSON
    }
    if (!res.ok) {
      const e = (data.error ?? {}) as { code?: unknown; message?: unknown };
      throw new RoomsError(res.status, String(e.code ?? "http_error").slice(0, 60), `Room service: HTTP ${res.status} ${String(e.code ?? "")} ${String(e.message ?? "").slice(0, 200)}`.trim());
    }
    return data;
  }

  async createRoom(p: { title: string; goal: string; template: string; hostName: string; createKey?: string }): Promise<{ code: string; join_url: string | null; share_sentence: string | null }> {
    if (this.#token) throw new Error("This host object already holds a room.");
    if (!TEMPLATES.includes(p.template)) throw new Error(`template: one of ${TEMPLATES.join(", ")}`);
    if (!p.title || p.title.length > MAX.title) throw new Error(`title: 1 to ${MAX.title} characters`);
    if (!p.goal || p.goal.length > MAX.goal) throw new Error(`goal: 1 to ${MAX.goal} characters`);
    const bad = nameProblem(p.hostName);
    if (bad) throw new Error(`host name: ${bad}`);
    const body: Record<string, unknown> = { title: p.title, goal: p.goal, template: p.template, host_name: p.hostName };
    if (p.createKey) body.create_key = p.createKey;
    const d = await this.call("POST", "/rooms", body);
    if (typeof d.code !== "string" || typeof d.host_seat !== "string") throw new RoomsError(502, "bad_response", "The room service answered without a room code or host seat.");
    this.#token = d.host_seat;
    this.code = d.code;
    this.joinUrl = typeof d.join_url === "string" ? d.join_url : null;
    this.shareSentence = typeof d.share_sentence === "string" ? d.share_sentence : null;
    return { code: this.code, join_url: this.joinUrl, share_sentence: this.shareSentence };
  }

  async status(code = this.code): Promise<RoomStatus> {
    if (!code) throw new Error("No room code.");
    const d = await this.call("GET", `/rooms/${encodeURIComponent(code)}`);
    return {
      code: String(d.code ?? code),
      state: String(d.state ?? "unknown"),
      participants: Number(d.participants ?? 0),
      joined_names: Array.isArray(d.joined_names) ? d.joined_names.map(String).slice(0, 50) : [],
      progress: Number(d.progress ?? 0),
      mediator_ready: d.mediator_ready === true,
    };
  }

  async start(): Promise<string> {
    const d = await this.call("POST", `/rooms/${encodeURIComponent(this.code ?? "")}/start`, {}, true);
    return String(d.state ?? "unknown");
  }

  async result(): Promise<RoomResult> {
    const d = await this.call("GET", "/seat/result", undefined, true);
    const r = d.result as { for_you?: unknown; shared?: unknown; generated_at?: unknown } | undefined;
    return {
      state: String(d.state ?? "unknown"),
      result: r ? { for_you: typeof r.for_you === "string" ? r.for_you : "", shared: typeof r.shared === "string" ? r.shared : "", generated_at: String(r.generated_at ?? "") } : null,
    };
  }

  /**
   * Starts one child process that holds the host seat: the token goes ONLY into that child's environment, under
   * `envName`; nothing of it is in the arguments. The child's stdout and stderr go to `logFile`, never to the screen.
   */
  spawnWithSeat(command: string, args: string[], o: { cwd: string; envName: string; logFile: string }): ChildProcess {
    if (!this.#token) throw new Error("No host seat: create the room first.");
    if (!ENV_RE.test(o.envName)) throw new Error("envName: an environment variable name");
    return spawnLogged(command, args, { cwd: o.cwd, logFile: o.logFile, env: { [o.envName]: this.#token }, drop: [o.envName] });
  }

  /** Belt and braces: replaces the host token in a file (a child's log) if it ever got there. Returns whether it did. */
  scrubFile(path: string): boolean {
    if (!this.#token) return false;
    let text: string;
    try {
      text = readFileSync(path, "utf8");
    } catch {
      return false;
    }
    if (!text.includes(this.#token)) return false;
    writeFileSync(path, text.split(this.#token).join("[redacted]"));
    return true;
  }

  /** Waits until `participants` seats (host included) have joined and the mediator is ready, then starts the room. */
  async startWhenJoined(participants: number, o: { timeoutMs?: number; pollMs?: number; onStatus?: (s: RoomStatus) => void } = {}): Promise<string> {
    const until = Date.now() + (o.timeoutMs ?? 15 * 60_000);
    for (;;) {
      const s = await this.status();
      o.onStatus?.(s);
      if (s.state !== "open") return s.state;
      if (s.participants >= participants && s.mediator_ready) return this.start();
      if (Date.now() > until) throw new Error("Timed out waiting for the agents to join.");
      await new Promise((r) => setTimeout(r, o.pollMs ?? 3000));
    }
  }

  /** Polls the host's result until it exists. */
  async waitForResult(o: { timeoutMs?: number; pollMs?: number; onStatus?: (s: RoomStatus) => void } = {}): Promise<RoomResult> {
    const until = Date.now() + (o.timeoutMs ?? 30 * 60_000);
    for (;;) {
      const r = await this.result();
      if (r.result) return r;
      if (o.onStatus) o.onStatus(await this.status());
      if (Date.now() > until) throw new Error("Timed out waiting for the room's result.");
      await new Promise((res) => setTimeout(res, o.pollMs ?? 5000));
    }
  }
}

/** Starts a child with stdout and stderr appended to `logFile` (never the screen) and stdin closed. */
export function spawnLogged(command: string, args: string[], o: { cwd: string; logFile: string; env?: Record<string, string>; drop?: string[] }): ChildProcess {
  const env: Record<string, string | undefined> = { ...process.env };
  for (const k of o.drop ?? []) delete env[k];
  Object.assign(env, o.env ?? {});
  const fd = openSync(o.logFile, "a", 0o600);
  try {
    return spawn(command, args, { cwd: o.cwd, env, stdio: ["ignore", fd, fd] });
  } finally {
    closeSync(fd);
  }
}
