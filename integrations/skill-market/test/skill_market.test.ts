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
import { getListing, loadCatalog, matchNeed } from "../src/listing.ts";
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

test("contract scanner finds the planted risks; the rework line sets the notice limit", () => {
  const text = fx("contract_saas_fictional.txt");
  const r1 = scanContract({ contract_text: text, allowed_governing_law: ["Austria", "Germany"] });
  const rules = r1.findings.map((f) => f.rule);
  for (const rule of ["auto_renewal", "liability", "unilateral_price_change", "sla_credits_missing", "data_processing_terms_missing", "governing_law"]) assert.ok(rules.includes(rule), rule);
  assert.ok(!rules.includes("long_termination_notice"));
  assert.equal(r1.checks.length, 7);
  assert.ok(r1.findings.every((f) => f.severity && f.suggested_edit && f.clause));
  assert.equal(r1.findings.find((f) => f.rule === "auto_renewal")?.clause, "2.2");
  const r2 = scanContract({ contract_text: text, allowed_governing_law: ["Austria"], change_requests: ["Result 1: flag termination notice periods longer than 30 days", "make it prettier"] });
  assert.equal(r2.findings.find((f) => f.rule === "long_termination_notice")?.clause, "6.1");
  assert.equal(r2.rework.not_understood.length, 1);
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
      buyer: { name: "Buyer Agent", brain: "." }, seller: { name: "Seller Agent", brain: ".", role: "service" },
      runner: { cbDir: ".", backend: "mock", model: "m", logDir, command: [process.execPath, "-e", stub] }, log: (s) => lines.push(s), pollMs: 5,
    });
    assert.equal(r.code, "WXYZ2345");
    const buyerLog = readFileSync(join(logDir, "WXYZ2345-buyer.log"), "utf8");
    const sellerLog = readFileSync(join(logDir, "WXYZ2345-seller.log"), "utf8");
    assert.match(buyerLog, /--seat-token-env CB_SEAT_TOKEN/);
    assert.match(buyerLog, new RegExp(`token given ${TOKEN.length}`));
    assert.match(sellerLog, /--role service/);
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
