// The parser against the real results in demo-kit/artifacts (fictional participants) and against broken input.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { parseRoomResult, parseRoomResultObject } from "../src/result.ts";

const artifact = (name: string) => readFileSync(new URL(`../../demo-kit/artifacts/${name}`, import.meta.url), "utf8");

test("real host result YQ15-ERTK: the build brief is parsed field by field, no steps for this seat", () => {
  const doc = JSON.parse(artifact("YQ15ERTK-host-result.json"));
  const c = parseRoomResultObject(doc.result);
  assert.deepEqual(c.problems, []);
  assert.deepEqual(c.nextSteps, []);
  const b = c.buildBrief!;
  assert.equal(b.title, "QR Quick Audit for Small Agencies");
  assert.equal(b.problem, "Not stated in the room.");
  assert.match(b.users, /^Owners of small agencies/);
  assert.equal(b.must_have.length, 5);
  assert.equal(b.must_have[0], "QR code opens a mobile web page instantly");
  assert.equal(b.not_now.length, 4);
  assert.match(b.stack, /^React with TypeScript/);
  assert.equal(b.done_when.length, 5);
  assert.equal(b.done_when[0], "Scanning the QR code shows a first screen on a phone within 10 seconds");
});

test("real host result 4K7X-1H1B: no brief and no steps is a valid result", () => {
  const c = parseRoomResultObject(JSON.parse(artifact("4K7X1H1B-host-result.json")).result);
  assert.deepEqual(c, { nextSteps: [], askFirst: false, buildBrief: null, problems: [] });
});

test("real participant text from RESULTS.md: three next steps and the ask-first line", () => {
  const md = artifact("RESULTS.md");
  const own = md.slice(md.indexOf("Your next steps:"), md.indexOf("## What these runs show"));
  const c = parseRoomResult(own);
  assert.equal(c.nextSteps.length, 3);
  assert.match(c.nextSteps[0], /^Sketch a Figma flow/);
  assert.match(c.nextSteps[2], /before 19:00\.$/);
  assert.equal(c.askFirst, true);
  assert.deepEqual(c.problems, []);
  assert.equal(c.buildBrief, null);
});

test("bullets inside the brief are never taken as next steps, whatever the order", () => {
  const text = "```build-brief\n# T\n## Problem\np\n## Users\nu\n## Must have\n- a\n## Not now\n- b\n## Stack\ns\n## Done when\n- [x] c\n```\nYour next steps:\n- one\n- two\n";
  const c = parseRoomResult(text);
  assert.deepEqual(c.nextSteps, ["one", "two"]);
  assert.deepEqual(c.buildBrief, { title: "T", problem: "p", users: "u", must_have: ["a"], not_now: ["b"], stack: "s", done_when: ["c"] });
  assert.deepEqual(c.problems, []);
});

test("the brief comes from the shared text when the seat's own text has none", () => {
  const c = parseRoomResultObject({ for_you: "Your next steps:\n- one\n- two", shared: "```build-brief\n# S\n## Problem\np\n## Users\nu\n## Must have\n- a\n## Not now\n- b\n## Stack\ns\n## Done when\n- c\n```" });
  assert.deepEqual(c.nextSteps, ["one", "two"]);
  assert.equal(c.buildBrief?.title, "S");
});

test("contract breaks are reported, not guessed around", () => {
  const few = parseRoomResult("Your next steps:\n- only one\n");
  assert.deepEqual(few.nextSteps, ["only one"]);
  assert.deepEqual(few.problems, ["next steps: expected 2 to 4 bullet points, found 1"]);

  const many = parseRoomResult("Your next steps:\n- 1\n- 2\n- 3\n- 4\n- 5\n");
  assert.equal(many.nextSteps.length, 5);
  assert.match(many.problems[0], /found 5/);

  const partial = parseRoomResult("```build-brief\n# T\n## Problem\np\n## Budget\n100\n## Must have\n- a\n```");
  assert.ok(partial.problems.includes('build-brief: unknown heading "## Budget"'));
  assert.ok(partial.problems.includes('build-brief: missing "## Stack"'));
  assert.deepEqual(partial.buildBrief?.must_have, ["a"]);

  const open = parseRoomResult("```build-brief\n# T\n## Problem\np");
  assert.ok(open.problems.includes("build-brief: the block is not closed"));
  assert.equal(open.buildBrief?.problem, "p");
});

test("Windows line ends, numbered bullets and text with no contract parts", () => {
  assert.deepEqual(parseRoomResult("Your next steps:\r\n1. one\r\n2) two\r\nAsk your owner before doing any of these.\r\n").nextSteps, ["one", "two"]);
  assert.deepEqual(parseRoomResult("Conclusions: nothing to do.\n- a stray bullet"), { nextSteps: [], askFirst: false, buildBrief: null, problems: [] });
  assert.deepEqual(parseRoomResult(""), { nextSteps: [], askFirst: false, buildBrief: null, problems: [] });
});

test("oversized text is capped", () => {
  const c = parseRoomResult(`Your next steps:\n- ${"x".repeat(5000)}\n- two\n`);
  assert.equal(c.nextSteps[0].length, 500);
});
