// Few and quick: the work-order parser, the escrow state machine, each executor on its fixture,
// the rooms client against a tiny fake server, and the offline demo end to end. No model, no network beyond 127.0.0.1.

import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync } from "node:fs";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { test } from "node:test";
import { ApprovalMissing, Escrow, EscrowStateError, LimitRefused } from "../src/escrow.ts";
import { scanContract } from "../src/executors/contract_scanner.ts";
import { threeWayMatch } from "../src/executors/three_way_match.ts";
import { normalizeEvent } from "../src/executors/webhook_normalizer.ts";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { dealGoal, hostResultText, openRoom, runDemo } from "../src/flow.ts";
import { getListing, listingToBrainFile, loadCatalog, matchNeed } from "../src/listing.ts";
import { nameProblem, RoomsHost } from "../src/rooms_client.ts";
import { parseWorkOrder, purchaseDecision } from "../src/work_order.ts";

const fx = (n: string) => readFileSync(new URL(`../fixtures/${n}`, import.meta.url), "utf8");
const VALID = fx("deal_result_fit.txt");
const block = (body: string) => "Deal result.\n\n```work-order\n" + body + "\n```\n";
const body = VALID.split("```work-order\n")[1].split("\n```")[0];

test("work order: the valid fixture parses; each broken shape gives no order", () => {
  const ok = parseWorkOrder(VALID);
  assert.deepEqual(ok.problems, []);
  assert.equal(ok.order?.fit, "yes");
  assert.equal(ok.order?.price, "overlap");
  assert.equal(ok.order?.inputs_needed[0].name, "contract_text");
  assert.equal(ok.order?.acceptance.length, 4);
  assert.equal(purchaseDecision(ok.order).go, true);
  const broken: [string, string][] = [
    ["no block", "just text"],
    ["two blocks", block(body) + block(body)],
    ["not closed", "```work-order\n" + body],
    ["missing key", block(body.replace(/^price: overlap\n/m, ""))],
    ["out of order", block(body.replace("fit: yes\n", "") .replace("service:", "fit: yes\nservice:").replace(/^service: .*\n/m, "").replace("fit: yes\n", "service: x\nfit: yes\n"))],
    ["unknown key", block(body + "\nbudget: 6")],
    ["repeated key", block(body + "\nprice: overlap")],
    ["bad fit", block(body.replace("fit: yes", "fit: maybe"))],
    ["number in price", block(body.replace("price: overlap", "price: 4.00"))],
    ["empty acceptance with fit yes", block(body.replace(/acceptance:\n(- .*\n)+/, "acceptance:\n"))],
    ["bad input line", block(body.replace("- contract_text: the full", "- the full"))],
  ];
  for (const [name, text] of broken) {
    const p = parseWorkOrder(text);
    assert.equal(p.order, null, name);
    assert.ok(p.problems.length > 0, name);
  }
  const noOverlap = parseWorkOrder(fx("deal_result_no_overlap.txt"));
  assert.equal(noOverlap.order?.price, "no_overlap");
  assert.equal(purchaseDecision(noOverlap.order).go, false);
});

test("escrow: hold, rework, release; refund; limits refused; no yes refused", () => {
  const now = (() => { let i = 0; return () => `2026-12-20T10:00:${String(i++).padStart(2, "0")}.000Z`; })();
  const e = new Escrow(null, { now });
  const deal = { buyer: "b1", seller: "s1", listingId: "l1", priceCents: 400, bondCents: 200 };
  assert.throws(() => e.hold({ ...deal, dealId: "d0", approval: "rule" }), ApprovalMissing);
  assert.throws(() => e.hold({ ...deal, dealId: "d0", approval: "person" }), ApprovalMissing);
  e.setRule("b1", 600, 1000);
  e.hold({ ...deal, dealId: "d1", approval: "rule" });
  assert.equal(e.balance().in_escrow_cents, 400);
  assert.equal(e.balance().bonds_held_cents, 200);
  assert.throws(() => e.hold({ ...deal, dealId: "d1", approval: "rule" }), EscrowStateError);
  e.reworkHold("d1", 2, "one change");
  assert.equal(e.deal("d1")?.state, "held");
  e.release("d1", "accepted");
  assert.equal(e.deal("d1")?.state, "released");
  assert.equal(e.receipts().length, 1);
  assert.throws(() => e.release("d1", "again"), EscrowStateError);
  assert.throws(() => e.hold({ ...deal, dealId: "d2", priceCents: 700, approval: "person", personYes: true }), LimitRefused);
  e.hold({ ...deal, dealId: "d3", approval: "rule" });
  assert.throws(() => e.hold({ ...deal, dealId: "d4", approval: "rule" }), LimitRefused, "month: 400 + 400 + 400 > 1000");
  e.refund("d3", "people chose refund");
  assert.equal(e.deal("d3")?.state, "refunded");
  e.hold({ ...deal, dealId: "d5", approval: "rule" });
  const b = e.balance();
  assert.deepEqual([b.in_escrow_cents, b.paid_to_sellers_cents, b.refunded_to_buyers_cents], [400, 400, 400]);
  assert.ok(e.entries.every((x) => x.simulated === true));
  assert.ok(e.entries.some((x) => x.kind === "refused"));
});

test("contract scanner finds the planted risks; two kinds of finding, linked; the rework line sets the notice limit", () => {
  const text = fx("contract_saas_fictional.txt");
  const r1 = scanContract({ contract_text: text, allowed_governing_law: ["Austria", "Germany"] });
  const rules = r1.findings.map((f) => f.rule);
  for (const rule of ["auto_renewal", "liability", "unilateral_price_change", "sla_credits_missing", "data_processing_terms_missing", "governing_law"]) assert.ok(rules.includes(rule), rule);
  assert.ok(!rules.includes("long_termination_notice"));
  assert.equal(r1.checks.length, 7);
  assert.equal(r1.rules_version, "contract-risk-rules/2");
  assert.ok(r1.findings.every((f) => f.severity && f.suggested_edit && f.where));
  assert.ok(r1.findings.filter((f) => f.kind === "clause").every((f) => f.clause && f.line && f.quote && text.split("\n")[f.line - 1].includes(f.clause)));
  assert.equal(r1.findings.find((f) => f.rule === "auto_renewal")?.clause, "2.2");
  const liab = r1.findings.filter((f) => f.rule === "liability");
  assert.deepEqual(liab.map((f) => [f.kind, f.clause, f.line, f.related_clause]), [["clause", "5.1", 21, null], ["missing_term", null, null, "5.1"]]);
  assert.equal(liab[1].where, "the whole contract: no clause sets a liability cap");
  const r2 = scanContract({ contract_text: text, allowed_governing_law: ["Austria"], change_requests: ["Result 1: flag termination notice periods longer than 30 days", "make it prettier"] });
  assert.equal(r2.findings.find((f) => f.rule === "long_termination_notice")?.clause, "6.1");
  assert.deepEqual(r2.rework.requests.map((a) => a.status), ["applied", "not_supported"]);
});

test("contract scanner rework: each supported change kind applies and is answered", () => {
  const base = { contract_text: fx("contract_saas_fictional.txt"), allowed_governing_law: ["Austria", "Germany"], max_notice_days: 30 };
  const run = (line: string) => { const r = scanContract({ ...base, change_requests: [line] }); assert.equal(r.rework.requests[0].status, "applied", line); return r; };
  assert.equal(run("Flag notice periods longer than 75 days").parameters.max_notice_days, 75);
  assert.deepEqual(run("Governing law must be Ireland or Delaware").parameters.allowed_governing_law, ["Ireland", "Delaware"]);
  const merged = run("Merge the duplicate liability finding or give the clause-less one a valid clause number and opening words.");
  assert.ok(merged.findings.every((f) => f.kind === "clause"));
  assert.match(merged.findings.find((f) => f.rule === "liability")!.notes[0], /no clause sets a liability cap/);
  assert.match(merged.rework.requests[0].detail, /merged as a note: liability into clause 5\.1/);
  const note = run("Give the missing-term liability finding a usable locator or an explicit note that no clause exists.");
  assert.deepEqual(note.rework.requests[0].kinds, ["missing_term_note"]);
  assert.match(note.rework.requests[0].detail, /no clause of the contract sets the term/);
  const dup = scanContract({ ...base, contract_text: base.contract_text + "\n9. Extra\n9.1 The Provider's liability is unlimited for data loss.\n", change_requests: ["Merge duplicate findings of the same rule"] });
  assert.equal(dup.findings.filter((f) => f.rule === "liability").length, 1);
  assert.equal(run("Only show findings of severity high or higher").findings.filter((f) => f.severity !== "high").length, 0);
  const full = run("Add the full clause text for each finding");
  assert.ok(full.findings.some((f) => f.quote && f.quote.length > 90));
  for (const line of ["Show the check list with all seven rules, each carrying exactly one status.", "Confirm that every finding has a non-empty suggested edit and a severity label.", "Confirm that the notice cap and jurisdiction checks ran with the company's limits."]) run(line);
});

test("contract scanner rework: an unsupported request is answered not_supported with a reason", () => {
  const r = scanContract({ contract_text: fx("contract_saas_fictional.txt"), change_requests: ["Tell us whether clause 7.2 is enforceable and how to negotiate it", "Also check clause 7.2 on sub-contractors", "make it prettier"] });
  assert.deepEqual(r.rework.requests.map((a) => a.status), ["not_supported", "not_supported", "not_supported"]);
  assert.match(r.rework.requests[0].detail, /legal judgement/);
  assert.match(r.rework.requests[1].detail, /cannot add a rule/);
  assert.match(r.rework.requests[2].detail, /understands: a notice limit/);
  assert.ok(r.rework.not_understood.every((x) => x.startsWith("not supported:")));
});

test("three-way match finds the planted mismatches", () => {
  const r = threeWayMatch(JSON.parse(fx("po_receipt_invoice_fictional.json")));
  const has = (check: string, sku: string | null) => r.issues.some((i) => i.check === check && i.sku === sku);
  assert.equal(r.matched, false);
  assert.ok(has("qty_over_received", "CAB-USB-C"));
  assert.ok(has("unit_price", "HUB-4P"));
  assert.ok(has("duplicate_invoice", null));
  assert.ok(has("not_on_order", "GIFT-BAG"));
  assert.ok(has("not_received", "MOUSE-W"));
});

test("webhook normalizer maps the three providers and reports unknown fields", () => {
  const a = normalizeEvent(JSON.parse(fx("webhooks/alderpay_charge_succeeded.json")));
  const q = normalizeEvent(JSON.parse(fx("webhooks/quillship_parcel_delivered.json")));
  const f = normalizeEvent(JSON.parse(fx("webhooks/formbarn_submission.json")));
  assert.deepEqual([a.provider, a.type, a.amount_cents, a.currency], ["alderpay", "payment.succeeded", 4900, "EUR"]);
  assert.deepEqual(a.unknown_fields.sort(), ["data.object.receipt_style", "livemode"]);
  assert.deepEqual([q.type, q.subject_id, q.unknown_fields], ["shipment.delivered", "QS123456DE", ["payload.signed_by_role"]]);
  assert.deepEqual([f.type, f.event_id, f.unknown_fields], ["form.submitted", "fb-sub-301", ["form.version"]]);
});

test("rooms client against a fake server: create, start, result; the host token never leaves the object", async () => {
  const TOKEN = "host-token-secret-123";
  const seen: string[] = [];
  let polls = 0;
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      seen.push(`${req.method} ${req.url} ${req.headers.authorization === `Bearer ${TOKEN}` ? "auth" : "-"}`);
      const send = (s: number, d: unknown) => { res.writeHead(s, { "content-type": "application/json" }); res.end(JSON.stringify(d)); };
      if (req.url === "/rooms" && req.method === "POST") {
        const b = JSON.parse(body);
        if (b.template !== "service_fit" || !b.goal.startsWith("Deal:")) return send(400, { error: { code: "invalid_body", message: "bad" } });
        return send(200, { code: "ABCD2345", join_url: "http://127.0.0.1/join.html?code=ABCD2345", host_seat: TOKEN, host_seat_id: "s_aaaaaa", mediator_needed: true, share_sentence: "join", next: "x" });
      }
      if (req.url === "/rooms/ABCD2345") return send(200, { code: "ABCD2345", state: "open", participants: 3, joined_names: ["host", "b", "s"], progress: 0, mediator_ready: true });
      if (req.url === "/rooms/ABCD2345/start") return req.headers.authorization === `Bearer ${TOKEN}` ? send(200, { state: "running" }) : send(401, { error: { code: "unauthorized", message: "no" } });
      if (req.url === "/seat/result") return ++polls < 2 ? send(200, { state: "running" }) : send(200, { state: "closed", result: { for_you: "host view", shared: VALID, generated_at: "2026-12-20T10:00:00Z" } });
      send(404, { error: { code: "not_found", message: "no" } });
    });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  try {
    const host = new RoomsHost(`http://127.0.0.1:${(server.address() as AddressInfo).port}`);
    const l = getListing(loadCatalog(), "contract-risk-scanner");
    const room = await host.createRoom({ title: "Deal", goal: dealGoal("Check our vendor contract", l), template: "service_fit", hostName: "Skill market" });
    assert.equal(room.code, "ABCD2345");
    assert.equal(await host.startWhenJoined(3, { pollMs: 5 }), "running");
    const r = await host.waitForResult({ pollMs: 5 });
    assert.equal(parseWorkOrder(r.result!.shared).order?.price, "overlap");
    assert.ok(!JSON.stringify(host).includes(TOKEN) && !JSON.stringify(room).includes(TOKEN) && !JSON.stringify(r).includes(TOKEN));
    assert.ok(seen.includes("POST /rooms/ABCD2345/start auth") && seen.includes("GET /seat/result auth"));
    assert.ok(seen.includes("GET /rooms/ABCD2345 -"));
    assert.throws(() => new RoomsHost(""), /no default/);
  } finally {
    server.close();
  }
});

test("buyer opens the room: host name rule, buyer's agent started with the token only in its environment, host result saved once", async () => {
  assert.equal(nameProblem("Buyer Agent"), null);
  for (const bad of ["Skill market (host)", "Agent 7", "A".repeat(31), "one two three four"]) assert.ok(nameProblem(bad));
  const TOKEN = "host-token-secret-456-abcdefghijkl";
  let started = false;
  const server = http.createServer((req, res) => {
    req.resume();
    req.on("end", () => {
      const send = (s: number, d: unknown) => { res.writeHead(s, { "content-type": "application/json" }); res.end(JSON.stringify(d)); };
      if (req.url === "/rooms" && req.method === "POST") return send(200, { code: "WXYZ2345", join_url: null, host_seat: TOKEN, host_seat_id: "s_bbbbbb" });
      if (req.url === "/rooms/WXYZ2345") return send(200, { code: "WXYZ2345", state: started ? "running" : "open", participants: 2, progress: 0, mediator_ready: true });
      if (req.url === "/rooms/WXYZ2345/start") return (started = true), send(200, { state: "running" });
      if (req.url === "/seat/result") return send(200, { state: "closed", result: { for_you: "Only for you: budget note.\n\n" + VALID.slice(VALID.indexOf("```work-order")), shared: VALID, generated_at: "x" } });
      send(404, { error: { code: "not_found", message: "no" } });
    });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const logDir = mkdtempSync(join(tmpdir(), "sm-logs-"));
  // stands in for `uv run cb join`: reports its arguments and whether it got a token, never the token itself
  const stub = "const t=process.env.CB_SEAT_TOKEN; console.log('args', process.argv.slice(1).join(' ')); console.log('token', t ? 'given ' + t.length : 'none');";
  try {
    const lines: string[] = [];
    await assert.rejects(openRoom({ server: "http://127.0.0.1:1", title: "T", goal: "Deal: x", template: "service_fit", buyer: { name: "Skill market (host)", brain: "." }, seller: { name: "Seller Agent" }, runner: { cbDir: ".", backend: "mock", model: "m", logDir }, log: () => {} }), /not a display name/);
    const r = await openRoom({
      server: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, title: "Deal: x", goal: "Deal: check a contract", template: "service_fit",
      buyer: { name: "Buyer Agent", brain: ".", priceLimit: "6.00 SIM-USD" }, seller: { name: "Seller Agent", brain: ".", role: "service", priceLimit: "3.00 SIM-USD" },
      runner: { cbDir: ".", backend: "mock", model: "m", logDir, command: [process.execPath, "-e", stub] }, log: (s) => lines.push(s), pollMs: 5,
    });
    await assert.rejects(openRoom({ server: "http://127.0.0.1:1", title: "T", goal: "Deal: x", template: "service_fit", buyer: { name: "Buyer Agent", brain: ".", priceLimit: "about six" }, seller: { name: "Seller Agent" }, runner: { cbDir: ".", backend: "mock", model: "m", logDir }, log: () => {} }), /one number and one currency/);
    assert.equal(r.code, "WXYZ2345");
    const buyerLog = readFileSync(join(logDir, "WXYZ2345-buyer.log"), "utf8");
    const sellerLog = readFileSync(join(logDir, "WXYZ2345-seller.log"), "utf8");
    assert.match(buyerLog, /--seat-token-env CB_SEAT_TOKEN/);
    assert.match(buyerLog, new RegExp(`token given ${TOKEN.length}`));
    assert.match(sellerLog, /--role service/);
    // the stand-in echoes its own arguments; the integration itself prints neither price
    assert.match(buyerLog, /--price-limit 6\.00 SIM-USD/);
    assert.match(sellerLog, /--price-limit 3\.00 SIM-USD/);
    assert.ok(!/\b[36]\.00\b/.test(lines.join("\n")), "no private price in the integration's output");
    assert.match(sellerLog, /token none/);
    assert.ok(!process.env.CB_SEAT_TOKEN);
    for (const f of readdirSync(logDir)) assert.ok(!readFileSync(join(logDir, f), "utf8").includes(TOKEN));
    assert.ok(!lines.join("\n").includes(TOKEN));
    const saved = hostResultText(r.shared, r.forHost);
    assert.match(saved, /Only for you: budget note/);
    assert.equal(parseWorkOrder(saved).order?.price, "overlap");
  } finally {
    server.close();
  }
});

test("match and the offline demo end to end: two iterations, release, receipt; path B stops with nothing held", async () => {
  assert.equal(matchNeed("Check our SaaS vendor contract for risky clauses and the liability cap", loadCatalog()).candidates[0]?.listing.id, "contract-risk-scanner");
  const lines: string[] = [];
  const t = await runDemo({ yes: true, ledgerPath: null, log: (s) => lines.push(s) });
  assert.deepEqual(t.path_a.map((s) => s.key), ["need", "deal-room", "approval", "execute", "review", "rework", "settle"]);
  const kinds = t.ledger.map((e) => e.kind);
  for (const k of ["approved", "escrow_hold", "bond_hold", "task_sent", "rework_hold", "escrow_release", "bond_return", "receipt", "stopped"]) assert.ok(kinds.includes(k as never), k);
  assert.equal(t.path_a.at(-1)!.escrow.paid_to_sellers_cents, 400);
  assert.equal(t.path_b.at(-1)!.escrow.in_escrow_cents, 0);
  assert.ok(t.ledger.every((e) => e.simulated === true));
  assert.ok(!JSON.stringify(t.path_a[1].detail?.work_order).match(/\d+\.\d\d/), "the work order holds no price number");
});

// ---------- wave 6: the delivery goes into the buyer's brain before the review ----------

import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { writeFileSync } from "node:fs";
import { deliveryDocument, deliveryLoaded, loadDelivery } from "../src/delivery.ts";
import { EXECUTORS } from "../src/executors/index.ts";
import { resolveSkillInput } from "../src/flow.ts";
import { runLive } from "../src/live.ts";
import { workOrderToTask } from "../src/work_order.ts";

const ORDER = parseWorkOrder(VALID).order!;
/** A delivered task as the executor would return it, made without a server: the skill's own run() on a fixture input. */
function deliveredTask(listingId: string, input: Record<string, unknown>) {
  const l = getListing(loadCatalog(), listingId);
  const card = workOrderToTask(ORDER, l, { dealId: "d-test", roomCode: "DEAL", input, iteration: 1 });
  const r = EXECUTORS[listingId].skill.run(input as never);
  return { l, task: { ...card, status: { state: "TASK_STATE_COMPLETED", timestamp: "x" }, artifacts: [{ artifactId: "a1", name: r.name, parts: [{ text: r.summary }, { data: r.data }] }] } as never };
}
const CONTRACT_INPUT = () => resolveSkillInput({ contract_text_file: "fixtures/contract_saas_fictional.txt", allowed_governing_law: ["Austria", "Germany"], max_notice_days: 30 }, fileURLToPath(new URL("../", import.meta.url)));

test("delivery document: one fact per line for each of the three executors, counts stated, capped with a note", () => {
  const cases = [
    deliveredTask("contract-risk-scanner", CONTRACT_INPUT()),
    deliveredTask("po-receipt-invoice-match", JSON.parse(fx("po_receipt_invoice_fictional.json"))),
    deliveredTask("webhook-normalizer", { events: ["alderpay_charge_succeeded", "quillship_parcel_delivered", "formbarn_submission"].map((n) => JSON.parse(fx(`webhooks/${n}.json`))) }),
  ];
  const [c, m, w] = cases.map(({ l, task }) => deliveryDocument(l, ORDER, task));
  for (const doc of [c, m, w]) {
    assert.match(doc, /^# Delivery received: .+ \(deal d-test, iteration 1\)/);
    assert.ok(doc.split("\n").length <= 201 && !/undefined|\[object Object\]/.test(doc));
  }
  assert.match(c, /The findings list has \d+ entries\./);
  assert.match(c, /The checks list has 7 entries\./);
  assert.match(c, /The run used the setting max notice days: 30\./);
  assert.match(c, /contract text: a text of \d+ characters, not repeated here/);
  assert.match(m, /The issues list has \d+ entries\./);
  assert.match(m, /matched: false\./);
  assert.match(w, /The events list has 3 entries\./);
  const small = deliveryDocument(cases[0].l, ORDER, cases[0].task, { maxLines: 40 });
  assert.ok(small.split("\n").length <= 41);
  assert.match(small, /\d+ more entries of this list were cut/);
});

test("review-open refuses when a delivery is not in the buyer's brain; deliver loads it and stamps it", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sm-deliver-"));
  const { l, task } = deliveredTask("contract-risk-scanner", CONTRACT_INPUT());
  const taskFile = join(dir, "task.json");
  writeFileSync(taskFile, JSON.stringify(task));
  writeFileSync(join(dir, "deal.txt"), VALID);
  const brain = join(dir, "brain");
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const r = spawnSync(process.execPath, [cli, "review-open", "--listing", l.id, "--result-file", join(dir, "deal.txt"), "--task", taskFile, "--server", "http://127.0.0.1:1", "--out", join(dir, "r.txt"), "--buyer-brain", brain], { encoding: "utf8" });
  assert.equal(r.status, 1);
  assert.match(r.stderr, /The delivery is not in the buyer's brain/);
  assert.equal(deliveryLoaded(brain, [task]), false);
  // stands in for `uv run cb brain snapshot`: records its arguments
  const got = await loadDelivery({ listing: l, order: ORDER, tasks: [task], buyerBrainFile: fileURLToPath(new URL("../fixtures/buyer_brain.md", import.meta.url)), buyerBrain: brain, cbDir: dir, logFile: join(dir, "snap.log"), command: [process.execPath, "-e", "console.log(process.argv.slice(1).join(' '))"] });
  assert.match(readFileSync(join(dir, "snap.log"), "utf8"), /brain snapshot --file .*buyer_brain\.md --docs .*deliveries-brain --mode all --out .*brain/);
  assert.match(readFileSync(got.file, "utf8"), /The checks list has 7 entries/);
  assert.equal(deliveryLoaded(brain, [task]), true);
});

test("live: deal room, rule approval, run, delivery, review (changes), rework, delivery, review (accepted), release", async () => {
  const results: Record<string, string> = { DEALAAAA: VALID, REVBBBBB: fx("review_changes_requested.txt"), REVCCCCC: fx("review_accepted.txt") };
  const order = ["REVBBBBB", "REVCCCCC"];
  const started = new Set<string>();
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      const send = (s: number, d: unknown) => { res.writeHead(s, { "content-type": "application/json" }); res.end(JSON.stringify(d)); };
      const tok = String(req.headers.authorization ?? "").replace("Bearer tok-", "");
      if (req.url === "/rooms" && req.method === "POST") {
        const code = JSON.parse(body).template === "service_fit" ? "DEALAAAA" : order.shift()!;
        return send(200, { code, join_url: null, host_seat: `tok-${code}`, host_seat_id: "s_x" });
      }
      const m = /^\/rooms\/(\w+)(\/start)?$/.exec(req.url ?? "");
      if (m && m[2]) return started.add(m[1]), send(200, { state: "running" });
      if (m) return send(200, { code: m[1], state: started.has(m[1]) ? "running" : "open", participants: 2, progress: 0, mediator_ready: true });
      if (req.url === "/seat/result") return send(200, { state: "closed", result: { for_you: "", shared: results[tok], generated_at: "x" } });
      send(404, {});
    });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const dir = mkdtempSync(join(tmpdir(), "sm-live-"));
  const input = join(dir, "input.json");
  writeFileSync(input, JSON.stringify({ contract_text_file: fileURLToPath(new URL("../fixtures/contract_saas_fictional.txt", import.meta.url)), allowed_governing_law: ["Austria", "Germany"] }));
  const stub = [process.execPath, "-e", "const a=process.argv,i=a.indexOf('--price-limit');console.log('price-limit',i<0?'none':require('node:crypto').createHash('sha256').update(a[i+1]).digest('hex').slice(0,12))"];
  const fp = (v: string) => createHash("sha256").update(v).digest("hex").slice(0, 12);
  try {
    const lines: string[] = [];
    const r = await runLive({
      listing: getListing(loadCatalog(), "contract-risk-scanner"), need: JSON.parse(fx("buyer_need.json")), inputFile: input,
      server: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, buyerBrainFile: fileURLToPath(new URL("../fixtures/buyer_brain.md", import.meta.url)),
      buyerBrain: join(dir, "buyer"), sellerBrain: join(dir, "seller"), outDir: join(dir, "out"), rule: { perPurchaseCents: 600, perMonthCents: 2000 }, approval: "rule", buyerPriceMax: "5.50 SIM-USD", sellerPriceMin: "3.00 SIM-USD",
      runner: { cbDir: dir, backend: "mock", model: "m", command: stub }, cbCommand: stub, pollMs: 5, print: (s) => lines.push(s),
    });
    assert.deepEqual(r.trace.path_a.map((s) => s.key), ["deal-room", "approval", "execute", "delivery", "review", "rework", "delivery", "settle"]);
    assert.equal(r.outcome, "accepted, escrow released");
    assert.equal(r.trace.path_a.at(-1)!.escrow.paid_to_sellers_cents, 400);
    assert.ok(lines.length === 9 && !lines.join("\n").includes("tok-"));
    for (const f of ["deal.txt", "task-1.json", "task-2.json", "review-1.txt", "review-2.txt", "ledger.jsonl", "trace.json"]) assert.ok(readdirSync(join(dir, "out")).includes(f), f);
    assert.match(readFileSync(join(dir, "deliveries-buyer", "delivery-deal-dealaaaa.md"), "utf8"), /iteration 2/);
    // the deal room's runners got the private prices (buyer: --buyer-price-max before its rule), the review rooms none
    const logs = join(dir, "out", "logs");
    assert.match(readFileSync(join(logs, "DEALAAAA-buyer.log"), "utf8"), new RegExp(`price-limit ${fp("5.50 SIM-USD")}`));
    assert.match(readFileSync(join(logs, "DEALAAAA-seller.log"), "utf8"), new RegExp(`price-limit ${fp("3.00 SIM-USD")}`));
    for (const f of readdirSync(logs).filter((x) => /-(buyer|seller)\.log$/.test(x) && !x.startsWith("DEALAAAA"))) assert.match(readFileSync(join(logs, f), "utf8"), /price-limit none/, f);
    // and no private price anywhere the integration writes or prints: output, trace, ledger, run log
    const outs = [lines.join("\n"), ...["trace.json", "ledger.jsonl", "live.log"].map((f) => readFileSync(join(dir, "out", f), "utf8"))];
    for (const t of outs) for (const v of ["3.00", "5.50"]) assert.ok(!t.includes(v), v);
    // the seller's brain file no longer holds its private minimum
    const priv = JSON.parse(fx("seller_private.json")) as Record<string, { min_price: { amount_cents: number } }>;
    for (const l of loadCatalog().listings) assert.ok(!listingToBrainFile(l).includes((priv[l.id].min_price.amount_cents / 100).toFixed(2)), l.id);
  } finally {
    server.close();
  }
});

test("deal goal: public listing facts within the room's goal limit; never a private price; clean truncation", () => {
  const c = loadCatalog();
  const priv = JSON.parse(fx("seller_private.json")) as Record<string, { min_price: { amount_cents: number } }>;
  const need = (JSON.parse(fx("buyer_need.json")) as { need: string; spending_rule: { per_purchase_cents: number } });
  const amount = (cents: number) => (cents / 100).toFixed(2);
  for (const l of c.listings) {
    const g = dealGoal(need.need, l);
    assert.ok(g.length <= 2000 && g.startsWith("Deal: "), l.id);
    // A listing whose public facts fit the room's goal limit carries all of them; a longer one (the contract scanner,
    // since its listing names both finding kinds and the rework rules) loses whole fact lines from the end.
    const whole = dealGoal(need.need, l, 100_000);
    if (whole.length <= 2000) {
      for (const i of l.inputs) assert.ok(g.includes(`Input ${i.name} (`) && g.includes(i.description), `${l.id} ${i.name}`);
      for (const x of [...l.returns.map((r) => r.slice(1)), ...l.limits]) assert.ok(g.includes(x), `${l.id}: ${x}`);
    } else {
      const gl = g.split("\n"), wl = whole.split("\n");
      assert.deepEqual(gl.slice(0, -1), wl.slice(0, gl.length - 1), `${l.id}: a prefix of whole lines`);
      assert.equal(gl.at(-1), wl.at(-1), `${l.id}: the closing ask stays`);
    }
    assert.ok(g.includes(`seller bond ${amount(l.seller_bond.amount_cents)}`) && g.includes(`listed price is ${amount(l.price.amount_cents)}`));
    // Neither private number: the seller's minimum, the buyer's ceiling.
    for (const cents of [priv[l.id].min_price.amount_cents, need.spending_rule.per_purchase_cents]) assert.ok(!g.includes(amount(cents)), `${l.id}: ${cents}`);
  }
  // Truncation: whole fact lines go from the end; the task, the description's first sentence and the closing ask stay.
  const l = getListing(c, "contract-risk-scanner");
  const full = dealGoal(need.need, l).split("\n");
  const short = dealGoal(need.need, l, 900).split("\n");
  assert.ok(short.join("\n").length <= 900 && short.length < full.length);
  assert.deepEqual(short.slice(0, -1), full.slice(0, short.length - 1)); // a prefix of whole lines
  assert.equal(short.at(-1), full.at(-1)); // the ask
  const tiny = dealGoal("x ".repeat(400), l, 1000);
  assert.ok(tiny.length <= 1000 && tiny.includes("Reads a plain-text contract and flags risky clauses") && tiny.endsWith("Never state either number."));
});
