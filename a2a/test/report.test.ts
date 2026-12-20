// Report back: the review room goal and the status table, from the fictional room's tasks (one done, three not).

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import type { Task } from "../src/a2a.ts";
import { buildReview, GOAL_MAX, reviewGoal, scrub, statusTable } from "../src/report.ts";

const tasks = () => JSON.parse(readFileSync(new URL("../fixtures/fictional_room_tasks.json", import.meta.url), "utf8")) as Task[];

test("goal: starts with the line Review:, lists what was asked, summarises the GEO artifact as stub data", () => {
  const goal = reviewGoal(tasks());
  const lines = goal.split("\n");
  assert.equal(lines[0], "Review:");
  assert.equal(lines[1], "Results of room DEMO-0001, iteration 1.");
  assert.equal(lines[3], "1. Ask the GEO Lab service for a geo_audit of https://example.org/club for the Vienna student market.");
  assert.equal(lines[6], "4. Build brief: Club page that AI engines can quote");
  const done = lines[8];
  assert.match(done, /^1\. Done by geo-lab-mock\. GEO audit of https:\/\/example\.org\/club \(STUB DATA, not a measurement\): mention rate 0\.42 \(95% CI 0\.3-0\.55\), top-3 rate 0\.25/);
  assert.match(done, /Top recommendations: \(1\) Add a one-sentence factual positioning statement/);
  assert.match(done, /\(3\) Publish an up-to-date events page with dates\. \[effort low\]$/);
  assert.deepEqual(lines.slice(9, 12), ["2. Not done (submitted).", "3. Not done (submitted).", "4. Not done (submitted)."]);
  assert.ok(goal.length <= GOAL_MAX);
});

test("goal: no names, contacts or other URLs; only the measured offer's URL stays", () => {
  const goal = reviewGoal(tasks());
  assert.deepEqual(goal.match(/https?:\/\/\S+/g)?.map((u) => u.replace(/[.,]$/, "")), ["https://example.org/club", "https://example.org/club"]);
  assert.ok(!goal.includes("Competitor A") && !goal.includes("Demo Student AI Club"), "competitors and the offer appear by numbers and URL only");
  assert.ok(!goal.includes("evidence-1") && !goal.includes("source-1"));

  const t = tasks();
  t[1].history[0].parts[0].text = "Call +43 660 1234567 or mail anna@example.org, see https://example.org/private-notes, then use 0.30-0.55";
  const g = reviewGoal(t);
  assert.match(g, /2\. Call \[contact removed\] or mail \[contact removed\], see \[link removed\], then use 0\.30-0\.55/);
  assert.equal(scrub("https://example.org/club.", new Set(["https://example.org/club"])), "https://example.org/club.");
});

test("goal: a failed task says why, real measurements are not marked as stub, and the goal is cut to the limit", () => {
  const t = tasks();
  t[1].status = { state: "TASK_STATE_REJECTED", timestamp: "x", message: { messageId: "m", role: "ROLE_AGENT", parts: [{ text: "url is required" }] } };
  (t[0].artifacts[0].parts[1].data as Record<string, unknown>).data_source = "measurement";
  const g = reviewGoal(t);
  assert.match(g, /2\. Not done \(rejected\): url is required/);
  assert.match(g, /\(measured data\)/);
  t[2].history[0].parts[0].text = "x".repeat(5000);
  for (let i = 0; i < 6; i++) t.push(structuredClone(t[0]));
  const long = reviewGoal(t);
  assert.ok(long.length <= GOAL_MAX, `goal is ${long.length} characters`);
  assert.equal(long.split("\n")[0], "Review:");
  assert.ok(long.endsWith("nothing is sent without its person's yes."), "the closing line survives the cut");
  assert.ok(reviewGoal(tasks(), { maxChars: 600 }).length <= 600);
});

test("status table: one row per task with state, source, iteration, service and artifacts", () => {
  const rows = statusTable(tasks()).split("\n");
  assert.equal(rows.length, 6);
  assert.match(rows[0], /^#\s+state\s+source\s+iter\s+service\s+artifacts\s+review\s+task$/);
  assert.match(rows[2], /^1\s+completed\s+next_step\s+1\s+geo-lab-mock\s+2\s+-\s+Ask the GEO Lab service/);
  assert.match(rows[5], /^4\s+submitted\s+build_brief\s+1\s+-\s+0\s+-\s+Build brief: Club page that AI engines can quote$/);
  assert.deepEqual(Object.keys(buildReview(tasks())), ["goal", "table"]);
});

test("command line: report prints the goal and the table", () => {
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const out = execFileSync(process.execPath, [cli, "report", fileURLToPath(new URL("../fixtures/fictional_room_tasks.json", import.meta.url))], { encoding: "utf8" });
  assert.match(out, /^Review room goal \(\d+ of 2000 characters; a person pastes it into the room site\):\n\nReview:\n/);
  assert.match(out, /\nStatus:\n\n#\s+state/);
});
