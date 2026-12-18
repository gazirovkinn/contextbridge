// Finding 1: a guest must not be able to take the host's role; the worker takes criteria and delivers the host's
// text only for the host seat.
import { assert, assertEquals, cand, createRoom, hostResult, http, local, opts, patchDoc, scripted, Seat, sleep, SPEAKER, start, waitReady } from "./_lib.ts";
import { newApp, req } from "../server/_helpers.ts";

Deno.test("F1 server: a guest cannot join as requester (shortlist) or company (service_fit); the default never gives the host's role", async () => {
  const app = await newApp();
  const sl = (await req(app, "POST", "/rooms", { body: SPEAKER })).json;
  const r = await req(app, "POST", `/rooms/${sl.code}/join`, { body: { display_name: "Mallory", role: "requester" } });
  assertEquals([r.status, r.json.error?.code], [400, "invalid_body"], "role requester for a guest");
  assert(/host seat/.test(r.json.error.message), "the refusal says why");
  const ok = await req(app, "POST", `/rooms/${sl.code}/join`, { body: { display_name: "Mallory", role: "candidate" } });
  assertEquals([ok.status, ok.json.room.your_role], [200, "candidate"]);
  assertEquals((await req(app, "POST", `/rooms/${sl.code}/join`, { body: { display_name: "Nora" } })).json.room.your_role, "candidate");

  const sf = (await req(app, "POST", "/rooms", { body: { title: "Fit", goal: "Does the service fit?", template: "service_fit", host_name: "Cafe Fiktiv" } })).json;
  assertEquals((await req(app, "POST", `/rooms/${sf.code}/join`, { body: { display_name: "Zed", role: "company" } })).status, 400, "role company for a guest");
  // even after the host seat left, a guest does not get the host's role by default
  assertEquals((await req(app, "POST", "/seat/leave", { token: sf.host_seat, body: {} })).status, 200);
  assertEquals((await req(app, "POST", `/rooms/${sf.code}/join`, { body: { display_name: "Zed" } })).json.room.your_role, "service");
});

Deno.test({ name: "F1 worker: a guest seat that holds the role requester gets neither the host's shortlist nor a say in the criteria", ...opts, fn: async () => {
  const L = await local();
  try {
    const room = await createRoom(L.base, SPEAKER); // the host created the room on the web page: no agent drives the host seat
    await waitReady(L.base, room.code);
    const c1 = cand(L.base, "Cara Fiction", "public speaking and ai safety, teaching");
    const c2 = cand(L.base, "Dan Fiction", "sales. marketing. social media");
    for (const c of [c1, c2]) await c.join(room.code);
    const mal = new Seat(L.base, "Mallory", scripted((t) => (/must-haves|looking for|offer|experience/i.test(t) ? "marketing and sales" : /nice|motivation|interest/i.test(t) ? "social media" : null)));
    // The snapshot server accepts the role from the joiner. The fixed server refuses it, so there the role is written
    // into the stored document, as an older server or someone with database access would leave it.
    const asked = await http(L.base, "POST", `/rooms/${room.code}/join`, { display_name: "Mallory", role: "requester" });
    if (asked.status === 200) mal.use(asked.json.seat, asked.json.seat_id);
    else {
      await mal.join(room.code);
      await patchDoc(L, room.code, (d) => (d.seats.find((s) => s.seat_id === mal.seatId)!.role = "requester"));
    }
    const runs = [c1, c2, mal].map((s) => s.run(40_000));
    await sleep(1200);
    assertEquals((await start(L.base, room)).status, 200);
    await Promise.all(runs);
    const host = await hostResult(L.base, room);
    const rogue: string = mal.result?.result?.for_you ?? "";
    assert(host.includes("Shortlist:"), "the host has its shortlist: " + host.slice(0, 120));
    assert(rogue !== host && !rogue.includes("Shortlist:") && !rogue.includes("Cara Fiction"), "the guest with role requester reads the host's shortlist");
    assert(!/Criteria used:[^\n]*(marketing|sales|social media)/.test(host), "the guest's answers became the criteria: " + host.split("\n")[3]);
    assert(/Criteria used:[^\n]*ai safety/.test(host), "criteria come from the room goal");
    assert(/1\. Cara Fiction \(self-reported, not verified; fit:/.test(host), "the honest best candidate leads, with the label (findings 8 and 11)");
    assert(L.logs.some((e) => e.event === "stage" && e.stage === "criteria" && e.requester_interviewed === false), "no requester was interviewed");
  } finally {
    await L.stop();
  }
} });
