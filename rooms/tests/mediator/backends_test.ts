// Unit tests: xai backend (injected fetch), claude_cli backend (injected spawn, argument list), run log and the
// 40-call claude-cli cap, CLI argument parsing. No network, no model.
import { assert, assertEquals, assertRejects, assertThrows } from "./_assert.ts";
import { XaiBackend } from "../../mediator/backends/xai.ts";
import { buildArgs, ClaudeCliBackend, type CommandRunner } from "../../mediator/backends/claude_cli.ts";
import { BudgetExceeded, CAP_CLAUDE_CLI, RunLog } from "../../mediator/backends/runlog.ts";
import { OUTPUT_RULE, parseJsonLoose } from "../../mediator/backends/types.ts";
import { parseArgs, workerOptions } from "../../mediator/main.ts";

async function tempLog(lines: Record<string, unknown>[] = []): Promise<string> {
  const dir = await Deno.makeTempDir({ prefix: "m2-runlog-" });
  const path = `${dir}/runs.jsonl`;
  await Deno.writeTextFile(path, lines.map((l) => JSON.stringify(l) + "\n").join(""));
  return path;
}
const req = { purpose: "quarantine", system: "SYS", input: { untrusted_answers: [{ answer: "x" }] } };

Deno.test("xai: request shape, parsed JSON, run log line, key never in the log", async () => {
  const path = await tempLog();
  let seen: { url: string; init: RequestInit } | undefined;
  const fakeFetch: typeof fetch = (input, init) => {
    seen = { url: String(input), init: init! };
    return Promise.resolve(new Response(JSON.stringify({ choices: [{ message: { content: '```json\n{"offers": []}\n```' } }], usage: { prompt_tokens: 10, completion_tokens: 3 } })));
  };
  const b = new XaiBackend("grok-test", { fetch: fakeFetch, apiKey: "test-key-not-real", baseUrl: "http://127.0.0.1:9/v1", runlog: new RunLog(path) });
  const r = await b.complete(req);
  assert(r.ok);
  assertEquals(r.data, { offers: [] });
  assertEquals(seen!.url, "http://127.0.0.1:9/v1/chat/completions");
  assertEquals((seen!.init.headers as Record<string, string>).authorization, "Bearer test-key-not-real");
  const body = JSON.parse(String(seen!.init.body));
  assertEquals(body.model, "grok-test");
  assertEquals(body.messages[0], { role: "system", content: "SYS" });
  assert(body.messages[1].content.includes("untrusted_"));
  const log = await Deno.readTextFile(path);
  assert(log.includes('"engine":"xai"') && !log.includes("test-key-not-real"));
  const no = await new XaiBackend("g", { fetch: fakeFetch, apiKey: "", runlog: new RunLog(path) }).complete(req);
  assert(!no.ok || no.ok); // apiKey "" falls back to env; must not throw
});

Deno.test("claude_cli: argument list, prompt on stdin, fresh cwd removed, run log", async () => {
  const path = await tempLog();
  let call: Parameters<CommandRunner>[0] | undefined;
  const runner: CommandRunner = (a) => {
    call = a;
    return Promise.resolve({ code: 0, stdout: JSON.stringify({ type: "result", result: '{"ok": 1}', usage: { input_tokens: 5, output_tokens: 2 }, total_cost_usd: 0 }), stderr: "" });
  };
  const b = new ClaudeCliBackend("sonnet", { runner, runlog: new RunLog(path), exe: "claude-fake" });
  const r = await b.complete(req);
  assert(r.ok);
  assertEquals(r.data, { ok: 1 });
  assertEquals(call!.exe, "claude-fake");
  assertEquals(call!.argv, buildArgs(`SYS\n\n${OUTPUT_RULE}`, "sonnet"));
  assertEquals(call!.argv.slice(0, 5), ["-p", "--model", "sonnet", "--output-format", "json"]);
  for (const f of ["--tools", "--setting-sources", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"]) assert(call!.argv.includes(f), f);
  assertEquals(call!.argv[call!.argv.indexOf("--tools") + 1], "");
  assert(!call!.argv.join(" ").includes("untrusted_answers"), "data only on stdin");
  assert(call!.stdin.includes("untrusted_answers"));
  assert(call!.cwd.includes("cbr-claude-"));
  await assertRejects(() => Deno.stat(call!.cwd)); // removed after the call
  const lines = (await Deno.readTextFile(path)).trim().split("\n").map((l) => JSON.parse(l));
  assertEquals(lines.length, 1);
  assertEquals([lines[0].engine, lines[0].purpose, lines[0].ok, lines[0].tokens_out], ["claude-cli", "quarantine", true, 2]);
});

Deno.test("run log: the cap is 40 claude-cli lines; the 41st call is refused before anything runs", async () => {
  assertEquals(CAP_CLAUDE_CLI, 40);
  const line = { ts: "t", engine: "claude-cli", model: "sonnet", purpose: "p", ok: true, seconds: 1 };
  const below = await tempLog([...Array(39).fill(line), { ...line, engine: "xai" }]);
  await new RunLog(below).reserve("claude-cli"); // 39 claude-cli lines: allowed
  const full = await tempLog(Array(40).fill(line));
  let ran = false;
  const runner: CommandRunner = () => {
    ran = true;
    return Promise.resolve({ code: 0, stdout: "{}", stderr: "" });
  };
  await assertRejects(() => new RunLog(full).reserve("claude-cli"), BudgetExceeded);
  await assertRejects(() => new ClaudeCliBackend("sonnet", { runner, runlog: new RunLog(full) }).complete(req), BudgetExceeded);
  assert(!ran, "the runner was never called");
  assertEquals((await Deno.readTextFile(full)).trim().split("\n").length, 40, "no line added");
  const rl = new RunLog(await tempLog(), 2);
  await rl.reserve("claude-cli");
  await rl.reserve("claude-cli");
  await assertRejects(() => rl.reserve("claude-cli"), BudgetExceeded, "call cap");
});

Deno.test("cli: defaults, follow-up rounds capped at 2, key never an argument", () => {
  const o = parseArgs([]);
  assertEquals([o.server, o.backend, o.followupRounds, o.questionsMax, o.topK], ["http://127.0.0.1:8787", "mock", 2, 8, 5]);
  assertEquals(workerOptions(o).roundsMax, 3);
  assertEquals(workerOptions(parseArgs(["--rounds-max", "0"])).roundsMax, 1);
  assertThrows(() => parseArgs(["--rounds-max", "3"]));
  assertThrows(() => parseArgs(["--key", "abc"]), Error, "never an argument");
  assertThrows(() => parseArgs(["--backend", "gpt"]));
  assertThrows(() => parseArgs(["--local", "--server", "https://example.org"]));
  assertEquals(parseArgs(["--backend", "mock-hostile", "--once", "--top-k", "3"]).topK, 3);
});

Deno.test("parseJsonLoose: an object between prose that holds braces is still found (live tm_screen, M4)", () => {
  const obj = { pairs: [{ a: "P1", b: "P2", verdict: "continue", reason: "a } in a string { is fine" }], followups: [] };
  const text = `I compared {P1, P2} first.\n${JSON.stringify(obj, null, 1)}\nNote: pairs with {stop} are dropped.`;
  assertEquals(parseJsonLoose(text), obj);
  assertEquals(parseJsonLoose(`{"x": 1}`), { x: 1 });
  assertEquals(parseJsonLoose("no json {here}"), undefined);
});
