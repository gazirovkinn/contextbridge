// Limits with an injected clock: room lifetime, inactivity, answers per seat, wait cap, base paths.
import { createRoom, dumpOf, eq, J, join, newApp, ok, PLAN, req, rpc, TestMediator, tool } from "./_helpers.ts";

const MIN = 60_000;
const TIMED_OUT = "This room timed out without a result.";

function clock() {
  const c = { t: Date.UTC(2026, 11, 13, 10, 0, 0), now: () => c.t, add: (m: number) => (c.t += m * MIN) };
  return c;
}

Deno.test("limits: 30-minute lifetime closes the room with the timed-out result and deletes questions", async () => {
  const c = clock();
  const app = await newApp({ now: c.now });
  const med = await TestMediator.make(app);
  const r = await createRoom(app);
  await med.ready(r.code, PLAN);
  const a = await join(app, r.code, "Alva Guest");
  eq(new Date((await req(app, "GET", `/rooms/${r.code}`)).json.expires_at).getTime(), c.t + 30 * MIN);
  for (let i = 0; i < 3; i++) { // activity every 8 minutes keeps the idle timer fresh
    c.add(8);
    await join(app, r.code, `Guest ${["One", "Two", "Three"][i]}`); // SEC: names hold letters only
  }
  c.add(5); // 29 minutes
  eq((await req(app, "GET", `/rooms/${r.code}`)).json.state, "open");
  c.add(1.5); // 30.5 minutes
  const st = await req(app, "GET", `/rooms/${r.code}`);
  eq([st.json.state, st.json.progress], ["closed", 1]);
  const res = await req(app, "GET", "/seat/result", { token: a.seat });
  eq([res.json.state, res.json.result.for_you, res.json.result.shared], ["closed", TIMED_OUT, TIMED_OUT]);
  eq((await req(app, "GET", "/seat/next?wait=0", { token: a.seat })).json.type, "result_ready");
  const doc = dumpOf(app).rooms.find((x) => x.code === r.code)!.doc;
  eq([doc.questions.length, doc.close_reason, "plan" in doc], [0, "timed_out", false]);
  const ans = await req(app, "POST", "/seat/answer", { token: a.seat, body: { question_id: a.questions.questions[0].id, answer: "late" } });
  eq(ans.status, 410);
  const w = await med.work(0, 0);
  eq(w.json.rooms.find((x: J) => x.code === r.code).close_reason, "timed_out");
});

Deno.test("limits: 10 minutes without activity close the room; polls are not activity; mediator/work enforces it", async () => {
  const c = clock();
  const app = await newApp({ now: c.now });
  const med = await TestMediator.make(app);
  const r = await createRoom(app);
  c.add(5);
  await req(app, "GET", `/rooms/${r.code}`);
  await req(app, "GET", "/seat/status", { token: r.host_seat });
  await req(app, "GET", "/seat/next?wait=0", { token: r.host_seat });
  c.add(4.9);
  eq((await req(app, "GET", `/rooms/${r.code}`)).json.state, "open");
  c.add(0.2); // 10.1 minutes after creation, polls did not count
  eq((await req(app, "GET", `/rooms/${r.code}`)).json.state, "closed");

  const r2 = await createRoom(app);
  c.add(11);
  const w = await med.work(0, 0); // nobody touched the room; the worker's poll closes it
  const x = w.json.rooms.find((x: J) => x.code === r2.code);
  eq([x.state, x.close_reason, x.has_result], ["closed", "timed_out", true]);
  // the config store can raise the numbers
  const app2 = await newApp({ now: c.now });
  (app2.store as unknown as { setConfig(k: string, v: string): void }).setConfig("idle_minutes", "60");
  const r3 = await createRoom(app2);
  c.add(20);
  eq((await req(app2, "GET", `/rooms/${r3.code}`)).json.state, "open");
});

Deno.test("limits: 50 answers per seat", async () => {
  const app = await newApp({ config: { maxQuestionsPerSeat: 60 } });
  const med = await TestMediator.make(app);
  const r = await createRoom(app);
  await med.ready(r.code, { participant: [PLAN.participant[0]] });
  const a = await join(app, r.code, "Alva Guest");
  await join(app, r.code, "Bo Guest");
  eq((await req(app, "POST", `/rooms/${r.code}/start`, { token: r.host_seat })).status, 200);
  const q = await med.questions(r.code, 2, Array.from({ length: 50 }, (_, i) => ({ seat_id: a.seat_id, key: `k${i}`, text: `Follow-up number ${i}?` })));
  eq(q.status, 200, q.text);
  const ids = [a.questions.questions[0].id, ...q.json.questions.map((x: J) => x.id)] as string[];
  eq(ids.length, 51);
  const batch = (xs: string[]) => req(app, "POST", "/seat/answer", { token: a.seat, body: { answers: xs.map((id) => ({ question_id: id, answer: "yes" })) } });
  eq((await batch(ids.slice(0, 24))).status, 200);
  eq((await batch(ids.slice(24, 48))).status, 200);
  eq((await batch(ids.slice(48, 51))).json.error.code, "limit_reached"); // 48 + 3 > 50, all-or-nothing
  eq((await batch(ids.slice(48, 50))).json.accepted, 2);
  const over = await batch(ids.slice(50, 51));
  eq([over.status, over.json.error.code], [429, "limit_reached"]);
  eq((await batch(Array(25).fill(0).map((_, i) => ids[i]))).status, 400); // more than 24 per batch
  // questions per seat cap
  const too = await med.questions(r.code, 3, Array.from({ length: 10 }, () => ({ seat_id: a.seat_id, text: "One more?" })));
  eq(too.json.error.code, "limit_reached");
});

Deno.test("limits: wait is capped at 25 seconds (REST, MCP, mediator)", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const r = await createRoom(app);
  await med.ready(r.code, PLAN);
  const a = await join(app, r.code, "Alva Guest");
  const t0 = performance.now();
  eq((await req(app, "GET", "/seat/next?wait=25", { token: a.seat })).json.type, "questions"); // something is there: no waiting
  ok(performance.now() - t0 < 2000);
  for (const w of ["26", "-1", "1.5", "abc"]) eq((await req(app, "GET", `/seat/next?wait=${w}`, { token: a.seat })).status, 400, w);
  eq((await tool(app, "room_next", { seat: a.seat, wait_seconds: 26 })).isError, true);
  eq((await tool(app, "room_next", { seat: a.seat, wait_seconds: 25 })).out.type, "questions");
  eq((await req(app, "GET", "/mediator/work?wait=26", { token: med.key })).status, 400);
  eq((await req(app, "GET", "/mediator/work?wait=0&since=0&extra=1", { token: med.key })).status, 400);
  // a short real wait returns "wait" with retry_after_seconds
  const b = await join(app, r.code, "Bo Guest");
  await req(app, "POST", "/seat/answer", { token: b.seat, body: { answers: b.questions.questions.map((q: J) => ({ question_id: q.id, answer: "fast" })) } });
  const t1 = performance.now();
  const wt = await req(app, "GET", "/seat/next?wait=1", { token: b.seat });
  eq([wt.json.type, typeof wt.json.retry_after_seconds, typeof wt.json.next], ["wait", "number", "string"]);
  ok(performance.now() - t1 >= 900, "waited about one second");
});

Deno.test("limits: base path /rooms and /functions/v1/rooms route the same", async () => {
  const app = await newApp({ basePath: "/rooms" });
  for (const prefix of ["/rooms", "/functions/v1/rooms"]) {
    const c = await req(app, "POST", "/rooms", { prefix, body: { title: "Base", goal: "Base path check.", template: "open", host_name: "Mira Host" } });
    eq(c.status, 200, prefix + c.text);
    for (const p2 of ["/rooms", "/functions/v1/rooms"]) {
      const s = await req(app, "GET", `/rooms/${c.json.code}`, { prefix: p2 });
      eq([s.status, s.json.code], [200, c.json.code], p2);
      eq((await req(app, "GET", "/seat/status", { prefix: p2, token: c.json.host_seat })).status, 200);
    }
    const root = await req(app, "GET", "/", { prefix });
    eq([root.status, root.json.service], [200, "contextbridge-rooms"]);
    const m = await app.handler(new Request(`http://rooms.test${prefix}/mcp`, { method: "POST", body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) }));
    eq((await m.json()).result.tools.length, 12); // SEC: room_lock and room_remove added; v5: room_my_view
  }
  eq((await req(app, "GET", "/rooms/ABCDEFGH")).status, 404); // without the base path: /rooms is the base, ABCDEFGH a route
  eq((await req(app, "GET", "/elsewhere/rooms")).status, 404);
  void rpc;
});
