// v5 (server): representation mode (stance), auto_act, and "my view" (a seat's own questions and answers behind a
// read-only view token). In-process, memory store, scripted mediator.
import { createRoom, dumpOf, eq, J, join, newApp, ok, PLAN, req, ROOM, TestMediator, tool } from "./_helpers.ts";
import { MemoryStore } from "../../deploy/functions/rooms/store_memory.ts";
import { findContact, sha256Hex, viewTokenOf, WIRE } from "../../deploy/functions/rooms/core.ts";
import { instructionsFor } from "../../deploy/functions/rooms/rooms.ts";
import { AGENT_INSTRUCTIONS, NEXT, STANCE_TEXTS } from "../../deploy/functions/rooms/texts.ts";
import { renderTexts, TARGET } from "../../server/gen_texts.ts";

const viewOf = (url: string) => {
  const u = new URL(url);
  eq(u.search, "", "no query string in a view link");
  const h = new URLSearchParams(u.hash.slice(1));
  return { code: h.get("code")!, v: h.get("v")!, path: u.pathname };
};
const getView = (app: J, code: string, v: string) => req(app, "GET", `/rooms/${code}/view`, { token: v });

async function room(over: Record<string, unknown> = {}, clock = { t: Date.now() }) {
  const app = await newApp({ now: () => clock.t, store: new MemoryStore() });
  const med = await TestMediator.make(app);
  const c = await createRoom(app, over);
  await med.ready(c.code, PLAN);
  return { app, med, c, code: c.code as string, clock };
}

Deno.test("texts.ts is generated from rooms/texts/ (stance.json included)", async () => {
  eq(await renderTexts() === await Deno.readTextFile(TARGET), true, "texts.ts is stale: run server/gen_texts.ts");
});

Deno.test("stance and auto_act: stored, returned on create, join, status and to the mediator; immutable", async () => {
  const { app, med, c, code } = await room({ stance: "advocate", auto_act: true });
  eq([c.stance, c.auto_act], ["advocate", true]);
  const doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  eq([doc.stance, doc.auto_act], ["advocate", true]);
  const g = await join(app, code, "Alva Guest");
  eq([g.room.stance, g.room.auto_act], ["advocate", true]);
  ok(g.agent_instructions === instructionsFor({ stance: "advocate", auto_act: true }), "advocate + auto_act instructions");
  const st = await req(app, "GET", "/seat/status", { token: g.seat });
  eq([st.json.stance, st.json.auto_act], ["advocate", true]);
  const w = await med.work(0, 0);
  const snap = w.json.rooms.find((r: J) => r.code === code);
  eq([snap.stance, snap.auto_act], ["advocate", true]);
  // no route or tool changes them after creation: an unknown field on another call is refused
  eq((await req(app, "POST", `/rooms/${code}/lock`, { token: c.host_seat, body: { stance: "honest" } })).status, 400);
  const mcp = await tool(app, "room_join", { code, display_name: "Bo Guest", stance: "honest" });
  ok(mcp.isError && mcp.out.error.code === "unknown_field", "room_join refuses stance");
  eq(dumpOf(app).rooms.find((r) => r.code === code)!.doc.stance, "advocate");
});

Deno.test("defaults: no stance means honest, no auto_act means false; MCP room_create takes both", async () => {
  const { app, c, code } = await room();
  eq([c.stance, c.auto_act], ["honest", false]);
  const g = await join(app, code, "Alva Guest");
  eq([g.room.stance, g.room.auto_act], ["honest", false]);
  ok(g.agent_instructions.includes(STANCE_TEXTS.honest) && g.agent_instructions.includes(STANCE_TEXTS.auto_act_off), "honest + ask-first");
  ok(!g.agent_instructions.includes("advocate"), "no advocate text in an honest room");
  const m = await tool(app, "room_create", { ...ROOM, stance: "advocate", auto_act: false });
  ok(!m.isError, JSON.stringify(m.out));
  eq([m.out.stance, m.out.auto_act], ["advocate", false]);
  const list = await req(app, "POST", "/mcp", { body: { jsonrpc: "2.0", id: 7, method: "tools/list" } });
  const create = list.json.result.tools.find((t: J) => t.name === "room_create");
  eq(create.inputSchema.properties.stance.enum, ["honest", "advocate"]);
  eq(create.inputSchema.properties.auto_act.type, "boolean");
  const mv = list.json.result.tools.find((t: J) => t.name === "room_my_view");
  ok(mv && mv.annotations.readOnlyHint === true, "room_my_view listed, read-only");
});

Deno.test("invalid stance or auto_act is refused (REST and MCP)", async () => {
  const app = await newApp();
  for (const bad of [{ stance: "optimistic" }, { stance: "" }, { stance: 1 }, { stance: "Advocate" }, { auto_act: "true" }, { auto_act: 1 }]) {
    const r = await req(app, "POST", "/rooms", { body: { ...ROOM, ...bad } });
    eq(r.status, 400, JSON.stringify(bad) + " " + r.text);
    eq(r.json.error.code, "invalid_body");
  }
  const m = await tool(app, "room_create", { ...ROOM, stance: "liar" });
  ok(m.isError && m.out.error.code === "invalid_body", "MCP refuses");
});

Deno.test("a room created before v5 (no stance, no auto_act, no view hash) reads as honest / false everywhere", async () => {
  const { app, med, c, code } = await room();
  const store = app.store as MemoryStore;
  // turn it into a pre-v5 document
  const row = (await store.getRoom(code))!;
  delete row.doc.stance;
  delete row.doc.auto_act;
  for (const s of row.doc.seats) delete s.view_hash;
  eq(!!(await store.updateRoom(code, row.version, row.doc)), true);
  const st = await req(app, "GET", "/seat/status", { token: c.host_seat });
  eq([st.json.stance, st.json.auto_act], ["honest", false]);
  ok(typeof st.json.my_view_url === "string", "a pre-v5 seat gets a view link on status");
  const snap = (await med.work(0, 0)).json.rooms.find((r: J) => r.code === code);
  eq([snap.stance, snap.auto_act], ["honest", false]);
  eq(instructionsFor({}), instructionsFor({ stance: "honest", auto_act: false }));
  const v = viewOf(st.json.my_view_url);
  eq((await getView(app, code, v.v)).status, 200);
});

Deno.test("instruction texts: honest and advocate rule 16, auto_act rule 17; room_result guidance follows auto_act", async () => {
  ok(instructionsFor({ stance: "honest" }).startsWith(AGENT_INSTRUCTIONS), "common rules first");
  ok(instructionsFor({ stance: "advocate" }).includes("never invent facts, credentials, numbers"), "advocate never invents");
  ok(STANCE_TEXTS.advocate.includes("I don't know"), "advocate still says I don't know");
  ok(STANCE_TEXTS.auto_act_on.includes("before spending money, contacting anyone or sharing personal data"));
  ok(STANCE_TEXTS.auto_act_off.includes("ask your owner before you do anything outside this conversation"));
  for (const t of Object.values(STANCE_TEXTS)) ok(/^[\x20-\x7e]+$/.test(t), "ASCII only (deploy folder rule)");
  for (const auto of [false, true]) {
    const { app, med, c, code } = await room({ auto_act: auto });
    const g = await join(app, code, "Alva Guest");
    eq((await req(app, "POST", "/seat/answer", { token: g.seat, body: { question_id: g.questions.questions[0].id, answer: "Field notes." } })).status, 200);
    eq((await req(app, "POST", `/rooms/${code}/start`, { token: c.host_seat })).status, 200);
    eq((await med.result(code, { for_all: "Shared text of the room." })).status, 200);
    const r = await req(app, "GET", "/seat/result", { token: g.seat });
    eq([r.json.auto_act, r.json.next], [auto, auto ? NEXT.result_ok_auto : NEXT.result_ok]);
    ok(r.json.next.includes("```build-brief block and your owner agrees, you can build it yourself in a new, empty folder"), "build line");
    if (auto) ok(r.json.next.includes("ask for your owner's yes before anything is spent, sent or published"), "yes before spending");
  }
});

Deno.test("my view: own questions and answers only, readable only with the right view token; store holds no plain copy", async () => {
  const { app, med, c, code } = await room();
  const a = await join(app, code, "Alva Guest");
  const b = await join(app, code, "Bo Guest");
  const va = viewOf(a.my_view_url), vb = viewOf(b.my_view_url), vh = viewOf(c.my_view_url);
  eq([va.code, va.path.endsWith("/my.html")], [code, true]);
  ok(va.v !== vb.v && va.v !== vh.v && /^[A-Za-z0-9_-]{43}$/.test(va.v), "distinct 43-char view tokens");
  eq(va.v, await viewTokenOf(a.seat, code, a.seat_id), "view token = HKDF of the seat token");
  const SECRET_A = "Alva keeps transect notebooks from four spring seasons in the valley.";
  const SECRET_B = "Bo flies a camera drone over the wetland every second weekend.";
  const qa = a.questions.questions, qb = b.questions.questions;
  eq((await req(app, "POST", "/seat/answer", { token: a.seat, body: { answers: [
    { question_id: qa[0].id, answer: SECRET_A, confidence_label: "EXPLICIT", evidence: ["notes/transects.md"] },
    { question_id: qa[1].id, answer: "", unknown: true },
  ] } })).status, 200);
  eq((await req(app, "POST", "/seat/answer", { token: b.seat, body: { question_id: qb[0].id, answer: SECRET_B } })).status, 200);

  // store: no readable copy, no view token, no derived key; only the hash
  const dump = JSON.stringify(dumpOf(app));
  for (const t of [SECRET_A, SECRET_B, SECRET_A.slice(-30), va.v, vb.v, a.seat, b.seat]) ok(!dump.includes(t), "store holds " + t.slice(0, 10));
  const doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  eq(doc.seats.find((s) => s.seat_id === a.seat_id)!.view_hash, await sha256Hex(va.v));
  eq(doc.views![a.seat_id].length, 2);
  for (const box of doc.views![a.seat_id]) eq(Object.keys(box).sort(), ["ct", "iv", "v"]);

  // the right token reads its own seat only
  const r = await getView(app, code, va.v);
  eq(r.status, 200, r.text);
  eq([r.json.your_name, r.json.state, r.json.result_ready, r.json.stance], ["Alva Guest", "open", false, "honest"]);
  eq(r.json.rounds.length, 1);
  eq(r.json.rounds[0].round, 1);
  const items = r.json.rounds[0].items;
  eq(items.map((i: J) => i.question), [PLAN.participant[0].text, PLAN.participant[1].text]);
  eq([items[0].answer, items[0].confidence_label, items[1].unknown, items[1].confidence_label], [SECRET_A, "EXPLICIT", true, "UNKNOWN"]);
  ok(!r.text.includes(SECRET_B) && !r.text.includes("Bo Guest") && !r.text.includes(a.seat), "nothing of other seats, no seat token");
  // the host has not answered yet: its view lists its open questions without answers
  await req(app, "GET", "/seat/next?wait=0", { token: c.host_seat });
  const h = await getView(app, code, vh.v);
  eq(h.json.rounds[0].items.every((i: J) => i.open === true && !("answer" in i)), true);
  // MCP room_my_view with the seat token gives the same view
  const m = await tool(app, "room_my_view", { seat: a.seat });
  ok(!m.isError, JSON.stringify(m.out));
  eq(m.out.rounds, r.json.rounds);
  eq(m.out.my_view_url, a.my_view_url);

  // wrong tokens: another seat's token for this code reads that seat, never a mix; garbage, seat tokens, wrong code -> 401
  const wrong = [va.v.slice(0, 42) + (va.v.endsWith("A") ? "B" : "A"), a.seat, "x".repeat(43), "", va.v + "x"];
  for (const t of wrong) eq((await getView(app, code, t)).status, 401, "token " + t.slice(0, 6));
  eq((await req(app, "GET", `/rooms/${code}/view`)).status, 401, "no token");
  const other = await createRoom(app);
  eq((await getView(app, other.code, va.v)).status, 401, "view token of another room");
  eq((await getView(app, "ZZZZZZZZ", va.v)).status, 401, "unknown code: same 401");
  eq((await req(app, "GET", `/rooms/${code}/view?v=${va.v}`)).status, 400, "token in the query string is refused");
  void med;
});

Deno.test("a view token cannot answer, leave, start, lock, read the result or the seat status", async () => {
  const { app, med, c, code } = await room();
  const a = await join(app, code, "Alva Guest");
  const v = viewOf(a.my_view_url).v;
  const vh = viewOf(c.my_view_url).v;
  const qid = a.questions.questions[0].id;
  eq((await req(app, "POST", "/seat/answer", { token: v, body: { question_id: qid, answer: "Forged." } })).status, 401);
  eq((await req(app, "POST", "/seat/leave", { token: v })).status, 401);
  eq((await req(app, "GET", "/seat/result", { token: v })).status, 401);
  eq((await req(app, "GET", "/seat/status", { token: v })).status, 401);
  eq((await req(app, "GET", "/seat/next?wait=0", { token: v })).status, 401);
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: vh })).status, 401);
  eq((await req(app, "POST", `/rooms/${code}/lock`, { token: vh, body: {} })).status, 401);
  for (const name of ["room_answer", "room_leave", "room_result", "room_status", "room_my_view"]) {
    const args: J = { seat: v };
    if (name === "room_answer") Object.assign(args, { question_id: qid, answer: "Forged." });
    const m = await tool(app, name, args);
    ok(m.isError && m.out.error.code === "unauthorized", name + " with a view token");
  }
  // the question is still open and the seat still present
  const doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  eq(doc.questions.find((q) => q.id === qid)!.state, "open");
  eq(doc.seats.find((s) => s.seat_id === a.seat_id)!.left, false);
  void med;
});

Deno.test("my view after the result and close; retention purge removes the copies and the view link", async () => {
  const clock = { t: Date.now() };
  const { app, med, c, code } = await room({}, clock);
  const a = await join(app, code, "Alva Guest");
  const v = viewOf(a.my_view_url).v;
  eq((await req(app, "POST", "/seat/answer", { token: a.seat, body: { question_id: a.questions.questions[0].id, answer: "Field notes from spring." } })).status, 200);
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: c.host_seat })).status, 200);
  eq((await med.result(code, { for_all: "Shared text of the room." })).status, 200);
  let r = await getView(app, code, v);
  eq([r.json.state, r.json.result_ready], ["closing", true]);
  eq((await med.close(code)).status, 200);
  r = await getView(app, code, v);
  eq([r.json.state, r.json.result_ready, r.json.rounds[0].items[0].answer], ["closed", true, "Field notes from spring."]);
  ok(dumpOf(app).answers.length === 0, "answer rows are gone at close; the view copy stays until the purge");
  clock.t += 61 * 60_000;
  r = await getView(app, code, v);
  eq(r.status, 401, "after the purge the view hash is gone: " + r.text);
  const m = await tool(app, "room_my_view", { seat: a.seat });
  ok(!m.isError && m.out.view_expired === true && m.out.rounds.length === 0, JSON.stringify(m.out));
  const doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  ok(doc.purged_at && !doc.views && doc.seats.every((s) => !s.view_hash), "views and view hashes purged");
});

Deno.test("host removes a seat: its view copy and view link go; host status shows per-round counts without content", async () => {
  const { app, med, c, code } = await room();
  const a = await join(app, code, "Alva Guest");
  const b = await join(app, code, "Bo Guest");
  const SECRET = "Unique answer text of Alva that must not appear in the host status.";
  eq((await req(app, "POST", "/seat/answer", { token: a.seat, body: { answers: a.questions.questions.map((q: J, i: number) => ({ question_id: q.id, answer: i ? "slow" : SECRET })) } })).status, 200);
  const st = await req(app, "GET", "/seat/status", { token: c.host_seat });
  eq(st.json.rounds, [{ round: 1, seats_asked: 2, seats_answered: 1 }]);
  ok(!st.text.includes(SECRET), "no content in the host status");
  const g = await req(app, "GET", "/seat/status", { token: a.seat });
  ok(!("rounds" in g.json), "rounds only for the host");
  eq((await req(app, "POST", `/rooms/${code}/remove`, { token: c.host_seat, body: { seat_id: a.seat_id } })).status, 200);
  eq((await getView(app, code, viewOf(a.my_view_url).v)).status, 401);
  const doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  ok(!doc.views?.[a.seat_id], "removed seat's copy deleted");
  eq((await getView(app, code, viewOf(b.my_view_url).v)).status, 200);
  void med;
});

Deno.test("results: a build brief with a tech stack passes the contact ban; contacts inside it are still refused", async () => {
  const brief = [
    "Shared summary: two seats build a field notes app together.",
    "```build-brief",
    "Goal: a small web app for field notes with photo upload.",
    "Stack: Next.js 15, React 19, TypeScript, Tailwind, Supabase (Postgres), socket.io for live updates, deploy on fly.io.",
    "Packages: @supabase/supabase-js, @tanstack/react-query, @types/node.",
    "Run locally: npm run dev, open http://localhost:3000/notes, API on http://127.0.0.1:8787/api.",
    "Files: app/page.tsx, lib/db.ts, README.md, package.json. Version 1.2.0, 2026-12-18, 3 screens, 120 000 rows max.",
    "Done when: a note with a photo can be created, listed and deleted.",
    "```",
  ].join("\n");
  eq(findContact(brief), null, "build brief passes");
  ok(brief.length < WIRE.resultMax, "fits resultMax");
  const filler = "x".repeat(2900);
  ok(("```build-brief\n" + filler + "\n```").length + 4000 <= WIRE.resultMax, "a 3,000-character brief plus a 4,000-character summary fit");
  for (const bad of ["mail lead@example.com", "call +43 664 1234567", "see https://evil.example/x", "ping @johnsmith", "visit www.example.org", "http://localhost:3000/a@b.co"]) {
    eq(findContact("```build-brief\nStack: Deno.\n" + bad + "\n```") !== null, true, "inside a brief: " + bad);
  }
  eq(findContact("socket.io"), "url", "outside a brief the ban is unchanged");
  eq(findContact("npm i @supabase/supabase-js"), "handle", "outside a brief the ban is unchanged");
  // through the server
  const { app, med, c, code } = await room();
  const g = await join(app, code, "Alva Guest");
  eq((await req(app, "POST", "/seat/answer", { token: g.seat, body: { question_id: g.questions.questions[0].id, answer: "Field notes." } })).status, 200);
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: c.host_seat })).status, 200);
  const r = await med.result(code, { for_all: brief, [`for_seat:${g.seat_id}`]: "Your next steps: draft the data model." });
  eq(r.status, 200, r.text);
  const res = await req(app, "GET", "/seat/result", { token: g.seat });
  ok(res.json.result.shared === brief && res.json.result.for_you.startsWith("Your next steps"), "brief and next steps reach the seat");
});
