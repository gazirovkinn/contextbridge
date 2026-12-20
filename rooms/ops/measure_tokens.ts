// Offline token measurement for cost planning. No network beyond 127.0.0.1, no key, no model.
//
//   deno run -A ops/measure_tokens.ts            (from rooms/)
//
// Runs the four fixture rooms (teammate_match, shortlist, service_fit, open) in-process. The mediator uses the real
// anthropic backend; its requests go to a fake Messages API that answers like the mock backend. For every request it
// records the purpose and the size of what would have been sent (system block + user turn, in characters), and prints
// a markdown table: calls and input tokens per room and per purpose, plus the cost for two model maps.
//
// Token rule: tokens = characters / 2.5. Source: "Models overview" (platform.claude.com, read 20.12.2026): 1M tokens
// is roughly 2.5M Unicode characters on the current tokenizer. The fixtures are English; other languages give more.
// Output sizes are NOT measured (the mock writes short answers): the OUT_EST table below is an estimate until the first
// live run, and so are thinking tokens.
import { AnthropicBackend, costUsd, DEFAULT_MODEL_MAP, modelFor, UsageMeter } from "../mediator/backends/anthropic.ts";
import { RunLog } from "../mediator/backends/runlog.ts";
import { schemaHint } from "../mediator/prompts.ts";
import { fakeMessagesApi } from "../tests/mediator/_fake_messages_api.ts";
import { loadRoom, runRoom, startLocal } from "../demo/scenario.ts";

const CHARS_PER_TOKEN = 2.5;
/** Estimated visible output tokens per call (not measured). Sonnet/Opus also think at medium effort: THINK_EST. */
const OUT_EST: Record<string, number> = { plan: 400, quarantine: 600, default: 1500 };
const THINK_EST = 1000; // per reasoning call on a model with thinking on (estimate, not measured)
const ROOMS = ["teammate_match", "shortlist", "service_fit", "open"];
const MAPS: Record<string, Record<string, string>> = {
  "all small (Haiku 5.5)": { default: "claude-haiku-5-5" },
  "small + strong (default map)": DEFAULT_MODEL_MAP,
};

type Rec = { purpose: string; inChars: number; schemaChars: number; mockOutChars: number };

async function measure(room: string): Promise<{ seats: number; recs: Rec[]; fallbacks: number; schemaErrors: string[] }> {
  const recs: Rec[] = [];
  const api = fakeMessagesApi("mock", (body, reply) => {
    const user = (body.messages as { content: string }[])[0].content;
    const sys = (body.system as { text: string }[])[0].text;
    const fmt = (body.output_config as Record<string, unknown> | undefined)?.format;
    recs.push({ purpose: user.split("\n")[0].replace("TASK: ", ""), inChars: sys.length + user.length, schemaChars: fmt ? JSON.stringify(fmt).length : 0, mockOutChars: reply.length });
  });
  const dir = await Deno.makeTempDir({ prefix: "h6-measure-" });
  const b = new AnthropicBackend({
    apiKey: "fake-key-for-the-local-fake-api-only", baseUrl: api.base, runlog: new RunLog(`${dir}/runs.jsonl`, 1000, Infinity),
    meter: new UsageMeter(), schemaHint, sleep: () => Promise.resolve(),
  });
  const local = await startLocal(b, { shuffle: <T>(xs: T[]) => [...xs] });
  try {
    const fx = await loadRoom(room);
    await runRoom(local.base, fx);
    return { seats: 1 + fx.guests.length, recs, fallbacks: local.worker.stats.fallbacks, schemaErrors: api.schemaErrors() };
  } finally {
    await local.stop();
    await api.stop();
    await Deno.remove(dir, { recursive: true });
  }
}

const tok = (chars: number) => Math.ceil(chars / CHARS_PER_TOKEN);
const outEst = (purpose: string, model: string) => (OUT_EST[purpose] ?? OUT_EST.default) + (model === "claude-haiku-5-5" ? 0 : THINK_EST);
const usd = (x: number) => `$${x < 0.1 ? x.toFixed(4) : x.toFixed(3)}`;

const rows: string[] = [];
const purposeRows: string[] = [];
const totals: Record<string, number[]> = {};
for (const room of ROOMS) {
  const m = await measure(room);
  const inTok = m.recs.reduce((s, r) => s + tok(r.inChars), 0);
  const costs = Object.entries(MAPS).map(([name, map]) => {
    const c = m.recs.reduce((s, r) => {
      const model = modelFor(map, r.purpose);
      return s + costUsd(model, { input_tokens: tok(r.inChars), output_tokens: outEst(r.purpose, model) });
    }, 0);
    (totals[name] ??= []).push(c);
    return c;
  });
  const outTok = m.recs.reduce((s, r) => s + outEst(r.purpose, modelFor(DEFAULT_MODEL_MAP, r.purpose)), 0);
  const budget = 10 + 4 * m.seats;
  rows.push(`| ${room} | ${m.seats} | ${m.recs.length} (budget ${budget}) | ${inTok} | ${outTok} | ${costs.map(usd).join(" | ")} |`);
  const by = new Map<string, Rec[]>();
  for (const r of m.recs) by.set(r.purpose, [...(by.get(r.purpose) ?? []), r]);
  for (const [p, rs] of by) {
    const avg = Math.round(rs.reduce((s, r) => s + r.inChars, 0) / rs.length);
    const mo = Math.round(rs.reduce((s, r) => s + r.mockOutChars, 0) / rs.length);
    purposeRows.push(`| ${room} | ${p} | ${rs.length} | ${avg} | ${tok(avg)} | ${rs[0].schemaChars} | ${tok(mo)} | ${outEst(p, modelFor(DEFAULT_MODEL_MAP, p))} |`);
  }
  if (m.fallbacks || m.schemaErrors.length) console.error(`${room}: fallbacks ${m.fallbacks}, schema errors ${m.schemaErrors.length}: ${m.schemaErrors.slice(0, 3).join("; ")}`);
}

console.log(`Measured ${new Date().toISOString().slice(0, 10)} on the mock path (fixture rooms, English). tokens = chars / ${CHARS_PER_TOKEN}.\n`);
console.log(`| Room (template) | Seats | Model calls | Input tokens | Output tokens (estimate, default map) | ${Object.keys(MAPS).join(" | ")} |`);
console.log(`|---|---|---|---|---|${Object.keys(MAPS).map(() => "---").join("|")}|`);
for (const r of rows) console.log(r);
console.log(`\n| Room | Purpose | Calls | Input chars (avg) | Input tokens (avg) | JSON schema chars | Mock output tokens | Output tokens used for cost (estimate) |`);
console.log(`|---|---|---|---|---|---|---|---|`);
for (const r of purposeRows) console.log(r);
for (const [name, cs] of Object.entries(totals)) {
  const avg = cs.reduce((s, c) => s + c, 0) / cs.length;
  console.log(`\n${name}: average ${usd(avg)} per room; 15 USD pays for about ${Math.floor(15 / avg)} such rooms.`);
}
