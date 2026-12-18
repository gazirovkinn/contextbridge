// Finding 7: the honest-limits texts say only what the code does. First the texts, then the behaviour behind each
// sentence that names a deletion.
import { assert, assertEquals, createRoom, http, local, opts, scripted, Seat, sleep, start, tm, waitClosed, waitReady } from "./_lib.ts";
import { join, newApp, PLAN, req, TestMediator } from "../server/_helpers.ts";
import type { MemoryStore } from "../../deploy/functions/rooms/store_memory.ts";

await import("../../web/js/i18n.js");
// deno-lint-ignore no-explicit-any
const I18N = (globalThis as any).CBR.I18N;
const ROOT = new URL("../../", import.meta.url);

Deno.test("F7 text: the limits name the model provider, the hosting provider, the lazy purge, what stays, and the room code as the only gate", async () => {
  const keys = Object.keys(I18N.en).filter((k) => /^limits_\d+$/.test(k));
  const en = keys.map((k) => I18N.en[k]).join(" ");
  const ru = keys.map((k) => I18N.ru[k]).join(" ");
  for (const k of keys) assert(I18N.ru[k], `${k} has a Russian text`);
  for (const must of ["provider of that model", "Anthropic", "xAI", "hosting provider (Supabase)", "readable form", "next time someone opens", "What stays", "only gate", "seat token", "stands in your chat", "work out that the other side did not", "self-reported, not verified", "shapes the questions", "word for word"]) {
    assert(en.includes(must), `English limits lack "${must}"`);
  }
  for (const must of ["Anthropic", "xAI", "Supabase", "GitHub Pages", "60 минут"]) assert(ru.includes(must), `Russian limits lack "${must}"`);
  // the promises the code does not keep are gone, on the pages and in the texts the server sends
  const next = await Deno.readTextFile(new URL("texts/next.json", ROOT));
  const rules = await Deno.readTextFile(new URL("texts/agent_instructions.md", ROOT));
  const served = await Deno.readTextFile(new URL("deploy/functions/rooms/texts.ts", ROOT));
  for (const [where, text] of [["pages (en)", en], ["next.json", next], ["agent_instructions.md", rules], ["texts.ts", served]] as const) {
    for (const gone of ["never see another person's answers", "never another participant's answers", "Nobody else in the room sees your answers", "nobody learns who decided what", "for 60 minutes. Names, times and message counts stay"]) {
      assert(!text.includes(gone), `${where} still says: ${gone}`);
    }
  }
  assert(rules.includes("provider") && rules.includes("hosting provider"), "the rules an agent gets name who reads the answers");
});

Deno.test({ name: "F7 behaviour: when a room closes the stored answers are deleted; the mediator tells nobody how a side decided", ...opts, fn: async () => {
  const L = await local();
  try {
    const room = await createRoom(L.base, { title: "Team", goal: "Find a teammate for a hackathon.", template: "teammate_match", host_name: "Ana Fiction" });
    await waitReady(L.base, room.code);
    const ana = new Seat(L.base, "Ana Fiction", scripted(tm("rust and backend", "ux research"), { seal: "YES" }));
    ana.use(room.host_seat, room.host_seat_id);
    const ben = new Seat(L.base, "Ben Fiction", scripted(tm("ux research and interaction design", "rust"), { seal: "NO" }));
    await ben.join(room.code);
    const runs = [ana.run(30_000), ben.run(30_000)];
    await sleep(1200);
    await start(L.base, room);
    await Promise.all(runs);
    await waitClosed(L.base, room.code, 15_000);
    const dump = L.store.dump();
    assertEquals(dump.answers.filter((a) => a.code === room.code).length, 0, "answer rows left after close");
    const doc = dump.rooms.find((r) => r.code === room.code)!.doc;
    assertEquals([doc.questions.length, doc.plan], [0, undefined]);
    const text = String(ben.result?.result?.for_you) + String(ben.result?.result?.shared);
    assert(text.includes("no mutual match") && !/nobody learns/.test(text), "the result promises that nobody learns who decided: " + text.slice(0, 160));
  } finally {
    await L.stop();
  }
} });

Deno.test("F7 behaviour: 60 minutes after close the mediator's polling alone deletes results, goal, title and names (nobody opens the room)", async () => {
  let t = Date.now();
  const app = await newApp({ now: () => t });
  const med = await TestMediator.make(app);
  const room = (await req(app, "POST", "/rooms", { body: { title: "Team secret title", goal: "GOAL-TEXT of the room.", template: "open", host_name: "Mira Host" } })).json;
  await med.ready(room.code, PLAN);
  const a = await join(app, room.code, "Alva Guest");
  assertEquals((await req(app, "POST", "/seat/answer", { token: a.seat, body: { question_id: a.questions.questions[0].id, answer: "Soil sampling." } })).status, 200);
  await req(app, "POST", `/rooms/${room.code}/start`, { token: room.host_seat, body: {} });
  assertEquals((await med.result(room.code, { for_all: "SHARED TEXT", for_host: "HOST TEXT" })).status, 200);
  assertEquals((await med.close(room.code)).status, 200);
  t += 61 * 60_000;
  assertEquals((await med.work(0, 0)).status, 200); // the worker's poll; no seat and no page touches the room
  const dump = (app.store as MemoryStore).dump();
  const doc = dump.rooms.find((r) => r.code === room.code)!.doc as unknown as Record<string, unknown> & { seats: { display_name: string; result_key?: unknown }[]; result: Record<string, unknown> };
  assert(typeof doc.purged_at === "number", "not purged without an access");
  assert(!("sealed" in doc.result) && !("goal" in doc) && !("contacts" in doc), "sealed results or goal left");
  assertEquals([doc.title, doc.seats.map((s) => s.display_name).join("")], ["", ""], "title or names left after the purge");
  for (const s of doc.seats) assert(!("result_key" in s), "a wrapped seat key is left");
  const all = JSON.stringify(dump);
  for (const gone of ["Team secret title", "GOAL-TEXT", "Mira Host", "Alva Guest"]) assert(!all.includes(gone), `${gone} still in the store`);
  assertEquals(dump.answers.length, 0);
});

Deno.test("F7 behaviour: the stored length of an answer does not tell YES from NO (padding)", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const room = (await req(app, "POST", "/rooms", { body: { title: "t", goal: "g", template: "open", host_name: "Mira Host" } })).json;
  await med.ready(room.code, { participant: [{ key: "seal", text: "Yes or no?", answer_schema: { type: "choice", choices: ["YES", "NO"] } }] });
  const a = await join(app, room.code, "Alva Guest"), b = await join(app, room.code, "Bo Guest");
  await req(app, "POST", "/seat/answer", { token: a.seat, body: { question_id: a.questions.questions[0].id, answer: "YES" } });
  await req(app, "POST", "/seat/answer", { token: b.seat, body: { question_id: b.questions.questions[0].id, answer: "NO" } });
  const rows = (app.store as MemoryStore).dump().answers;
  assertEquals(rows.length, 2);
  assertEquals(rows[0].envelope.ct.length, rows[1].envelope.ct.length, "ciphertext lengths of YES and NO");
  // and the mediator still reads the answer
  assertEquals((await med.decrypt(rows[1].envelope, room.code, b.seat_id, rows[1].question_id)).answer, "NO");
});
