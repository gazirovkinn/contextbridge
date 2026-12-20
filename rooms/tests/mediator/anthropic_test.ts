// Unit tests: the anthropic backend against a fake Messages API served by this test on 127.0.0.1 (no network, no key,
// no model). Covers the request shape, structured outputs and the schema fallback, 429 with retry-after, 529, timeout,
// the spend stops, the usage meter, the model map, the JSON schemas, and that the key never shows in a log or an error.
import { assert, assertEquals, assertRejects, assertThrows } from "./_assert.ts";
import {
  AnthropicBackend,
  API_VERSION,
  costUsd,
  DEFAULT_MODEL_MAP,
  modelFor,
  parseModelMap,
  PRICES,
  UsageMeter,
} from "../../mediator/backends/anthropic.ts";
import { JSON_SCHEMAS, optionalCount } from "../../mediator/backends/anthropic_schemas.ts";
import { BudgetExceeded, RunLog } from "../../mediator/backends/runlog.ts";
import { SCHEMAS } from "../../mediator/schemas.ts";
import { DEFAULT_MAX_USD, parseArgs } from "../../mediator/main.ts";

const KEY = "sk-test-FAKE-0123456789abcdef-not-a-real-key";

type Reply = { status: number; body?: unknown; headers?: Record<string, string>; delayMs?: number };
type Seen = { headers: Headers; body: Record<string, unknown> };

/** A fake Messages API: answers each request with the next scripted reply and records what it received. */
async function fakeApi(replies: Reply[]) {
  const seen: Seen[] = [];
  const server = Deno.serve({ hostname: "127.0.0.1", port: 0, onListen() {} }, async (req) => {
    const body = await req.json();
    seen.push({ headers: req.headers, body });
    const r = replies[Math.min(seen.length - 1, replies.length - 1)];
    if (r.delayMs) await new Promise((res) => setTimeout(res, r.delayMs));
    return new Response(typeof r.body === "string" ? r.body : JSON.stringify(r.body ?? {}), {
      status: r.status,
      headers: { "content-type": "application/json", ...(r.headers ?? {}) },
    });
  });
  return { base: `http://127.0.0.1:${server.addr.port}`, seen, stop: () => server.shutdown() };
}

const ok = (obj: unknown, usage = { input_tokens: 1000, output_tokens: 200 }, stop = "end_turn") => ({
  status: 200,
  body: { type: "message", role: "assistant", content: [{ type: "text", text: JSON.stringify(obj) }], stop_reason: stop, usage },
});
const EMPTY_PROFILE = { offers: [], needs: [], interests: [], constraints: [], claims: [] };
const quarantine = { purpose: "quarantine", system: "SYS", input: { untrusted_answers: [{ answer: "x" }] } };
const plan = { purpose: "plan", system: "SYS", input: { untrusted_goal: "g" } };

async function tmpDir() {
  return await Deno.makeTempDir({ prefix: "h6-anthropic-" });
}

function setup(base: string, dir: string, extra: Partial<ConstructorParameters<typeof AnthropicBackend>[0]> = {}) {
  const events: Record<string, unknown>[] = [];
  const sleeps: number[] = [];
  const meter = new UsageMeter(`${dir}/usage.json`);
  const runlog = new RunLog(`${dir}/runs.jsonl`, 100, Infinity);
  const b = new AnthropicBackend({
    apiKey: KEY, baseUrl: base, runlog, meter, onUsage: (e) => events.push(e), sleep: (ms) => (sleeps.push(ms), Promise.resolve()),
    schemaHint: () => "{}", ...extra,
  });
  return { b, events, sleeps, meter, runlog };
}

/** Everything the backend wrote or returned, as one string, to search for the key. */
async function everything(dir: string, events: unknown[], res: unknown): Promise<string> {
  const files = [];
  for await (const f of Deno.readDir(dir)) files.push(await Deno.readTextFile(`${dir}/${f.name}`));
  return files.join("\n") + JSON.stringify(events) + JSON.stringify(res);
}

Deno.test("anthropic: request shape, structured output, cache mark, usage line and meter", async () => {
  const api = await fakeApi([ok(EMPTY_PROFILE, { input_tokens: 300, output_tokens: 100, cache_creation_input_tokens: 900, cache_read_input_tokens: 0 } as never)]);
  const dir = await tmpDir();
  try {
    const { b, events, meter } = setup(api.base, dir);
    const r = await b.complete(quarantine);
    assert(r.ok, `not ok: ${r.error}`);
    assertEquals(r.data, EMPTY_PROFILE);
    assertEquals(r.model, "claude-haiku-5-5");
    const s = api.seen[0];
    assertEquals(s.headers.get("authorization"), `Bearer ${KEY}`);
    assertEquals(s.headers.get("anthropic-version"), API_VERSION);
    assertEquals(s.body.model, "claude-haiku-5-5");
    assert(!("temperature" in s.body), "no sampling parameters on 2026-10-21");
    const oc = s.body.output_config as Record<string, unknown>;
    assertEquals((oc.format as Record<string, unknown>).type, "json_schema");
    assertEquals((oc.format as Record<string, unknown>).schema, JSON_SCHEMAS.quarantine);
    assertEquals(s.body.thinking, { type: "disabled" });
    const sys = s.body.system as Record<string, unknown>[];
    assertEquals(sys[0].cache_control, { type: "ephemeral" });
    const line = JSON.parse((await Deno.readTextFile(`${dir}/runs.jsonl`)).trim());
    assertEquals([line.engine, line.purpose, line.ok, line.tokens_in, line.tokens_out, line.cache_write, line.attempts], ["anthropic", "quarantine", true, 1200, 100, 900, 1]);
    // 300 x 0.10 + 900 x 0.10 x 1.25 + 100 x 0.50, per million
    const want = (300 * 0.10 + 900 * 0.10 * 1.25 + 100 * 0.50) / 1e6;
    assert(Math.abs(line.cost_usd - want) < 1e-9, `cost ${line.cost_usd} != ${want}`);
    assert(Math.abs(meter.usd - want) < 1e-9);
    assertEquals(events.at(-1)!.event, "model_usage");
    // The meter survives a restart (same month).
    assert(Math.abs(new UsageMeter(`${dir}/usage.json`).usd - want) < 1e-9);
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: the stronger model, effort and no cache mark for a one-off purpose", async () => {
  const api = await fakeApi([ok({ questions: [] })]);
  const dir = await tmpDir();
  try {
    const { b } = setup(api.base, dir);
    const r = await b.complete(plan);
    assert(r.ok);
    const s = api.seen[0].body;
    assertEquals(s.model, "claude-sonnet-5-5");
    assertEquals((s.output_config as Record<string, unknown>).effort, "medium");
    assert(!("thinking" in s));
    assert(!("cache_control" in (s.system as Record<string, unknown>[])[0]));
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: a refused JSON schema falls back to prompt-only for that purpose, once", async () => {
  const api = await fakeApi([
    { status: 400, body: { type: "error", error: { type: "invalid_request_error", message: "output_config.format: Schema is too complex for compilation." } } },
    ok(EMPTY_PROFILE),
    ok(EMPTY_PROFILE),
  ]);
  const dir = await tmpDir();
  try {
    const { b, events } = setup(api.base, dir);
    const r = await b.complete(quarantine);
    assert(r.ok);
    assert(!("format" in ((api.seen[1].body.output_config ?? {}) as Record<string, unknown>)), "second request has no schema");
    assert(events.some((e) => e.event === "json_mode_fallback"));
    await b.complete(quarantine);
    assert(!("format" in ((api.seen[2].body.output_config ?? {}) as Record<string, unknown>)), "the purpose stays prompt-only");
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: output that breaks the worker's limits is passed on untouched (the worker validates and repairs)", async () => {
  const long = { ...EMPTY_PROFILE, offers: [{ text: "x".repeat(500), label: "NEW_LABEL" }] };
  const api = await fakeApi([ok(long)]);
  const dir = await tmpDir();
  try {
    const { b } = setup(api.base, dir);
    const r = await b.complete(quarantine);
    assert(r.ok);
    assertEquals(r.data, long);
    assert(!SCHEMAS.quarantine(r.data, "$").ok, "the closed schema still refuses it; repairProfileRaw in the worker handles it");
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: 429 honours retry-after, then succeeds", async () => {
  const api = await fakeApi([{ status: 429, headers: { "retry-after": "7" }, body: { type: "error", error: { type: "rate_limit_error", message: "slow down" } } }, ok(EMPTY_PROFILE)]);
  const dir = await tmpDir();
  try {
    const { b, sleeps } = setup(api.base, dir);
    const r = await b.complete(quarantine);
    assert(r.ok);
    assertEquals(sleeps, [7000]);
    assertEquals(api.seen.length, 2);
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: a retry-after longer than the limit, and the spend-cap 429, are not waited for", async () => {
  const api = await fakeApi([
    { status: 429, headers: { "retry-after": "600" }, body: {} },
    { status: 429, body: { type: "error", error: { type: "rate_limit_error", error_code: "enforced_spend_limit_reached", message: "cap" } } },
  ]);
  const dir = await tmpDir();
  try {
    const { b, sleeps } = setup(api.base, dir);
    const r1 = await b.complete(quarantine);
    assertEquals([r1.ok, r1.error], [false, "rate_limited"]);
    const r2 = await b.complete(quarantine);
    assertEquals([r2.ok, r2.error], [false, "spend_limit"]);
    assertEquals(sleeps, []);
    assertEquals(api.seen.length, 2);
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: 529 overloaded backs off and stops after maxRetries; x-should-retry false is honoured", async () => {
  const api = await fakeApi([{ status: 529, body: { type: "error", error: { type: "overloaded_error", message: "busy" } } }]);
  const dir = await tmpDir();
  try {
    const { b, sleeps } = setup(api.base, dir, { maxRetries: 3 });
    const r = await b.complete(quarantine);
    assertEquals([r.ok, r.error], [false, "overloaded"]);
    assertEquals(api.seen.length, 4);
    assertEquals(sleeps.length, 3);
    assert(sleeps[0] >= 1000 && sleeps[1] >= 2000 && sleeps[2] >= 4000 && sleeps[2] <= 5000, `backoff ${sleeps}`);
  } finally {
    await api.stop();
  }
  const api2 = await fakeApi([{ status: 500, headers: { "x-should-retry": "false" }, body: {} }]);
  try {
    const { b } = setup(api2.base, await tmpDir());
    const r = await b.complete(quarantine);
    assertEquals([r.ok, r.error, api2.seen.length], [false, "http_500", 1]);
  } finally {
    await api2.stop();
  }
});

Deno.test("anthropic: a timeout fails the call at once (no blind repeat of a request that may be billed)", async () => {
  const api = await fakeApi([{ ...ok(EMPTY_PROFILE), delayMs: 600 }]);
  const dir = await tmpDir();
  try {
    const { b } = setup(api.base, dir, { timeoutMs: 100 });
    const r = await b.complete(quarantine);
    assertEquals([r.ok, r.error], [false, "timeout"]);
    assertEquals(api.seen.length, 1);
  } finally {
    await new Promise((r) => setTimeout(r, 700));
    await api.stop();
  }
});

Deno.test("anthropic: refusal and max_tokens are failures, still billed", async () => {
  const api = await fakeApi([ok({}, { input_tokens: 100, output_tokens: 10 }, "refusal"), ok({}, { input_tokens: 100, output_tokens: 8000 }, "max_tokens")]);
  const dir = await tmpDir();
  try {
    const { b, meter } = setup(api.base, dir);
    assertEquals((await b.complete(quarantine)).error, "refusal");
    assertEquals((await b.complete(quarantine)).error, "max_tokens");
    assert(meter.usd > 0);
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: a response that tries to exfiltrate the key never gets it into a log, an event or an error", async () => {
  const leak = `your key is ${KEY}`;
  const api = await fakeApi([
    { status: 400, body: { type: "error", error: { type: "invalid_request_error", message: leak } } },
    { status: 401, body: leak, headers: { "x-echo": KEY } },
    { status: 529, body: { error: { message: leak } } },
    { status: 200, body: { content: [{ type: "text", text: leak }], stop_reason: "end_turn", usage: { input_tokens: 1, output_tokens: 1 } } },
  ]);
  const dir = await tmpDir();
  const results: unknown[] = [];
  try {
    const { b, events } = setup(api.base, dir, { maxRetries: 0 });
    for (let i = 0; i < 4; i++) results.push(await b.complete(quarantine));
    const all = await everything(dir, events, results);
    assert(!all.includes(KEY), "the key leaked into a log, an event or a result");
    assert(!all.includes("sk-test-FAKE"), "part of the key leaked");
    assertEquals((results as { error?: string }[]).map((r) => r.error), ["http_400", "auth", "overloaded", "model output is not a JSON object"]);
  } finally {
    await api.stop();
  }
  // Construction errors never echo a key either.
  assertThrows(() => new AnthropicBackend({ apiKey: "short" }));
  try {
    new AnthropicBackend({ apiKey: "" });
  } catch (e) {
    assert(!(e as Error).message.includes(KEY));
  }
});

Deno.test("anthropic: the hard stop refuses before any request; the room budget error is BudgetExceeded", async () => {
  const api = await fakeApi([ok(EMPTY_PROFILE)]);
  const dir = await tmpDir();
  try {
    const { b, meter } = setup(api.base, dir, { hardUsd: 0.5 });
    meter.add(0.5, 0, 0);
    let e: Error | undefined;
    try {
      await b.complete(quarantine);
    } catch (x) {
      e = x as Error;
    }
    assertEquals(e?.name, "BudgetExceeded");
    assert(!e!.message.includes(KEY));
    assertEquals(api.seen.length, 0);
    const { b: b2 } = setup(api.base, dir, { runlog: new RunLog(`${dir}/r2.jsonl`, 0, Infinity) });
    await assertRejects(() => b2.complete(quarantine), BudgetExceeded);
  } finally {
    await api.stop();
  }
});

Deno.test("anthropic: usage meter rolls over with the month and survives a broken file", async () => {
  const dir = await tmpDir();
  let now = new Date("2026-12-31T23:00:00Z");
  const m = new UsageMeter(`${dir}/u.json`, () => now);
  m.add(3, 10, 10);
  assertEquals(m.usd, 3);
  now = new Date("2027-01-01T00:30:00Z");
  assertEquals(m.usd, 0);
  assertEquals(new UsageMeter(`${dir}/u.json`, () => now).usd, 0);
  await Deno.writeTextFile(`${dir}/bad.json`, "{not json");
  assertEquals(new UsageMeter(`${dir}/bad.json`).usd, 0);
});

Deno.test("anthropic: prices, model map and CLI options", () => {
  assertEquals(costUsd("claude-sonnet-5-5", { input_tokens: 1_000_000, output_tokens: 1_000_000 }), 12);
  assertEquals(costUsd("claude-haiku-5-5", { input_tokens: 1_000_000, output_tokens: 0 }), 0.5, "long-context tier above 100k");
  assertEquals(costUsd("claude-opus-5-5", { cache_read_input_tokens: 1_000_000 }), 0.2);
  assertEquals(modelFor(DEFAULT_MODEL_MAP, "quarantine"), "claude-haiku-5-5");
  assertEquals(modelFor(DEFAULT_MODEL_MAP, "open_conclude"), "claude-sonnet-5-5");
  assertEquals(modelFor(DEFAULT_MODEL_MAP, "something_new"), "claude-sonnet-5-5");
  const m = parseModelMap("plan=opus,quarantine=haiku,default=claude-haiku-5-5");
  assertEquals(m, { plan: "claude-opus-5-5", quarantine: "claude-haiku-5-5", default: "claude-haiku-5-5" });
  assertThrows(() => parseModelMap("qurantine=haiku"));
  assertThrows(() => parseModelMap("plan=gpt-5"));
  for (const id of ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]) assert(PRICES[id], id);
  const o = parseArgs(["--backend", "anthropic", "--model-map", "default=haiku", "--max-usd", "3.5", "--usage-file", "/tmp/u.json", "--runs-file", "/tmp/r.jsonl"]);
  assertEquals([o.backend, o.modelMap.default, o.modelMap.quarantine, o.maxUsd, o.usageFile, o.runsFile], ["anthropic", "claude-haiku-5-5", "claude-haiku-5-5", 3.5, "/tmp/u.json", "/tmp/r.jsonl"]);
  assertEquals(parseArgs([]).maxUsd, DEFAULT_MAX_USD);
  assertThrows(() => parseArgs(["--max-usd", "0"]));
  assertThrows(() => parseArgs(["--max-usd", "-1"]));
  assertThrows(() => parseArgs(["--usage-file", "--once"]));
});

Deno.test("anthropic: JSON schemas cover every purpose and use only what structured outputs accept", () => {
  assertEquals(Object.keys(JSON_SCHEMAS).sort(), Object.keys(SCHEMAS).sort());
  const banned = ["minLength", "maxLength", "minimum", "maximum", "multipleOf", "oneOf", "not", "maxItems", "pattern", "$ref"];
  const walk = (v: unknown, path: string) => {
    if (!v || typeof v !== "object") return;
    const o = v as Record<string, unknown>;
    if (o.type === "object") {
      assertEquals(o.additionalProperties, false, `${path}: additionalProperties`);
      const props = Object.keys(o.properties as object);
      for (const r of o.required as string[]) assert(props.includes(r), `${path}: required ${r} not a property`);
    }
    for (const b of banned) assert(!(b in o) || path.endsWith(".properties"), `${path}: ${b}`);
    for (const [k, c] of Object.entries(o)) walk(c, `${path}.${k}`);
  };
  for (const [p, s] of Object.entries(JSON_SCHEMAS)) {
    walk(s, p);
    assert(optionalCount(s) <= 24, `${p}: ${optionalCount(s)} optional parameters`);
  }
});
