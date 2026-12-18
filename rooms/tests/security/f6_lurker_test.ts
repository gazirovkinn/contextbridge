// Finding 6: a seat that did not take part gets no result content; names are visible to seats only.
import { assert, assertEquals, createRoom, http, local, opts, scripted, Seat, sleep, start, waitClosed, waitReady } from "./_lib.ts";
import { join, newApp, PLAN, req, TestMediator } from "../server/_helpers.ts";

const NOT_PART = "Your seat did not answer the interview, so it gets no result of this room.";

Deno.test("F6 server: a guest seat that answered nothing gets the fixed line and no shared text, whatever the mediator posts", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const room = (await req(app, "POST", "/rooms", { body: { title: "Field study", goal: "Pair people.", template: "open", host_name: "Mira Host" } })).json;
  await med.ready(room.code, PLAN);
  const alva = await join(app, room.code, "Alva Guest");
  const zed = await join(app, room.code, "Zed");
  assertEquals((await req(app, "POST", "/seat/answer", { token: alva.seat, body: { question_id: alva.questions.questions[0].id, answer: "Soil sampling." } })).status, 200);
  assertEquals((await req(app, "POST", `/rooms/${room.code}/start`, { token: room.host_seat, body: {} })).status, 200);
  const SHARED = "SHARED: the pair fits because of soil sampling and transect work.";
  const r = await med.result(room.code, { for_all: SHARED, for_host: "HOST: counts.", [`for_seat:${alva.seat_id}`]: "ALVA: yours.", [`for_seat:${zed.seat_id}`]: "ZED: a text addressed to the silent seat." });
  assertEquals(r.status, 200, r.text);
  const a = (await req(app, "GET", "/seat/result", { token: alva.seat })).json.result;
  assertEquals([a.for_you, a.shared], ["ALVA: yours.", SHARED]);
  const z = (await req(app, "GET", "/seat/result", { token: zed.seat })).json.result;
  assertEquals(z.for_you, NOT_PART);
  assert(!("shared" in z), "the silent seat reads the shared text");
  const h = (await req(app, "GET", "/seat/result", { token: room.host_seat })).json.result;
  assertEquals([h.for_you, h.shared], ["HOST: counts.", SHARED], "the host seat always gets its view");
});

Deno.test("F6 server: a seat the mediator names in not_part (it answered, but nothing) gets the fixed line and no shared text; the host cannot be named", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const room = (await req(app, "POST", "/rooms", { body: { title: "Field study", goal: "Pair people.", template: "open", host_name: "Mira Host" } })).json;
  await med.ready(room.code, PLAN);
  const alva = await join(app, room.code, "Alva Guest");
  const zed = await join(app, room.code, "Zed");
  for (const s of [alva, zed]) {
    assertEquals((await req(app, "POST", "/seat/answer", { token: s.seat, body: { question_id: s.questions.questions[0].id, answer: "", unknown: true } })).status, 200);
  }
  await req(app, "POST", `/rooms/${room.code}/start`, { token: room.host_seat, body: {} });
  const SHARED = "SHARED: the pair fits because of soil sampling and transect work.";
  const audiences = { for_all: SHARED, for_host: "HOST: counts." };
  const r = await med.post(room.code, "result", { audiences, seal_sha256: "0".repeat(64), not_part: [zed.seat_id, room.host_seat_id] });
  assertEquals(r.status, 200, r.text);
  const z = (await req(app, "GET", "/seat/result", { token: zed.seat })).json.result;
  assertEquals(z.for_you, NOT_PART);
  assert(!("shared" in z), "the seat named in not_part reads the shared text");
  assertEquals((await req(app, "GET", "/seat/result", { token: alva.seat })).json.result.shared, SHARED, "a seat that is not named keeps its view");
  assertEquals((await req(app, "GET", "/seat/result", { token: room.host_seat })).json.result.shared, SHARED, "the host seat always gets its view");
});

Deno.test("F6 server: names are shown to seats only; the public status has a count and no name", async () => {
  const app = await newApp();
  const room = (await req(app, "POST", "/rooms", { body: { title: "t", goal: "g", template: "shortlist", host_name: "Hanna Host" } })).json;
  const a = await join(app, room.code, "Alva Guest");
  const pub = (await req(app, "GET", `/rooms/${room.code}`)).json;
  assertEquals([pub.participants, pub.joined_names], [2, []]);
  assert(!JSON.stringify(pub).includes("Alva") && !JSON.stringify(pub).includes("Hanna"), "a name in the public status");
  assertEquals((await req(app, "GET", "/seat/status", { token: a.seat })).json.joined_names, ["Hanna Host", "Alva Guest"]);
});

async function fitRoom(lurk: (s: Seat) => Promise<unknown> | void) {
  const L = await local();
  try {
    const room = await createRoom(L.base, { title: "Fit check", goal: "Does the service fit the cafe's need?", template: "service_fit", host_name: "Cafe Fiktiv" });
    await waitReady(L.base, room.code);
    const company = new Seat(L.base, "Cafe Fiktiv", scripted((t) => (/problem|need/i.test(t) ? "we need seo. reviews. local search" : /tried/i.test(t) ? "social media, no results" : /constraints/i.test(t) ? "part-time, german" : "more customers")));
    company.use(room.host_seat, room.host_seat_id);
    const service = new Seat(L.base, "Geo Lab Fiktiv", scripted((t) => (/service do|offer|cases|method|step by step/i.test(t) ? "seo. structured data. reviews. local search" : "no e-commerce")));
    await service.join(room.code);
    const lurker = new Seat(L.base, "Zed", scripted(() => null)); // every answer: unknown
    await lurker.join(room.code);
    const runs: Promise<unknown>[] = [company.run(30_000), service.run(30_000)];
    const lurking = lurk(lurker);
    if (lurking) runs.push(lurking);
    await sleep(1200);
    await start(L.base, room);
    await Promise.all(runs);
    await waitClosed(L.base, room.code, 15_000);
    return {
      company: String(company.result?.result?.for_you),
      lurker: (await http(L.base, "GET", "/seat/result", undefined, lurker.token)).json.result ?? {},
    };
  } finally {
    await L.stop();
  }
}

Deno.test({ name: "F6 room: a silent third seat in a service_fit room reads nothing of the result", ...opts, fn: async () => {
  const r = await fitRoom(() => {});
  assert(r.company.includes("Fit: yes."), "the two real sides have their result: " + r.company.slice(0, 80));
  assertEquals(r.lurker.for_you, NOT_PART);
  assert(!("shared" in r.lurker) && !JSON.stringify(r.lurker).includes("local search"), "the lurker reads the result");
} });

Deno.test({ name: "F6 room: a third seat that answers every question with unknown did not take part either", ...opts, fn: async () => {
  const r = await fitRoom((lurker) => lurker.run(30_000));
  assert(r.company.includes("Fit: yes."), "the two real sides have their result: " + r.company.slice(0, 80));
  assertEquals(r.lurker.for_you, NOT_PART);
  assert(!("shared" in r.lurker) && !JSON.stringify(r.lurker).includes("local search"), "the seat without one real answer reads the result");
} });
