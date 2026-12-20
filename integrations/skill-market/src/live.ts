// The whole purchase, live, in one call: what hackathon's full_flow.sh did by hand, done in code.
//   deal room -> stop unless fit yes|partly and price overlap -> approval (spending rule or the person's yes) ->
//   SIMULATED escrow hold -> A2A run -> delivery into the buyer's brain -> review room -> settle;
//   on changes_requested: run again with the changes, deliver, review again, settle (until the loop's iteration cap).
// One printed line per step. Room details (join links, status lines, agent log paths) go to <out-dir>/live.log.
// The host seat token stays inside RoomsHost (src/rooms_client.ts); nothing here can print it.
// Every file goes into --out-dir: deal.txt, task-N.json, review-N.txt, ledger.jsonl, trace.json, logs/.

import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import type { Task } from "../../../a2a/src/a2a.ts";
import { fetchAgentCard } from "../../../a2a/src/client.ts";
import type { Json } from "../../../a2a/src/mcp.ts";
import { withResult } from "../../../a2a/src/report.ts";
import { loadDelivery } from "./delivery.ts";
import { Escrow, formatEntry, SIMULATED_HEADER } from "./escrow.ts";
import { serveExecutor } from "./executors/index.ts";
import { dealGoal, dealReviewGoal, findingsOf, hostResultText, openRoom, readResultFile, resolveSkillInput, sendWorkOrder, settle } from "./flow.ts";
import type { RunnerOptions, Trace, TraceStep } from "./flow.ts";
import { money, priceLimitArg } from "./listing.ts";
import type { Listing } from "./listing.ts";
import { formatWorkOrder, parseWorkOrder, purchaseDecision, workOrderToTask } from "./work_order.ts";

export type LiveOptions = {
  listing: Listing;
  need: { need: string; buyer?: string; company?: string };
  inputFile: string;
  server: string;
  buyerBrainFile: string;
  buyerBrain: string;
  sellerBrain: string;
  outDir: string;
  /** A spending rule to set before the approval (cents). */
  rule?: { perPurchaseCents: number; perMonthCents: number };
  /** The buyer's private maximum for the deal room ("6.00 SIM-USD"); without it the rule's per-purchase amount, if any. */
  buyerPriceMax?: string;
  /** The seller's private minimum ("3.00 SIM-USD"), from the market's private file; goes only to the seller's runner. */
  sellerPriceMin?: string;
  /** Who says yes: the spending rule (--yes-rule), the person (--yes), or nobody yet (stop before money). */
  approval: "rule" | "person" | null;
  buyerName?: string;
  sellerName?: string;
  runner: Omit<RunnerOptions, "logDir">;
  /** Replaces `uv run cb` for the brain rebuild (tests). */
  cbCommand?: string[];
  agentUrl?: string;
  maxIterations?: number;
  createKey?: string;
  pollMs?: number;
  timeoutMs?: number;
  print: (s: string) => void;
};

type Sides = Pick<TraceStep, "buyer" | "mediator" | "seller">;
const verdictOf = (text: string) => /verdict:\s*(accepted|changes_requested|undecided)/.exec(text)?.[1] ?? "none";

export async function runLive(o: LiveOptions): Promise<{ trace: Trace; outcome: string }> {
  const l = o.listing;
  const out = resolve(o.outDir);
  const logDir = resolve(out, "logs");
  mkdirSync(logDir, { recursive: true });
  const runLog = resolve(out, "live.log");
  const roomLog = (s: string) => appendFileSync(runLog, s + "\n");
  const escrow = new Escrow(resolve(out, "ledger.jsonl"));
  const buyer = o.need.buyer ?? "buyer-agent";
  const seller = l.id.split("-")[0];
  const runner: RunnerOptions = { ...o.runner, logDir };
  const names = { buyer: { name: o.buyerName ?? "Buyer Agent", brain: o.buyerBrain }, seller: { name: o.sellerName ?? "Seller Agent", brain: o.sellerBrain } };
  const steps: TraceStep[] = [];
  let seen = escrow.entries.length;
  const step = (key: string, title: string, summary: string, sides: Sides, detail?: Json) => {
    const ledger = escrow.entries.slice(seen).map(formatEntry);
    seen = escrow.entries.length;
    steps.push({ n: steps.length + 1, key, title, summary, ...sides, escrow: escrow.balance(), ledger, detail });
    o.print(`${String(steps.length).padStart(2)}. ${key.padEnd(10)} ${summary}`);
  };
  const trace = (outcome: string): Trace => ({
    title: `A live skill purchase: ${l.name} (simulated money)`,
    simulated: SIMULATED_HEADER,
    generated_by: "integrations/skill-market/src/cli.ts live",
    clock: "wall clock of the run",
    parties: { buyer: { agent: buyer, company: o.need.company ?? "" }, seller: { name: l.seller, listing: l.id, listing_name: l.name }, mediator: "ContextBridge room service (live)", outcome },
    path_a: steps,
    path_b: [],
    ledger: escrow.entries.filter((e) => !e.deal_id || e.deal_id === dealId || e.kind === "rule_set"),
  });
  const finish = (outcome: string) => {
    const t = trace(outcome);
    writeFileSync(resolve(out, "trace.json"), JSON.stringify(t, null, 2) + "\n");
    o.print(`Done: ${outcome}. Trace ${resolve(out, "trace.json")}, ledger ${resolve(out, "ledger.jsonl")}.`);
    return { trace: t, outcome };
  };
  // the two private prices go only to the runners of the deal room (as --price-limit), never into a print, the trace or the ledger
  const buyerMax = o.buyerPriceMax ?? (o.rule ? priceLimitArg(o.rule.perPurchaseCents) : undefined);
  const room = (template: "service_fit" | "open", title: string, goal: string, role?: string) => {
    const deal = template === "service_fit";
    return openRoom({ server: o.server, title: title.slice(0, 120), goal, template, buyer: { ...names.buyer, priceLimit: deal ? buyerMax : undefined }, seller: { ...names.seller, role, priceLimit: deal ? o.sellerPriceMin : undefined }, runner, log: roomLog, createKey: o.createKey, pollMs: o.pollMs, timeoutMs: o.timeoutMs });
  };
  let dealId = "";

  // 1 deal room
  const goal = dealGoal(o.need.need, l);
  const d = await room("service_fit", `Deal: ${l.name}`, goal, "service");
  dealId = `deal-${d.code.toLowerCase()}`;
  const dealText = hostResultText(d.shared, d.forHost);
  writeFileSync(resolve(out, "deal.txt"), dealText);
  const parsed = parseWorkOrder(readResultFile(resolve(out, "deal.txt")));
  const decision = purchaseDecision(parsed.order);
  escrow.record("deal_room", { deal_id: dealId, buyer, seller, listing_id: l.id, note: `service_fit room ${d.code}, live` });
  escrow.record("work_order", { deal_id: dealId, listing_id: l.id, note: `fit ${parsed.order?.fit ?? "none"}, price ${parsed.order?.price ?? "none"}; ${decision.reason}` });
  step("deal-room", "2. Deal room (live)", `room ${d.code}: work order fit ${parsed.order?.fit ?? "none"}, price ${parsed.order?.price ?? "none"} -> ${decision.go ? "go" : "stop"}`, {
    buyer: { saw: ["the deal goal", "the mediator's questions to it", "the shared result"], did: ["answered from the buyer's brain; the private price question from its owner's own maximum (--price-limit, never the brain; only the mediator read it)"], did_not_see: ["the seller's minimum", "the seller agent's answers"] },
    mediator: { saw: ["both agents' answers", "both private numbers"], did: ["wrote the shared result with one work-order block"], did_not_see: [] },
    seller: { saw: ["the deal goal", "the mediator's questions to it", "the shared result"], did: ["answered from the brain file made from the listing; the private price question from the seller's own minimum (--price-limit, never the brain)"], did_not_see: ["the buyer's maximum", "the buyer agent's answers"] },
  }, { kind: "deal", goal, shared_result: d.shared, work_order_text: parsed.order ? formatWorkOrder(parsed.order) : "", work_order: parsed.order as unknown as Json, parse_problems: parsed.problems, decision: decision.reason });
  if (!parsed.order || !decision.go) {
    escrow.record("stopped", { deal_id: dealId, listing_id: l.id, note: decision.reason });
    return finish(`stopped after the deal room: ${decision.reason}`);
  }
  const order = parsed.order;

  // 3 approval and escrow
  if (o.rule) escrow.setRule(buyer, o.rule.perPurchaseCents, o.rule.perMonthCents);
  if (!o.approval) {
    return finish("stopped before any money: no yes given (add --yes-rule to let the spending rule decide, or --yes for the person's yes)");
  }
  try {
    escrow.hold({ dealId, buyer, seller, listingId: l.id, priceCents: l.price.amount_cents, bondCents: l.seller_bond.amount_cents, approval: o.approval, personYes: o.approval === "person" });
  } catch (e) {
    escrow.record("refused", { deal_id: dealId, listing_id: l.id, note: (e as Error).message });
    step("approval", "3. Approval refused", `not held: ${(e as Error).message}`, { buyer: { saw: [], did: [], did_not_see: [] }, mediator: { saw: [], did: [], did_not_see: [] }, seller: { saw: [], did: [], did_not_see: [] } });
    return finish("stopped at the approval");
  }
  step("approval", "3. Approval and escrow", `${o.approval === "rule" ? "the spending rule" : "the person"} said yes; ${money(l.price)} held with bond ${money(l.seller_bond)}`, {
    buyer: { saw: ["the work order", "its own spending rule"], did: [o.approval === "rule" ? "the spending rule set in advance is the yes" : "the person said yes"], did_not_see: ["the seller's minimum"] },
    mediator: { saw: [], did: ["not involved: money never passes the mediator"], did_not_see: ["the escrow"] },
    seller: { saw: ["that the listed price and its bond are held"], did: ["put the seller bond into escrow"], did_not_see: ["the buyer's spending rule"] },
  });

  const rawInput = JSON.parse(readFileSync(o.inputFile, "utf8")) as Record<string, unknown>;
  const input = resolveSkillInput(rawInput, dirname(resolve(o.inputFile)));
  const local = o.agentUrl ? null : await serveExecutor(l.id);
  try {
    const agentCard = local ? local.card : await fetchAgentCard(o.agentUrl!);
    const runCards = async (cards: Task[], iteration: number): Promise<Task[]> => {
      const done: Task[] = [];
      for (const card of cards) {
        const t = withResult(card, await sendWorkOrder(card, agentCard, { ownerApproved: true }), l.id);
        escrow.record("task_sent", { deal_id: dealId, listing_id: l.id, iteration, note: `A2A SendMessage, task card ${card.id}` });
        escrow.record("delivered", { deal_id: dealId, listing_id: l.id, iteration, note: t.status.state });
        done.push(t);
      }
      writeFileSync(resolve(out, `task-${iteration}.json`), JSON.stringify(done.length === 1 ? done[0] : done, null, 2) + "\n");
      const f = done.map((t) => findingsOf(t));
      step(iteration === 1 ? "execute" : "rework", iteration === 1 ? "4. Execution over A2A" : `5b. Rework, iteration ${iteration}`,
        `iteration ${iteration}: ${done.length} task${done.length > 1 ? "s" : ""} ${done.map((t) => t.status.state.replace("TASK_STATE_", "").toLowerCase()).join(", ")}; ${done.map((t) => t.artifacts[0]?.parts.find((p) => p.text)?.text ?? "no artifact").join(" | ").slice(0, 160)}`, {
          buyer: { saw: ["the artifacts"], did: [iteration === 1 ? "sent the skill input with the work order attached" : "sent the requested changes with the same input (escrow still held)"], did_not_see: ["how the seller's skill works inside"] },
          mediator: { saw: [], did: ["not involved"], did_not_see: ["the skill input"] },
          seller: { saw: ["the work order", "the skill input, only for this run"], did: ["ran its skill and returned artifacts"], did_not_see: ["the buyer's other policies", "the buyer's budget"] },
        }, { kind: "findings", iteration, task_text: String(cards[0]?.history[0].parts[0].text ?? ""), ...(f.length === 1 && f[0] && typeof f[0] === "object" && "findings" in (f[0] as object) ? (f[0] as Record<string, Json>) : { data: f as unknown as Json }) });
      return done;
    };
    const deliver = async (tasks: Task[], iteration: number) => {
      const r = await loadDelivery({ listing: l, order, tasks, buyerBrainFile: o.buyerBrainFile, buyerBrain: o.buyerBrain, cbDir: o.runner.cbDir, logFile: resolve(logDir, `${dealId}-delivery-${iteration}.log`), command: o.cbCommand });
      step("delivery", `5a. Delivery loaded into the buyer's brain (iteration ${iteration})`, `delivery document (${r.lines} lines) written and the buyer's brain rebuilt with it (cb brain snapshot)`, {
        buyer: { saw: ["the delivery document, now in its own brain"], did: ["loaded the delivery as a received document; the brain's injection and privacy checks ran over it"], did_not_see: [] },
        mediator: { saw: [], did: ["not involved"], did_not_see: ["the document itself; it hears only the buyer agent's answers"] },
        seller: { saw: [], did: ["not involved"], did_not_see: ["the buyer's brain"] },
      }, { kind: "delivery", iteration, document: readFileSync(r.file, "utf8") });
    };

    let tasks = await runCards([workOrderToTask(order, l, { dealId, roomCode: d.code, input, iteration: 1 })], 1);
    let iteration = 1;
    for (;;) {
      await deliver(tasks, iteration);
      const rgoal = dealReviewGoal(l, order, tasks);
      const r = await room("open", `Review: ${l.name}`, rgoal);
      const reviewText = hostResultText(r.shared, r.forHost);
      writeFileSync(resolve(out, `review-${iteration}.txt`), reviewText);
      const s = settle({ escrow, dealId, listing: l, order, reviewed: tasks, reviewText, input, maxIterations: o.maxIterations });
      step(s.action === "released" ? "settle" : "review", s.action === "released" ? "6. Review accepted and settlement" : `5. Business review, iteration ${iteration}`,
        `review room ${r.code}: verdict ${verdictOf(r.shared)}${s.outcome.parsed.reasons[0] ? ` (${s.outcome.parsed.reasons[0].slice(0, 90)})` : ""} -> ${s.action}`, {
          buyer: { saw: ["the review goal", "the shared verdict"], did: ["judged the delivery from its brain against the acceptance lines"], did_not_see: ["the seller agent's answers"] },
          mediator: { saw: ["both agents' review answers"], did: [`released one review-verdict block: ${s.outcome.verdict}`], did_not_see: ["the payment"] },
          seller: { saw: ["the review goal", "the shared verdict"], did: ["answered the mediator's questions on the delivery"], did_not_see: ["the buyer's brain"] },
        }, { kind: s.action === "released" ? "settlement" : "review", iteration, goal: rgoal, shared_result: r.shared, verdict: s.outcome.parsed as unknown as Json, action: s.note, receipt: (s.action === "released" ? escrow.receipts().at(-1) : null) as unknown as Json });
      if (s.action !== "rework") return finish(s.action === "released" ? "accepted, escrow released" : `the people decide: ${s.note}`);
      iteration += 1;
      tasks = await runCards(s.reworkCards, iteration);
    }
  } finally {
    await local?.close();
  }
}
