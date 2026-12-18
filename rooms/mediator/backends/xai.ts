// xAI adapter: OpenAI-compatible chat completions. `fetch` is injected; tested against a mock only, never called
// for real in this project (no key exists for the builder). The key is read from env XAI_API_KEY only when no key is
// passed, and is never logged.
import { type Backend, type ModelRequest, type ModelResponse, parseJsonLoose, renderPrompt } from "./types.ts";
import { RunLog } from "./runlog.ts";

export class XaiBackend implements Backend {
  readonly name = "xai";
  constructor(
    readonly model = "grok-4",
    private opts: {
      fetch?: typeof fetch;
      apiKey?: string;
      baseUrl?: string;
      runlog?: RunLog;
      timeoutMs?: number;
      schemaHint?: (purpose: string) => string;
    } = {},
  ) {}

  async complete(req: ModelRequest): Promise<ModelResponse> {
    const runlog = this.opts.runlog ?? new RunLog();
    await runlog.reserve(this.name);
    const key = this.opts.apiKey ?? Deno.env.get("XAI_API_KEY");
    const t0 = performance.now();
    let ok = false;
    let data: unknown;
    let error: string | undefined;
    let usage: { prompt_tokens?: number; completion_tokens?: number } = {};
    try {
      if (!key) throw new Error("no_key");
      const ac = new AbortController();
      const timer = setTimeout(() => ac.abort(), this.opts.timeoutMs ?? 120_000);
      try {
        const res = await (this.opts.fetch ?? fetch)(`${this.opts.baseUrl ?? "https://api.x.ai/v1"}/chat/completions`, {
          method: "POST",
          headers: { "authorization": `Bearer ${key}`, "content-type": "application/json" },
          body: JSON.stringify({
            model: this.model,
            temperature: 0,
            response_format: { type: "json_object" },
            messages: [
              { role: "system", content: req.system },
              { role: "user", content: renderPrompt(req, this.opts.schemaHint?.(req.purpose) ?? "") },
            ],
          }),
          signal: ac.signal,
        });
        if (!res.ok) {
          await res.body?.cancel();
          throw new Error(`http_${res.status}`);
        }
        const body = await res.json();
        usage = body?.usage ?? {};
        const text = body?.choices?.[0]?.message?.content;
        if (typeof text !== "string") throw new Error("no_content");
        data = parseJsonLoose(text);
        if (data && typeof data === "object") ok = true;
        else error = "model output is not a JSON object";
      } finally {
        clearTimeout(timer);
      }
    } catch (e) {
      error = e instanceof Error ? e.message.slice(0, 60) : "error";
    }
    const seconds = Math.round((performance.now() - t0) / 10) / 100;
    await runlog.record({
      ts: new Date().toISOString(), engine: this.name, model: this.model, purpose: req.purpose, ok, seconds,
      tokens_in: usage.prompt_tokens, tokens_out: usage.completion_tokens, error,
    });
    return { ok, data, error, seconds, engine: this.name, model: this.model };
  }
}
