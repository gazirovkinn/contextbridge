// S3: results and contacts are sealed to the seat token. The store never holds a readable result or contact;
// only the holder of a seat token opens that seat's result; after the retention window everything sealed is purged.
import { createRoom, dumpOf, eq, J, join, newApp, ok, PLAN, req, TestMediator, tool } from "./_helpers.ts";
import { MemoryStore } from "../../deploy/functions/rooms/store_memory.ts";
import { contactAad, openSealed, resultAad, sha256Hex, unwrapSeatKey } from "../../deploy/functions/rooms/core.ts";

const AU_TEXT = {
  for_host: "HOST-ONLY: the quiet orchard plan worked for two of the three seats.",
  for_all: "SHARED: three participants were interviewed and one pair fits well together.",
  host: "HOSTSEAT-OWN: your own profile matched the river survey group best of all.",
  alva: "ALVA-ONLY: your transect notebooks fit exactly one partner in this room.",
  bo: "BO-ONLY: drone photography found no fitting partner in this room this time.",
  cleo: "CLEO-ONLY: this text must never be sealed because cleo left the room early.",
};
const CONTACT = { alva: "Contact of Bo Guest: bo.guest@example.test", bo: "Contact of Alva Guest: alva.guest@example.test" };

async function setup(clock: { t: number }, store = new MemoryStore()) {
  const app = await newApp({ now: () => clock.t, store });
  const med = await TestMediator.make(app);
  const c = await createRoom(app);
  const code = c.code as string;
  await med.ready(code, PLAN);
  const seats: Record<string, J> = { host: { seat: c.host_seat, seat_id: c.host_seat_id } };
  for (const n of ["alva", "bo", "cleo"]) seats[n] = await join(app, code, n[0].toUpperCase() + n.slice(1) + " Guest");
  // SEC (finding 6): a guest seat gets a result only if it answered something in round 1
  for (const n of ["alva", "bo"]) {
    const a = await req(app, "POST", "/seat/answer", { token: seats[n].seat, body: { question_id: seats[n].questions.questions[0].id, answer: "Transects and field notes." } });
    eq(a.status, 200, a.text);
  }
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: seats.host.seat })).status, 200);
  eq((await req(app, "POST", "/seat/leave", { token: seats.cleo.seat })).status, 200);
  return { app, med, code, seats };
}
const audiences = (seats: Record<string, J>): Record<string, string> => ({
  for_host: AU_TEXT.for_host,
  for_all: AU_TEXT.for_all,
  [`for_seat:${seats.host.seat_id}`]: AU_TEXT.host,
  [`for_seat:${seats.alva.seat_id}`]: AU_TEXT.alva,
  [`for_seat:${seats.bo.seat_id}`]: AU_TEXT.bo,
  [`for_seat:${seats.cleo.seat_id}`]: AU_TEXT.cleo,
});

Deno.test("sealed result: store holds no readable result or contact; each seat opens exactly its own view", async () => {
  const clock = { t: Date.now() };
  const { app, med, code, seats } = await setup(clock);
  eq((await med.result(code, audiences(seats))).status, 200);

  // the store: no audience text, one sealed envelope per present seat, none for the seat that left
  let s = JSON.stringify(dumpOf(app));
  for (const t of Object.values(AU_TEXT)) ok(!s.includes(t), "audience text in store: " + t.slice(0, 12));
  for (const t of Object.values(AU_TEXT)) ok(!s.includes(t.slice(-40)), "40-character tail of an audience in store");
  let doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  ok(!("audiences" in doc.result!), "no audiences field");
  eq(Object.keys(doc.result!.sealed!).sort(), [seats.host.seat_id, seats.alva.seat_id, seats.bo.seat_id].sort());
  for (const b of Object.values(doc.result!.sealed!)) {
    eq(Object.keys(b).sort(), ["alg", "ct", "epk", "iv", "v"]);
    eq([b.v, b.alg, Object.keys(b.epk).sort()], [1, "ECDH-ES+A256GCM", ["crv", "kty", "x", "y"]]);
  }

  // contacts after mutual consent: sealed per seat as well
  eq((await med.post(code, "contact", { contacts: { [seats.alva.seat_id]: CONTACT.alva, [seats.bo.seat_id]: CONTACT.bo } })).status, 200);
  eq((await med.post(code, "contact", { contacts: { [seats.alva.seat_id]: "again" } })).status, 409, "contact posted twice");
  s = JSON.stringify(dumpOf(app));
  for (const t of Object.values(CONTACT)) ok(!s.includes(t) && !s.includes(t.split(": ")[1]), "contact text in store");
  doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  eq(Object.keys(doc.contacts!).sort(), [seats.alva.seat_id, seats.bo.seat_id].sort());
  for (const b of Object.values(doc.contacts!)) eq(Object.keys(b).sort(), ["alg", "ct", "epk", "iv", "v"]);

  // each seat reads exactly its own view, by REST and by MCP
  const want: Record<string, J> = {
    host: { for_you: AU_TEXT.for_host + "\n\n" + AU_TEXT.host, shared: AU_TEXT.for_all },
    alva: { for_you: AU_TEXT.alva, shared: AU_TEXT.for_all, contact: CONTACT.alva },
    bo: { for_you: AU_TEXT.bo, shared: AU_TEXT.for_all, contact: CONTACT.bo },
  };
  for (const n of ["host", "alva", "bo"]) {
    const r = await req(app, "GET", "/seat/result", { token: seats[n].seat });
    eq(r.status, 200, r.text);
    const { generated_at, ...rest } = r.json.result;
    eq(rest, want[n], n);
    ok(typeof generated_at === "string" && r.json.state === "closing" && typeof r.json.next === "string");
    const m = await tool(app, "room_result", { seat: seats[n].seat });
    eq(m.out, r.json, `${n}: MCP and REST agree`);
    for (const [k, t] of Object.entries(AU_TEXT)) {
      const mine = k === "for_all" || k === n || (n === "host" && k === "for_host");
      eq(r.text.includes(t), mine, `${n} and ${k}`);
    }
    for (const [k, t] of Object.entries(CONTACT)) eq(r.text.includes(t), k === n, `${n} and contact of ${k}`);
  }
  eq((await req(app, "GET", "/seat/result", { token: seats.cleo.seat })).json.error.code, "seat_left");
  eq((await req(app, "GET", "/seat/result", { token: "x".repeat(43) })).status, 401, "wrong token");

  // a box moved to another seat's slot does not open (AAD and key are bound to code|seat)
  const alvaBox = doc.result!.sealed![seats.alva.seat_id];
  const seatOf = (n: string) => doc.seats.find((x) => x.seat_id === seats[n].seat_id)!;
  const boKey = await unwrapSeatKey(seats.bo.seat, code, seats.bo.seat_id, seatOf("bo").result_key!);
  const alvaKey = await unwrapSeatKey(seats.alva.seat, code, seats.alva.seat_id, seatOf("alva").result_key!);
  const fails = async (f: () => Promise<unknown>) => f().then(() => false, () => true);
  ok(await fails(() => openSealed(boKey, alvaBox, resultAad(code, seats.bo.seat_id))), "alva's box opened in bo's slot");
  ok(await fails(() => openSealed(alvaKey, alvaBox, resultAad(code, seats.bo.seat_id))), "alva's box opened under bo's AAD");
  ok(await fails(() => openSealed(alvaKey, alvaBox, contactAad(code, seats.alva.seat_id))), "result box opened as contact");
  eq(JSON.parse(await openSealed(alvaKey, alvaBox, resultAad(code, seats.alva.seat_id))).for_you, AU_TEXT.alva);
  // the same move through the store: bo's fetch fails, it never returns alva's text
  const row = (await app.store.getRoom(code))!;
  const moved = structuredClone(row.doc);
  moved.result!.sealed![seats.bo.seat_id] = alvaBox;
  ok(await app.store.updateRoom(code, row.version, moved));
  const mr = await req(app, "GET", "/seat/result", { token: seats.bo.seat });
  eq(mr.status, 500);
  ok(!mr.text.includes(AU_TEXT.alva));

  // the private key cannot be unwrapped from what the store holds
  const d = dumpOf(app);
  s = JSON.stringify(d);
  for (const n of ["host", "alva", "bo", "cleo"]) ok(!s.includes(seats[n].seat), `token of ${n} in store`);
  for (const seat of d.rooms.find((r) => r.code === code)!.doc.seats) {
    eq(Object.keys(seat.result_key!).sort(), ["iv", "pub", "wrapped"]);
    ok(!("d" in seat.result_key!.pub), "private scalar in the public key");
    ok(await fails(() => unwrapSeatKey(seat.token_hash, code, seat.seat_id, seat.result_key!)), "unwrapped with the token hash");
  }
  const hostSeat = d.rooms.find((r) => r.code === code)!.doc.seats.find((x) => x.is_host)!;
  eq(hostSeat.token_hash, await sha256Hex(seats.host.seat));
  ok(await fails(() => unwrapSeatKey(seats.alva.seat, code, hostSeat.seat_id, hostSeat.result_key!)), "another seat's token unwraps the host key");
});

Deno.test("sealed result: timed-out room serves the fixed text and seals nothing; result_minutes from config", async () => {
  const clock = { t: Date.now() };
  const store = new MemoryStore({ result_minutes: "5" });
  const app = await newApp({ now: () => clock.t, store });
  const c = await createRoom(app);
  clock.t += 31 * 60_000;
  const r = await req(app, "GET", "/seat/result", { token: c.host_seat });
  eq([r.status, r.json.state, r.json.result.for_you, r.json.result.shared], [200, "closed", "This room timed out without a result.", "This room timed out without a result."]);
  const doc = dumpOf(app).rooms[0].doc;
  eq([doc.result!.fixed, "sealed" in doc.result!, doc.close_reason], ["timed_out", false, "timed_out"]);
  eq((await req(app, "GET", `/rooms/${c.code}`)).json.close_reason, "timed_out");
  clock.t += 6 * 60_000;
  const x = await req(app, "GET", "/seat/result", { token: c.host_seat });
  eq([x.status, x.json.state, x.json.result_expired, "result" in x.json], [200, "closed", true, false]);
});

Deno.test("sealed result: retention window, lazy purge of sealed results, contacts, wrapped keys and goal", async () => {
  const clock = { t: Date.now() };
  const { app, med, code, seats } = await setup(clock);
  eq((await med.result(code, audiences(seats))).status, 200);
  eq((await med.post(code, "contact", { contacts: { [seats.alva.seat_id]: CONTACT.alva, [seats.bo.seat_id]: CONTACT.bo } })).status, 200);
  eq((await med.close(code)).status, 200);
  eq((await req(app, "GET", `/rooms/${code}`)).json.close_reason, "completed");

  clock.t += 59 * 60_000; // inside the default 60 minutes
  const before = await req(app, "GET", "/seat/result", { token: seats.alva.seat });
  eq([before.json.state, before.json.result.for_you, before.json.result.contact], ["closed", AU_TEXT.alva, CONTACT.alva]);
  let doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  ok(doc.result!.sealed && doc.contacts && doc.goal && !doc.purged_at, "nothing purged inside the window");

  clock.t += 2 * 60_000;
  const after = await req(app, "GET", "/seat/result", { token: seats.alva.seat });
  eq(after.status, 200);
  eq([after.json.state, after.json.result_expired, "result" in after.json], ["closed", true, false]);
  ok(/deleted from the server/.test(after.json.next) && /owner/.test(after.json.next), after.json.next);
  const m = await tool(app, "room_result", { seat: seats.host.seat });
  eq(m.out.result_expired, true);
  doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  ok(!("sealed" in doc.result!) && !("contacts" in doc) && !("goal" in doc), "sealed, contacts or goal left after purge");
  for (const seat of doc.seats) ok(!("result_key" in seat), "wrapped key left after purge");
  ok(typeof doc.purged_at === "number");
  const s = JSON.stringify(dumpOf(app));
  for (const k of ["sealed", "wrapped", "epk", "\"contacts\"", "Pair people for a small field study"]) ok(!s.includes(k), "dump holds " + k);

  const pub = await req(app, "GET", `/rooms/${code}`);
  eq([pub.status, pub.json.state, pub.json.close_reason], [200, "closed", "completed"]);
  eq((await req(app, "GET", "/seat/status", { token: seats.bo.seat })).status, 200);
});

Deno.test("sealed result: the purge also runs on a public status request after the window", async () => {
  const clock = { t: Date.now() };
  const { app, med, code, seats } = await setup(clock);
  eq((await med.result(code, audiences(seats))).status, 200);
  eq((await med.close(code)).status, 200);
  clock.t += 61 * 60_000;
  eq((await req(app, "GET", `/rooms/${code}`)).json.close_reason, "completed");
  const doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  ok(doc.purged_at && !doc.result!.sealed && doc.seats.every((x) => !x.result_key), "public status did not purge");
});

Deno.test("logs: a StoreError message is logged (operation, status, code); other error messages are not", async () => {
  const { toApiError } = await import("../../deploy/functions/rooms/http.ts");
  const { StoreError } = await import("../../deploy/functions/rooms/store_pg.ts");
  const lines: string[] = [];
  const orig = console.error;
  console.error = (...a: unknown[]) => void lines.push(a.join(" "));
  try {
    eq(toApiError(new StoreError("getRoom", 503, "PGRST301"), "/rooms").code, "internal");
    eq(toApiError(new Error("secret row content Alva"), "/seat/result").code, "internal");
    const fake = new Error("store getRoom failed (500) select * from rooms where goal = 'secret'");
    fake.name = "StoreError";
    toApiError(fake, "/x");
  } finally {
    console.error = orig;
  }
  eq(lines[0], "internal error in /rooms: store getRoom failed (503 PGRST301)");
  ok(lines.length === 3 && !lines.slice(1).some((l) => l.includes("secret")), lines.join(" / "));
});
