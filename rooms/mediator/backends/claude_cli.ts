// `claude -p` backend in clean headless mode, ported from context-bridge/contextbridge/backends/claude_cli.py:
//   claude -p --model sonnet --output-format json --system-prompt <system> --tools "" --setting-sources ""
//          --strict-mcp-config --no-session-persistence --disable-slash-commands
// Prompt on stdin (nothing in argv but the system prompt, nothing in `ps` of the data), cwd = a fresh empty temp
// directory (no CLAUDE.md or project config is found), JSON envelope parsed, every attempt appended to runs.jsonl.
import { type Backend, type ModelRequest, type ModelResponse, OUTPUT_RULE, parseJsonLoose, renderPrompt } from "./types.ts";
import { RunLog } from "./runlog.ts";

export type CommandRunner = (args: { exe: string; argv: string[]; stdin: string; cwd: string; timeoutMs: number }) => Promise<{
  code: number;
  stdout: string;
  stderr: string;
}>;

export function buildArgs(system: string, model: string): string[] {
  return [
    "-p", "--model", model, "--output-format", "json", "--system-prompt", system, "--tools", "", "--setting-sources", "",
    "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands",
  ];
}

/**
 * SEC (finding 13): the child gets a cleared environment with only what the CLI needs to start and to sign in.
 * The mediator key (ROOMS_MEDIATOR_KEY), Supabase keys and every other variable of the worker stay out of it.
 */
const CHILD_ENV = ["PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TERM", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"];
export function childEnv(parent: Record<string, string>): Record<string, string> {
  const env: Record<string, string> = {};
  for (const [k, v] of Object.entries(parent)) {
    if (CHILD_ENV.includes(k) || /^(ANTHROPIC|CLAUDE)_[A-Z0-9_]+$/.test(k)) env[k] = v;
  }
  env.CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = "1";
  return env;
}

export const denoRunner: CommandRunner = async ({ exe, argv, stdin, cwd, timeoutMs }) => {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const child = new Deno.Command(exe, { args: argv, cwd, stdin: "piped", stdout: "piped", stderr: "piped", signal: ac.signal, clearEnv: true, env: childEnv(Deno.env.toObject()) }).spawn();
    const w = child.stdin.getWriter();
    await w.write(new TextEncoder().encode(stdin));
    await w.close();
    const out = await child.output();
    return { code: out.code, stdout: new TextDecoder().decode(out.stdout), stderr: new TextDecoder().decode(out.stderr) };
  } finally {
    clearTimeout(timer);
  }
};

export type Envelope = { result?: string; is_error?: boolean; usage?: Record<string, number>; total_cost_usd?: number; type?: string };

export function parseEnvelope(stdout: string): Envelope {
  try {
    let env = JSON.parse(stdout);
    if (Array.isArray(env)) env = [...env].reverse().find((e) => e && e.type === "result") ?? {};
    return env && typeof env === "object" ? env : {};
  } catch {
    return {};
  }
}

export class ClaudeCliBackend implements Backend {
  readonly name = "claude-cli";
  constructor(
    readonly model = "sonnet",
    private opts: { runlog?: RunLog; runner?: CommandRunner; exe?: string; timeoutMs?: number; runId?: string; schemaHint?: (purpose: string) => string } = {},
  ) {}

  /** Raw call: system + user text -> parsed JSON. Used by the mediator (via complete) and by the participant agent. */
  async call(system: string, prompt: string, purpose: string): Promise<ModelResponse> {
    const runlog = this.opts.runlog ?? new RunLog();
    await runlog.reserve(this.name); // throws BudgetExceeded before anything runs
    const t0 = performance.now();
    let ok = false;
    let data: unknown;
    let error: string | undefined;
    let env: Envelope = {};
    const tmp = await Deno.makeTempDir({ prefix: "cbr-claude-" });
    try {
      const out = await (this.opts.runner ?? denoRunner)({
        exe: this.opts.exe ?? "claude",
        argv: buildArgs(`${system}\n\n${OUTPUT_RULE}`, this.model),
        stdin: prompt,
        cwd: tmp,
        timeoutMs: this.opts.timeoutMs ?? 240_000,
      });
      env = parseEnvelope(out.stdout);
      const text = env.result ?? "";
      if (out.code !== 0 || env.is_error) {
        error = `claude exited ${out.code}${env.is_error ? " (is_error)" : ""}`;
      } else {
        data = parseJsonLoose(text);
        if (data && typeof data === "object") ok = true;
        else error = "model output is not a JSON object";
      }
    } catch (e) {
      error = e instanceof Error ? `${e.name}` : "error";
    } finally {
      // Remove only the temp directory this call created.
      if (tmp.includes("cbr-claude-")) await Deno.remove(tmp, { recursive: true }).catch(() => {});
      const seconds = Math.round((performance.now() - t0) / 10) / 100;
      const u = env.usage ?? {};
      const tin = env.usage ? (u.input_tokens ?? 0) + (u.cache_creation_input_tokens ?? 0) + (u.cache_read_input_tokens ?? 0) : undefined;
      await runlog.record({
        ts: new Date().toISOString(), engine: this.name, model: this.model, purpose, ok, seconds,
        tokens_in: tin, tokens_out: u.output_tokens, cost_usd: env.total_cost_usd, run_id: this.opts.runId, error,
      });
    }
    const seconds = Math.round((performance.now() - t0) / 10) / 100;
    return { ok, data, error, seconds, engine: this.name, model: this.model };
  }

  complete(req: ModelRequest): Promise<ModelResponse> {
    const hint = this.opts.schemaHint?.(req.purpose) ?? "";
    return this.call(req.system, renderPrompt(req, hint), req.purpose);
  }
}
