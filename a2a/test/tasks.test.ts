import assert from "node:assert/strict";
import { test } from "node:test";
import { parseRoomResult } from "../src/result.ts";
import { cardText, formatCards, toTaskCards } from "../src/tasks.ts";

const TEXT = "Your next steps:\n- First step\n- Second step\n```build-brief\n# Tiny tool\n## Problem\np\n## Users\nu\n## Must have\n- a\n- b\n## Not now\n- c\n## Stack\ns\n## Done when\n- [ ] d\n```";
const ids = () => {
  let n = 0;
  return () => `id-${++n}`;
};

test("each next step becomes a submitted task, the build brief one task with a data part", () => {
  const cards = toTaskCards(parseRoomResult(TEXT), { roomCode: "ABCD-EFGH", newId: ids(), now: () => "2026-12-18T15:00:00.000Z" });
  assert.equal(cards.length, 3);
  assert.deepEqual(cards[0], {
    id: "id-2",
    contextId: "id-1",
    status: { state: "TASK_STATE_SUBMITTED", timestamp: "2026-12-18T15:00:00.000Z" },
    artifacts: [],
    history: [{ messageId: "id-3", role: "ROLE_USER", parts: [{ text: "First step" }], taskId: "id-2", contextId: "id-1" }],
    metadata: { room_code: "ABCD-EFGH", source: "next_step", index: 1, auto_act: false },
  });
  assert.deepEqual(cards.map((c) => c.metadata.source), ["next_step", "next_step", "build_brief"]);
  assert.ok(cards.every((c) => c.contextId === "id-1"), "one context for the whole room result");
  const brief = cards[2].history[0].parts;
  assert.equal(brief[0].text, "Build the MVP from this build brief: Tiny tool");
  assert.equal(brief[1].mediaType, "application/json");
  assert.deepEqual(brief[1].data, { title: "Tiny tool", problem: "p", users: "u", must_have: ["a", "b"], not_now: ["c"], stack: "s", done_when: ["d"] });
  assert.equal(new Set(cards.map((c) => c.id)).size, 3);
});

test("auto_act is copied from the room and is off unless the room said on", () => {
  const c = parseRoomResult(TEXT);
  assert.equal(toTaskCards(c, { roomCode: "X" })[0].metadata.auto_act, false);
  assert.equal(toTaskCards(c, { roomCode: "X", autoAct: true })[0].metadata.auto_act, true);
});

test("pretty print: one line per card, the yes rule on top, contract notes at the end", () => {
  const c = parseRoomResult("Your next steps:\n- Only step\n");
  const out = formatCards(toTaskCards(c, { roomCode: "ABCD-EFGH", newId: ids() }), c.problems);
  assert.match(out, /^Room ABCD-EFGH: 1 task card, auto_act off\. Nothing starts without the person's yes\./);
  assert.match(out, / 1\. \[submitted\] next_step   Only step/);
  assert.match(out, /Note: next steps: expected 2 to 4 bullet points, found 1$/);
  assert.equal(cardText(toTaskCards(c, { roomCode: "X" })[0]), "Only step");
  assert.match(formatCards([]), /^No task cards/);
});
