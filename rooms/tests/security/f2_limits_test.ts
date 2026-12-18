// Finding 2: limits per caller on creating and joining, no junk seat rows, no model call at creation, a model budget
// per room, host lock and remove, an optional passphrase for creating rooms.
import { assert, assertEquals, cand, createRoom, http, local, MockBackend, opts, sleep, SPEAKER, start, waitClosed, waitReady } from "./_lib.ts";
import { createApp } from "../../deploy/functions/rooms/app.ts";
import type { MemoryStore } from "../../deploy/functions/rooms/store_memory.ts";
import { sha256Hex } from "../../deploy/functions/rooms/core.ts";
import { MKEY, newApp, req } from "../server/_helpers.ts";
import { ClaudeCliBackend } from "../../mediator/backends/claude_cli.ts";
import { RunLog } from "../../mediator/backends/runlog.ts";
import { schemaHint } from "../../mediator/prompts.ts";

const OPEN = { title: "x", goal: "y", template: "open", host_name: "Zed" };
const from = (ip: string) => ({ "x-forwarded-for": ip });
const NAMES = ["Ada", "Bea", "Cy", "Dee", "Eli", "Fay", "Gus", "Hal", "Ivy", "Jo", "Kai", "Lea", "Max", "Nell"];

Deno.test("F2 create: the 11th room of one caller inside ten minutes is refused with 429 rate_limited; another caller is not affected; the window ends", async () => {
  let t = Date.now();
  const app = await newApp({ now: () => t });
  for (let i = 0; i < 10; i++) assertEquals((await req(app, "POST", "/rooms", { body: OPEN, headers: from("203.0.113.7") })).status, 200, `create ${i + 1}`);
  const r = await req(app, "POST", "/rooms", { body: OPEN, headers: from("203.0.113.7") });
  assertEquals([r.status, r.json.error?.code], [429, "rate_limited"]);
  assert(typeof r.json.next === "string" && /loop/.test(r.json.next), "the next sentence tells the agent not to retry in a loop");
  assertEquals((await req(app, "POST", "/rooms", { body: OPEN, headers: from("198.51.100.9") })).status, 200, "the host at another address still creates its room");
  t += 11 * 60_000;
  assertEquals((await req(app, "POST", "/rooms", { body: OPEN, headers: from("203.0.113.7") })).status, 200, "allowed again in the next window");
  // the store holds a hash of the caller, never the address
  const dump = JSON.stringify((app.store as MemoryStore).dump());
  assert(!dump.includes("203.0.113.7") && !dump.includes("198.51.100.9"), "a network address is stored");
});

Deno.test("F2 create: a limit for all callers together bounds what forged addresses can create", async () => {
  // deno-lint-ignore no-explicit-any
  const app = await newApp({ config: { createGlobal: 4 } as any });
  let ok = 0, busy = 0;
  for (let i = 0; i < 8; i++) {
    const r = await req(app, "POST", "/rooms", { body: OPEN, headers: from(`203.0.113.${i + 1}`) });
    if (r.status === 200) ok++;
    else if (r.json.error?.code === "server_busy") busy++;
  }
  assertEquals([ok, busy], [4, 4]);
});

Deno.test("F2 join: one caller cannot fill a room; refused joins leave no seat row; a guest from another address gets in", async () => {
  const app = await newApp();
  const room = (await req(app, "POST", "/rooms", { body: { ...OPEN, max_participants: 12 }, headers: from("198.51.100.9") })).json;
  let ok = 0;
  const codes: string[] = [];
  for (const n of NAMES.slice(0, 12)) {
    const r = await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: n }, headers: from("203.0.113.7") });
    if (r.status === 200) ok++;
    else codes.push(r.json.error?.code);
  }
  assertEquals(ok, 8, "joins of one caller into one room inside one window");
  assertEquals([...new Set(codes)], ["rate_limited"]);
  const real = await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "Real Guest" }, headers: from("192.0.2.33") });
  assertEquals(real.status, 200, "a guest from another address: " + JSON.stringify(real.json.error ?? {}));
  const dump = (app.store as MemoryStore).dump();
  assertEquals(dump.seats.length, 1 + 8 + 1, "one seat row per seat that exists: refused joins left none");
});

Deno.test("F2 join: a refused join (full room, taken name, started room) writes no seat row", async () => {
  const app = await newApp();
  const room = (await req(app, "POST", "/rooms", { body: { ...OPEN, max_participants: 2 } })).json;
  assertEquals((await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "Ada" } })).status, 200);
  const rows = () => (app.store as MemoryStore).dump().seats.length;
  const before = rows();
  assertEquals((await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "Bea" } })).json.error?.code, "room_full");
  assertEquals((await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "ada" } })).status >= 400, true);
  assertEquals(rows(), before, "seat rows after refused joins");
});

Deno.test("F2 host controls: lock stops joins (409 room_locked), remove ends a seat (410 seat_left), only the host may use them, REST and MCP", async () => {
  const app = await newApp();
  const room = (await req(app, "POST", "/rooms", { body: OPEN })).json;
  const a = (await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "Ada" } })).json;
  const b = (await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "Bea" } })).json;
  // a guest can do neither
  assertEquals((await req(app, "POST", `/rooms/${room.code}/lock`, { token: a.seat, body: { locked: true } })).json.error?.code, "forbidden");
  assertEquals((await req(app, "POST", `/rooms/${room.code}/remove`, { token: a.seat, body: { seat_id: b.seat_id } })).json.error?.code, "forbidden");
  // the host sees every seat with its id
  const st = (await req(app, "GET", "/seat/status", { token: room.host_seat })).json;
  assertEquals(st.seats.map((s: { display_name: string }) => s.display_name), ["Zed", "Ada", "Bea"]);
  assert(!("seats" in (await req(app, "GET", "/seat/status", { token: a.seat })).json), "a guest gets the seat list with ids");
  // remove
  const rm = await req(app, "POST", `/rooms/${room.code}/remove`, { token: room.host_seat, body: { seat_id: b.seat_id } });
  assertEquals([rm.status, rm.json.ok, rm.json.removed, rm.json.participants], [200, true, b.seat_id, 2]);
  for (const path of ["/seat/status", "/seat/result", "/seat/next?wait=0"]) {
    const r = await req(app, "GET", path, { token: b.seat });
    assertEquals([r.status, r.json.error?.code], [410, "seat_left"], path);
  }
  assertEquals((await req(app, "POST", `/rooms/${room.code}/remove`, { token: room.host_seat, body: { seat_id: room.host_seat_id } })).json.error?.code, "invalid_body", "the host seat cannot be removed");
  // lock
  const lk = await req(app, "POST", `/rooms/${room.code}/lock`, { token: room.host_seat, body: { locked: true } });
  assertEquals([lk.status, lk.json.locked], [200, true]);
  const j = await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "Bea" } });
  assertEquals([j.status, j.json.error?.code], [409, "room_locked"]);
  assertEquals((await req(app, "GET", `/rooms/${room.code}`)).json.locked, true);
  // MCP: the same two actions as tools
  const call = async (name: string, args: Record<string, unknown>) =>
    (await req(app, "POST", "/mcp", { body: { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } } })).json.result?.structuredContent;
  assertEquals((await call("room_lock", { seat: room.host_seat, locked: false })).locked, false);
  assertEquals((await req(app, "POST", `/rooms/${room.code}/join`, { body: { display_name: "Bea" } })).status, 200);
  assertEquals((await call("room_remove", { seat: room.host_seat, seat_id: a.seat_id })).removed, a.seat_id);
  assertEquals((await call("room_remove", { seat: a.seat, seat_id: room.host_seat_id })).error?.code, "seat_left");
});

Deno.test("F2 passphrase: with create_key_hash set, a room is created only with the organiser's passphrase", async () => {
  // deno-lint-ignore no-explicit-any
  const app = createApp({ mediatorKeyHash: await sha256Hex(MKEY), createKeyHash: await sha256Hex("stage-pass-fiction") } as any);
  const no = await req(app, "POST", "/rooms", { body: OPEN });
  assertEquals([no.status, no.json.error?.code], [403, "create_key_required"]);
  assertEquals((await req(app, "POST", "/rooms", { body: { ...OPEN, create_key: "wrong" } })).status, 403);
  assertEquals((await req(app, "POST", "/rooms", { body: { ...OPEN, create_key: "stage-pass-fiction" } })).status, 200);
});

Deno.test({ name: "F2 model: creating rooms calls no model; the plan call comes when a room starts", ...opts, fn: async () => {
  const backend = new MockBackend();
  const L = await local(backend);
  try {
    const rooms = [];
    for (let i = 0; i < 5; i++) rooms.push(await createRoom(L.base, SPEAKER));
    for (const r of rooms) await waitReady(L.base, r.code);
    assertEquals(backend.calls, [], "model calls after five creates");
    const c = cand(L.base, "Cara Fiction", "ai safety. public speaking");
    await c.join(rooms[0].code);
    const run = c.run(30_000);
    await sleep(1000);
    await start(L.base, rooms[0]);
    await run;
    assertEquals(backend.calls.filter((p) => p === "plan").length, 1, "one plan call, for the room that started");
    assertEquals((await waitClosed(L.base, rooms[0].code)).close_reason, "completed");
  } finally {
    await L.stop();
  }
} });

Deno.test({ name: "F2 model: creates do not use up a real backend's call cap (claude-cli with a fake runner: nothing is spawned)", ...opts, fn: async () => {
  const log = await Deno.makeTempFile({ suffix: ".jsonl" });
  let spawned = 0;
  const backend = new ClaudeCliBackend("sonnet", {
    runlog: new RunLog(log, 3), schemaHint,
    runner: () => (spawned++, Promise.resolve({ code: 0, stdout: JSON.stringify({ type: "result", result: '{"questions":[]}' }), stderr: "" })),
  });
  const L = await local(backend);
  try {
    const rooms = [];
    for (let i = 0; i < 6; i++) rooms.push(await createRoom(L.base, { title: "x", goal: "y", template: "open", host_name: "Zed" }));
    for (const r of rooms) await waitReady(L.base, r.code);
    assertEquals(spawned, 0, "model CLI spawned by anonymous creates");
    assertEquals(L.logs.filter((e) => e.event === "model_output_refused").length, 0);
  } finally {
    await L.stop();
    await Deno.remove(log).catch(() => {});
  }
} });

Deno.test({ name: "F2 model: the budget is per room: a room that used its calls falls back, the next room has its own", ...opts, fn: async () => {
  const backend = new MockBackend();
  const L = await local(backend, { roomCallsMax: 3 });
  try {
    const one = async () => {
      const before = backend.calls.length;
      const room = await createRoom(L.base, SPEAKER);
      await waitReady(L.base, room.code);
      const seats = [cand(L.base, "Cara Fiction", "ai safety. public speaking"), cand(L.base, "Dan Fiction", "marketing")];
      for (const s of seats) await s.join(room.code);
      const runs = seats.map((s) => s.run(30_000));
      await sleep(1000);
      await start(L.base, room);
      await Promise.all(runs);
      const st = await waitClosed(L.base, room.code);
      return { calls: backend.calls.length - before, state: st.state };
    };
    const a = await one();
    const b = await one();
    assertEquals([a.state, b.state], ["closed", "closed"]);
    assert(a.calls <= 3 && b.calls <= 3, `calls per room: ${a.calls}, ${b.calls}`);
    assertEquals(b.calls, a.calls, "the second room got the same budget as the first");
    assert(L.logs.some((e) => e.event === "room_budget_exhausted"), "budget exhaustion is logged");
  } finally {
    await L.stop();
  }
} });
