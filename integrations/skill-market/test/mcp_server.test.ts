// The marketplace's MCP server: the handshake over stdio, the whole purchase through its tools offline (fixture room
// results, a stub standing in for `cb`, a fake room server), and a check that no tool result leaks a secret.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { createMarket, TOOLS } from "../src/mcp_server.ts";

const fx = (n: string) => readFileSync(new URL(`../fixtures/${n}`, import.meta.url), "utf8");
const SEAT = "seat-secret-0123456789abcdefghijklmnopqrstuvwxyz";
const outputs: string[] = [];

test("stdio: initialize, tools/list and one tools/call answer one JSON line each", async () => {
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const child = spawn(process.execPath, [cli, "mcp", "--state-dir", mkdtempSync(join(tmpdir(), "mcp-std-"))], { stdio: ["pipe", "pipe", "pipe"] });
  const lines: string[] = [];
  const rl = createInterface({ input: child.stdout });
  const got = new Promise<void>((res) => rl.on("line", (l) => { lines.push(l); if (lines.length === 3) res(); }));
  const send = (m: unknown) => child.stdin.write(JSON.stringify(m) + "\n");
  send({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-11-25", capabilities: {}, clientInfo: { name: "t", version: "0" } } });
  send({ jsonrpc: "2.0", method: "notifications/initialized" });
  send({ jsonrpc: "2.0", id: 2, method: "tools/list" });
  send({ jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "market_listing", arguments: { listing_id: "contract-risk-scanner", extra: 1 } } });
  await got;
  child.stdin.end();
  const [init, list, call] = lines.map((l) => JSON.parse(l));
  assert.equal(init.result.protocolVersion, "2025-11-25");
  assert.deepEqual(list.result.tools.map((t: { name: string }) => t.name), TOOLS.map((t) => t.name));
  assert.equal(list.result.tools.length, 13);
  for (const t of list.result.tools) assert.equal(t.inputSchema.additionalProperties, false);
  assert.equal(call.result.isError, true);
  assert.match(call.result.structuredContent.error, /unknown field "extra"/);
});

test("the whole purchase through the tools: prepare, seller joins, work order, no yes refused, purchase, run, review, settle", async () => {
  const joins: { code: string; body: { display_name: string; role?: string } }[] = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      const m = /^\/rooms\/([A-Z2-9]+)\/join$/.exec(req.url ?? "");
      res.writeHead(m ? 200 : 404, { "content-type": "application/json" });
      if (m) joins.push({ code: m[1], body: JSON.parse(body) });
      res.end(JSON.stringify(m ? { seat: SEAT, room: { code: m[1] } } : {}));
    });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  // stands in for `uv run cb`: "brain snapshot" makes the brain folder; "join" joins the fake server and prints lines
  // like the runner's screen, including an answer with the private minimum and the seat token (both must stay inside)
  const stub = `const a=process.argv.slice(1);const fs=require('fs');
if(a[0]==='brain'){const o=a[a.indexOf('--out')+1];fs.mkdirSync(o,{recursive:true});fs.writeFileSync(o+'/brain.json','{}');}
else{const code=a[1].replace('-','');const s=a[a.indexOf('--server')+1];const role=a.includes('--role')?a[a.indexOf('--role')+1]:undefined;
fetch(s+'/rooms/'+code+'/join',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({display_name:a[a.indexOf('--name')+1],role})}).then(r=>r.json()).then(j=>{
console.log('== Room '+code+': Deal');console.log('   seat '+j.seat);console.log('Q1 What is your minimum price?');console.log('A1: Our private minimum is 3.00 SIM-USD (simulated).');console.log('== RESULT for you');});}`;
  const dir = mkdtempSync(join(tmpdir(), "mcp-flow-"));
  const market = createMarket({ stateDir: join(dir, "state"), roomsServer: base, runnerBackend: "mock", runnerModel: "m", cbDir: dir, cbCommand: [process.execPath, "-e", stub] });
  const call = async (name: string, args: unknown) => {
    const r = (await market.handle({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } })) as { result: { structuredContent: Record<string, any>; isError: boolean; content: { text: string }[] } };
    outputs.push(r.result.content[0].text);
    return r.result;
  };
  try {
    const need = JSON.parse(fx("buyer_need.json")).need as string;
    const found = await call("market_search", { need });
    assert.equal(found.structuredContent.candidates[0].listing_id, "contract-risk-scanner");
    const prep = (await call("deal_prepare", { listing_id: "contract-risk-scanner", need })).structuredContent;
    assert.equal(prep.room_create.template, "service_fit");
    assert.match(prep.room_create.goal, /^Deal: /);
    assert.match(prep.steps.join(" "), /never invent it/);

    assert.equal((await call("seller_join", { listing_id: "contract-risk-scanner", room_code: SEAT, room_kind: "deal" })).isError, true);
    const join1 = (await call("seller_join", { listing_id: "contract-risk-scanner", room_code: "DEAL-AAAA", room_kind: "deal" })).structuredContent;
    let st: Record<string, any> = {};
    for (let i = 0; i < 100 && st.state !== "finished"; i++) {
      await new Promise((r) => setTimeout(r, 50));
      st = (await call("seller_status", { handle: join1.handle })).structuredContent;
    }
    assert.equal(st.state, "finished");
    assert.deepEqual(joins[0], { code: "DEALAAAA", body: { display_name: "Seller Agent", role: "service" } });

    const deal = (await call("deal_result", { listing_id: "contract-risk-scanner", result_text: fx("deal_result_fit.txt") })).structuredContent;
    assert.equal(deal.can_purchase, true);
    assert.match(deal.ask_person[0], /Shall I buy/);
    assert.equal((await call("purchase", { deal_id: deal.deal_id, person_said_yes: false })).isError, true);
    assert.match((await call("purchase", { deal_id: deal.deal_id, person_said_yes: true, basis: "spending_rule" })).structuredContent.error, /No yes from the buyer's person and no spending rule/);
    const held = (await call("purchase", { deal_id: deal.deal_id, person_said_yes: true })).structuredContent;
    assert.match(held.held, /4\.00 SIM-USD \(simulated\)/);

    const contract = fx("contract_saas_fictional.txt");
    assert.match((await call("run_skill", { deal_id: deal.deal_id, input: { contract_text: "/etc/contract.txt" } })).structuredContent.error, /not a file path or a URL/);
    const run = (await call("run_skill", { deal_id: deal.deal_id, input: { contract_text: contract, allowed_governing_law: ["Austria", "Germany"] } })).structuredContent;
    assert.deepEqual(run.task_states, ["completed"]);
    assert.match(run.delivery_document, /^# Delivery received: Contract risk scanner/);

    const rev = (await call("review_prepare", { deal_id: deal.deal_id })).structuredContent;
    assert.equal(rev.room_create.template, "open");
    assert.match(rev.room_create.goal, /^Review:/);
    const done = (await call("settle", { deal_id: deal.deal_id, review_result_text: fx("review_accepted.txt") })).structuredContent;
    assert.equal(done.action, "released");
    const ledger = (await call("ledger", {})).structuredContent;
    assert.match(ledger.balance.paid_to_sellers, /^4\.00 SIM-USD \(simulated\)/);
    assert.equal(ledger.receipts.length, 1);
  } finally {
    market.close();
    server.close();
  }
});

test("no tool result holds the seller's private minimum, a seat token or a path outside the state folder", () => {
  assert.ok(outputs.length > 15);
  const all = outputs.join("\n");
  assert.ok(!all.includes("3.00 SIM-USD"), "private minimum");
  assert.ok(!all.includes(SEAT), "seat token");
  assert.ok(!all.includes(tmpdir()), "a path outside the state folder");
  assert.match(all, /answered question 1|the room's result arrived/);
});
