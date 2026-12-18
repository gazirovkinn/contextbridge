// Findings 2, 7 and 12, storage side: the three store calls the fixes need behave the same in the memory store and in
// the Postgres store (over the emulated PostgREST, which mirrors deploy/migration.sql and deploy/migration_v2.sql).
import { assert, assertEquals } from "./_lib.ts";
import type { NewAnswer, RoomDoc, Store } from "../../deploy/functions/rooms/core.ts";
import { MemoryStore } from "../../deploy/functions/rooms/store_memory.ts";
import { PgStore } from "../../deploy/functions/rooms/store_pg.ts";
import { FakePostgrest } from "../deploy/fake_postgrest.ts";

function doc(code: string, state: RoomDoc["state"] = "open", closed_at?: number): RoomDoc {
  const d: RoomDoc = {
    v: 1, code, title: "T " + code, goal: "G", template: "open", roles: ["participant"], max_participants: 5, state,
    created_at: 1_700_000_000_000, last_activity: 1_700_000_000_000, host_seat_id: "s_aaaaaa", seats: [], questions: [], notices: [],
  };
  if (closed_at !== undefined) d.closed_at = closed_at;
  return d;
}

const KEY = "test-service-key-not-real";
const env = { v: 1, alg: "RSA-OAEP-256+A256GCM", wk: "w", iv: "i", ct: "c" } as const;
const ans = (code: string, qid: string): NewAnswer => ({ code, seat_id: "s_bbbbbb", question_id: qid, envelope: { ...env }, received_at: 1 });
const makers: Record<string, () => Store> = {
  MemoryStore: () => new MemoryStore(),
  PgStore: () => new PgStore({ url: "https://fake.supabase.test/", key: KEY, fetch: new FakePostgrest(KEY).fetch, configCacheMs: 0 }),
};

for (const [name, make] of Object.entries(makers)) {
  Deno.test(`${name}: rateHit counts per bucket and window and forgets earlier windows`, async () => {
    const s = make();
    assertEquals([await s.rateHit("a", 600_000, 2), await s.rateHit("a", 600_000, 2), await s.rateHit("a", 600_000, 2)], [true, true, false]);
    assertEquals(await s.rateHit("b", 600_000, 2), true, "another bucket has its own count");
    assertEquals(await s.rateHit("a", 1_200_000, 2), true, "the next window starts at one");
    assertEquals([await s.rateHit("a", 1_200_000, 2), await s.rateHit("a", 1_200_000, 2)], [true, false]);
  });

  Deno.test(`${name}: deleteAnswers removes the rows of one room only`, async () => {
    const s = make();
    await s.createRoom(doc("AAAAAAAA"));
    await s.createRoom(doc("BBBBBBBB"));
    assert(await s.insertAnswers([ans("AAAAAAAA", "q_1"), ans("AAAAAAAA", "q_2"), ans("BBBBBBBB", "q_1")]));
    await s.deleteAnswers("AAAAAAAA");
    const ch = await s.changes(0, 0);
    assertEquals(ch.answers.map((a) => a.code), ["BBBBBBBB"]);
    await s.deleteAnswers("AAAAAAAA"); // twice is harmless
  });

  Deno.test(`${name}: listPurgeDue returns closed rooms past the time that are not purged yet`, async () => {
    const s = make();
    await s.createRoom(doc("AAAAAAAA", "closed", 1000));
    await s.createRoom(doc("BBBBBBBB", "closed", 5000));
    await s.createRoom(doc("CCCCCCCC", "open"));
    await s.createRoom({ ...doc("DDDDDDDD", "closed", 1000), purged_at: 2000 });
    assertEquals((await s.listPurgeDue(3000)).map((r) => r.code), ["AAAAAAAA"]);
    assertEquals((await s.listPurgeDue(9000)).map((r) => r.code).sort(), ["AAAAAAAA", "BBBBBBBB"]);
  });
}
