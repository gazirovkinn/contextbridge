// Every real model call is appended to rooms/runs.jsonl (or --runs-file): { ts, engine, model, purpose, ok, seconds, tokens? }.
// Newer optional fields (cache_write, cache_read, usd_total, attempts) are only added; old readers ignore them.
// Hard cap in code: a claude-cli call is refused when the file already holds CAP claude-cli lines.

export const CAP_CLAUDE_CLI = 40; // project cap, raised from 20 by the main session on 14.12 (was 80 in DESIGN 7.7); never beyond
export const DEFAULT_RUNLOG = new URL("../../runs.jsonl", import.meta.url);

export class BudgetExceeded extends Error {
  constructor(msg: string) {
    super(msg);
    this.name = "BudgetExceeded";
  }
}

export type RunLine = {
  ts: string;
  engine: string;
  model: string;
  purpose: string;
  ok: boolean;
  seconds: number;
  tokens_in?: number;
  tokens_out?: number;
  cost_usd?: number;
  /** anthropic backend: prompt tokens written to / read from the prompt cache (also counted in tokens_in). */
  cache_write?: number;
  cache_read?: number;
  /** anthropic backend: estimated USD spent this month after this call (UsageMeter). */
  usd_total?: number;
  /** anthropic backend: HTTP requests sent for this call (retries on 429/529/5xx included). */
  attempts?: number;
  run_id?: string;
  error?: string;
};

export class RunLog {
  /** In-process cap on top of the file cap (for example 30 for one live run). */
  private calls = 0;
  constructor(public path: string | URL = DEFAULT_RUNLOG, public maxCallsThisProcess = Infinity, public cap = CAP_CLAUDE_CLI) {}

  async countEngine(engine: string): Promise<number> {
    let text = "";
    try {
      text = await Deno.readTextFile(this.path);
    } catch (e) {
      if (e instanceof Deno.errors.NotFound) return 0;
      throw e;
    }
    let n = 0;
    for (const line of text.split("\n")) {
      if (!line.trim()) continue;
      try {
        if (JSON.parse(line).engine === engine) n++;
      } catch { /* a broken line still counts as a call, to be safe */ n++; }
    }
    return n;
  }

  /** Throws before anything runs if a cap is reached. */
  async reserve(engine: string): Promise<void> {
    if (this.calls >= this.maxCallsThisProcess) throw new BudgetExceeded(`process call cap ${this.maxCallsThisProcess} reached`);
    if (engine === "claude-cli") {
      const n = await this.countEngine(engine);
      if (n >= this.cap) throw new BudgetExceeded(`runs.jsonl already holds ${n} claude-cli lines (cap ${this.cap})`);
    }
    this.calls++;
  }

  async record(line: RunLine): Promise<void> {
    await Deno.writeTextFile(this.path, JSON.stringify(line) + "\n", { append: true, create: true });
  }

  used(): number {
    return this.calls;
  }
}
