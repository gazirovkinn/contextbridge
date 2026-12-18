// A whole room over REST, and the same room through POST /mcp tools/call only (mediator side stays REST).
import { createRoom, eq, J, join, newApp, ok, PLAN, req, rpc, TestMediator, tool } from "./_helpers.ts";
import { NEXT } from "../../deploy/functions/rooms/texts.ts";

const A1 = "Soil sampling in alpine meadows, two weeks";
const B1 = "Bird counts along the river in the mornings";

Deno.test("REST: create, key, plan, two joins, batch answers, start, round 2, result per audience, close", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const c = await createRoom(app);
  const code = c.code as string;
  ok(/^[0-9A-HJKMNP-TV-Z]{8}$/.test(code), "code shape");
  eq(c.join_url, `http://127.0.0.1:8787/web/join.html?code=${code}`);
  eq(c.mediator_needed, true);
  ok(c.share_sentence.includes(`${code.slice(0, 4)}-${code.slice(4)}`), "share sentence names the code");
  ok(/^s_[a-z0-9]{6}$/.test(c.host_seat_id) && c.host_seat.length >= 40 && typeof c.next === "string");
  const host = c.host_seat as string;

  let st = await req(app, "GET", `/rooms/${code}`);
  eq([st.status, st.json.state, st.json.mediator_ready, st.json.participants, st.json.progress], [200, "open", false, 1, 0]);
  ok(!("goal" in st.json), "no goal in public status");
  // start refused before the mediator is ready
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: host })).json.error.code, "mediator_not_ready");

  await med.ready(code, PLAN);
  st = await req(app, "GET", `/rooms/${code}`);
  eq(st.json.mediator_ready, true);
  // no guest yet
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: host })).json.error.code, "not_enough_participants");

  const a = await join(app, code, "Alva Guest");
  const b = await join(app, code.toLowerCase().replace(/^(.{4})/, "$1-"), "Bo Guest"); // normalised code input
  for (const s of [a, b]) {
    eq(s.room.your_role, "participant");
    eq(s.room.goal, c.share_sentence ? "Pair people for a small field study in spring." : "");
    eq([s.questions.type, s.questions.round, s.questions.questions.length], ["questions", 1, 2]);
    eq(s.questions.questions[1].answer_schema, { type: "choice", choices: ["slow", "fast"] });
    eq(s.next, NEXT.join_questions);
  }
  // re-delivered unchanged by next
  const n0 = await req(app, "GET", "/seat/next?wait=0", { token: a.seat });
  eq(n0.json.questions, a.questions.questions);

  const qa = a.questions.questions, qb = b.questions.questions;
  let r = await req(app, "POST", "/seat/answer", {
    token: a.seat,
    body: {
      answers: [
        { question_id: qa[0].id, answer: A1, evidence: ["notes/fieldwork-2025.md"], confidence_label: "EXPLICIT" },
        { question_id: qa[1].id, answer: "slow" },
      ],
    },
  });
  eq([r.status, r.json.ok, r.json.accepted, r.json.remaining, r.json.next], [200, true, 2, 0, NEXT.answer_done]);
  r = await req(app, "POST", "/seat/answer", {
    token: b.seat,
    body: { answers: [{ question_id: qb[0].id, answer: B1, confidence: 0.7 }, { question_id: qb[1].id, answer: "", unknown: true }] },
  });
  eq([r.status, r.json.accepted], [200, 2]);

  // a guest cannot start; the host can
  eq((await req(app, "POST", `/rooms/${code}/start`, { token: a.seat })).status, 403);
  r = await req(app, "POST", `/rooms/${code}/start`, { token: host });
  eq([r.status, r.json.state], [200, "running"]);

  // mediator reads the envelopes
  const w = await med.work(0, 0);
  eq(w.status, 200);
  const room = w.json.rooms.find((x: J) => x.code === code);
  eq([room.state, room.has_key, room.has_plan, room.seats.length, room.answers.length], ["running", true, true, 3, 4]);
  const plain = await Promise.all(room.answers.map((x: J) => med.decrypt(x.envelope, code, x.seat_id, x.question_id)));
  const byQ = Object.fromEntries(room.answers.map((x: J, i: number) => [x.question_id, plain[i]]));
  eq(byQ[qa[0].id], { answer: A1, evidence: ["notes/fieldwork-2025.md"], confidence_label: "EXPLICIT", unknown: false });
  eq(byQ[qa[1].id].confidence_label, "INFERRED");
  eq(byQ[qb[1].id], { answer: "", evidence: [], confidence_label: "UNKNOWN", unknown: true });
  // cursor: nothing new since the returned cursor
  const w2 = await med.work(w.json.cursor, 0);
  eq(w2.json.rooms.length, 0);

  // follow-up round for seat A only
  const q2 = await med.questions(code, 2, [{
    seat_id: a.seat_id, key: "days", text: "How many days can your owner spend in the field?",
    answer_schema: { type: "number", min: 0, max: 60 },
  }]);
  eq(q2.status, 200, q2.text);
  let n = await req(app, "GET", "/seat/next?wait=0", { token: a.seat });
  eq([n.json.type, n.json.round, n.json.questions[0].id], ["questions", 2, q2.json.questions[0].id]);
  eq((await req(app, "GET", "/seat/next?wait=0", { token: b.seat })).json.type, "wait");
  r = await req(app, "POST", "/seat/answer", { token: a.seat, body: { question_id: n.json.questions[0].id, answer: "12" } });
  eq([r.status, r.json.accepted, r.json.remaining], [200, 1, 0]);
  st = await req(app, "GET", `/rooms/${code}`);
  ok(st.json.progress > 0.1 && st.json.progress <= 0.8, "progress running");

  // result per audience
  const au = {
    for_host: "Host view: two seats answered; one pair looks promising.",
    for_all: "Two participants were interviewed; the mediator found one fitting pair.",
    [`for_seat:${a.seat_id}`]: "Alva: the slow pace fits you; ask about field days.",
    [`for_seat:${b.seat_id}`]: "Bo: your morning counts fit; pace is unknown.",
  };
  eq((await med.result(code, au)).status, 200);
  eq((await med.result(code, au)).json.error.code, "result_sealed");
  n = await req(app, "GET", "/seat/next?wait=0", { token: a.seat });
  eq(n.json.type, "result_ready");
  const hr = await req(app, "GET", "/seat/result", { token: host });
  eq([hr.json.state, hr.json.result.for_you, hr.json.result.shared], ["closing", au.for_host, au.for_all]);
  const ar = await req(app, "GET", "/seat/result", { token: a.seat });
  eq([ar.json.result.for_you, ar.json.result.shared], [au[`for_seat:${a.seat_id}`], au.for_all]);
  ok(typeof ar.json.result.generated_at === "string");

  eq((await med.close(code)).status, 200);
  st = await req(app, "GET", `/rooms/${code}`);
  eq([st.json.state, st.json.progress], ["closed", 1]);
  const s = await req(app, "GET", "/seat/status", { token: b.seat });
  eq([s.status, s.json.state, s.json.your_seat_id, s.json.is_host, s.json.open_questions], [200, "closed", b.seat_id, false, 0]);
});

Deno.test("MCP only: room_create from inside Claude, joins, batch answer, start, round 2, result, status, help", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const init = await rpc(app, "initialize", { protocolVersion: "2025-11-25", capabilities: {}, clientInfo: { name: "claude", version: "1" } });
  eq(init.json.result.protocolVersion, "2025-11-25");
  const help = await tool(app, "contextbridge_help", {});
  ok(!help.isError && help.out.agent_instructions.includes("EXPLICIT"));

  // "from inside Claude": no Origin header, everything via tools/call
  const c = await tool(app, "room_create", { ...{ title: "Co-author search", goal: "Find a co-author for a short paper.", template: "open", host_name: "Mira Host" } });
  ok(!c.isError, JSON.stringify(c.out));
  const code = c.out.code as string;
  await med.ready(code, PLAN);

  const a = (await tool(app, "room_join", { code, display_name: "Alva Guest" })).out;
  const b = (await tool(app, "room_join", { code: `${code.slice(0, 4)}-${code.slice(4)}`, display_name: "Bo Guest" })).out;
  eq([a.questions.round, b.questions.questions.length], [1, 2]);

  for (const [s, text] of [[a, A1], [b, B1]] as [J, string][]) {
    const qs = s.questions.questions;
    const r = await tool(app, "room_answer", {
      seat: s.seat,
      answers: [{ question_id: qs[0].id, answer: text, confidence_label: "OBSERVED" }, { question_id: qs[1].id, answer: "fast" }],
    });
    eq([r.isError, r.out.accepted, r.out.remaining], [false, 2, 0]);
  }
  let r = await tool(app, "room_start", { seat: c.out.host_seat });
  eq([r.isError, r.out.state], [false, "running"]);

  const q2 = await med.questions(code, 2, [{ seat_id: b.seat_id, text: "Which method does your owner use most?" }]);
  eq(q2.status, 200);
  r = await tool(app, "room_next", { seat: b.seat, wait_seconds: 0 });
  eq([r.out.type, r.out.round], ["questions", 2]);
  r = await tool(app, "room_answer", { seat: b.seat, question_id: r.out.questions[0].id, answer: "Field observation", unknown: false });
  eq([r.isError, r.out.accepted], [false, 1]);

  const w = await med.work(0, 0);
  const room = w.json.rooms.find((x: J) => x.code === code);
  eq(room.answers.length, 5);

  const au = {
    for_host: "Host: one pair.",
    for_all: "Two agents were interviewed.",
    [`for_seat:${a.seat_id}`]: "Alva: fits.",
  };
  eq((await med.result(code, au)).status, 200);
  r = await tool(app, "room_next", { seat: a.seat, wait_seconds: 0 });
  eq(r.out.type, "result_ready");
  r = await tool(app, "room_result", { seat: a.seat });
  eq([r.out.result.for_you, r.out.result.shared], ["Alva: fits.", "Two agents were interviewed."]);
  r = await tool(app, "room_result", { seat: b.seat }); // no own audience: the shared text
  eq(r.out.result.for_you, "Two agents were interviewed.");
  r = await tool(app, "room_result", { seat: c.out.host_seat });
  eq(r.out.result.for_you, "Host: one pair.");
  eq((await med.close(code)).status, 200);
  r = await tool(app, "room_status", { seat: a.seat });
  eq([r.out.state, r.out.your_role], ["closed", "participant"]);
});
