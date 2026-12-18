// S3: owner-only questions. Permission comes only from the owner: an affirmative answer to an owner_only question needs
// owner_confirmation, an owner_message form needs owner_min_seconds after the first delivery, the form lives only in the envelope.
import { createRoom, dumpOf, eq, J, join, newApp, ok, req, TestMediator, tool } from "./_helpers.ts";
import { NEXT } from "../../deploy/functions/rooms/texts.ts";

const MARK = "ZQXOWNERWORDS";
const SHARE = "May the references your agent gives be named in the shared result?";
const PLAN = {
  participant: [
    { key: "focus", text: "What does your owner want to work on in this study?" },
    { key: "share_refs", text: SHARE, answer_schema: { type: "choice", choices: ["yes", "no"] }, owner_only: true },
  ],
};
const said = (words = `Yes, go ahead ${MARK}`) => ({ source: "owner_message", words });

async function room() {
  const clock = { t: Date.now() };
  const app = await newApp({ now: () => clock.t });
  const med = await TestMediator.make(app);
  const c = await createRoom(app);
  const code = c.code as string;
  await med.ready(code, PLAN);
  return { clock, app, med, c, code };
}
const qid = (seat: J, i: number) => seat.questions.questions[i].id as string;
const answer = (app: J, token: string, body: J) => req(app, "POST", "/seat/answer", { token, body });

Deno.test("owner_only: flag round trip through plan, join, next, MCP; owner_consent always carries it", async () => {
  const { app, med, c, code } = await room();
  // the mediator may send only true
  const other = await createRoom(app, { title: "Other" });
  eq((await med.post(other.code, "key", { public_key_jwk: med.jwk })).status, 200);
  for (const v of [false, "true", 1]) {
    const r = await med.post(other.code, "plan", { questionnaires: { participant: [{ key: "k", text: "Share?", owner_only: v }] } });
    eq([r.status, r.json.error.code], [400, "invalid_body"], String(v));
  }
  const a = await join(app, code, "Alva Guest");
  eq(a.questions.questions[0].owner_only, undefined, "ordinary question has no flag");
  eq(Object.keys(a.questions.questions[0]).sort(), ["id", "text"]);
  eq(a.questions.questions[1].owner_only, true);
  eq(a.questions.next, NEXT.next_owner_only);
  const host = await req(app, "GET", "/seat/next?wait=0", { token: c.host_seat });
  eq(host.json.questions.map((q: J) => q.owner_only ?? false), [false, true]);
  eq(host.json.next, NEXT.next_owner_only);
  const bj = await tool(app, "room_join", { code, display_name: "Bo Guest" });
  eq(bj.out.questions.questions.map((q: J) => q.owner_only ?? false), [false, true]);
  const bn = await tool(app, "room_next", { seat: bj.out.seat, wait_seconds: 0 });
  eq(bn.out.questions.map((q: J) => q.owner_only ?? false), [false, true]);
  // the store keeps the flag and the first delivery
  const doc = dumpOf(app).rooms.find((r) => r.code === code)!.doc;
  const mine = doc.questions.filter((q) => q.seat_id === a.seat_id);
  eq(mine.map((q) => q.owner_only ?? false), [false, true]);
  ok(mine.every((q) => typeof q.delivered_at === "number"), "first delivery recorded at join");

  // round 2 with the flag, consent without it: both arrive owner-only
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: c.host_seat })).status, 200);
  const q2 = await med.questions(code, 2, [{ seat_id: a.seat_id, text: "May the mediator name your notebooks?", answer_schema: { type: "boolean" }, owner_only: true }]);
  eq(q2.status, 200, q2.text);
  await answer(app, a.seat, { answers: [{ question_id: qid(a, 0), answer: "Soil" }, { question_id: qid(a, 1), answer: "no" }] });
  const n2 = await req(app, "GET", "/seat/next?wait=0", { token: a.seat });
  eq([n2.json.round, n2.json.questions[0].owner_only], [2, true]);
  eq((await med.result(code, { for_all: "One pair fits." })).status, 200);
  const cq = await med.questions(code, "consent", [{ seat_id: a.seat_id, text: "Exchange contact details?", answer_schema: { type: "owner_consent" } }]);
  eq(cq.status, 200, cq.text);
  const n3 = await req(app, "GET", "/seat/next?wait=0", { token: a.seat });
  eq([n3.json.round, n3.json.questions[0].owner_only, n3.json.next], ["consent", true, NEXT.next_consent]);
});

Deno.test("owner_only: answer rule, delay, batch, envelope, contact, ordinary question, no echo", async () => {
  const { clock, app, med, c, code } = await room();
  const errors: string[] = [];
  const refused = async (token: string, body: J, status: number, codeName: string, msg: string) => {
    const r = await answer(app, token, body);
    eq([r.status, r.json?.error?.code], [status, codeName], msg);
    ok(typeof r.json.next === "string" && r.json.next === NEXT[`err_${codeName}`], msg + ": next");
    errors.push(r.text);
  };
  const a = await join(app, code, "Alva Guest");
  const share = qid(a, 1);

  // bare affirmatives are refused; a batch with one refused item is refused as a whole
  await refused(a.seat, { question_id: share, answer: "yes" }, 422, "owner_confirmation_required", "bare yes");
  await refused(a.seat, { answers: [{ question_id: qid(a, 0), answer: "Soil samples" }, { question_id: share, answer: "yes" }] }, 422, "owner_confirmation_required", "batch");
  // owner_message too early (5 s after the delivery), as a batch too
  clock.t += 5_000;
  await refused(a.seat, { question_id: share, answer: "yes", owner_confirmation: said() }, 409, "owner_confirmation_too_early", "5 s");
  await refused(a.seat, { answers: [{ question_id: qid(a, 0), answer: "Soil samples" }, { question_id: share, answer: "yes", owner_confirmation: said() }] }, 409, "owner_confirmation_too_early", "batch 5 s");
  // the form is closed; words carry the contact ban
  await refused(a.seat, { question_id: share, answer: "yes", owner_confirmation: { source: "owner_message", words: MARK, extra: 1 } }, 400, "unknown_field", "closed form");
  await refused(a.seat, { question_id: share, answer: "yes", owner_confirmation: { source: MARK, words: "ok" } }, 400, "invalid_body", "source");
  await refused(a.seat, { question_id: share, answer: "yes", owner_confirmation: said(`yes, mail me at ${MARK.toLowerCase()}@example.org`) }, 422, "contact_details_not_allowed", "contact in words");
  // the ordinary item alone is accepted; nothing of the refused batches was taken
  let r = await answer(app, a.seat, { answers: [{ question_id: qid(a, 0), answer: "Soil samples" }] });
  eq([r.status, r.json.accepted, r.json.remaining], [200, 1, 1], r.text);
  // an ordinary question with the form
  const b = await join(app, code, "Bo Guest");
  await refused(b.seat, { question_id: qid(b, 0), answer: "Rivers", owner_confirmation: said() }, 422, "invalid_answer", "ordinary + form");
  // 16 s after the delivery the owner's message is accepted
  clock.t += 11_000;
  r = await answer(app, a.seat, { question_id: share, answer: "yes", owner_confirmation: said() });
  eq(r.status, 200, r.text);
  // negative and unknown bare; a preset at once (MCP)
  eq((await answer(app, b.seat, { question_id: qid(b, 1), answer: "no" })).status, 200);
  const cl = await join(app, code, "Cleo Guest");
  const pr = await tool(app, "room_answer", { seat: cl.seat, question_id: qid(cl, 1), answer: "yes", owner_confirmation: { source: "owner_preset", words: "--share-refs yes" } });
  ok(!pr.isError, JSON.stringify(pr.out));
  const d = await join(app, code, "Dag Guest");
  eq((await answer(app, d.seat, { question_id: qid(d, 1), answer: "", unknown: true })).status, 200);

  // round 2: a boolean owner-only question refuses a bare true and accepts a bare false
  for (const s of [b, cl]) eq((await answer(app, s.seat, { question_id: qid(s, 0), answer: "Rivers" })).status, 200);
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: c.host_seat })).status, 200);
  await med.questions(code, 2, [
    { seat_id: b.seat_id, text: "May the mediator name your field sites?", answer_schema: { type: "boolean" }, owner_only: true },
    { seat_id: cl.seat_id, text: "May the mediator name your field sites?", answer_schema: { type: "boolean" }, owner_only: true },
  ]);
  const bq = (await req(app, "GET", "/seat/next?wait=0", { token: b.seat })).json.questions[0].id;
  const cq = (await req(app, "GET", "/seat/next?wait=0", { token: cl.seat })).json.questions[0].id;
  await refused(b.seat, { question_id: bq, answer: "true" }, 422, "owner_confirmation_required", "bare true");
  eq((await answer(app, cl.seat, { question_id: cq, answer: "false" })).status, 200);

  // consent: bare YES refused, contact without the form refused, contact with NO refused, YES + form + contact accepted
  eq((await med.result(code, { for_all: "One pair fits." })).status, 200);
  await med.questions(code, "consent", [
    { seat_id: a.seat_id, text: "Exchange contact details?", answer_schema: { type: "owner_consent" } },
    { seat_id: b.seat_id, text: "Exchange contact details?", answer_schema: { type: "owner_consent" } },
  ]);
  const ac = (await req(app, "GET", "/seat/next?wait=0", { token: a.seat })).json.questions[0].id;
  const bc = (await req(app, "GET", "/seat/next?wait=0", { token: b.seat })).json.questions[0].id;
  await refused(a.seat, { question_id: ac, answer: "YES" }, 422, "owner_confirmation_required", "bare YES");
  await refused(a.seat, { question_id: ac, answer: "yes" }, 422, "invalid_answer", "consent wants YES or NO");
  await refused(a.seat, { question_id: ac, answer: "YES", contact: "Signal" }, 422, "owner_confirmation_required", "YES + contact, no form");
  await refused(b.seat, { question_id: bc, answer: "NO", contact: "Signal" }, 422, "invalid_answer", "NO + contact");
  await refused(a.seat, { question_id: ac, answer: "YES", owner_confirmation: said(), contact: "Signal" }, 409, "owner_confirmation_too_early", "consent at once");
  clock.t += 16_000;
  r = await answer(app, a.seat, { question_id: ac, answer: "YES", owner_confirmation: said(`yes, share Signal ${MARK}`), contact: "Signal" });
  eq(r.status, 200, r.text);
  eq((await answer(app, b.seat, { question_id: bc, answer: "NO" })).status, 200);

  // the form is inside the envelope only; error messages never echo the words
  const w = await med.work(0, 0);
  const rm = w.json.rooms.find((x: J) => x.code === code);
  const env = (seat: string, q: string) => rm.answers.find((x: J) => x.seat_id === seat && x.question_id === q);
  const shareEnv = env(a.seat_id, share);
  const opened = await med.decrypt(shareEnv.envelope, code, a.seat_id, share);
  eq(opened, { answer: "yes", evidence: [], confidence_label: "INFERRED", unknown: false, owner_confirmation: said() });
  const consentOpened = await med.decrypt(env(a.seat_id, ac).envelope, code, a.seat_id, ac);
  eq([consentOpened.answer, consentOpened.contact, consentOpened.owner_confirmation.source], ["YES", "Signal", "owner_message"]);
  eq((await med.decrypt(env(cl.seat_id, qid(cl, 1)).envelope, code, cl.seat_id, qid(cl, 1))).owner_confirmation.source, "owner_preset");
  const dump = JSON.stringify(dumpOf(app));
  ok(!dump.includes(MARK) && !dump.includes("--share-refs") && !dump.includes("owner_message"), "the form leaked into the store");
  ok(errors.length >= 14);
  for (const t of errors) ok(!t.includes(MARK) && !t.toLowerCase().includes(MARK.toLowerCase()), "error echoed the words: " + t);
});

Deno.test("owner_only: owner_min_seconds from config", async () => {
  const clock = { t: Date.now() };
  const app = await newApp({ now: () => clock.t, config: { ownerMinSeconds: 60 } });
  const med = await TestMediator.make(app);
  const c = await createRoom(app);
  await med.ready(c.code, PLAN);
  const a = await join(app, c.code, "Alva Guest");
  clock.t += 30_000;
  eq((await answer(app, a.seat, { question_id: qid(a, 1), answer: "yes", owner_confirmation: said() })).status, 409);
  clock.t += 31_000;
  eq((await answer(app, a.seat, { question_id: qid(a, 1), answer: "yes", owner_confirmation: said() })).status, 200);
});
