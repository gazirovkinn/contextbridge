// Finding 3: a post the server refuses never makes the worker repeat a stage (one fallback, close, done), and the
// server and the worker agree on every pattern and length they both check.
import { assert, assertEquals, cand, createRoom, FALLBACK, http, local, MockBackend, opts, scripted, Seat, sleep, SPEAKER, start, tm, waitClosed, waitReady } from "./_lib.ts";
import { findContact } from "../../deploy/functions/rooms/core.ts";
import { containsContactDetails, filterOutgoing, QUESTION_MAX } from "../../mediator/filter.ts";

const refuse = (code: string, status: number) => new Response(JSON.stringify({ error: { code, message: "refused by the test" } }), { status, headers: { "content-type": "application/json" } });

Deno.test({ name: "F3: the server refuses the result -> one fallback post, the room closes as failed, no stage and no model call is repeated", ...opts, fn: async () => {
  const backend = new MockBackend();
  let resultPosts = 0;
  const L = await local(backend, {}, {
    wrapFetch: (f) => (input, init) => {
      if (/\/mediator\/rooms\/[^/]+\/result$/.test(String(input)) && resultPosts++ === 0) return Promise.resolve(refuse("contact_details_not_allowed", 422));
      return f(input, init);
    },
  });
  try {
    const room = await createRoom(L.base, SPEAKER);
    await waitReady(L.base, room.code);
    const seats = [cand(L.base, "Cara Fiction", "ai safety. public speaking"), cand(L.base, "Dan Fiction", "public speaking. teaching")];
    for (const s of seats) await s.join(room.code);
    const runs = seats.map((s) => s.run(25_000));
    await sleep(1200);
    await start(L.base, room);
    const st = await waitClosed(L.base, room.code, 20_000);
    assertEquals([st.state, st.close_reason], ["closed", "failed"], "the room must end, not stay running");
    await Promise.all(runs);
    const calls = backend.calls.length;
    await sleep(3500); // three more polls of the worker
    assertEquals(backend.calls.length, calls, "model calls after the room ended");
    assertEquals(backend.calls.filter((p) => p === "sl_rank").length, 1, "the ranking was not repeated");
    assertEquals(resultPosts, 2, "result posts: the refused one and one fallback");
    assert(L.logs.filter((e) => e.event === "room_error").length <= 1, "room_error events");
    const host = await http(L.base, "GET", "/seat/result", undefined, room.host_seat);
    assertEquals(host.json.result?.for_you, FALLBACK);
    assertEquals(L.worker.vault.size(), 0, "the key is dropped");
  } finally {
    await L.stop();
  }
} });

Deno.test({ name: "F3: the server refuses the contact post -> the room closes as completed, nothing loops", ...opts, fn: async () => {
  const backend = new MockBackend();
  let contactPosts = 0;
  const L = await local(backend, {}, {
    wrapFetch: (f) => (input, init) => {
      if (/\/mediator\/rooms\/[^/]+\/contact$/.test(String(input))) return (contactPosts++, Promise.resolve(refuse("invalid_body", 400)));
      return f(input, init);
    },
  });
  try {
    const room = await createRoom(L.base, { title: "Team", goal: "Find a teammate for a hackathon.", template: "teammate_match", host_name: "Ana Fiction" });
    await waitReady(L.base, room.code);
    const ana = new Seat(L.base, "Ana Fiction", scripted(tm("rust and backend", "ux research"), { seal: "YES", consent: { answer: "YES", contact: "Signal handle given in person" } }));
    ana.use(room.host_seat, room.host_seat_id);
    const ben = new Seat(L.base, "Ben Fiction", scripted(tm("ux research and interaction design", "rust"), { seal: "YES", consent: { answer: "YES", contact: "Matrix room of the meetup" } }));
    await ben.join(room.code);
    const runs = [ana.run(30_000), ben.run(30_000)];
    await sleep(1200);
    await start(L.base, room);
    await Promise.all(runs);
    const st = await waitClosed(L.base, room.code, 15_000);
    assertEquals([st.state, st.close_reason], ["closed", "completed"]);
    assertEquals(contactPosts, 1, "the refused contact post was repeated");
    assert(L.logs.some((e) => e.event === "consent_outcome"), "consent outcome logged");
    assertEquals(L.logs.filter((e) => e.event === "room_error").length, 0);
    assert(String(ben.result?.result?.for_you).includes("mutual match with"), "the result itself stays");
  } finally {
    await L.stop();
  }
} });

Deno.test({ name: "F3: the longest contact the server accepts, between seats with the longest names, is delivered; the room does not loop", ...opts, fn: async () => {
  const L = await local(new MockBackend(), { consentWaitMs: 12_000 });
  try {
    const A = "Maximiliana Wolfeschlegel-Stei", B = "Bartholomaeus Featherstonehaug"; // 30 characters each
    const room = await createRoom(L.base, { title: "Team", goal: "Find a teammate for a hackathon.", template: "teammate_match", host_name: A });
    await waitReady(L.base, room.code);
    // The longest single-line contact this server takes: 200 characters on the snapshot, 80 after the fix. Each seat
    // sends 200 first and, if the server refuses that, 80.
    const long = (n: number) => ("fiction desk " + "x".repeat(200)).slice(0, n);
    const sent = new Map<string, string>();
    const pick = (who: string, inner: ReturnType<typeof scripted>): ReturnType<typeof scripted> => {
      let tries = 0;
      return (q, round) => {
        const a = inner(q, round);
        if (a && a.contact) sent.set(who, a.contact = long(tries++ === 0 ? 200 : 80));
        return a;
      };
    };
    const consent = { answer: "YES" as const, contact: "x" };
    const ana = new Seat(L.base, A, pick("ana", scripted(tm("rust and backend", "ux research"), { seal: "YES", consent })));
    ana.use(room.host_seat, room.host_seat_id);
    const ben = new Seat(L.base, B, pick("ben", scripted(tm("ux research and interaction design", "rust"), { seal: "YES", consent })));
    await ben.join(room.code);
    const runs = [ana.run(35_000), ben.run(35_000)];
    await sleep(1200);
    await start(L.base, room);
    const st = await waitClosed(L.base, room.code, 30_000);
    assertEquals([st.state, st.close_reason], ["closed", "completed"], "the room must end");
    await Promise.all(runs);
    assertEquals(L.logs.filter((e) => e.event === "room_error").length, 0, "room_error events (a refused contact post)");
    assert(String(ben.result?.result?.contact).includes(sent.get("ana")!), "Ben got Ana's contact: " + String(ben.result?.result?.contact).slice(0, 80));
    assert(String(ana.result?.result?.contact).includes(sent.get("ben")!), "Ana got Ben's contact");
  } finally {
    await L.stop();
  }
} });

Deno.test("F3: whatever the server's contact ban refuses, the mediator's filter refuses too (same lengths)", () => {
  const samples = [
    "Call 0664 1234567", "Tel 0664 1234567", "0664 1234567", "+43 664 1234567", "(555) 123-4567", "555-1234", "0043 664 123 45 67",
    "write to anna@example.com", "anna [at] example [dot] com", "see www.example.org", "mallory.example.com", "tg://resolve?domain=x",
    "ping @anna_fiction", "x.gl/abc", "example.social/anna", "mailto:anna", "sms:+43660", "reach me at 06641234567 today", "0 6 6 4 1 2 3 4 5 6 7",
    "Dan (0664 1234567)", "1. Call 0664-123-4567.", "site: fiction.bio", "a.ws", "ＷＷＷ.example.com",
  ];
  for (const s of samples) {
    if (findContact(s.normalize("NFKC")) !== null) assert(containsContactDetails(s), `the server refuses ${JSON.stringify(s)} and the mediator lets it through`);
  }
  assert(!filterOutgoing("1. Call 0664 1234567 (fit: strong).", 8000).ok, "a phone-like text inside a result line");
  assertEquals(QUESTION_MAX, 600);
});
