// Command line for the action layer.
//   node src/cli.ts cards <room_result.json | result.txt> [--room CODE] [--json]
//   node src/cli.ts demo [--yes]        the full loop against the mock GEO Lab agent; with --yes it goes on:
//                                       registry match, report back, a review with changes, a second run, acceptance
//   node src/cli.ts geo-agent           runs the mock GEO Lab agent (PORT, default 8791)
//   node src/cli.ts match <tasks.json>  ranks registered services for each task card (registry/registry.json)
//   node src/cli.ts report <tasks.json> the review room goal and a status table for the people
//   node src/cli.ts loop <tasks.json> <review_result.txt> [--max-iterations N] [--json]
//                                       reads the review-verdict block and makes new task cards for requested changes

import { readFileSync } from "node:fs";
import type { AddressInfo } from "node:net";
import { fileURLToPath } from "node:url";
import { fetchAgentCard, jsonRpcUrl, waitForTask } from "./client.ts";
import { dispatch, matchSkill } from "./dispatch.ts";
import { GeoLabMock, geoAgentCard, loadGeoStub } from "./geo_agent.ts";
import { parseRoomResult, parseRoomResultObject } from "./result.ts";
import type { RoomConclusions } from "./result.ts";
import { applyReview, DEFAULT_MAX_ITERATIONS, formatOutcome } from "./loop.ts";
import { firstDispatchable, formatMatches, loadRegistry, match, toSkillMatch } from "./registry.ts";
import { buildReview, withResult } from "./report.ts";
import { createA2AServer } from "./server.ts";
import { cardText, formatCards, toTaskCards } from "./tasks.ts";
import type { Task } from "./a2a.ts";

const args = process.argv.slice(2);
const flag = (name: string) => args.includes(name);
const option = (name: string) => (args.includes(name) ? args[args.indexOf(name) + 1] : undefined);

function readResult(path: string): { conclusions: RoomConclusions; autoAct: boolean } {
  const raw = readFileSync(path, "utf8");
  try {
    const doc = JSON.parse(raw) as { result?: { for_you?: unknown; shared?: unknown }; auto_act?: unknown };
    if (doc && typeof doc === "object" && doc.result) return { conclusions: parseRoomResultObject(doc.result), autoAct: doc.auto_act === true };
  } catch {
    // not JSON: a plain result text
  }
  return { conclusions: parseRoomResult(raw), autoAct: false };
}

/** A list of task cards: a JSON array, { tasks: [...] }, or a saved room result (turned into cards first). */
function readTasks(path: string): Task[] {
  const raw = readFileSync(path, "utf8");
  let doc: unknown;
  try {
    doc = JSON.parse(raw);
  } catch {
    return toTaskCards(parseRoomResult(raw), { roomCode: option("--room") ?? "UNKNOWN" });
  }
  const d = doc as { tasks?: unknown; result?: unknown };
  const list = Array.isArray(doc) ? doc : Array.isArray(d?.tasks) ? d.tasks : null;
  if (!list) {
    const { conclusions, autoAct } = readResult(path);
    return toTaskCards(conclusions, { roomCode: option("--room") ?? "UNKNOWN", autoAct });
  }
  const ok = (t: unknown): t is Task => {
    const x = t as Task;
    return !!x && typeof x.id === "string" && typeof x.status?.state === "string" && Array.isArray(x.history) && typeof x.metadata === "object" && x.metadata !== null;
  };
  const bad = list.filter((t) => !ok(t)).length;
  if (bad) console.error(`Note: ${bad} entr${bad === 1 ? "y is" : "ies are"} not a task card and ${bad === 1 ? "was" : "were"} skipped.`);
  return list.filter(ok);
}

/** The text of a review room's result: the shared part of a saved room_result answer, or a plain text. */
function readReview(path: string): string {
  const raw = readFileSync(path, "utf8");
  try {
    const doc = JSON.parse(raw) as { result?: { shared?: unknown } };
    if (typeof doc?.result?.shared === "string") return doc.result.shared;
  } catch {
    // a plain result text
  }
  return raw;
}

async function demo() {
  const fixture = fileURLToPath(new URL("../fixtures/fictional_geo_room_result.json", import.meta.url));
  const { conclusions, autoAct } = readResult(fixture);
  const cards = toTaskCards(conclusions, { roomCode: "DEMO-0001", autoAct });
  console.log("1. Room result (fictional fixture) -> task cards\n");
  console.log(formatCards(cards, conclusions.problems));

  const agent = new GeoLabMock(loadGeoStub());
  // The card needs the port, which is known only after listen(): fill it in then.
  const served: Record<string, unknown> = {};
  const server = createA2AServer(agent, served);
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  Object.assign(served, geoAgentCard(base));
  try {
    const card = await fetchAgentCard(base);
    console.log(`\n2. Service agent found: ${card.name}, skills: ${(card.skills as { id: string }[]).map((s) => s.id).join(", ")}`);
    const hit = cards.map((c) => ({ c, m: matchSkill(c, [card]) })).find((x) => x.m);
    if (!hit?.m) return console.log("No card matches a skill of this agent.");
    console.log(`\n3. Card "${cardText(hit.c)}"\n   matches skill ${hit.m.skillId} with input ${JSON.stringify(hit.m.input)}`);
    if (!flag("--yes")) return console.log("\n4. Waiting for the person's yes. Nothing was sent. Run again with --yes to approve this one task.");
    console.log("\n4. The person said yes. Sending the task over A2A (SendMessage).");
    const remote = await dispatch(hit.c, hit.m, { ownerApproved: true });
    const done = await waitForTask(jsonRpcUrl(card), remote.id, { pollMs: 100, onState: (t) => console.log(`   state: ${t.status.state}`) });
    console.log("\n5. Artifacts returned:");
    for (const a of done.artifacts) {
      const text = a.parts.find((p) => typeof p.text === "string")?.text;
      console.log(`   - ${a.name}${text ? `: ${text}` : ""}`);
    }
    const report = done.artifacts[0]?.parts.find((p) => p.data)?.data as { data_source?: string; caveats?: string[] } | undefined;
    console.log(`\n   data_source: ${report?.data_source}, caveats: ${(report?.caveats ?? []).join("; ")}`);
    await demoLoop(cards, hit.c, done, card);
  } finally {
    agent.close();
    server.closeAllConnections();
    server.close();
  }
}

const indent = (text: string) => text.split("\n").map((l) => `   ${l}`).join("\n");
const fixtureText = (name: string) => readFileSync(new URL(`../fixtures/${name}`, import.meta.url), "utf8");

/** Steps 6 to 12 of the demo: registry match, report back, review with changes, second run, review accepted. */
async function demoLoop(cards: Task[], sent: Task, sentResult: Task, agentCard: Record<string, unknown>) {
  const reg = loadRegistry();
  console.log("\n6. Registry match for every card (registry/registry.json, no model):");
  cards.forEach((c, i) => {
    const r = match(c, reg);
    const list = r.candidates.map((x) => `${x.service_id}/${x.skill_id} [${x.state}${x.dispatchable ? ", dispatchable" : ""}${x.fit === "part" ? ", part fit" : ""}]`).join(", ");
    console.log(`   card ${i + 1}: ${list || "no candidate, a person does it"}`);
  });
  console.log(`   The card sent in step 4 matches ${firstDispatchable(match(sent, reg))?.service_id}, the first candidate dispatch() can reach.`);

  let tasks = cards.map((c) => (c.id === sent.id ? withResult(c, sentResult, "geo-lab-mock") : c));
  const first = buildReview(tasks);
  console.log(`\n7. Report back. Review room goal (${first.goal.length} of 2000 characters, a person pastes it into the room site):\n`);
  console.log(indent(first.goal));
  console.log(`\n${indent(first.table)}`);

  const changes = applyReview(tasks, fixtureText("fictional_review_changes_requested.txt"));
  console.log("\n8. Review room result (fictional fixture): verdict " + changes.verdict);
  for (const t of changes.newTasks) {
    console.log(`   new task ${t.metadata.index}, iteration ${t.metadata.iteration}: ${cardText(t)}`);
    console.log(`      parent: ${t.metadata.parent_task_id ? `task ${t.metadata.parent_task_id}` : `room ${t.metadata.parent_room_code}`} (${t.metadata.parent_reason})`);
  }

  console.log("\n9. Match the new tasks:");
  const picks = changes.newTasks.map((t) => ({ t, c: firstDispatchable(match(t, reg)) }));
  for (const { t, c } of picks) console.log(`   new task ${t.metadata.index}: ${c ? `${c.service_id}/${c.skill_id}, input ${JSON.stringify(c.input)}` : "no candidate, a person does it"}`);

  const pick = picks.find((x) => x.c);
  tasks = changes.newTasks;
  if (pick?.c) {
    console.log(`\n10. Second run. The demo takes --yes as the person's yes for new task ${pick.t.metadata.index} too; a real run asks again.`);
    const remote = await dispatch(pick.t, toSkillMatch(pick.c, agentCard), { ownerApproved: true });
    const done = await waitForTask(jsonRpcUrl(agentCard), remote.id, { pollMs: 100, onState: (t) => console.log(`   state: ${t.status.state}`) });
    console.log(`   artifacts: ${done.artifacts.map((a) => a.name).join(", ")}`);
    tasks = tasks.map((t) => (t.id === pick.t.id ? withResult(t, done, pick.c!.service_id) : t));
  }
  const second = buildReview(tasks);
  console.log(`\n11. Report back, iteration 2. Review room goal (${second.goal.length} characters):\n`);
  console.log(indent(second.goal));

  const accepted = applyReview(tasks, fixtureText("fictional_review_accepted.txt"));
  console.log(`\n12. Review room result (fictional fixture): verdict ${accepted.verdict}`);
  for (const n of accepted.notes) console.log(`   ${n}`);
  console.log(`\n${indent(buildReview(accepted.tasks).table)}`);
  console.log(`\nDone: accepted after ${accepted.iteration} iterations (cap ${accepted.maxIterations}). No room was created and no model was called; the two review results are fixtures.`);
}

const command = args[0];
if (command === "cards" && args[1]) {
  const { conclusions, autoAct } = readResult(args[1]);
  const cards = toTaskCards(conclusions, { roomCode: option("--room") ?? "UNKNOWN", autoAct });
  console.log(flag("--json") ? JSON.stringify(cards, null, 2) : formatCards(cards, conclusions.problems));
} else if (command === "match" && args[1]) {
  const tasks = readTasks(args[1]);
  const reg = loadRegistry();
  const results = tasks.map((t) => match(t, reg));
  console.log(flag("--json") ? JSON.stringify(results, null, 2) : formatMatches(results, tasks));
} else if (command === "report" && args[1]) {
  const { goal, table } = buildReview(readTasks(args[1]));
  console.log(`Review room goal (${goal.length} of 2000 characters; a person pastes it into the room site):\n\n${goal}\n\nStatus:\n\n${table}`);
} else if (command === "loop" && args[1] && args[2]) {
  const out = applyReview(readTasks(args[1]), readReview(args[2]), { maxIterations: Number(option("--max-iterations") ?? DEFAULT_MAX_ITERATIONS) });
  if (flag("--json")) console.log(JSON.stringify({ verdict: out.verdict, notes: out.notes, tasks: out.tasks, newTasks: out.newTasks }, null, 2));
  else {
    console.log(formatOutcome(out));
    if (out.newTasks.length) {
      console.log(`\nNew task cards:\n${formatCards(out.newTasks)}`);
      for (const t of out.newTasks) console.log(`    task ${t.metadata.index}: ${t.metadata.parent_task_id ? `parent task ${t.metadata.parent_task_id}` : `parent room ${t.metadata.parent_room_code}`} (${t.metadata.parent_reason})`);
      const reg = loadRegistry();
      console.log(`\nMatch for the new tasks:\n${formatMatches(out.newTasks.map((t) => match(t, reg)), out.newTasks)}`);
    }
  }
} else if (command === "demo") {
  await demo();
} else if (command === "geo-agent") {
  const port = Number(process.env.PORT ?? 8791);
  const host = process.env.HOST ?? "127.0.0.1";
  const publicUrl = process.env.PUBLIC_URL ?? `http://${host}:${port}`;
  createA2AServer(new GeoLabMock(loadGeoStub()), geoAgentCard(publicUrl)).listen(port, host, () => {
    console.log(`geo-lab mock: ${publicUrl}/.well-known/agent-card.json, JSON-RPC at ${publicUrl}/a2a (send "A2A-Version: 1.0")`);
  });
} else {
  console.error("Usage:\n  node src/cli.ts cards <room_result.json | result.txt> [--room CODE] [--json]\n  node src/cli.ts demo [--yes]\n  node src/cli.ts geo-agent\n  node src/cli.ts match <tasks.json> [--json]\n  node src/cli.ts report <tasks.json>\n  node src/cli.ts loop <tasks.json> <review_result.txt> [--max-iterations N] [--json]");
  process.exit(2);
}
