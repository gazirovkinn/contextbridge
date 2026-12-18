// (a) One Store conformance suite, run against MemoryStore and against PgStore over the fake PostgREST.
import type { NewAnswer, RoomDoc, Store } from "../../deploy/functions/rooms/core.ts";
import { MemoryStore } from "../../deploy/functions/rooms/store_memory.ts";
import { PgStore, StoreError } from "../../deploy/functions/rooms/store_pg.ts";
import { FakePostgrest } from "./fake_postgrest.ts";

const KEY = "test-service-key-not-real";
const SEED = { site_url: "https://example.test/rooms/", room_minutes: "30", idle_minutes: "10" };

function ok(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error("assertion failed: " + msg);
}
function eq(a: unknown, b: unknown, msg: string) {
  const x = JSON.stringify(a), y = JSON.stringify(b);
  if (x !== y) throw new Error(`assertion failed: ${msg}\n  got:  ${x}\n  want: ${y}`);
}

export function doc(code: string, state: RoomDoc["state"] = "open", closed_at?: number): RoomDoc {
  const d: RoomDoc = {
    v: 1, code, title: "T " + code, goal: "G", template: "open", roles: ["participant"], max_participants: 5, state,
    created_at: 1_700_000_000_000, last_activity: 1_700_000_000_000, host_seat_id: "s_aaaaaa",
    seats: [], questions: [], notices: [],
  };
  if (closed_at !== undefined) d.closed_at = closed_at;
  return d;
}
const env = { v: 1, alg: "RSA-OAEP-256+A256GCM", wk: "w", iv: "i", ct: "c" } as const;
const ans = (code: string, qid: string): NewAnswer => ({ code, seat_id: "s_bbbbbb", question_id: qid, envelope: { ...env }, received_at: 1_700_000_000_500 });

type Make = () => Store;
const makers: Record<string, Make> = {
  MemoryStore: () => new MemoryStore(SEED),
  PgStore: () => new PgStore({ url: "https://fake.supabase.test/", key: KEY, fetch: new FakePostgrest(KEY, SEED).fetch, configCacheMs: 0 }),
};

for (const [name, make] of Object.entries(makers)) {
  Deno.test(`${name}: getRoom / createRoom / duplicate code`, async () => {
    const s = make();
    eq(await s.getRoom("AAAAAAAA"), null, "unknown room");
    const r = await s.createRoom(doc("AAAAAAAA"));
    ok(r, "created");
    eq([r.code, r.version], ["AAAAAAAA", 1], "first version");
    ok(r.seq > 0, "seq taken");
    eq(await s.createRoom(doc("AAAAAAAA")), null, "duplicate code refused");
    const g = await s.getRoom("AAAAAAAA");
    eq(g, r, "read back equals created");
  });

  Deno.test(`${name}: updateRoom compare-and-set`, async () => {
    const s = make();
    const r1 = (await s.createRoom(doc("BBBBBBBB")))!;
    const d2 = { ...r1.doc, title: "changed" };
    const r2 = await s.updateRoom("BBBBBBBB", 1, d2);
    ok(r2, "update at current version");
    eq(r2.version, 2, "version bumped");
    ok(r2.seq > r1.seq, "seq bumped");
    eq(r2.doc.title, "changed", "doc stored");
    eq(await s.updateRoom("BBBBBBBB", 1, { ...d2, title: "stale" }), null, "stale version refused");
    eq((await s.getRoom("BBBBBBBB"))!.doc.title, "changed", "stale write left no trace");
    eq(await s.updateRoom("ZZZZZZZZ", 1, doc("ZZZZZZZZ")), null, "unknown room refused");
    const r3 = await s.updateRoom("BBBBBBBB", 2, { ...d2, title: "third" });
    ok(r3 && r3.version === 3 && r3.seq > r2.seq, "next update");
  });

  Deno.test(`${name}: listActiveRooms leaves out closed rooms`, async () => {
    const s = make();
    await s.createRoom(doc("CCCCCCC1"));
    const r = (await s.createRoom(doc("CCCCCCC2")))!;
    await s.updateRoom("CCCCCCC2", r.version, { ...r.doc, state: "closed", closed_at: 5 });
    await s.createRoom(doc("CCCCCCC3", "running"));
    eq((await s.listActiveRooms()).map((x) => x.code).sort(), ["CCCCCCC1", "CCCCCCC3"], "active rooms");
  });

  Deno.test(`${name}: seats insert / duplicate / find`, async () => {
    const s = make();
    await s.createRoom(doc("DDDDDDDD"));
    const h = "a".repeat(64);
    eq(await s.insertSeat(h, "DDDDDDDD", "s_cccccc"), true, "insert");
    eq(await s.insertSeat(h, "DDDDDDDD", "s_dddddd"), false, "duplicate token hash refused");
    eq(await s.findSeat(h), { code: "DDDDDDDD", seat_id: "s_cccccc" }, "find");
    eq(await s.findSeat("b".repeat(64)), null, "unknown");
  });

  Deno.test(`${name}: insertAnswers is all-or-nothing on (code, question_id)`, async () => {
    const s = make();
    await s.createRoom(doc("EEEEEEEE"));
    const a = await s.insertAnswers([ans("EEEEEEEE", "q_1"), ans("EEEEEEEE", "q_2")]);
    ok(a && a.length === 2, "two stored");
    eq(a.map((x) => x.question_id), ["q_1", "q_2"], "input order");
    ok(a[1].seq > a[0].seq, "increasing seq");
    eq(a[0].envelope, env, "envelope round trip");
    eq(await s.insertAnswers([ans("EEEEEEEE", "q_3"), ans("EEEEEEEE", "q_1")]), null, "conflict with stored answer");
    eq(await s.insertAnswers([ans("EEEEEEEE", "q_4"), ans("EEEEEEEE", "q_4")]), null, "duplicate inside batch");
    const ch = await s.changes(0, 0);
    eq(ch.answers.map((x) => x.question_id).sort(), ["q_1", "q_2"], "failed batches stored nothing");
    const b = await s.insertAnswers([ans("EEEEEEEE", "q_3")]);
    ok(b && b[0].seq > a[1].seq, "q_3 can still be answered");
  });

  Deno.test(`${name}: changes cursor, since and closedAfter`, async () => {
    const s = make();
    await s.createRoom(doc("FFFFFFF1"));
    const old = (await s.createRoom(doc("FFFFFFF2")))!;
    await s.updateRoom("FFFFFFF2", old.version, { ...old.doc, state: "closed", closed_at: 1000 });
    const recent = (await s.createRoom(doc("FFFFFFF3")))!;
    await s.updateRoom("FFFFFFF3", recent.version, { ...recent.doc, state: "closed", closed_at: 5000 });

    const c0 = await s.changes(0, 2000);
    eq(c0.rooms.map((r) => r.code).sort(), ["FFFFFFF1", "FFFFFFF3"], "since 0: open + recently closed");
    const top = Math.max(...c0.rooms.map((r) => r.seq));
    ok(c0.cursor >= top, "cursor covers returned rooms");

    const c1 = await s.changes(c0.cursor, 2000);
    eq([c1.rooms.length, c1.answers.length], [0, 0], "nothing new after cursor");
    eq(c1.cursor, c0.cursor, "cursor stable");

    await s.insertAnswers([ans("FFFFFFF1", "q_x")]);
    const c2 = await s.changes(c0.cursor, 2000);
    eq(c2.rooms.map((r) => r.code), ["FFFFFFF1"], "room of a new answer is returned");
    eq(c2.answers.map((a) => a.question_id), ["q_x"], "new answer returned");
    ok(c2.cursor > c0.cursor, "cursor moved");

    const f1 = (await s.getRoom("FFFFFFF1"))!;
    await s.updateRoom("FFFFFFF1", f1.version, { ...f1.doc, title: "moved" });
    const c3 = await s.changes(c2.cursor, 2000);
    eq(c3.rooms.map((r) => r.doc.title), ["moved"], "updated room returned");
    eq(c3.answers.length, 0, "old answers not repeated");

    const all = await s.changes(0, 0);
    eq(all.rooms.length, 3, "closedAfter 0 keeps every room");
    eq(all.answers.length, 1, "since 0 returns stored answers of returned rooms");
  });

  Deno.test(`${name}: getConfig`, async () => {
    const s = make();
    const c = await s.getConfig();
    eq([c.site_url, c.room_minutes, c.idle_minutes, c.mediator_key_hash], [SEED.site_url, "30", "10", undefined], "seed config");
  });
}

Deno.test("PgStore: errors carry no SQL, no row content, no key", async () => {
  const fake = new FakePostgrest(KEY, SEED);
  const s = new PgStore({ url: "https://fake.supabase.test", key: KEY, fetch: fake.fetch, configCacheMs: 0 });
  await s.createRoom(doc("GGGGGGGG"));
  for (const status of [500, 400, 503]) {
    fake.failNext = status;
    try {
      await s.updateRoom("GGGGGGGG", 1, doc("GGGGGGGG"));
      throw new Error("no throw");
    } catch (e) {
      ok(e instanceof StoreError, "StoreError");
      const m = (e as Error).message;
      ok(m === `store updateRoom failed (${status} XX000)`, "message: " + m);
      ok(!/secret|update |GGGG|test-service/i.test(m + ((e as Error).stack ?? "")), "nothing leaked");
    }
  }
  // seat conflict: the PostgREST message holds the token hash; it never reaches the caller
  await s.insertSeat("c".repeat(64), "GGGGGGGG", "s_eeeeee");
  eq(await s.insertSeat("c".repeat(64), "GGGGGGGG", "s_ffffff"), false, "conflict is false, not an error");
  try {
    await s.insertSeat("d".repeat(64), "NOROOM00", "s_ffffff");
    throw new Error("no throw");
  } catch (e) {
    eq((e as Error).message, "store insertSeat failed (409 23503)", "fk violation surfaces as code only");
  }
  // wrong key
  const bad = new PgStore({ url: "https://fake.supabase.test", key: "wrong", fetch: fake.fetch });
  try {
    await bad.getConfig();
    throw new Error("no throw");
  } catch (e) {
    eq((e as Error).message, "store getConfig failed (401 PGRST301)", "auth failure");
  }
  // unreachable
  const down = new PgStore({ url: "https://fake.supabase.test", key: KEY, fetch: () => Promise.reject(new TypeError(`connect ${KEY}`)) });
  try {
    await down.getRoom("GGGGGGGG");
    throw new Error("no throw");
  } catch (e) {
    eq((e as Error).message, "store getRoom failed (unreachable)", "network failure");
  }
});

Deno.test("PgStore: key headers and config cache", async () => {
  const fake = new FakePostgrest(KEY, SEED);
  const s = new PgStore({ url: "https://fake.supabase.test", key: KEY, fetch: fake.fetch });
  await s.getConfig();
  await s.getConfig();
  eq(fake.calls.filter((c) => c.path.startsWith("/rest/v1/cbr_config")).length, 1, "second getConfig served from the 5 s cache");
  const seen: Headers[] = [];
  const spy = (i: string, init: RequestInit) => {
    seen.push(new Headers(init.headers));
    return new FakePostgrest("sb_secret_fake", SEED).fetch(i, init);
  };
  await new PgStore({ url: "https://fake.supabase.test", key: "sb_secret_fake", fetch: spy }).getConfig();
  eq([seen[0].get("apikey"), seen[0].get("authorization")], ["sb_secret_fake", null], "new secret key only as apikey");
});
