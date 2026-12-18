// Finding 5: text the mediator itself sent (questions, criteria) and the frame the code writes are not a seat's secret;
// a copied span withholds one item, never the whole result.
import { assert, assertEquals, cand, createRoom, FALLBACK, hostResult, local, MockBackend, opts, scripted, Seat, sleep, SPEAKER, start, waitClosed, waitReady } from "./_lib.ts";

class SentenceCriteria extends MockBackend {
  // deno-lint-ignore no-explicit-any
  override complete(req: any) {
    if (req.purpose === "sl_criteria") {
      this.calls.push(req.purpose);
      return Promise.resolve({ ok: true, data: { criteria: [{ key: "c1", text: "hands-on experience giving public talks", kind: "must" }] }, seconds: 0, engine: "mock", model: "scripted-criteria" });
    }
    return super.complete(req);
  }
}

async function shortlist(backend: MockBackend, seats: (base: string) => Seat[], hostAnswers?: (t: string) => string | null) {
  const L = await local(backend);
  try {
    const room = await createRoom(L.base, SPEAKER);
    await waitReady(L.base, room.code);
    const ss = seats(L.base);
    for (const s of ss) await s.join(room.code);
    if (hostAnswers) {
      const h = new Seat(L.base, "Hanna Host", scripted(hostAnswers));
      h.use(room.host_seat, room.host_seat_id);
      ss.push(h);
    }
    const runs = ss.map((s) => s.run(25_000));
    await sleep(1200);
    await start(L.base, room);
    const st = await waitClosed(L.base, room.code, 20_000);
    await Promise.all(runs);
    return { st, host: await hostResult(L.base, room), logs: L.logs, seats: ss };
  } finally {
    await L.stop();
  }
}

Deno.test({ name: "F5: a candidate repeats the criterion of the mediator's own question -> the result stays", ...opts, fn: async () => {
  const r = await shortlist(new SentenceCriteria(), (base) => [
    cand(base, "Cara Fiction", "public speaking. teaching"),
    new Seat(base, "Dan Fiction", scripted((t) => {
      const m = /this criterion: (.+)\? Give evidence/.exec(t);
      if (m) return `Regarding ${m[1]}: three meetup talks in 2026, public speaking.`;
      return /offer|experience|example/i.test(t) ? "public speaking. workshops" : "english";
    })),
  ]);
  assertEquals([r.st.state, r.st.close_reason], ["closed", "completed"]);
  assert(!r.host.includes(FALLBACK) && r.host.includes("Criteria used: hands-on experience giving public talks (must)."), r.host.slice(0, 300));
  assertEquals(r.logs.filter((e) => e.event === "fallback").length, 0);
} });

Deno.test({ name: "F5: an answer that happens to share 20 characters with a reason costs that one reason, not the room's result", ...opts, fn: async () => {
  const r = await shortlist(
    new MockBackend(),
    (base) => [cand(base, "Cara Fiction", "public speaking and ai safety, teaching"), cand(base, "Dan Fiction", "marketing and sales, social media")],
    (t) => (/must-haves|looking for/i.test(t) ? "marketing and sales" : /nice/i.test(t) ? "social media" : null),
  );
  assertEquals([r.st.state, r.st.close_reason], ["closed", "completed"]);
  assert(!r.host.includes(FALLBACK), "the whole result was replaced by the fallback");
  assert(/1\. Dan Fiction \([^)]*fit: strong, score 60\)/.test(r.host), "names and fit stay: " + r.host.split("\n").slice(2, 6).join(" / "));
  assert(r.host.includes("One point is withheld here"), "the reason that carries the candidate's wording is withheld");
  assert(!r.host.includes("Meets: marketing, sales, social media"), "the copied reason reached the host");
} });

Deno.test({ name: "F5: a seat cannot end the result by writing pieces of the code's own frame into an answer", ...opts, fn: async () => {
  const frame = "public speaking. ai safety. (fit: possible, score 50). Why: Meets and Shortlist: 2 of 2 interviewed candidates. The mediator recommends; the host decides. Participants joined: 3. Answered the interview: 2.";
  const r = await shortlist(new MockBackend(), (base) => [cand(base, "Cara Fiction", "ai safety. public speaking"), cand(base, "Dan Fiction", frame)]);
  assertEquals([r.st.state, r.st.close_reason], ["closed", "completed"]);
  assert(!r.host.includes(FALLBACK) && /1\. (Cara|Dan) Fiction/.test(r.host), "host text: " + r.host.slice(0, 200));
} });
