// End-to-end over real HTTP on both sides: an A2A client -> the bridge -> a mocked rooms MCP endpoint.

import assert from "node:assert/strict";
import type { AddressInfo } from "node:net";
import { test } from "node:test";
import { Bridge } from "../src/bridge.ts";
import { createMcpClient } from "../src/mcp.ts";
import { createBridgeServer } from "../src/server.ts";
import { HOST_SEAT, SEAT, startMockRooms } from "./mock_rooms.ts";
import type { MockScript } from "./mock_rooms.ts";

type Json = Record<string, any>;

const CONTEXT = "I build MCP servers in TypeScript. I am free on weekends. My private note: the canary is PINEAPPLE-42.";
const JOIN = `Join room ABCD-EFGH as Alex Example; here is what you know about me: ${CONTEXT}`;
const RESULT = {
  state: "closed",
  result: {
    for_you: "You and Jonas fit: both want an agent project.\n\nYour next steps:\n- Message Jonas about the weekend slot\n- Draft the one-page spec\n\nNote: the room is closed.",
    shared: "The room agreed to build an agent project.",
    generated_at: "2026-12-18T15:00:00Z",
  },
};
const ROUND1 = {
  type: "questions",
  round: 1,
  questions: [
    { id: "q_1", text: "What has your owner built with MCP servers?" },
    { id: "q_2", text: "What is the budget for travelling abroad?" },
  ],
};

async function setup(script: MockScript, blockingWaitMs = 5000) {
  const mock = await startMockRooms(script);
  const bridge = new Bridge(createMcpClient(mock.url), { waitSeconds: 0, pollMs: 5, closingWaitMs: 20, blockingWaitMs });
  const server = createBridgeServer(bridge, { publicUrl: "http://bridge.test" });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  let n = 0;
  const post = (body: string, headers: Record<string, string> = {}) =>
    fetch(`${base}/a2a`, { method: "POST", headers: { "content-type": "application/json", "a2a-version": "1.0", ...headers }, body });
  const rpc = async (method: string, params: Json = {}, headers: Record<string, string> = {}) => {
    const res = await post(JSON.stringify({ jsonrpc: "2.0", id: ++n, method, params }), headers);
    return { raw: await res.clone().text(), body: (await res.json()) as Json };
  };
  const user = (parts: Json[], taskId?: string) => ({ messageId: `m-${++n}`, role: "ROLE_USER", parts, ...(taskId ? { taskId } : {}) });
  const until = async (id: string, state: string) => {
    for (let i = 0; i < 400; i++) {
      const t = (await rpc("GetTask", { id })).body.result;
      if (t.status.state === state) return t;
      await new Promise((r) => setTimeout(r, 5));
    }
    throw new Error(`task never reached ${state}`);
  };
  const close = async () => {
    server.closeAllConnections();
    await new Promise<void>((r) => server.close(() => r()));
    await mock.close();
  };
  return { mock, base, post, rpc, user, until, close };
}

test("agent card: A2A 1.0 shape, JSON-RPC interface, three skills", async () => {
  const s = await setup({ next: [] });
  try {
    const card = (await (await fetch(`${s.base}/.well-known/agent-card.json`)).json()) as Json;
    for (const f of ["name", "description", "supportedInterfaces", "version", "capabilities", "defaultInputModes", "defaultOutputModes", "skills"]) {
      assert.ok(f in card, `missing ${f}`);
    }
    assert.deepEqual(card.supportedInterfaces, [{ url: "http://bridge.test/a2a", protocolBinding: "JSONRPC", protocolVersion: "1.0" }]);
    assert.deepEqual(card.skills.map((k: Json) => k.id), ["create-room", "join-room", "report-result"]);
    for (const k of card.skills) assert.ok(k.name && k.description && Array.isArray(k.tags) && k.tags.length);
  } finally {
    await s.close();
  }
});

test("join: answers from context, unknown stays unknown, result and next steps come back as artifacts", async () => {
  const s = await setup({ next: [ROUND1, { type: "notice", text: "Round two starts soon." }, { type: "result_ready" }], result: RESULT });
  try {
    const { raw, body } = await s.rpc("SendMessage", { message: s.user([{ text: JOIN }]) });
    const task = body.result.task;
    assert.equal(task.status.state, "TASK_STATE_COMPLETED");
    assert.equal(task.status.message.role, "ROLE_AGENT");

    const join = s.mock.calls.find((c) => c.name === "room_join")!;
    assert.deepEqual(join.args, { code: "ABCD-EFGH", display_name: "Alex Example" });
    const answers = s.mock.calls.find((c) => c.name === "room_answer")!.args.answers as Json[];
    assert.match(answers[0].answer, /MCP servers in TypeScript/);
    assert.equal(answers[0].unknown, undefined);
    assert.deepEqual(answers[1], { question_id: "q_2", answer: "", unknown: true });
    assert.deepEqual(task.metadata, { answered: 1, unknown: 1 });

    const names = task.artifacts.map((a: Json) => a.name);
    assert.deepEqual(names, ["room-result", "shared-result", "next-step-1", "next-step-2"]);
    assert.equal(task.artifacts[2].parts[0].text, "Message Jonas about the weekend slot");
    assert.deepEqual(task.artifacts[3].parts[1].data, { kind: "next_step", index: 2, executed: false });
    for (const a of task.artifacts) assert.ok(a.artifactId && a.parts.length);

    // Privacy: the seat token and the person's context never leave the bridge through A2A.
    assert.ok(!raw.includes(SEAT), "seat token leaked");
    assert.ok(!raw.includes("PINEAPPLE-42"), "context leaked into the task");
    assert.match(task.history[0].parts[0].text, /context withheld: 3 facts/);
    assert.ok(task.history.some((m: Json) => /Notice from the mediator/.test(m.parts[0].text)));
    const got = (await s.rpc("GetTask", { id: task.id, historyLength: 1 })).body.result;
    assert.equal(got.history.length, 1);
  } finally {
    await s.close();
  }
});

test("input-required: a permission question goes to the person and their own words go back", async () => {
  const ownerOnly = {
    type: "questions",
    round: 2,
    questions: [{ id: "q_perm", text: "May the references your agent gives be shown to the room?", answer_schema: { type: "choice", choices: ["yes", "no"] }, owner_only: true }],
  };
  const s = await setup({ next: [ROUND1, ownerOnly, { type: "result_ready" }], result: RESULT });
  try {
    const first = (await s.rpc("SendMessage", { message: s.user([{ text: JOIN }]) })).body.result.task;
    assert.equal(first.status.state, "TASK_STATE_INPUT_REQUIRED");
    assert.match(first.status.message.parts[0].text, /\[q_perm\].*Reply with one of: yes \| no/s);
    assert.ok(!s.mock.calls.some((c) => (c.args.answers as Json[] | undefined)?.some((a) => a.question_id === "q_perm")));

    const bad = (await s.rpc("SendMessage", { message: s.user([{ text: "maybe" }], first.id) })).body.result.task;
    assert.equal(bad.status.state, "TASK_STATE_INPUT_REQUIRED");
    assert.match(bad.status.message.parts[0].text, /reply with one of yes \| no/i);

    const done = (await s.rpc("SendMessage", { message: s.user([{ text: "Yes" }], first.id) })).body.result.task;
    assert.equal(done.status.state, "TASK_STATE_COMPLETED");
    const sent = s.mock.calls.filter((c) => c.name === "room_answer").at(-1)!.args.answers as Json[];
    assert.deepEqual(sent, [{ question_id: "q_perm", answer: "yes", owner_confirmation: { source: "owner_message", words: "Yes" } }]);
  } finally {
    await s.close();
  }
});

test("consent: YES needs a contact channel, NO is always fine", async () => {
  const consent = { type: "questions", round: "consent", questions: [{ id: "q_c", text: "Exchange contact details?", answer_schema: { type: "owner_consent" } }] };
  const s = await setup({ next: [consent, { type: "result_ready" }], result: RESULT });
  try {
    const first = (await s.rpc("SendMessage", { message: s.user([{ text: JOIN }]) })).body.result.task;
    assert.equal(first.status.state, "TASK_STATE_INPUT_REQUIRED");
    const bare = (await s.rpc("SendMessage", { message: s.user([{ text: "yes" }], first.id) })).body.result.task;
    assert.equal(bare.status.state, "TASK_STATE_INPUT_REQUIRED");
    const done = (await s.rpc("SendMessage", { message: s.user([{ text: "YES, alex (fictional) on signal" }], first.id) })).body.result.task;
    assert.equal(done.status.state, "TASK_STATE_COMPLETED");
    const sent = s.mock.calls.filter((c) => c.name === "room_answer").at(-1)!.args.answers as Json[];
    assert.equal(sent[0].answer, "YES");
    assert.equal(sent[0].contact, "alex (fictional) on signal");
    assert.equal(sent[0].owner_confirmation.source, "owner_message");
  } finally {
    await s.close();
  }
});

test("cancel: the task is canceled and the seat leaves the room", async () => {
  const consent = { type: "questions", round: "consent", questions: [{ id: "q_c", text: "Exchange contact details?", answer_schema: { type: "owner_consent" } }] };
  const s = await setup({ next: [consent] });
  try {
    const first = (await s.rpc("SendMessage", { message: s.user([{ text: JOIN }]) })).body.result.task;
    const canceled = (await s.rpc("CancelTask", { id: first.id })).body.result;
    assert.equal(canceled.status.state, "TASK_STATE_CANCELED");
    assert.deepEqual(s.mock.calls.at(-1), { name: "room_leave", args: { seat: SEAT } });
    assert.equal((await s.rpc("CancelTask", { id: first.id })).body.error.code, -32002);
    assert.equal((await s.rpc("SendMessage", { message: s.user([{ text: "no" }], first.id) })).body.error.code, -32004);
  } finally {
    await s.close();
  }
});

test("a refused join fails the task with the service's error code", async () => {
  const s = await setup({ next: [], refuse: { room_join: "room_not_found" } });
  try {
    const task = (await s.rpc("SendMessage", { message: s.user([{ text: JOIN }]) })).body.result.task;
    assert.equal(task.status.state, "TASK_STATE_FAILED");
    assert.match(task.status.message.parts[0].text, /room_not_found/);
  } finally {
    await s.close();
  }
});

test("returnImmediately gives the task back at once; GetTask follows it to the end", async () => {
  const s = await setup({ next: [ROUND1, { type: "result_ready" }], result: RESULT });
  try {
    const task = (await s.rpc("SendMessage", { message: s.user([{ text: JOIN }]), configuration: { returnImmediately: true } })).body.result.task;
    assert.ok(["TASK_STATE_SUBMITTED", "TASK_STATE_WORKING", "TASK_STATE_COMPLETED"].includes(task.status.state));
    const end = await s.until(task.id, "TASK_STATE_COMPLETED");
    assert.equal(end.artifacts[0].name, "room-result");
  } finally {
    await s.close();
  }
});

test("streaming: the task first, then status and artifact events, closing on the terminal state", async () => {
  const s = await setup({ next: [ROUND1, { type: "result_ready" }], result: RESULT });
  try {
    const res = await s.post(JSON.stringify({ jsonrpc: "2.0", id: 7, method: "SendStreamingMessage", params: { message: s.user([{ text: JOIN }]) } }));
    assert.match(res.headers.get("content-type") ?? "", /text\/event-stream/);
    const text = await res.text();
    const events = text.split("\n\n").filter(Boolean).map((b) => JSON.parse(b.replace(/^data: /, "")) as Json);
    assert.ok(events.every((e) => e.jsonrpc === "2.0" && e.id === 7));
    assert.ok(events[0].result.task.id);
    assert.ok(events.some((e) => e.result.artifactUpdate?.artifact.name === "next-step-1"));
    assert.equal(events.at(-1)!.result.statusUpdate.status.state, "TASK_STATE_COMPLETED");
    assert.ok(!text.includes(SEAT));
  } finally {
    await s.close();
  }
});

test("create: the room code and share sentence come back, the host token does not; start goes through", async () => {
  const s = await setup({ next: [] }, 100);
  try {
    const data = { action: "create", title: "Fictional room", goal: "Find what to build", template: "open", host_name: "Alex Example", context: [CONTEXT] };
    const { raw, body } = await s.rpc("SendMessage", { message: s.user([{ data }]) });
    const task = body.result.task;
    assert.equal(task.status.state, "TASK_STATE_WORKING");
    assert.equal(task.artifacts[0].name, "room-created");
    assert.deepEqual(task.artifacts[0].parts[1].data, { code: "WXYZ2345", join_url: "https://example.invalid/join.html?code=WXYZ2345" });
    assert.ok(!raw.includes(HOST_SEAT), "host seat token leaked");
    const started = (await s.rpc("SendMessage", { message: s.user([{ text: "start" }], task.id) })).body.result.task;
    assert.match(started.status.message.parts[0].text, /Room started/);
    assert.ok(s.mock.calls.some((c) => c.name === "room_start" && c.args.seat === HOST_SEAT));
    await s.rpc("CancelTask", { id: task.id });
  } finally {
    await s.close();
  }
});

test("protocol errors: unknown task, unknown method, bad JSON, bad version, no instruction", async () => {
  const s = await setup({ next: [] });
  try {
    assert.equal((await s.rpc("GetTask", { id: "nope" })).body.error.code, -32001);
    assert.equal((await s.rpc("tasks/get", { id: "nope" })).body.error.code, -32601);
    assert.equal(((await (await s.post("{not json")).json()) as Json).error.code, -32700);
    assert.equal((await s.rpc("GetTask", { id: "nope" }, { "a2a-version": "0.3" })).body.error.code, -32009);
    assert.equal((await s.rpc("SendMessage", { message: { role: "ROLE_USER", parts: [] } })).body.error.code, -32602);
    assert.equal((await s.rpc("CreateTaskPushNotificationConfig", {})).body.error.code, -32003);
    const hello = (await s.rpc("SendMessage", { message: s.user([{ text: "hello there" }]) })).body.result;
    assert.equal(hello.task, undefined);
    assert.equal(hello.message.role, "ROLE_AGENT");
    assert.equal(s.mock.calls.length, 0, "no room call without an instruction");
  } finally {
    await s.close();
  }
});
