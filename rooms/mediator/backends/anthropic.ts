// Claude API backend: POST /v1/messages over HTTPS with plain `fetch` (no SDK). Built and tested against a local fake
// server only; the builder had no key and made no real call. Facts used here were read on 20.12.2026 in the Claude
// platform docs (pages named next to each fact; the runbook rooms/ops/RUNBOOK.md lists them with quotes).
//
// Safety rules of this file:
// - The key is handed in by main.ts (read once from env ROOMS_ANTHROPIC_API_KEY). It lives in a private field, goes
//   only into the Authorization header, and is never logged, written, or put into an error. Errors are code words
//   (http_429, timeout, refusal ...); response bodies are never copied into a log or an error.
// - One worker call = one `complete()`. Inside it, only requests the API refused before doing work (429, 529, 5xx,
//   a network failure) are retried, at most `maxRetries` times. A timeout is not retried here: the worker's own single
//   retry and fallback take over, inside the room's call budget.
// - Every answered request is priced from PRICES and added to the UsageMeter; past `hardUsd` no request is sent.
import { type Backend, type ModelRequest, type ModelResponse, OUTPUT_RULE, parseJsonLoose, renderPrompt } from "./types.ts";
import { BudgetExceeded, RunLog } from "./runlog.ts";
import { jsonSchemaFor } from "./anthropic_schemas.ts";

/** Name of the environment variable that holds the API key (not ANTHROPIC_API_KEY: the claude CLI would pick that up). */
export const KEY_ENV = "ROOMS_ANTHROPIC_API_KEY";
export const API_BASE = "https://api.anthropic.com";
/** "API versions" page: send anthropic-version 2026-10-21; that version refuses temperature/top_p/top_k (we send none). */
export const API_VERSION = "2026-10-21";

// ------------------------------------------------------------------ prices (USD per million tokens)

/** The day the prices below were read on the "Pricing" and "Models overview" pages. Change both together. */
export const PRICES_VERIFIED = "2026-12-20";
export type Price = { in: number; out: number; cacheRead: number; long?: { above: number; in: number; out: number } };
export const PRICES: Record<string, Price> = {
  // Haiku 5.5: $0.10 / $0.50 for a prompt of up to 100k tokens, $0.50 / $2.50 above; cache read 0.1x.
  "claude-haiku-5-5": { in: 0.10, out: 0.50, cacheRead: 0.10, long: { above: 100_000, in: 0.50, out: 2.50 } },
  // Sonnet 5.5 and Opus 5.5: cache reads 0.05x of the input price.
  "claude-sonnet-5-5": { in: 2, out: 10, cacheRead: 0.05 },
  "claude-opus-5-5": { in: 4, out: 20, cacheRead: 0.05 },
};
/** A 5-minute cache write costs 1.25x the input price (Prompt caching page). */
export const CACHE_WRITE = 1.25;
export const MODEL_ALIASES: Record<string, string> = { haiku: "claude-haiku-5-5", sonnet: "claude-sonnet-5-5", opus: "claude-opus-5-5" };

export type Usage = { input_tokens?: number; output_tokens?: number; cache_creation_input_tokens?: number; cache_read_input_tokens?: number };

/** Estimated cost of one answered request. input_tokens counts only the tokens after the last cache breakpoint. */
export function costUsd(model: string, u: Usage): number {
  const p = PRICES[model];
  if (!p) return 0;
  const tin = u.input_tokens ?? 0, cw = u.cache_creation_input_tokens ?? 0, cr = u.cache_read_input_tokens ?? 0, out = u.output_tokens ?? 0;
  // The long-context tier is chosen by the whole prompt, cache reads and writes included (Pricing page).
  const long = p.long && tin + cw + cr > p.long.above;
  const pin = long ? p.long!.in : p.in, pout = long ? p.long!.out : p.out;
  return (tin * pin + cw * pin * CACHE_WRITE + cr * pin * p.cacheRead + out * pout) / 1_000_000;
}

// ------------------------------------------------------------------ model per purpose

/** Purposes the worker uses (worker.ts callChecked call sites). */
export const PURPOSES = ["plan", "quarantine", "tm_screen", "tm_final", "sl_criteria", "sl_rank", "sf_fit", "open_conclude"] as const;
/**
 * Default map: the small model for quarantine (one call per seat per round, extraction of a profile from one seat's
 * answers: the bulk of the calls), the stronger model for every reasoning call (plan, screen, verdicts, conclusions).
 */
export const DEFAULT_MODEL_MAP: Record<string, string> = { quarantine: "claude-haiku-5-5", default: "claude-sonnet-5-5" };

/** `plan=sonnet,quarantine=claude-haiku-5-5,default=sonnet` -> map. Unknown purposes and unpriced models are refused. */
export function parseModelMap(text: string): Record<string, string> {
  const map: Record<string, string> = { ...DEFAULT_MODEL_MAP };
  for (const part of text.split(",").map((x) => x.trim()).filter(Boolean)) {
    const m = part.match(/^([a-z_]+)=([a-z0-9.-]+)$/);
    if (!m) throw new Error(`--model-map entries look like purpose=model (got "${part.slice(0, 40)}")`);
    const [, purpose, raw] = m;
    if (purpose !== "default" && !(PURPOSES as readonly string[]).includes(purpose)) {
      throw new Error(`--model-map: unknown purpose ${purpose} (use ${[...PURPOSES, "default"].join(", ")})`);
    }
    const model = MODEL_ALIASES[raw] ?? raw;
    if (!PRICES[model]) throw new Error(`--model-map: no price for model ${model} (known: ${Object.keys(PRICES).join(", ")}); add it to PRICES first`);
    map[purpose] = model;
  }
  return map;
}

export function modelFor(map: Record<string, string>, purpose: string): string {
  return map[purpose] ?? map.default ?? DEFAULT_MODEL_MAP.default;
}

/**
 * Per-model request settings ("Effort" page). Haiku 5.5: thinking off (allowed at effort high or below), extraction
 * needs no thinking. Sonnet 5.5: "disabled" is refused, so adaptive thinking stays on at medium effort (the default is
 * high). Opus 5.5: thinking cannot be turned off; medium is its default. Thinking tokens bill as output and count
 * toward max_tokens, so max_tokens leaves room for them and is also the worst-case output cost of one call.
 */
export const MODEL_SETTINGS: Record<string, { effort?: string; thinking?: Record<string, string>; maxTokens: number }> = {
  "claude-haiku-5-5": { thinking: { type: "disabled" }, maxTokens: 8_000 },
  "claude-sonnet-5-5": { effort: "medium", maxTokens: 16_000 },
  "claude-opus-5-5": { effort: "medium", maxTokens: 16_000 },
};

// ------------------------------------------------------------------ usage meter

export type UsageState = { month: string; usd: number; calls: number; tokens_in: number; tokens_out: number };

/**
 * Running totals of tokens and estimated USD. With a file, the totals survive a restart and start again at zero in a
 * new calendar month (UTC), like a monthly spend limit in the Console. The file holds numbers only.
 */
export class UsageMeter {
  state: UsageState;
  constructor(private path?: string, private now: () => Date = () => new Date()) {
    this.state = { month: this.month(), usd: 0, calls: 0, tokens_in: 0, tokens_out: 0 };
    if (path) {
      try {
        const s = JSON.parse(Deno.readTextFileSync(path));
        if (s && s.month === this.state.month && typeof s.usd === "number") this.state = { ...this.state, ...s };
      } catch { /* missing or broken file: start from zero */ }
    }
  }
  private month(): string {
    return this.now().toISOString().slice(0, 7);
  }
  get usd(): number {
    if (this.state.month !== this.month()) this.state = { month: this.month(), usd: 0, calls: 0, tokens_in: 0, tokens_out: 0 };
    return this.state.usd;
  }
  add(usd: number, tin: number, tout: number) {
    void this.usd; // roll the month first
    this.state.usd += usd;
    this.state.calls++;
    this.state.tokens_in += tin;
    this.state.tokens_out += tout;
    if (this.path) {
      try {
        const tmp = `${this.path}.tmp`;
        Deno.writeTextFileSync(tmp, JSON.stringify(this.state), { mode: 0o600 });
        Deno.renameSync(tmp, this.path);
      } catch { /* a meter that cannot be saved still counts in memory */ }
    }
  }
}

// ------------------------------------------------------------------ backend

export type AnthropicOptions = {
  apiKey: string;
  modelMap?: Record<string, string>;
  fetch?: typeof fetch;
  baseUrl?: string;
  runlog?: RunLog;
  meter?: UsageMeter;
  /** No request is sent once the meter reaches this (USD). The soft stop for new rooms lives in main.ts. */
  hardUsd?: number;
  timeoutMs?: number;
  maxRetries?: number;
  /** Longest retry-after the backend waits for; a longer one fails the call (the worker falls back). */
  maxRetryAfterS?: number;
  schemaHint?: (purpose: string) => string;
  /** "schema" (default): output_config.format with the purpose's JSON schema; "prompt": the prompt alone, as claude-cli. */
  jsonMode?: "schema" | "prompt";
  /** Purposes whose system prompt is marked for caching (called several times within minutes). */
  cachePurposes?: string[];
  onUsage?: (e: Record<string, unknown>) => void;
  sleep?: (ms: number) => Promise<void>;
};

type Attempt = { status: number; body?: Record<string, unknown>; retryAfterS?: number; shouldRetry?: boolean; text?: string; error?: string };

export class AnthropicBackend implements Backend {
  readonly name = "anthropic";
  readonly model: string;
  #key: string;
  private map: Record<string, string>;
  /** Purposes whose JSON schema the API refused once: sent as prompt-only from then on (logged once). */
  private promptOnly = new Set<string>();

  constructor(private o: AnthropicOptions) {
    if (!o.apiKey || o.apiKey.length < 16) throw new Error(`No Claude API key: set env ${KEY_ENV} (the key is never an argument).`);
    this.#key = o.apiKey;
    this.map = o.modelMap ?? { ...DEFAULT_MODEL_MAP };
    this.model = modelFor(this.map, "default");
  }

  /** Any text that might leave this object passes through here: the key never does. */
  private scrub(t: string): string {
    return t.split(this.#key).join("[key]");
  }

  private async send(body: Record<string, unknown>): Promise<Attempt> {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), this.o.timeoutMs ?? 180_000);
    try {
      const res = await (this.o.fetch ?? fetch)(`${this.o.baseUrl ?? API_BASE}/v1/messages`, {
        method: "POST",
        headers: { "authorization": `Bearer ${this.#key}`, "anthropic-version": API_VERSION, "content-type": "application/json" },
        body: JSON.stringify(body),
        signal: ac.signal,
      });
      const text = await res.text();
      let json: Record<string, unknown> | undefined;
      try {
        json = JSON.parse(text);
      } catch { /* not JSON */ }
      const ra = Number(res.headers.get("retry-after"));
      return {
        status: res.status, body: json, text: res.ok ? undefined : text.slice(0, 2000),
        retryAfterS: res.headers.has("retry-after") && Number.isFinite(ra) ? Math.max(0, ra) : undefined,
        shouldRetry: res.headers.get("x-should-retry") === "false" ? false : undefined,
      };
    } catch (e) {
      return { status: 0, error: ac.signal.aborted ? "timeout" : e instanceof Error && e.name === "TypeError" ? "network" : "fetch_error" };
    } finally {
      clearTimeout(timer);
    }
  }

  async complete(req: ModelRequest): Promise<ModelResponse> {
    const runlog = this.o.runlog ?? new RunLog();
    const meter = this.o.meter;
    if (meter && this.o.hardUsd !== undefined && meter.usd >= this.o.hardUsd) {
      throw new BudgetExceeded(`estimated spend ${meter.usd.toFixed(2)} USD reached the hard stop ${this.o.hardUsd} USD`);
    }
    await runlog.reserve(this.name); // throws BudgetExceeded before anything is sent
    const model = modelFor(this.map, req.purpose);
    const set = MODEL_SETTINGS[model] ?? { maxTokens: 8_000 };
    const schema = jsonSchemaFor(req.purpose);
    let useSchema = (this.o.jsonMode ?? "schema") === "schema" && !!schema && !this.promptOnly.has(req.purpose);
    const cache = (this.o.cachePurposes ?? ["quarantine"]).includes(req.purpose);
    const build = () => {
      const output_config: Record<string, unknown> = {};
      if (set.effort) output_config.effort = set.effort;
      if (useSchema) output_config.format = { type: "json_schema", schema };
      return {
        model,
        max_tokens: set.maxTokens,
        // The stable part (task rules) is the system block; it is the cached prefix where caching is on.
        system: [{ type: "text", text: `${req.system}\n\n${OUTPUT_RULE}`, ...(cache ? { cache_control: { type: "ephemeral" } } : {}) }],
        messages: [{ role: "user", content: renderPrompt(req, this.o.schemaHint?.(req.purpose) ?? "") }],
        ...(Object.keys(output_config).length ? { output_config } : {}),
        ...(set.thinking ? { thinking: set.thinking } : {}),
      };
    };

    const t0 = performance.now();
    const maxRetries = this.o.maxRetries ?? 3;
    const sleep = this.o.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
    let ok = false, data: unknown, error: string | undefined, usage: Usage = {}, attempts = 0, usd = 0;
    for (let n = 0; n <= maxRetries; n++) {
      attempts++;
      const r = await this.send(build());
      if (r.status === 200 && r.body) {
        usage = (r.body.usage ?? {}) as Usage;
        usd = costUsd(model, usage);
        const stop = r.body.stop_reason;
        const blocks = Array.isArray(r.body.content) ? r.body.content as { type?: string; text?: string }[] : [];
        const text = blocks.filter((b) => b && b.type === "text" && typeof b.text === "string").map((b) => b.text).join("");
        if (stop === "refusal") error = "refusal";
        else if (stop === "max_tokens") error = "max_tokens";
        else {
          data = parseJsonLoose(text);
          if (data && typeof data === "object" && !Array.isArray(data)) ok = true;
          else (error = "model output is not a JSON object"), (data = undefined);
        }
        break;
      }
      if (r.status === 0) {
        error = r.error;
        if (r.error === "timeout") break; // the request may have been billed: no blind repeat here
        if (n < maxRetries) await sleep(this.backoffMs(n));
        continue;
      }
      if (r.status === 400 && useSchema && /schema|output_config|json_schema|format/i.test(r.text ?? "")) {
        // The API refused our JSON schema: send this purpose prompt-only from now on (the worker validates either way).
        useSchema = false;
        this.promptOnly.add(req.purpose);
        this.o.onUsage?.({ event: "json_mode_fallback", purpose: req.purpose, model });
        continue;
      }
      if (r.status === 429 || r.status === 529 || r.status >= 500) {
        const spendCap = r.status === 429 && (r.body?.error as Record<string, unknown> | undefined)?.error_code === "enforced_spend_limit_reached";
        error = spendCap ? "spend_limit" : r.status === 429 ? "rate_limited" : r.status === 529 ? "overloaded" : `http_${r.status}`;
        if (spendCap || r.shouldRetry === false || n >= maxRetries) break;
        if (r.retryAfterS !== undefined && r.retryAfterS > (this.o.maxRetryAfterS ?? 60)) break;
        await sleep(r.retryAfterS !== undefined ? r.retryAfterS * 1000 : this.backoffMs(n));
        continue;
      }
      error = r.status === 401 || r.status === 403 ? "auth" : `http_${r.status}`;
      break;
    }
    if (error) error = this.scrub(error).slice(0, 60);

    const seconds = Math.round((performance.now() - t0) / 10) / 100;
    const cw = usage.cache_creation_input_tokens ?? 0, cr = usage.cache_read_input_tokens ?? 0;
    const tin = (usage.input_tokens ?? 0) + cw + cr, tout = usage.output_tokens ?? 0;
    if (usd > 0 || tin > 0) meter?.add(usd, tin, tout);
    const total = meter ? Math.round(meter.usd * 1e8) / 1e8 : undefined;
    await runlog.record({
      ts: new Date().toISOString(), engine: this.name, model, purpose: req.purpose, ok, seconds,
      tokens_in: usage.input_tokens === undefined ? undefined : tin, tokens_out: usage.output_tokens,
      cache_write: cw || undefined, cache_read: cr || undefined, cost_usd: Math.round(usd * 1e8) / 1e8, usd_total: total,
      attempts, error,
    });
    this.o.onUsage?.({
      event: "model_usage", purpose: req.purpose, model, ok, attempts, seconds, tokens_in: tin, tokens_out: tout, cache_write: cw, cache_read: cr,
      usd: Math.round(usd * 1e8) / 1e8, usd_total: total, ...(error ? { error } : {}),
    });
    return { ok, data, error, seconds, engine: this.name, model, usage: { tokens_in: tin, tokens_out: tout, usd: Math.round(usd * 1e8) / 1e8 } };
  }

  /** 1 s, 2 s, 4 s ... up to 30 s, with up to 25% jitter. */
  private backoffMs(n: number): number {
    const base = Math.min(30_000, 1000 * 2 ** n);
    return Math.round(base * (1 + Math.random() * 0.25));
  }
}
