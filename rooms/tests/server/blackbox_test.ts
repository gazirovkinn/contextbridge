// The black box: no seat ever receives another seat's answer or audience; the store keeps no plaintext answer
// and (after close) no question text; envelopes are bound to code|seat|question; a closed room refuses every write.
import { createRoom, dumpOf, eq, J, join, newApp, ok, req, TestMediator, tool } from "./_helpers.ts";

const Q1 = "Which research method does your owner trust most for this kind of study?";
const Q2 = "What kind of partner would your owner avoid, in one sentence?";
const QF = "Which week in spring is your owner free for the field trip?";
const ANS: Record<string, string[]> = {
  alva: ["Alva trusts long transect walks with paper notebooks", "Alva avoids partners who skip the morning briefings"],
  bo: ["Bo prefers drone photography over walking surveys", "Bo avoids partners without any statistics background"],
  cleo: ["Cleo relies on interviews with local farmers", "Cleo avoids partners who publish without sharing data"],
};
const FOLLOW = "Alva could travel in the second week of April only";

Deno.test("black box: recorded seat traffic, audiences, store dump, envelope binding, closed room", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const logs: Record<string, string[]> = { host: [], alva: [], bo: [], cleo: [] };
  const c = await createRoom(app, {}, logs.host);
  const code = c.code as string;
  await med.ready(code, { participant: [{ key: "method", text: Q1 }, { key: "avoid", text: Q2 }] });

  const seats: Record<string, J> = { host: { seat: c.host_seat, seat_id: c.host_seat_id } };
  for (const n of ["alva", "bo", "cleo"]) seats[n] = await join(app, code, n[0].toUpperCase() + n.slice(1) + " Guest", logs[n]);
  // the host's agent also polls once (its round 1 is instantiated, it leaves it unanswered)
  await req(app, "GET", "/seat/next?wait=0", { token: seats.host.seat, log: logs.host });

  // alva and bo answer by REST, cleo by MCP
  for (const n of ["alva", "bo"]) {
    const qs = seats[n].questions.questions;
    const r = await req(app, "POST", "/seat/answer", {
      token: seats[n].seat, log: logs[n],
      body: { answers: qs.map((q: J, i: number) => ({ question_id: q.id, answer: ANS[n][i], confidence_label: "EXPLICIT" })) },
    });
    eq(r.status, 200, r.text);
  }
  const cq = seats.cleo.questions.questions;
  const cr = await tool(app, "room_answer", {
    seat: seats.cleo.seat, answers: cq.map((q: J, i: number) => ({ question_id: q.id, answer: ANS.cleo[i] })),
  }, logs.cleo);
  ok(!cr.isError);
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: seats.host.seat, log: logs.host })).status, 200);

  const fq = await med.questions(code, 2, [{ seat_id: seats.alva.seat_id, text: QF }]);
  const fn = await req(app, "GET", "/seat/next?wait=0", { token: seats.alva.seat, log: logs.alva });
  eq(fn.json.questions[0].id, fq.json.questions[0].id);
  await req(app, "POST", "/seat/answer", { token: seats.alva.seat, log: logs.alva, body: { question_id: fn.json.questions[0].id, answer: FOLLOW } });
  eq((await med.post(code, "notice", { text: "The mediator is reading the answers now." })).status, 200);
  for (const n of ["bo", "cleo"]) await req(app, "GET", "/seat/next?wait=0", { token: seats[n].seat, log: logs[n] });

  // mediator view: stored envelopes decrypt only under their own AAD
  const w = await med.work(0, 0);
  const room = w.json.rooms.find((x: J) => x.code === code);
  eq(room.answers.length, 7);
  for (const x of room.answers) eq(Object.keys(x.envelope).sort(), ["alg", "ct", "iv", "v", "wk"]);
  eq(room.answers[0].envelope.v, 1);
  eq(room.answers[0].envelope.alg, "RSA-OAEP-256+A256GCM");
  const a0 = room.answers.find((x: J) => x.seat_id === seats.alva.seat_id && x.question_id === seats.alva.questions.questions[0].id);
  eq((await med.decrypt(a0.envelope, code, a0.seat_id, a0.question_id)).answer, ANS.alva[0]);
  const moved = async (c2: string, s2: string, q2: string) => {
    try {
      await med.decrypt(a0.envelope, c2, s2, q2);
      return false;
    } catch {
      return true;
    }
  };
  ok(await moved(code, seats.bo.seat_id, a0.question_id), "moved to another seat must fail");
  ok(await moved(code, a0.seat_id, seats.alva.questions.questions[1].id), "moved to another question must fail");
  ok(await moved("ZZZZZZZZ", a0.seat_id, a0.question_id), "moved to another room must fail");

  // the store never holds a plaintext answer, not even while running
  const running = JSON.stringify(dumpOf(app));
  for (const t of [...Object.values(ANS).flat(), FOLLOW]) ok(!running.includes(t), "plaintext answer in store while running");

  const au: Record<string, string> = {
    for_host: "HOST-ONLY: three seats answered, one did not respond.",
    for_all: "Three participants were interviewed; one pair fits.",
    [`for_seat:${seats.alva.seat_id}`]: "ALVA-ONLY: your transect method fits one partner.",
    [`for_seat:${seats.bo.seat_id}`]: "BO-ONLY: no fitting partner this time.",
    [`for_seat:${seats.cleo.seat_id}`]: "CLEO-ONLY: one partner shares your data rule.",
  };
  eq((await med.result(code, au)).status, 200);
  for (const n of ["host", "alva", "bo", "cleo"]) {
    await req(app, "GET", "/seat/next?wait=0", { token: seats[n].seat, log: logs[n] });
    await req(app, "GET", "/seat/result", { token: seats[n].seat, log: logs[n] });
    await req(app, "GET", "/seat/status", { token: seats[n].seat, log: logs[n] });
  }
  await tool(app, "room_result", { seat: seats.bo.seat }, logs.bo);
  eq((await med.close(code)).status, 200);

  // what each seat received
  const own: Record<string, string> = { alva: "ALVA-ONLY", bo: "BO-ONLY", cleo: "CLEO-ONLY", host: "HOST-ONLY" };
  for (const [n, log] of Object.entries(logs)) {
    const all = log.join("\n");
    ok(log.length >= 4, `${n} recorded`);
    for (const [m, texts] of Object.entries(ANS)) {
      if (m === n) continue;
      for (const t of texts) ok(!all.includes(t), `${n} received an answer of ${m}`);
    }
    if (n !== "alva") ok(!all.includes(FOLLOW), `${n} received alva's follow-up answer`);
    for (const [m, marker] of Object.entries(own)) {
      if (m === n) ok(all.includes(marker), `${n} did not get its own audience`);
      else ok(!all.includes(marker), `${n} received the audience of ${m}`);
    }
    ok(all.includes(au.for_all), `${n} got the shared result`);
    if (n !== "alva") ok(!all.includes(QF), `${n} saw alva's follow-up question`);
  }

  // the store after close: no plaintext answer, no question text, only envelopes
  const d = dumpOf(app);
  const s = JSON.stringify(d);
  for (const t of [...Object.values(ANS).flat(), FOLLOW]) ok(!s.includes(t), "plaintext answer in store");
  for (const t of [Q1, Q2, QF]) ok(!s.includes(t), "question text in store after close");
  const r0 = d.rooms.find((r) => r.code === code)!;
  eq([r0.doc.state, r0.doc.questions.length, "plan" in r0.doc, r0.doc.notices.length], ["closed", 0, false, 0]);
  for (const a of d.answers) eq(Object.keys(a.envelope).sort(), ["alg", "ct", "iv", "v", "wk"]);
  ok(!s.includes(seats.alva.seat) && !s.includes(c.host_seat), "raw seat token in store");

  // closed room: every write 410, reads still answer
  const g = seats.alva.seat;
  const writes: [string, string, J, string | undefined][] = [
    ["POST", `/rooms/${code}/join`, { display_name: "Late Guest" }, undefined],
    ["POST", `/rooms/${code}/start`, undefined, c.host_seat],
    ["POST", "/seat/answer", { question_id: "q_aaaaaaaaaa", answer: "late" }, g],
    ["POST", "/seat/leave", undefined, g],
  ];
  for (const [m, p, body, token] of writes) {
    const r = await req(app, m, p, { body, token });
    eq([r.status, r.json.error.code], [410, "room_closed"], p);
    ok(typeof r.json.next === "string");
  }
  const medWrites: [string, J][] = [
    ["key", { public_key_jwk: med.jwk }],
    ["plan", { questionnaires: { participant: [{ key: "x", text: "Late question?" }] } }],
    ["questions", { round: 2, questions: [{ seat_id: seats.alva.seat_id, text: "Late question?" }] }],
    ["notice", { text: "Late notice." }],
    ["result", { audiences: { for_all: "Again." }, seal_sha256: "0".repeat(64) }],
    ["contact", { contacts: { [seats.alva.seat_id]: "late" } }],
    ["close", { reason: "completed" }],
  ];
  for (const [a, body] of medWrites) eq((await med.post(code, a, body)).status, 410, a);
  eq((await tool(app, "room_answer", { seat: g, question_id: "q_aaaaaaaaaa", answer: "late" })).out.error.code, "room_closed");
  eq((await req(app, "GET", `/rooms/${code}`)).json.state, "closed");
  eq((await req(app, "GET", "/seat/result", { token: g })).json.result.for_you, au[`for_seat:${seats.alva.seat_id}`]);
  eq((await req(app, "GET", "/seat/next?wait=0", { token: g })).json.type, "result_ready");
});
