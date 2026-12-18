// The pages' own api.js / core.js against the REAL server core (createApp) on 127.0.0.1, port 0.
// A scripted mediator (tests/web/real_server.ts) moves the room through open → mediator ready → running
// → closing (result) → closed. Every field the pages read must exist in the real responses.
import { assert, assertEquals } from "./_assert.ts";
import { RESULT_FOR_ALL, RESULT_FOR_HOST, startRealServer } from "./real_server.ts";

await import("../../web/config.js");
await import("../../web/js/i18n.js");
await import("../../web/js/core.js");
await import("../../web/js/api.js");
// deno-lint-ignore no-explicit-any
const CBR = (globalThis as any).CBR;
const { api, core } = CBR;
const t = (k: string) => CBR.I18N.en[k];

const STATUS_FIELDS = ["code", "title", "template", "state", "participants", "joined_names", "progress", "mediator_ready", "expires_at", "locked"];
const CREATE_FIELDS = ["code", "join_url", "host_seat", "host_seat_id", "share_sentence"];
const sanitizeOps = { sanitizeOps: false, sanitizeResources: false };

function hasFields(obj: Record<string, unknown>, fields: string[], what: string) {
  for (const f of fields) assert(f in obj, `${what}: field ${f} missing in the real response ${JSON.stringify(Object.keys(obj))}`);
}

async function raw(origin: string, method: string, path: string, body?: unknown, token?: string) {
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (token) headers.authorization = "Bearer " + token;
  const res = await fetch(origin + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  return { status: res.status, data: await res.json() };
}

Deno.test({
  name: "real core: create, status, join, start refused, mediator ready, start, result, closed — as the pages see it",
  ...sanitizeOps,
  fn: async () => {
    const s = await startRealServer();
    const saved = CBR.config.BASE;
    CBR.config.BASE = s.origin;
    try {
      // --- create (the index page's validated body) ---
      const v = core.validateCreate({ title: "Study partners", goal: "Find a co-author for a small study.", template: "teammate_match", host_name: "Mira Test", max_participants: "" });
      assert(v.ok, "form validates");
      const c = await api.createRoom(v.body);
      assertEquals(c.status, 200, "create");
      hasFields(c.data, CREATE_FIELDS, "POST /rooms");
      assert(core.normalizeCode(c.data.code) === c.data.code, "code passes the page's normaliser unchanged");
      const code = c.data.code as string;
      const host = c.data.host_seat as string;
      assertEquals(c.data.join_url, `${s.origin}/web/join.html?code=${code}`, "join_url points at join.html next to the pages");
      assert(c.data.share_sentence.includes(c.data.join_url), "share sentence carries the join link");
      assert(!c.data.join_url.includes(host), "token never in the join link");
      // The link the host page shows and encodes in the QR, when served from the dev server or file://
      assertEquals(core.joinUrl(new URL(`${s.origin}/web/index.html`), c.data.join_url, code), c.data.join_url);
      assertEquals(core.joinUrl(new URL("file:///x/web/index.html"), c.data.join_url, code), c.data.join_url);
      const page = await fetch(c.data.join_url);
      assertEquals(page.status, 200, "the join link opens join.html on the same server");
      await page.body?.cancel();

      // --- public status, open, mediator not connected ---
      let st = await api.roomStatus(code);
      assertEquals(st.status, 200);
      hasFields(st.data, STATUS_FIELDS, "GET /rooms/{code}");
      assert(!("goal" in st.data), "public status has no goal");
      assertEquals([st.data.state, st.data.participants, st.data.joined_names, st.data.progress, st.data.mediator_ready], ["open", 1, [], 0, false], "public status shows the count, never the names");
      assertEquals(st.data.locked, false);
      assertEquals(core.describeStatus(st.data, Date.now()).key, "st_waiting_mediator");
      assertEquals(core.canStart(st.data), false);
      assertEquals(core.startHintKey(st.data), "start_hint_mediator");
      assert(t("st_waiting_mediator"), "message exists");
      assertEquals(core.progressPercent(st.data), 0);

      // --- join a guest (the guest's agent does this; the page only shows the name afterwards) ---
      const j = await raw(s.origin, "POST", `/rooms/${code}/join`, { display_name: "Tomas Guest" });
      assertEquals(j.status, 200, "join");
      hasFields(j.data, ["seat", "seat_id", "room", "agent_instructions", "next"], "POST /rooms/{code}/join");
      const guest = j.data.seat as string;
      st = await api.roomStatus(code);
      assertEquals([st.data.participants, st.data.joined_names], [2, []], "public joined_names stays empty");
      const seen = await api.seatStatus(host);
      assertEquals(seen.status, 200);
      assertEquals(seen.data.joined_names, ["Mira Test", "Tomas Guest"], "the host seat sees the names");
      assertEquals(seen.data.seats.map((x: { display_name: string; is_host: boolean }) => [x.display_name, x.is_host]), [["Mira Test", true], ["Tomas Guest", false]]);
      hasFields(seen.data.seats[0], ["seat_id", "display_name", "role", "is_host", "answers"], "seat status .seats[]");
      const gs = await api.seatStatus(guest);
      assertEquals(gs.status, 200);
      assertEquals(gs.data.joined_names, ["Mira Test", "Tomas Guest"], "a guest seat sees the names too");
      assert(!("seats" in gs.data), "only the host gets the seats list");

      // --- Start refused while the mediator is not ready: 409 mediator_not_ready → the page's own message ---
      let start = await api.startRoom(code, host);
      assertEquals([start.status, start.data.error.code], [409, "mediator_not_ready"]);
      assertEquals(core.errorKey(start), "st_waiting_mediator");
      // a guest may not start
      start = await api.startRoom(code, guest);
      assertEquals(start.status, 403);
      assertEquals(core.errorKey(start), "e_unauthorized");

      // --- seat/status for the host ---
      const ss = await api.seatStatus(host);
      assertEquals(ss.status, 200);
      hasFields(ss.data, [...STATUS_FIELDS, "your_seat_id", "your_role", "is_host", "open_questions"], "GET /seat/status");
      assertEquals([ss.data.is_host, ss.data.your_seat_id], [true, c.data.host_seat_id]);

      // --- result before there is one ---
      let r = await api.seatResult(host);
      assertEquals([r.status, r.data.state, "result" in r.data], [200, "open", false]);

      // --- mediator ready (key + plan) ---
      const k = await s.mediator.registerKey(code);
      assertEquals(k.status, 200, "key " + JSON.stringify(k.data));
      st = await api.roomStatus(code);
      assertEquals(st.data.mediator_ready, false, "key alone is not ready");
      const p = await s.mediator.plan(code, "teammate_match");
      assertEquals(p.status, 200, "plan " + JSON.stringify(p.data));
      st = await api.roomStatus(code);
      assertEquals(st.data.mediator_ready, true);
      assertEquals(core.describeStatus(st.data, Date.now()).key, "st_open");
      assertEquals(core.canStart(st.data), true, "Start enabled: mediator ready and one guest");
      assertEquals(core.startHintKey(st.data), null);

      // --- start → running ---
      start = await api.startRoom(code, host);
      assertEquals([start.status, start.data.state], [200, "running"]);
      st = await api.roomStatus(code);
      assertEquals(st.data.state, "running");
      assertEquals(core.describeStatus(st.data, Date.now()).key, "st_running");
      assertEquals(core.canStart(st.data), false);
      assert(core.progressPercent(st.data) >= 10 && core.progressPercent(st.data) < 95, "running progress " + st.data.progress);
      const late = await raw(s.origin, "POST", `/rooms/${code}/join`, { display_name: "Late Guest" });
      assertEquals(core.errorKey(late), "e_room_not_open");

      // --- result → closing ---
      const res = await s.mediator.result(code);
      assertEquals(res.status, 200, "result " + JSON.stringify(res.data));
      st = await api.roomStatus(code);
      assertEquals([st.data.state, core.describeStatus(st.data, Date.now()).key, core.progressPercent(st.data)], ["closing", "st_result_ready", 95]);
      r = await api.seatResult(host);
      assertEquals(r.status, 200);
      hasFields(r.data, ["state", "result"], "GET /seat/result");
      hasFields(r.data.result, ["for_you", "shared", "generated_at"], "GET /seat/result .result");
      assertEquals([r.data.state, r.data.result.for_you, r.data.result.shared], ["closing", RESULT_FOR_HOST, RESULT_FOR_ALL]);
      const rg = await api.seatResult(guest);
      // a seat that answered nothing gets no result (honest limits, point 5): neither the shared text nor the host's part reaches it
      assertEquals(rg.data.result.for_you, "Your seat did not answer the interview, so it gets no result of this room.");
      assert(!JSON.stringify(rg.data).includes(RESULT_FOR_HOST) && !JSON.stringify(rg.data).includes(RESULT_FOR_ALL), "nothing of the result reaches a seat that did not answer");
      const pub = await api.roomStatus(code);
      assert(!JSON.stringify(pub.data).includes("co-author") && !JSON.stringify(pub.data).includes(RESULT_FOR_HOST), "public status shows neither goal nor result");

      // --- close → closed; result still readable ---
      const cl = await s.mediator.close(code);
      assertEquals(cl.status, 200);
      st = await api.roomStatus(code);
      assertEquals([st.data.state, core.describeStatus(st.data, Date.now()), core.progressPercent(st.data)], ["closed", { key: "st_closed", final: true }, 100]);
      r = await api.seatResult(host);
      assertEquals([r.status, r.data.state, r.data.result.for_you], [200, "closed", RESULT_FOR_HOST]);
      start = await api.startRoom(code, host);
      assertEquals(start.status, 410);
      assertEquals(core.errorKey(start), "st_closed");
      assertEquals(st.data.close_reason, "completed");

      // --- 60 minutes after close the sealed result is gone: result_expired, no result (host page: own line) ---
      s.advance(59 * 60_000);
      r = await api.seatResult(host);
      assertEquals([r.status, r.data.result?.for_you, "result_expired" in r.data], [200, RESULT_FOR_HOST, false], "within the window a reload fetches it again");
      s.advance(2 * 60_000);
      r = await api.seatResult(host);
      assertEquals(r.status, 200);
      assertEquals([r.data.state, r.data.result_expired, "result" in r.data], ["closed", true, false]);
      assert(CBR.I18N.en.result_expired && CBR.I18N.ru.result_expired, "the page has its own line for it");
      st = await api.roomStatus(code);
      assertEquals([st.data.state, core.describeStatus(st.data, Date.now()).key], ["closed", "st_closed"]);
    } finally {
      CBR.config.BASE = saved;
      await s.close();
    }
  },
});

Deno.test({
  name: "real core: lock refuses a join with room_locked, unlock allows it, remove ends the seat (seat_left)",
  ...sanitizeOps,
  fn: async () => {
    const s = await startRealServer();
    const saved = CBR.config.BASE;
    CBR.config.BASE = s.origin;
    try {
      const c = await api.createRoom({ title: "Locked room", goal: "A goal.", template: "open", host_name: "Mira Test" });
      const code = c.data.code as string;
      const host = c.data.host_seat as string;
      const join = (name: string) => raw(s.origin, "POST", `/rooms/${code}/join`, { display_name: name });

      const lk = await api.lockRoom(code, host, true);
      assertEquals([lk.status, lk.data.locked], [200, true]);
      let st = await api.roomStatus(code);
      assertEquals(st.data.locked, true);
      assertEquals(core.describeStatus({ ...st.data, mediator_ready: true }, Date.now()).key, "st_locked");
      const refused = await join("Tomas Guest");
      assertEquals([refused.status, refused.data.error.code], [409, "room_locked"]);
      assertEquals(core.errorKey(refused), "e_room_locked");
      // a guest cannot lock or unlock
      const nope = await raw(s.origin, "POST", `/rooms/${code}/lock`, { locked: false }, "x".repeat(43));
      assert(nope.status === 401 || nope.status === 403, "lock with a wrong token: " + nope.status);

      const ul = await api.lockRoom(code, host, false);
      assertEquals([ul.status, ul.data.locked], [200, false]);
      const j = await join("Tomas Guest");
      assertEquals(j.status, 200);
      const guest = j.data.seat as string;
      const guestId = j.data.seat_id as string;
      const forbidden = await api.removeSeat(code, guest, guestId);
      assertEquals([forbidden.status, forbidden.data.error.code], [403, "forbidden"], "a guest cannot remove");
      const self = await api.removeSeat(code, host, c.data.host_seat_id);
      assertEquals([self.status, self.data.error.code], [400, "invalid_body"], "the host seat cannot be removed");
      const none = await api.removeSeat(code, host, "s_zzzzzz");
      assertEquals([none.status, none.data.error.code], [400, "invalid_body"], "not a present seat");

      const rm = await api.removeSeat(code, host, guestId);
      assertEquals([rm.status, rm.data.ok, rm.data.removed, rm.data.participants], [200, true, guestId, 1]);
      const gone = await api.seatStatus(guest);
      assertEquals([gone.status, gone.data.error.code], [410, "seat_left"]);
      st = await api.roomStatus(code);
      assertEquals(st.data.participants, 1);
      const seen = await api.seatStatus(host);
      assertEquals(seen.data.joined_names, ["Mira Test"]);

      await s.mediator.close(code);
      const late = await api.lockRoom(code, host, true);
      assertEquals([late.status, late.data.error.code], [410, "room_closed"]);
    } finally {
      CBR.config.BASE = saved;
      await s.close();
    }
  },
});

Deno.test({
  name: "real core: wrong token, unknown room, unreachable server, timed-out room map to the pages' own messages",
  ...sanitizeOps,
  fn: async () => {
    const s = await startRealServer();
    const saved = CBR.config.BASE;
    CBR.config.BASE = s.origin;
    try {
      const bad = await api.seatResult("x".repeat(43));
      assertEquals([bad.status, bad.data.error.code], [401, "unauthorized"]);
      assertEquals(core.errorKey(bad), "e_unauthorized");
      const startBad = await api.startRoom("0000AAAA", "x".repeat(43));
      assert(startBad.status === 401 || startBad.status === 404, "start with a wrong token: " + startBad.status);
      const nf = await api.roomStatus("0000AAAA");
      assertEquals([nf.status, core.errorKey(nf)], [404, "st_not_found"]);

      // timed out: the server closes lazily; the public status carries close_reason "timed_out" (since S3), so the
      // page shows its own "timed out" line, and the result is the server's fixed timeout text.
      const c = await api.createRoom({ title: "Short room", goal: "A goal.", template: "open", host_name: "Mira Test" });
      s.advance(31 * 60_000);
      const st = await api.roomStatus(c.data.code);
      assertEquals(st.data.state, "closed");
      assertEquals(st.data.close_reason, "timed_out");
      assertEquals(core.describeStatus(st.data, Date.now() + 31 * 60_000).key, "st_timed_out");
      const r = await api.seatResult(c.data.code ? c.data.host_seat : "");
      assertEquals(r.data.result.shared, "This room timed out without a result.");
    } finally {
      CBR.config.BASE = saved;
      await s.close();
    }
    // unreachable: the port is closed now
    CBR.config.BASE = s.origin;
    try {
      const u = await api.roomStatus("0000AAAA");
      assertEquals(u, { ok: false, network: true });
      assertEquals(core.errorKey(u), "st_unreachable");
    } finally {
      CBR.config.BASE = saved;
    }
  },
});

Deno.test({
  name: "real core: the helper serves the pages and the API on one origin; config.js picks that origin",
  ...sanitizeOps,
  fn: async () => {
    const s = await startRealServer();
    try {
      for (const p of ["index.html", "join.html", "connect.html", "config.js", "styles.css", "js/api.js", "js/qr.js"]) {
        const res = await fetch(`${s.origin}/web/${p}`);
        assertEquals(res.status, 200, p);
        await res.body?.cancel();
      }
      assertEquals(CBR.config.resolveBase(new URL(`${s.origin}/web/index.html`)), s.origin);
      const opt = await fetch(`${s.origin}/rooms`, { method: "OPTIONS" });
      assertEquals(opt.headers.get("access-control-allow-origin"), "*", "CORS * lets file:// and GitHub Pages call the API");
      await opt.body?.cancel();
    } finally {
      await s.close();
    }
  },
});

Deno.test({
  name: "real core: every close_reason of the public status has its own plain line in both languages",
  ...sanitizeOps,
  fn: async () => {
    const s = await startRealServer();
    const saved = CBR.config.BASE;
    CBR.config.BASE = s.origin;
    try {
      const want: Record<string, string> = {
        completed: "st_closed", failed: "st_closed_failed", no_participants: "st_closed_no_participants",
        mediator_restarted: "st_closed_restarted",
      };
      for (const [reason, key] of Object.entries(want)) {
        const c = await api.createRoom({ title: "Room " + reason, goal: "A goal.", template: "open", host_name: "Mira Test" });
        const cl = await s.mediator.close(c.data.code, reason);
        assertEquals(cl.status, 200, reason + " " + JSON.stringify(cl.data));
        const st = await api.roomStatus(c.data.code);
        assertEquals([st.data.state, st.data.close_reason], ["closed", reason]);
        assertEquals(core.describeStatus(st.data, Date.now()).key, key, reason);
      }
      for (const key of [...Object.values(want), "st_timed_out", "result_expired"]) {
        assert(CBR.I18N.en[key] && CBR.I18N.ru[key], key + " in EN and RU");
      }
    } finally {
      CBR.config.BASE = saved;
      await s.close();
    }
  },
});
