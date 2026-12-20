// Command line of the skill-market integration. Every money output is SIMULATED (SIM-USD test units).
//   node src/cli.ts demo --yes [--trace demo/trace.json] [--ledger out/demo-ledger.jsonl]
//   node src/cli.ts match "<need text>"
//   node src/cli.ts seller-brain --listing ID [--out FILE]                the seller's brain file made from the listing
//   node src/cli.ts deal-goal --listing ID --need-file F
//   node src/cli.ts deal-open --listing ID --need-file F --server BASE --out deal.txt --buyer-brain DIR [--seller-brain DIR]
//        [--buyer-name "Buyer Agent"] [--seller-name "Seller Agent"] [--runner-backend claude-cli] [--runner-model sonnet]
//        [--cb-dir ../../context-bridge] [--log-dir out/logs]      the buyer's side creates the room and is its host seat
//        [--buyer-price-max "6.00 SIM-USD"] [--ledger L]   the buyer's private maximum (default: its spending rule in the ledger)
//        the private prices go to the runners only as --price-limit (seller: from --private, fixtures/seller_private.json)
//   node src/cli.ts work-order --result-file deal.txt [--json]
//   node src/cli.ts rule --buyer B --per-purchase 6.00 --per-month 20.00 [--ledger L]
//   node src/cli.ts approve --deal D --listing ID --buyer B --result-file deal.txt (--yes | --rule) [--ledger L]
//   node src/cli.ts run --deal D --listing ID --result-file deal.txt --input input.json --yes --out task.json [--agent URL] [--change "..."] [--iteration N]
//   node src/cli.ts review-goal --listing ID --result-file deal.txt --task task.json
//   node src/cli.ts deliver --listing ID --result-file deal.txt --task task.json --buyer-brain-file F --buyer-brain DIR [--cb-dir DIR] [--log-dir DIR]
//        writes the delivery document next to the brain and rebuilds the buyer's brain with it (cb brain snapshot)
//   node src/cli.ts review-open --listing ID --result-file deal.txt --task task.json --server BASE --out review.txt --buyer-brain DIR [same options]
//        [--deliver --buyer-brain-file F | --no-deliver]   refuses when a delivery exists that is not in the buyer's brain
//   node src/cli.ts live --listing ID --need-file F --input input.json --server BASE --buyer-brain-file F --buyer-brain DIR
//        --seller-brain DIR --out-dir DIR [--rule-per-purchase 6.00 --rule-per-month 20.00] [--yes-rule | --yes]
//        [--buyer-price-max "6.00 SIM-USD"]   the buyer's private maximum for the deal room (default: the rule's per-purchase)
//        the whole purchase in one command; without a yes it stops after the deal room, before any money
//   node src/cli.ts settle --deal D --listing ID --result-file deal.txt --task task.json --review-file review.txt --input input.json [--out rework.json] [--ledger L]
//   node src/cli.ts settle --deal D (--release | --refund [--forfeit-bond]) --yes [--ledger L]    the people's own decision
//   node src/cli.ts ledger [--ledger L]
//   node src/cli.ts serve --listing ID [--port N]                         runs one executor on 127.0.0.1
//   node src/cli.ts cards                                                 writes cards/*.json from the code
//   node src/cli.ts mcp [--http --port N] [--state-dir DIR] [--rooms-server BASE] [--runner-backend claude-cli|mock]
//        [--runner-model sonnet] [--cb-dir DIR] [--seller-name "Seller Agent"]   the marketplace's MCP server (src/mcp_server.ts)

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import type { Task } from "../../../a2a/src/a2a.ts";
import { fetchAgentCard } from "../../../a2a/src/client.ts";
import { withResult } from "../../../a2a/src/report.ts";
import { Escrow, formatBalance, formatEntry, SIMULATED_HEADER } from "./escrow.ts";
import { skillAgentCard } from "./executors/agent.ts";
import { EXECUTORS, executorFor, serveExecutor } from "./executors/index.ts";
import { deliveryLoaded, hasDelivery, loadDelivery } from "./delivery.ts";
import { runLive } from "./live.ts";
import { createMarket, serveHttp, serveStdio } from "./mcp_server.ts";
import { dealGoal, dealReviewGoal, findingsOf, hostResultText, openRoom, PACKAGE_DIR, readResultFile, resolveSkillInput, runDemo, sendWorkOrder, settle } from "./flow.ts";
import { getListing, listingToBrainFile, loadCatalog, matchNeed, money, PRICE_LIMIT_RE, priceLimitArg } from "./listing.ts";
import type { SellerPrivate } from "./listing.ts";
import { formatWorkOrder, parseWorkOrder, purchaseDecision, workOrderToTask } from "./work_order.ts";

const args = process.argv.slice(2);
const cmd = args[0];
const flag = (n: string) => args.includes(n);
const opt = (n: string) => (args.includes(n) ? args[args.indexOf(n) + 1] : undefined);
const need = (n: string) => {
  const v = opt(n);
  if (!v) throw new Error(`${cmd} needs ${n}`);
  return v;
};
const out = (s: string) => process.stdout.write(s + "\n");
const ledgerPath = () => resolve(opt("--ledger") ?? resolve(PACKAGE_DIR, "out/ledger.jsonl"));
const cents = (s: string) => {
  if (!/^\d{1,6}(\.\d{1,2})?$/.test(s)) throw new Error(`"${s.slice(0, 20)}" is not an amount like 6.00`);
  return Math.round(Number(s) * 100);
};
const writeOut = (path: string, text: string) => {
  mkdirSync(dirname(resolve(path)), { recursive: true });
  writeFileSync(path, text);
};
const orderFrom = (file: string) => {
  const p = parseWorkOrder(readResultFile(file));
  if (!p.order) throw new Error(`No valid work order in ${file}: ${p.problems.join("; ")}`);
  return p.order;
};
const readTask = (file: string) => JSON.parse(readFileSync(file, "utf8")) as Task | Task[];
const tasksOf = (file: string) => {
  const t = readTask(file);
  return Array.isArray(t) ? t : [t];
};
const cbDir = () => resolve(opt("--cb-dir") ?? resolve(PACKAGE_DIR, "../../context-bridge"));
const logDir = () => resolve(opt("--log-dir") ?? resolve(PACKAGE_DIR, "out/logs"));
const deliverNow = async (l: ReturnType<typeof getListing>) => {
  const tasks = tasksOf(need("--task"));
  const r = await loadDelivery({
    listing: l, order: orderFrom(need("--result-file")), tasks, buyerBrainFile: need("--buyer-brain-file"), buyerBrain: need("--buyer-brain"),
    cbDir: cbDir(), logFile: resolve(logDir(), `${String(tasks[0]?.metadata?.deal_id ?? "deal")}-delivery.log`), deliveriesDir: opt("--deliveries-dir"),
  });
  out(`Delivery document (${r.lines} lines) written to ${r.file}; the buyer's brain was rebuilt with it (log ${r.log}).`);
};
const privateOf = (id: string): SellerPrivate => {
  const p = JSON.parse(readFileSync(opt("--private") ?? resolve(PACKAGE_DIR, "fixtures/seller_private.json"), "utf8")) as Record<string, SellerPrivate>;
  if (!p[id]) throw new Error(`No private minimum for ${id}`);
  return p[id];
};

/** --buyer-price-max, checked; never echoed in an error. */
const buyerPriceMax = () => {
  const v = opt("--buyer-price-max");
  if (v === undefined) return undefined;
  const s = v.trim().replace(/\s+/g, " ").toUpperCase();
  if (!PRICE_LIMIT_RE.test(s)) throw new Error('--buyer-price-max takes one number and one currency, like "6.00 SIM-USD".');
  return s;
};

async function main() {
  const catalog = loadCatalog(opt("--catalog") ? resolve(opt("--catalog")!) : undefined);
  switch (cmd) {
    case "demo": {
      out(`Skill market demo, offline. ${SIMULATED_HEADER}`);
      const trace = await runDemo({ yes: flag("--yes"), ledgerPath: opt("--ledger") ? resolve(opt("--ledger")!) : null, log: out });
      const path = opt("--trace") ?? resolve(PACKAGE_DIR, "out/trace.json");
      writeOut(path, JSON.stringify(trace, null, 2) + "\n");
      out(`Trace written to ${opt("--trace") ?? "out/trace.json"} (${trace.path_a.length} + ${trace.path_b.length} steps, ${trace.ledger.length} ledger lines).`);
      if (!flag("--yes")) out("Stopped before the purchase: run with --yes to go on (all money simulated).");
      return;
    }
    case "match": {
      const text = args.slice(1).filter((a) => !a.startsWith("--")).join(" ") || need("--need");
      const m = matchNeed(text, catalog);
      out(m.reason);
      m.candidates.forEach((c, i) => out(`${i + 1}. ${c.listing.id}: ${c.listing.name} by ${c.listing.seller}, ${money(c.listing.price)} per run, score ${c.candidate.score}\n   reason: ${c.candidate.reason}`));
      return;
    }
    case "seller-brain": {
      const l = getListing(catalog, need("--listing"));
      const text = listingToBrainFile(l);
      if (opt("--out")) writeOut(opt("--out")!, text);
      out(opt("--out") ? `Seller brain file written to ${opt("--out")}. Check it with: cb brain check ${opt("--out")}` : text);
      return;
    }
    case "deal-goal": {
      const n = JSON.parse(readFileSync(need("--need-file"), "utf8")) as { need: string };
      out(dealGoal(n.need, getListing(catalog, need("--listing"))));
      return;
    }
    case "deliver": {
      await deliverNow(getListing(catalog, need("--listing")));
      return;
    }
    case "live": {
      const l = getListing(catalog, need("--listing"));
      const n = JSON.parse(readFileSync(need("--need-file"), "utf8")) as { need: string; buyer?: string; company?: string };
      const pp = opt("--rule-per-purchase"), pm = opt("--rule-per-month");
      if (!!pp !== !!pm) throw new Error("Give both --rule-per-purchase and --rule-per-month, or neither.");
      out(`Live purchase of ${l.id}. ${SIMULATED_HEADER}`);
      await runLive({
        listing: l, need: n, inputFile: need("--input"), server: need("--server"), buyerBrainFile: need("--buyer-brain-file"), buyerBrain: need("--buyer-brain"),
        sellerBrain: need("--seller-brain"), outDir: need("--out-dir"), rule: pp && pm ? { perPurchaseCents: cents(pp), perMonthCents: cents(pm) } : undefined,
        buyerPriceMax: buyerPriceMax(), sellerPriceMin: priceLimitArg(privateOf(l.id).min_price),
        approval: flag("--yes-rule") ? "rule" : flag("--yes") ? "person" : null, buyerName: opt("--buyer-name"), sellerName: opt("--seller-name"),
        runner: { cbDir: cbDir(), backend: opt("--runner-backend") ?? "claude-cli", model: opt("--runner-model") ?? "sonnet" },
        agentUrl: opt("--agent"), maxIterations: opt("--max-iterations") ? Number(opt("--max-iterations")) : undefined,
        createKey: process.env.CB_CREATE_KEY || undefined, print: out,
      });
      return;
    }
    case "deal-open":
    case "review-open": {
      const l = getListing(catalog, need("--listing"));
      need("--out");
      if (cmd === "review-open") {
        if (flag("--deliver")) await deliverNow(l);
        else if (!flag("--no-deliver")) {
          const tasks = tasksOf(need("--task"));
          if (hasDelivery(tasks) && !deliveryLoaded(need("--buyer-brain"), tasks, opt("--deliveries-dir"))) {
            throw new Error(
              "The delivery is not in the buyer's brain. In the review room the buyer's agent answers only from its brain, so the " +
              "mediator cannot check the delivery (the first live run got changes_requested: acceptance \"rests on missing evidence\"). " +
              "Add --deliver --buyer-brain-file F to load it first, run `deliver` before this, or add --no-deliver to open the room anyway.",
            );
          }
        }
      }
      const goal = cmd === "deal-open"
        ? dealGoal((JSON.parse(readFileSync(need("--need-file"), "utf8")) as { need: string }).need, l)
        : dealReviewGoal(l, orderFrom(need("--result-file")), tasksOf(need("--task")));
      const deal = cmd === "deal-open";
      // deal room only: the private prices go to the runners as --price-limit, never printed. Buyer: --buyer-price-max,
      // else its spending rule's per-purchase amount from the ledger, else none (its brain answers, as before).
      let buyerMax: string | undefined, sellerMin: string | undefined;
      if (deal) {
        const who = (JSON.parse(readFileSync(need("--need-file"), "utf8")) as { buyer?: string }).buyer ?? "buyer-agent";
        const rule = new Escrow(ledgerPath()).ruleOf(who);
        buyerMax = buyerPriceMax() ?? (rule ? priceLimitArg(rule.per_purchase_cents) : undefined);
        if (opt("--seller-brain")) sellerMin = priceLimitArg(privateOf(l.id).min_price);
      }
      const r = await openRoom({
        server: need("--server"), goal, title: `${deal ? "Deal" : "Review"}: ${l.name}`.slice(0, 120), template: deal ? "service_fit" : "open",
        buyer: { name: opt("--buyer-name") ?? "Buyer Agent", brain: opt("--buyer-brain"), priceLimit: buyerMax },
        seller: { name: opt("--seller-name") ?? "Seller Agent", brain: opt("--seller-brain"), role: deal ? "service" : undefined, priceLimit: sellerMin },
        runner: {
          cbDir: cbDir(), backend: opt("--runner-backend") ?? "claude-cli", model: opt("--runner-model") ?? "sonnet", logDir: logDir(),
        },
        log: out, createKey: process.env.CB_CREATE_KEY || undefined,
      });
      writeOut(need("--out"), hostResultText(r.shared, r.forHost));
      out(`Room ${r.code}: the host's result (shared part and the buyer's own part) saved to ${opt("--out")}. Agent logs: ${r.logs.join(", ")}`);
      if (cmd === "deal-open") {
        const p = parseWorkOrder(readResultFile(need("--out")));
        out(p.order ? formatWorkOrder(p.order) : `No valid work order: ${p.problems.join("; ")}`);
        out(purchaseDecision(p.order).reason);
      }
      return;
    }
    case "work-order": {
      const p = parseWorkOrder(readResultFile(need("--result-file")));
      if (flag("--json")) return out(JSON.stringify({ ...p, decision: purchaseDecision(p.order) }, null, 2));
      out(p.order ? formatWorkOrder(p.order) : "No valid work order.");
      for (const x of p.problems) out(`Note: ${x}`);
      out(purchaseDecision(p.order).reason);
      return;
    }
    case "rule": {
      const e = new Escrow(ledgerPath());
      out(SIMULATED_HEADER);
      out(formatEntry(e.setRule(need("--buyer"), cents(need("--per-purchase")), cents(need("--per-month")))));
      return;
    }
    case "approve": {
      const l = getListing(catalog, need("--listing"));
      const d = purchaseDecision(orderFrom(need("--result-file")));
      out(SIMULATED_HEADER);
      if (!d.go) return out(`Not approved: ${d.reason}`);
      const e = new Escrow(ledgerPath());
      const entries = e.hold({ dealId: need("--deal"), buyer: need("--buyer"), seller: l.id.split("-")[0], listingId: l.id, priceCents: l.price.amount_cents, bondCents: l.seller_bond.amount_cents, approval: flag("--rule") ? "rule" : "person", personYes: flag("--yes") });
      entries.forEach((x) => out(formatEntry(x)));
      out(formatBalance(e.balance()));
      return;
    }
    case "run": {
      const l = getListing(catalog, need("--listing"));
      const order = orderFrom(need("--result-file"));
      const inputFile = need("--input");
      const input = resolveSkillInput(JSON.parse(readFileSync(inputFile, "utf8")) as Record<string, unknown>, dirname(resolve(inputFile)));
      if (opt("--change")) input.change_requests = [opt("--change")!];
      const e = new Escrow(ledgerPath());
      const deal = e.deal(need("--deal"));
      if (!deal || deal.state !== "held") throw new Error("Nothing is held in escrow for this deal: run approve first.");
      const iteration = Number(opt("--iteration") ?? deal.iteration);
      const card = workOrderToTask(order, l, { dealId: deal.deal_id, roomCode: opt("--room") ?? "DEAL", input, iteration });
      const local = opt("--agent") ? null : await serveExecutor(l.id);
      try {
        const agentCard = local ? local.card : await fetchAgentCard(opt("--agent")!);
        const remote = await sendWorkOrder(card, agentCard, { ownerApproved: flag("--yes") });
        const task = withResult(card, remote, l.id);
        e.record("task_sent", { deal_id: deal.deal_id, listing_id: l.id, iteration, note: `A2A SendMessage, task card ${card.id}` });
        e.record("delivered", { deal_id: deal.deal_id, listing_id: l.id, iteration, note: task.status.state });
        writeOut(need("--out"), JSON.stringify(task, null, 2) + "\n");
        out(`${task.status.state}: ${task.artifacts[0]?.parts.find((p) => p.text)?.text ?? "no artifact"}`);
        out(JSON.stringify(findingsOf(task), null, 2).slice(0, 4000));
      } finally {
        await local?.close();
      }
      return;
    }
    case "review-goal": {
      out(dealReviewGoal(getListing(catalog, need("--listing")), orderFrom(need("--result-file")), tasksOf(need("--task"))));
      return;
    }
    case "settle": {
      const e = new Escrow(ledgerPath());
      out(SIMULATED_HEADER);
      if (flag("--release") || flag("--refund")) {
        if (!flag("--yes")) throw new Error("Release or refund is the people's decision: add --yes to confirm it.");
        const entries = flag("--release") ? e.release(need("--deal"), "the people chose release") : e.refund(need("--deal"), "the people chose refund", { forfeitBond: flag("--forfeit-bond") });
        entries.forEach((x) => out(formatEntry(x)));
        out(formatBalance(e.balance()));
        return;
      }
      const l = getListing(catalog, need("--listing"));
      const inputFile = need("--input");
      const s = settle({
        escrow: e, dealId: need("--deal"), listing: l, order: orderFrom(need("--result-file")), reviewed: tasksOf(need("--task")),
        reviewText: readResultFile(need("--review-file")), input: resolveSkillInput(JSON.parse(readFileSync(inputFile, "utf8")) as Record<string, unknown>, dirname(resolve(inputFile))),
        maxIterations: opt("--max-iterations") ? Number(opt("--max-iterations")) : undefined,
      });
      s.entries.forEach((x) => out(formatEntry(x)));
      out(s.note);
      if (s.reworkCards.length && opt("--out")) {
        writeOut(opt("--out")!, JSON.stringify(s.reworkCards, null, 2) + "\n");
        out(`Rework cards written to ${opt("--out")}; run them with: run ... --change "<change>" --iteration ${s.outcome.iteration + 1} --yes`);
      }
      out(formatBalance(e.balance()));
      return;
    }
    case "ledger": {
      const e = new Escrow(ledgerPath());
      out(SIMULATED_HEADER);
      e.entries.forEach((x) => out(formatEntry(x)));
      e.receipts().forEach((r) => out(`Receipt: ${r.note}`));
      out(formatBalance(e.balance()));
      return;
    }
    case "serve": {
      const s = await serveExecutor(need("--listing"), Number(opt("--port") ?? executorFor(need("--listing")).port));
      out(`${String(s.card.name)} on ${s.base} (Agent Card at ${s.base}/.well-known/agent-card.json). Ctrl+C stops it.`);
      return;
    }
    case "mcp": {
      // stdout belongs to the protocol in stdio mode: nothing else is printed there
      const market = createMarket({
        stateDir: resolve(opt("--state-dir") ?? resolve(PACKAGE_DIR, "out/mcp-state")), roomsServer: opt("--rooms-server"),
        runnerBackend: opt("--runner-backend") ?? "claude-cli", runnerModel: opt("--runner-model") ?? "sonnet", cbDir: opt("--cb-dir") ? resolve(opt("--cb-dir")!) : undefined,
        sellerName: opt("--seller-name"), buyerId: opt("--buyer-id"), catalog,
      });
      if (flag("--http")) {
        const h = await serveHttp(market, Number(opt("--port") ?? 8790));
        process.stderr.write(`Skill market MCP server (Streamable HTTP, stateless) on ${h.url}. All money simulated.\n`);
      } else serveStdio(market);
      return;
    }
    case "cards": {
      for (const [id, x] of Object.entries(EXECUTORS)) {
        const path = resolve(PACKAGE_DIR, `cards/${id}.json`);
        writeOut(path, JSON.stringify(skillAgentCard(x.skill, { publicUrl: `http://127.0.0.1:${x.port}`, seller: x.seller }), null, 2) + "\n");
        out(`cards/${id}.json`);
      }
      return;
    }
    default:
      out("Commands: demo, match, seller-brain, deal-goal, deal-open, work-order, rule, approve, run, deliver, review-goal, review-open, live, settle, ledger, serve, cards, mcp. See the head of src/cli.ts and INTEGRATION.md.");
  }
}

main().catch((e: Error) => {
  process.stderr.write(`Error: ${e.message}\n`);
  process.exit(1);
});
