// Whole rooms through the anthropic backend against a fake Messages API on 127.0.0.1. The fake answers each request
// with the mock backend's output for the same purpose and input (read back out of the rendered prompt), so the room
// runs as on the mock path while every byte goes through the real HTTP client. No network, no key, no model.
import { assert, assertEquals } from "./_assert.ts";
import { AnthropicBackend, UsageMeter } from "../../mediator/backends/anthropic.ts";
import { fakeMessagesApi } from "./_fake_messages_api.ts";
import { RunLog } from "../../mediator/backends/runlog.ts";
import { schemaHint } from "../../mediator/prompts.ts";
import { loadRoom, runRoom, startLocal } from "../../demo/scenario.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const KEY = "sk-test-ROOM-FAKE-abcdefghijklmnop-not-real";

async function backendFor(base: string, extra: Record<string, unknown> = {}) {
  const dir = await Deno.makeTempDir({ prefix: "h6-room-" });
  const events: Record<string, unknown>[] = [];
  const meter = new UsageMeter(`${dir}/usage.json`);
  const b = new AnthropicBackend({
    apiKey: KEY, baseUrl: base, runlog: new RunLog(`${dir}/runs.jsonl`, 1000, Infinity), meter, schemaHint,
    onUsage: (e) => events.push(e), sleep: () => Promise.resolve(), ...extra,
  });
  return { b, dir, events, meter };
}

Deno.test({ name: "anthropic room: teammate_match completes through the HTTP client, usage is counted, the key stays out", ...opts, fn: async () => {
  const api = fakeMessagesApi("mock");
  const { b, dir, events, meter } = await backendFor(api.base);
  const local = await startLocal(b, { shuffle: <T>(xs: T[]) => [...xs] });
  try {
    const run = await runRoom(local.base, await loadRoom("teammate_match"));
    const doc = local.store.dump().rooms.find((r) => r.code === run.code)!.doc;
    assertEquals([doc.state, doc.close_reason], ["closed", "completed"]);
    assertEquals(local.worker.stats.fallbacks, 0);
    assert(api.requests() >= 4, `requests ${api.requests()}`);
    assert(meter.usd > 0 && meter.state.calls === api.requests());
    const logs = JSON.stringify(local.logs) + JSON.stringify(events) + await Deno.readTextFile(`${dir}/runs.jsonl`);
    assert(!logs.includes(KEY));
    assertEquals(api.schemaErrors(), [], "every mock output fits the JSON schema sent for its purpose");
  } finally {
    await local.stop();
    await api.stop();
  }
} });

Deno.test({ name: "anthropic room: an API that is always overloaded ends in the worker's fallback, within the room budget", ...opts, fn: async () => {
  const api = fakeMessagesApi("overloaded");
  const { b, events } = await backendFor(api.base, { maxRetries: 1 });
  const local = await startLocal(b, { shuffle: <T>(xs: T[]) => [...xs], roomCallsMax: 6 });
  try {
    const run = await runRoom(local.base, await loadRoom("teammate_match"));
    const doc = local.store.dump().rooms.find((r) => r.code === run.code)!.doc;
    assertEquals(doc.state, "closed");
    assert(local.worker.stats.fallbacks >= 1, "the worker's fallback ran");
    assert(local.worker.stats.model_calls <= 6, `model calls ${local.worker.stats.model_calls} within the room budget`);
    assert(api.requests() <= 6 * 2, `HTTP requests ${api.requests()} <= budget x (1 + maxRetries)`);
    assert(events.every((e) => e.event !== "model_usage" || e.error === "overloaded"));
  } finally {
    await local.stop();
    await api.stop();
  }
} });
