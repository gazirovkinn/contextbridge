// The service registry (stage 4 stand-in): closed shape, agreement with the Agent Cards, and match() on real fixtures.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { cardProblems, firstDispatchable, loadRegistry, match, parseRegistry, RegistryError, validateRegistry } from "../src/registry.ts";
import { parseRoomResult, parseRoomResultObject } from "../src/result.ts";
import { toTaskCards } from "../src/tasks.ts";

type Json = Record<string, any>;
const read = (rel: string) => JSON.parse(readFileSync(new URL(rel, import.meta.url), "utf8")) as Json;
const reg = loadRegistry();
const geoCards = () => toTaskCards(parseRoomResultObject(read("../fixtures/fictional_geo_room_result.json").result), { roomCode: "DEMO-0001" });

test("registry file: valid closed shape, two GEO Lab entries, skills agree with their Agent Cards", () => {
  assert.deepEqual(reg.services.map((s) => [s.id, s.state, s.protocol]), [["geo-lab-mock", "mock", "A2A-JSONRPC"], ["geo-lab", "local", "MCP"]]);
  assert.deepEqual(cardProblems(reg), []);
  const changed = structuredClone(reg);
  changed.services[1].skills[0].tags = ["geo"];
  assert.deepEqual(cardProblems(changed), ["geo-lab: tags of geo_audit differ from the card"]);
});

test("registry shape: unknown fields, bad values, duplicates and unsafe card paths are refused, never repaired", () => {
  const raw = read("../registry/registry.json");
  const bad = structuredClone(raw);
  bad.services[0].endpoint = "http://x";
  bad.services[0].state = "running";
  bad.services[0].skills[0].tags = ["Has Space"];
  bad.services[1].id = "geo-lab-mock";
  bad.services[1].agent_card = "../../secrets.json";
  const problems = validateRegistry(bad);
  assert.ok(problems.includes('services[0]: unknown field "endpoint"'));
  assert.ok(problems.includes("services[0].state: one of mock, local, live"));
  assert.ok(problems.includes("services[0].skills[0].tags[0]: not a valid value"));
  assert.ok(problems.includes("services[1].agent_card: a relative .json path in this repository or an http(s) URL"));
  assert.ok(problems.includes("registry.services: service ids must be unique"));
  assert.throws(() => parseRegistry(bad), RegistryError);
  assert.deepEqual(validateRegistry({ version: 2, services: [] }), ["registry.version: must be 1", "registry.services: a list of 1 to 100 services"]);
  const noInput = structuredClone(raw);
  delete noInput.services[0].skills[0].input;
  assert.deepEqual(validateRegistry(noInput), ['services[0].skills[0]: missing "input"', "services[0].skills[0].input: must be { required, optional }"]);
  const url = structuredClone(raw);
  url.services[0].agent_card = "https://example.org/.well-known/agent-card.json";
  assert.deepEqual(validateRegistry(url), []);
});

test("match on the GEO fixture: the geo_audit step gets both GEO Lab entries with reasons, other steps get none", () => {
  const cards = geoCards();
  const [geo, positioning, review, brief] = cards.map((c) => match(c, reg));
  assert.deepEqual(geo.candidates.map((c) => [c.service_id, c.skill_id, c.fit, c.dispatchable]), [["geo-lab", "geo_audit", "full", false], ["geo-lab-mock", "geo_audit", "full", true]]);
  assert.equal(geo.candidates[0].score, geo.candidates[1].score, "same words, so the local service ranks first only by state");
  assert.deepEqual(geo.candidates[1].input, { url: "https://example.org/club" });
  assert.match(geo.candidates[0].reason, /^the task text names the skill; the task text has tags geo, audit; input url https:\/\/example\.org\/club; served over MCP, not A2A/);
  assert.equal(firstDispatchable(geo)?.service_id, "geo-lab-mock");

  for (const none of [positioning, review]) {
    assert.deepEqual(none.candidates, []);
    assert.match(none.reason, /^No candidate:/);
  }
  // "Bring the audit summary": one tag alone is not enough, so no guess.
  assert.match(review.text, /audit/);

  // The build brief mentions a GEO audit only in its data part: a partial fit without a URL, so nothing to send.
  assert.deepEqual(brief.candidates.map((c) => [c.service_id, c.fit, c.missing]), [["geo-lab", "part", ["url"]], ["geo-lab-mock", "part", ["url"]]]);
  assert.match(brief.candidates[1].reason, /only a part of the task fits/);
  assert.equal(firstDispatchable(brief), null);
});

test("match on the real demo results: the QR audit build brief and an empty result fit no service", () => {
  const doc = JSON.parse(readFileSync(new URL("../../demo-kit/artifacts/YQ15ERTK-host-result.json", import.meta.url), "utf8"));
  const cards = toTaskCards(parseRoomResultObject(doc.result), { roomCode: "YQ15-ERTK" });
  assert.equal(cards.length, 1);
  const r = match(cards[0], reg);
  assert.deepEqual(r.candidates, []);
  assert.match(r.reason, /A person does this task, or a service is added to the registry\.$/);
});

test("match rules: URL words do not count, geo_recommend needs a job id, ties are stable", () => {
  const one = (text: string) => match(toTaskCards(parseRoomResult(`Your next steps:\n- ${text}\n- other\n`), { roomCode: "X" })[0], reg);
  assert.deepEqual(one("Read https://example.org/geo-audit-competitors today").candidates, []);
  const rec = one("Recommend what to change first, from the GEO recommendations and evidence");
  assert.deepEqual(rec.candidates.map((c) => [c.skill_id, c.missing, c.dispatchable]), [["geo_recommend", ["job_id"], false]]);
  const vis = one("Measure the AI visibility and share of voice of https://example.org/club");
  assert.deepEqual(vis.candidates.map((c) => c.service_id), ["geo-lab", "geo-lab-mock"]);
  assert.deepEqual(one("Measure the AI visibility and share of voice of https://example.org/club").candidates, vis.candidates);
});

test("command line: match prints each task with its candidates and reasons", () => {
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const out = execFileSync(process.execPath, [cli, "match", fileURLToPath(new URL("../fixtures/fictional_geo_room_result.json", import.meta.url))], { encoding: "utf8" });
  assert.match(out, /^Task 1 \(next_step\): Ask the GEO Lab service/);
  assert.match(out, /2\. geo-lab-mock \/ geo_audit \[mock, A2A-JSONRPC\] score 14, fit full, dispatchable/);
  assert.match(out, /Task 2 \(next_step\): Draft a one-sentence positioning statement[^\n]*\n   No candidate:/);
});
