import assert from "node:assert/strict";
import { test } from "node:test";
import { answerFromContext, extractNextSteps, needsOwner, ownerAnswers, parseInstruction, splitFacts, validDisplayName } from "../src/context.ts";

test("parseInstruction: join from text, with and without a hyphen in the code", () => {
  const a = parseInstruction([{ text: "Please join room abcd-efgh as Alex Example; here is what you know about me: I like Rust. I live in Graz." }]);
  assert.equal(a.action, "join");
  if (a.action !== "join") return;
  assert.equal(a.code, "ABCD-EFGH");
  assert.equal(a.displayName, "Alex Example");
  assert.deepEqual(a.facts, ["I like Rust.", "I live in Graz."]);
  assert.ok(!a.summary.includes("Rust"));
  const b = parseInstruction([{ text: "Join ContextBridge room ABCD1234 as Mira" }]);
  assert.deepEqual(b.action === "join" && [b.code, b.displayName, b.facts.length], ["ABCD1234", "Mira", 0]);
});

test("parseInstruction: refuses names the room service would refuse, and text with no instruction", () => {
  assert.equal(parseInstruction([{ text: "Join room ABCD1234 as Alex99" }]).action, "unknown");
  assert.equal(parseInstruction([{ text: "What can you do?" }]).action, "unknown");
  assert.equal(parseInstruction([{ data: { action: "create", title: "T", goal: "G", template: "nope", host_name: "Alex" } }]).action, "unknown");
  assert.equal(parseInstruction([{ data: { action: "join", code: "ABC", display_name: "Alex" } }]).action, "unknown");
});

test("parseInstruction: create from a data part", () => {
  const c = parseInstruction([{ data: { action: "create", title: "Weekend", goal: "What to build", template: "open", host_name: "Alex Example", context: "I like Rust." } }]);
  assert.equal(c.action, "create");
  if (c.action !== "create") return;
  assert.deepEqual([c.title, c.goal, c.template, c.hostName, c.facts], ["Weekend", "What to build", "open", "Alex Example", ["I like Rust."]]);
});

test("display names: one to three words of letters, up to 30 characters", () => {
  assert.ok(validDisplayName("Alex"));
  assert.ok(validDisplayName("Anne-Marie O'Neil"));
  assert.ok(!validDisplayName("Alex 2"));
  assert.ok(!validDisplayName("a b c d"));
  assert.ok(!validDisplayName("x".repeat(31)));
});

test("splitFacts: lines, sentences and bullets", () => {
  assert.deepEqual(splitFacts("- I like Rust\n- I live in Graz. I work nights."), ["I like Rust", "I live in Graz.", "I work nights."]);
});

test("answerFromContext: best matching facts, or unknown without a guess", () => {
  const facts = ["I build MCP servers in TypeScript.", "I am free on weekends.", "My budget is small."];
  const hit = answerFromContext({ id: "q1", text: "Which weekends is your owner free?" }, facts);
  assert.equal(hit.answer, "I am free on weekends.");
  assert.equal(hit.confidence_label, "EXPLICIT");
  assert.deepEqual(answerFromContext({ id: "q2", text: "Which languages does your owner speak?" }, facts), { question_id: "q2", answer: "", unknown: true });
  assert.deepEqual(answerFromContext({ id: "q3", text: "What about your owner?" }, facts), { question_id: "q3", answer: "", unknown: true });
});

test("needsOwner: permissions, consent, the final yes or no and closed shapes go to the person", () => {
  assert.ok(!needsOwner({ id: "q", text: "t" }, 1));
  assert.ok(needsOwner({ id: "q", text: "t", owner_only: true }, 1));
  assert.ok(needsOwner({ id: "q", text: "t" }, "consent"));
  assert.ok(needsOwner({ id: "q", text: "t" }, "seal"));
  assert.ok(needsOwner({ id: "q", text: "t", answer_schema: { type: "choice", choices: ["a", "b"] } }, 2));
});

test("ownerAnswers: several questions by line order or by id", () => {
  const qs = [
    { id: "q_a", text: "A?", answer_schema: { type: "boolean" } },
    { id: "q_b", text: "B?", answer_schema: { type: "number" } },
  ];
  const byOrder = ownerAnswers(qs, 2, "yes\n3");
  assert.deepEqual(byOrder, { ok: true, answers: [{ question_id: "q_a", answer: "true" }, { question_id: "q_b", answer: "3" }] });
  const byId = ownerAnswers(qs, 2, "q_b: 4\nq_a: no");
  assert.deepEqual(byId, { ok: true, answers: [{ question_id: "q_a", answer: "false" }, { question_id: "q_b", answer: "4" }] });
  assert.equal(ownerAnswers(qs, 2, "yes").ok, false);
  assert.deepEqual(ownerAnswers([{ id: "q_c", text: "C?" }], "consent", "no"), { ok: true, answers: [{ question_id: "q_c", answer: "NO" }] });
});

test("extractNextSteps: bullets, numbers, markdown heading, plain lines, none", () => {
  assert.deepEqual(extractNextSteps("Intro\n\nYour next steps:\n- One\n- Two\n\nMore text\n- not a step"), ["One", "Two"]);
  assert.deepEqual(extractNextSteps("## Your next steps\n1. First\n2) Second\n## Other\n- x"), ["First", "Second"]);
  assert.deepEqual(extractNextSteps("**Your next steps**\nCall Jonas\nWrite the spec\n\nDone"), ["Call Jonas", "Write the spec"]);
  assert.deepEqual(extractNextSteps("No such section here.\n- a"), []);
});
