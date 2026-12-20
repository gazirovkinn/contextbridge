// The six steps of a purchase in a skill marketplace, with ContextBridge as the communication layer:
//   1 NEED        match() finds candidate listings for the buyer agent's task (a2a/src/registry.ts rules, no model)
//   2 DEAL ROOM   a service_fit room with goal "Deal: ..."; the mediator interviews the buyer's agent (buyer brain) and
//                 the seller's agent (brain file made from the listing) and releases one work-order block
//   3 APPROVAL    the buyer's person, or the spending rule set in advance, says yes; price and bond go into SIMULATED escrow
//   4 EXECUTION   the work order becomes an A2A task, sent to the seller's executor with the same yes rule as dispatch()
//   5 REVIEW      a review room ("Review: ...", template open) with the same two agents; the mediator's review-verdict decides
//   6 SETTLEMENT  accepted: release, bond back, receipt; changes_requested: rework, escrow stays held; undecided or cap: people
// Every step that needs a room result takes either a live room server or a saved result text.
// All money is simulated. No model is called here. The only network use is localhost (executors) and, when asked,
// the room server the caller names.

import { randomUUID } from "node:crypto";
import type { ChildProcess } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { STATE } from "../../../a2a/src/a2a.ts";
import type { Task } from "../../../a2a/src/a2a.ts";
import { a2aCall, jsonRpcUrl, waitForTask } from "../../../a2a/src/client.ts";
import { OwnerApprovalRequired } from "../../../a2a/src/dispatch.ts";
import { applyReview, DEFAULT_MAX_ITERATIONS } from "../../../a2a/src/loop.ts";
import type { LoopOutcome } from "../../../a2a/src/loop.ts";
import type { Json } from "../../../a2a/src/mcp.ts";
import { GOAL_MAX, resultLine, withResult } from "../../../a2a/src/report.ts";
import { Escrow, formatBalance, formatEntry, SIMULATED_HEADER } from "./escrow.ts";
import type { Entry } from "./escrow.ts";
import { serveExecutor } from "./executors/index.ts";
import { getListing, listingToBrainFile, loadCatalog, matchNeed, money, PRICE_LIMIT_RE, typeWord } from "./listing.ts";
import type { Catalog, Listing } from "./listing.ts";
import { nameProblem, RoomsHost, spawnLogged } from "./rooms_client.ts";
import { formatWorkOrder, parseWorkOrder, purchaseDecision, workOrderToTask } from "./work_order.ts";
import type { WorkOrder } from "./work_order.ts";

const cut = (s: string, n: number) => (s.length <= n ? s : `${s.slice(0, n - 3).trimEnd()}...`);
const oneLine = (s: string) => s.replace(/\s+/g, " ").trim();
export const FIXTURES = new URL("../fixtures/", import.meta.url);
export const PACKAGE_DIR = fileURLToPath(new URL("../", import.meta.url));
export const fixture = (name: string) => readFileSync(new URL(name, FIXTURES), "utf8");

// ---------- step 2: deal room ----------

/**
 * The deal room goal: "Deal:", the task in the buyer's words, and the listing's public facts, one per line, in the
 * wording of the seller's brain file (listingToBrainFile), so that a seller agent quoting its listing quotes text every
 * participant was already given (the span guard treats goal text as public: rooms/CHANGES_V10_PUBLIC_TEXT.md). Never
 * the seller's private minimum or the buyer's ceiling: neither is an argument here. At most GOAL_MAX characters: fact
 * lines are dropped whole from the end; the task, the first sentence of the description and the closing ask stay.
 */
export function dealGoal(need: string, l: Listing, max = GOAL_MAX): string {
  const head = `Deal: ${cut(oneLine(need), 500)}`;
  const lower = (s: string) => s.replace(/^[A-Z](?![A-Z])/, (c) => c.toLowerCase());
  const candidate = (d: string) => oneLine(`Candidate skill: ${l.name} by ${l.seller}. ${d}`);
  const facts = [
    `The listed price is ${money(l.price)} per run; seller bond ${money(l.seller_bond)}.`,
    ...l.returns.map((r) => `One run returns ${lower(r)}`),
    ...l.inputs.map((i) => `Input ${i.name} (${typeWord[i.type]}, ${i.required ? "required" : "optional"}): ${i.description}`),
    ...l.limits.map((x) => `What the skill cannot do: ${x}`),
  ].map((x) => cut(oneLine(x), 400));
  const ask = "Find out whether this skill fits the buyer's need, what exactly it would do, which inputs it needs, what it delivers, how the buyer checks it, what is not included, and whether the buyer's private maximum and the seller's private minimum price overlap. Never state either number.";
  const build = (d: string, n: number) => [head, candidate(d), ...facts.slice(0, n), ask].join("\n");
  for (let n = facts.length; n >= 0; n--) {
    const t = build(l.description, n);
    if (t.length <= max) return t;
  }
  const first = l.description.match(/^.*?[.!?](?=\s|$)/)?.[0] ?? l.description;
  return cut(build(first, 0), max);
}

/** Reads a saved room result: plain text, or a saved room_result answer (JSON with result.shared). Returns the shared text. */
export function readResultFile(path: string): string {
  const raw = readFileSync(path, "utf8");
  try {
    const d = JSON.parse(raw) as { result?: { shared?: unknown; for_you?: unknown } };
    if (d && typeof d === "object" && d.result) return [d.result.shared, d.result.for_you].filter((x) => typeof x === "string").join("\n\n");
  } catch {
    // plain text
  }
  return raw;
}

/** Where the two headless agents run when the integration starts them itself (`cb join`, context-bridge folder). */
export type RunnerOptions = { cbDir: string; backend: string; model: string; logDir: string; command?: string[] };
/** priceLimit: the side's private price for a deal room, passed to its runner as --price-limit (only in that child's
 * argument list, on the owner's own machine); never printed here, never in a trace, the ledger or a log. */
export type Side = { name: string; brain?: string; priceLimit?: string };
export const HOST_TOKEN_ENV = "CB_SEAT_TOKEN";

const q = (s: string) => (/^[\w@%+=:,./-]+$/.test(s) ? s : `"${s.replace(/(["\\$`])/g, "\\$1")}"`);

/**
 * The host's saved result: the shared part, then the host's own part. A fenced block (work-order, review-verdict) that
 * the shared part already holds is left out of the host's part, so the saved text holds each block once and the
 * parsers (exactly one block) keep working.
 */
export function hostResultText(shared: string, forHost: string): string {
  const own = forHost.replace(/```[a-z-]*\n[\s\S]*?\n```/g, (b) => (shared.includes(b) ? "(block as in the shared part above)" : b)).trim();
  if (!own || own === shared.trim()) return shared;
  return `${shared.trim()}\n\n--- for the buyer (host seat) only ---\n${own}\n`;
}

/**
 * Live: THE BUYER'S SIDE opens the room. The buyer is the host seat (first role: company in a service_fit room); the
 * seller's agent joins as a guest (role service in the deal room, no role in the review room). The buyer's own headless
 * agent answers on the host seat: started here as a child process (`cb join --seat-token-env`), the host token only in
 * that child's environment. The seller's agent is started too when its brain is given (a one-machine demo); otherwise
 * its join command is printed. The room is started here when both seats are in and the mediator is ready. Returns the
 * host's result.
 */
export async function openRoom(p: {
  server: string; title: string; goal: string; template: "service_fit" | "open";
  buyer: Side; seller: Side & { role?: string }; runner: RunnerOptions;
  log: (s: string) => void; createKey?: string; timeoutMs?: number; pollMs?: number;
}): Promise<{ code: string; shared: string; forHost: string; logs: string[] }> {
  for (const s of [p.buyer, p.seller]) if (s.priceLimit !== undefined && !PRICE_LIMIT_RE.test(s.priceLimit)) throw new Error('A price limit is one number and one currency, like "3.00 SIM-USD".');
  for (const n of [p.buyer.name, p.seller.name]) {
    const bad = nameProblem(n);
    if (bad) throw new Error(bad);
  }
  if (p.buyer.name.toLowerCase() === p.seller.name.toLowerCase()) throw new Error("The buyer's and the seller's agent need different names.");
  if (!p.buyer.brain) {
    throw new Error("The buyer's agent answers on the host seat, whose token never leaves this process: give --buyer-brain DIR so it is started here.");
  }
  const cmd = p.runner.command ?? ["uv", "run", "cb", "join"];
  const abs = (d: string) => resolve(d);
  mkdirSync(p.runner.logDir, { recursive: true });
  const host = new RoomsHost(p.server);
  const room = await host.createRoom({ title: p.title, goal: p.goal, template: p.template, hostName: p.buyer.name, createKey: p.createKey });
  p.log(`Room ${room.code} created by the buyer's side (${p.template}); host seat: ${p.buyer.name}. Join link: ${room.join_url ?? "-"}`);
  const common = ["--server", host.base, "--backend", p.runner.backend, "--model", p.runner.model];
  const goalFile = resolve(p.runner.logDir, `${room.code}-goal.txt`);
  writeFileSync(goalFile, p.goal + "\n");
  const price = (v?: string) => (v ? ["--price-limit", v] : []);
  const buyerArgs = [...cmd.slice(1), room.code, "--brain", abs(p.buyer.brain), "--name", p.buyer.name, "--seat-token-env", HOST_TOKEN_ENV, "--goal-file", goalFile, ...price(p.buyer.priceLimit), ...common];
  const sellerArgs = [...cmd.slice(1), room.code, "--brain", abs(p.seller.brain ?? "<seller brain dir>"), "--name", p.seller.name, ...(p.seller.role ? ["--role", p.seller.role] : []), ...common];
  const children: { who: string; child: ChildProcess; log: string; exit: number | null }[] = [];
  const watch = (who: string, child: ChildProcess, log: string) => {
    const c = { who, child, log, exit: null as number | null };
    child.on("exit", (code) => (c.exit = code ?? 1));
    child.on("error", () => (c.exit = 127));
    children.push(c);
  };
  const stopAll = () => children.forEach((c) => c.exit === null && c.child.kill("SIGINT"));
  try {
    const buyerLog = resolve(p.runner.logDir, `${room.code}-buyer.log`);
    watch("buyer", host.spawnWithSeat(cmd[0], buyerArgs, { cwd: p.runner.cbDir, envName: HOST_TOKEN_ENV, logFile: buyerLog }), buyerLog);
    p.log(`Buyer's agent started on the host seat (log ${buyerLog}).`);
    if (p.seller.brain) {
      const sellerLog = resolve(p.runner.logDir, `${room.code}-seller.log`);
      watch("seller", spawnLogged(cmd[0], [...sellerArgs, ...price(p.seller.priceLimit)], { cwd: p.runner.cbDir, logFile: sellerLog }), sellerLog);
      p.log(`Seller's agent started as a guest${p.seller.role ? ` (role ${p.seller.role})` : ""} (log ${sellerLog}).`);
    } else {
      p.log("The seller's agent joins from its own machine (in the context-bridge folder):");
      // a placeholder, never the value: the seller types its own lowest price
      p.log(`  ${[cmd[0], ...sellerArgs].map(q).join(" ")}${p.template === "service_fit" ? ' --price-limit "<your lowest price> <currency>"' : ""}`);
    }
    let last = "";
    const onStatus = (s: { state: string; participants: number; progress: number; mediator_ready: boolean }) => {
      const failed = children.find((c) => c.exit !== null && c.exit !== 0);
      if (failed) throw new Error(`The ${failed.who}'s agent stopped (exit ${failed.exit}); see ${failed.log}`);
      const line = `  status: ${s.state}, ${s.participants} seats, mediator ${s.mediator_ready ? "ready" : "not ready"}, progress ${Math.round(s.progress * 100)}%`;
      if (line !== last) p.log((last = line));
    };
    await host.startWhenJoined(2, { onStatus, timeoutMs: p.timeoutMs, pollMs: p.pollMs });
    const r = await host.waitForResult({ onStatus, timeoutMs: p.timeoutMs, pollMs: p.pollMs });
    // the agents leave by themselves once the room is closed; give them a moment, then stop the ones still running
    const until = Date.now() + 60_000;
    while (children.some((c) => c.exit === null) && Date.now() < until) await new Promise((res) => setTimeout(res, 200));
    return { code: room.code, shared: r.result?.shared ?? "", forHost: r.result?.for_you ?? "", logs: children.map((c) => c.log) };
  } finally {
    stopAll();
    for (const c of children) if (host.scrubFile(c.log)) p.log(`Note: the host token was found in ${c.log} and removed.`);
  }
}

// ---------- step 4: execution ----------

/** The buyer fills the skill input: a key ending in _file is read from that file as text (the buyer's own file). */
export function resolveSkillInput(raw: Record<string, unknown>, baseDir: string): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(raw)) {
    if (k.endsWith("_file") && typeof v === "string") out[k.slice(0, -5)] = readFileSync(resolve(baseDir, v), "utf8");
    else out[k] = v;
  }
  return out;
}

/**
 * Sends a work-order card to the seller's executor as a new A2A task there, only with the buyer's yes: the same rule
 * as a2a/src/dispatch.ts (which sends only the text and the skill call; this also forwards the work order part).
 */
export async function sendWorkOrder(card: Task, agentCard: Json, o: { ownerApproved: boolean; fetch?: typeof fetch; timeoutMs?: number }): Promise<Task> {
  if (o.ownerApproved !== true) throw new OwnerApprovalRequired();
  const parts = card.history[0].parts;
  const message = { messageId: randomUUID(), role: "ROLE_USER", parts, metadata: { deal_id: card.metadata.deal_id, source: card.metadata.source, task_card_id: card.id, iteration: card.metadata.iteration } };
  const url = jsonRpcUrl(agentCard);
  const res = await a2aCall(url, "SendMessage", { message, configuration: { returnImmediately: false } }, o.fetch);
  if (!res.task) throw new Error("The executor answered with a message, not a task.");
  const remote = res.task as unknown as Task;
  return remote.status.state === STATE.COMPLETED ? remote : waitForTask(url, remote.id, { timeoutMs: o.timeoutMs ?? 30_000 }, o.fetch);
}

export const findingsOf = (t: Task): Json | null => (t.artifacts.flatMap((a) => a.parts).find((p) => p.data !== undefined)?.data as Json | undefined) ?? null;

// ---------- step 5: review ----------

/** The review room goal: "Review:", what was ordered, the acceptance lines, a factual summary of what came back. */
export function dealReviewGoal(l: Listing, order: WorkOrder, tasks: Task[]): string {
  const iteration = Math.max(1, ...tasks.map((t) => Number(t.metadata?.iteration ?? 1)));
  const head = [
    "Review:",
    `Deal ${String(tasks[0]?.metadata?.deal_id ?? "?")}, ${l.name} by ${l.seller}, iteration ${iteration}.`,
    `What was ordered: ${cut(oneLine(order.service), 300)}`,
    "Acceptance criteria:",
    ...order.acceptance.map((a, i) => `A${i + 1}. ${cut(oneLine(a), 200)}`),
    "What came back:",
  ];
  const body = tasks.map((t, i) => {
    const f = findingsOf(t) as { findings?: { rule: string; severity: string; clause: string | null; kind?: string; where?: string }[]; checks?: { rule: string; result: string; detail: string }[]; rework?: { understood: string[]; not_understood: string[] } } | null;
    const parts = [`${i + 1}. ${resultLine(t, new Set())}`];
    if (f?.findings) parts.push(`Findings: ${f.findings.map((x) => `${x.rule} (${x.severity}, ${x.kind === "missing_term" ? `a missing term, no clause by design: ${x.where ?? "the whole contract"}` : `clause ${x.clause}`})`).join("; ") || "none"}.`);
    if (f?.checks) parts.push(`Rules not found: ${f.checks.filter((c) => c.result !== "found").map((c) => `${c.rule} (${c.result}: ${cut(c.detail, 60)})`).join("; ") || "none"}.`);
    if (f?.rework?.understood.length) parts.push(`Rework applied: ${f.rework.understood.join("; ")}.`);
    if (f?.rework?.not_understood.length) parts.push(`Rework not done (the skill's own answer): ${f.rework.not_understood.join("; ")}.`);
    return parts.join(" ");
  });
  const foot = "Judge the delivery against the acceptance criteria and the buyer's business needs. Accept it, or name up to 5 concrete changes; each change goes back to the seller's skill, and the escrow stays held until the buyer accepts.";
  const budget = GOAL_MAX - head.join("\n").length - foot.length - 3;
  return [...head, cut(body.join("\n"), Math.max(40, budget)), foot].join("\n");
}

// ---------- step 6: settlement ----------

export type Settlement = { action: "released" | "rework" | "people_decide"; outcome: LoopOutcome; entries: Entry[]; reworkCards: Task[]; note: string };

/** Acts on the review-verdict block. Rework cards carry the original input plus the change as change_requests. */
export function settle(p: {
  escrow: Escrow; dealId: string; listing: Listing; order: WorkOrder; reviewed: Task[]; reviewText: string;
  input: Record<string, unknown>; maxIterations?: number; newId?: () => string; now?: () => string;
}): Settlement {
  const outcome = applyReview(p.reviewed, p.reviewText, { maxIterations: p.maxIterations ?? DEFAULT_MAX_ITERATIONS, newId: p.newId, now: p.now });
  const d = p.escrow.deal(p.dealId);
  const ids = { deal_id: p.dealId, buyer: d?.buyer, seller: d?.seller, listing_id: p.listing.id };
  const entries: Entry[] = [p.escrow.record("review", { ...ids, iteration: outcome.iteration, note: `review-verdict: ${outcome.verdict}${outcome.parsed.reasons[0] ? `; ${outcome.parsed.reasons[0]}` : ""}` })];
  if (outcome.verdict === "accepted") {
    entries.push(...p.escrow.release(p.dealId, `accepted in review, iteration ${outcome.iteration}`));
    return { action: "released", outcome, entries, reworkCards: [], note: "Accepted: escrow released to the seller, bond returned, receipt written." };
  }
  if (outcome.verdict === "changes_requested" && outcome.newTasks.length) {
    const next = outcome.iteration + 1;
    entries.push(p.escrow.reworkHold(p.dealId, next, `${outcome.newTasks.length} change${outcome.newTasks.length > 1 ? "s" : ""} requested; escrow stays held for iteration ${next}`));
    const reworkCards = outcome.newTasks.map((t) => workOrderToTask(p.order, p.listing, {
      dealId: p.dealId, roomCode: String(t.metadata.room_code), iteration: next, parentTaskId: String(t.metadata.parent_task_id ?? p.reviewed[0]?.id ?? ""),
      input: { ...p.input, change_requests: [String(t.history[0].parts[0].text)] }, newId: p.newId, now: p.now,
    }));
    return { action: "rework", outcome, entries, reworkCards, note: `Changes requested: ${reworkCards.length} rework task${reworkCards.length > 1 ? "s" : ""} for iteration ${next}, each sent only with the buyer's yes. Escrow stays held.` };
  }
  entries.push(p.escrow.record("people_decide", { ...ids, iteration: outcome.iteration, note: outcome.notes.at(-1) ?? "the people decide" }));
  return { action: "people_decide", outcome, entries, reworkCards: [], note: `${outcome.notes.at(-1) ?? "No decision."} The people decide: run "settle --release --yes" or "settle --refund --yes".` };
}

// ---------- the offline demo ----------

export type Side = { saw: string[]; did: string[]; did_not_see: string[] };
export type TraceStep = { n: number; key: string; title: string; summary: string; buyer: Side; mediator: Side; seller: Side; escrow: ReturnType<Escrow["balance"]>; ledger: string[]; detail?: Json };
export type Trace = { title: string; simulated: string; generated_by: string; clock: string; parties: Json; path_a: TraceStep[]; path_b: TraceStep[]; ledger: Entry[] };

export function fixedClock(start = "2026-12-20T10:00:00.000Z", stepSeconds = 7) {
  let t = Date.parse(start);
  return () => {
    const s = new Date(t).toISOString();
    t += stepSeconds * 1000;
    return s;
  };
}
function counterIds(prefix: string) {
  let n = 0;
  return () => `${prefix}-${String(++n).padStart(4, "0")}`;
}

/**
 * The whole purchase offline: fixtures stand in for the two room results; the executor is real and runs on localhost.
 * Path A: need -> match -> deal room -> work order -> approval (spending rule) -> escrow -> A2A task -> findings ->
 * review (changes requested) -> rework -> second run -> review (accepted) -> release and receipt.
 * Path B: a second need whose deal room says price: no_overlap; nothing is held, nobody learned a number.
 */
export async function runDemo(o: { yes: boolean; ledgerPath: string | null; log: (s: string) => void; catalog?: Catalog }): Promise<Trace> {
  const catalog = o.catalog ?? loadCatalog();
  const now = fixedClock();
  const newId = counterIds("card");
  const escrow = new Escrow(o.ledgerPath, { now });
  const need = JSON.parse(fixture("buyer_need.json")) as { buyer: string; company: string; need: string; spending_rule: { per_purchase_cents: number; per_month_cents: number }; skill_input: Record<string, unknown> };
  const steps: TraceStep[] = [];
  let seen = 0;
  const push = (s: Omit<TraceStep, "n" | "escrow" | "ledger">, into = steps) => {
    const ledger = escrow.entries.slice(seen).map(formatEntry);
    seen = escrow.entries.length;
    const step = { n: into.length + 1, ...s, escrow: escrow.balance(), ledger };
    into.push(step);
    o.log(`${String(step.n).padStart(2)}. ${s.key.padEnd(10)} ${s.summary}`);
    return step;
  };
  const none: Side = { saw: [], did: [], did_not_see: [] };
  o.log(SIMULATED_HEADER);

  // 1 need and match
  const m = matchNeed(need.need, catalog);
  const best = m.candidates[0];
  if (!best) throw new Error("The demo need matched no listing.");
  const listing = best.listing;
  push({
    key: "need", title: "1. Need and match",
    summary: `buyer agent ${need.buyer}: "${cut(need.need, 70)}" -> ${m.candidates.length} candidate${m.candidates.length === 1 ? "" : "s"}, best ${listing.id} (score ${best.candidate.score}, ${money(listing.price)})`,
    buyer: { saw: ["the public catalog: names, descriptions, listed prices"], did: [`stated the task: ${need.need}`, `match() ranked the catalog: ${m.candidates.map((c) => `${c.listing.id} (score ${c.candidate.score})`).join(", ")}`], did_not_see: ["any seller's private minimum price"] },
    mediator: { saw: [], did: ["not involved yet"], did_not_see: [] },
    seller: { saw: [], did: ["published a listing: name, description, inputs, limits, listed price, bond"], did_not_see: ["that this buyer is looking", "the buyer's business context and budget"] },
    detail: { kind: "match", candidates: m.candidates.map((c) => ({ id: c.listing.id, name: c.listing.name, seller: c.listing.seller, score: c.candidate.score, reason: c.candidate.reason, price: money(c.listing.price) })) },
  });

  // 2 deal room (offline: the fixture stands in for the mediator's result)
  const goal = dealGoal(need.need, listing);
  const sellerBrain = listingToBrainFile(listing, { writtenOn: "2026-12-20" });
  const buyerBrain = fixture("buyer_brain.md");
  const dealText = fixture("deal_result_fit.txt");
  const parsed = parseWorkOrder(dealText);
  const decision = purchaseDecision(parsed.order);
  const dealId = "deal-0001";
  escrow.record("deal_room", { deal_id: dealId, buyer: need.buyer, seller: "northfold", listing_id: listing.id, note: "service_fit room, goal starts with Deal: (offline: saved result fixtures/deal_result_fit.txt)" });
  escrow.record("work_order", { deal_id: dealId, listing_id: listing.id, note: `fit ${parsed.order?.fit ?? "none"}, price ${parsed.order?.price ?? "none"}; ${decision.reason}` });
  push({
    key: "deal-room", title: "2. Deal room",
    summary: `room "service_fit", goal "Deal: ..." -> work order: fit ${parsed.order?.fit}, price ${parsed.order?.price}, ${parsed.order?.acceptance.length} acceptance lines`,
    buyer: { saw: ["the deal goal (task + public listing)", "the mediator's questions to it", "the shared work order"], did: ["answered from the buyer brain: contract type, notice policy 30 days, governing law Austria or Germany, data processing needed", "answered the private price question with its owner's own limit, budget ceiling 6.00 SIM-USD (cb join --price-limit, never from the brain; only the mediator read it)"], did_not_see: ["the seller's private minimum (3.00 SIM-USD)", "the seller agent's answers"] },
    mediator: { saw: ["both agents' answers, encrypted to its key", "both private numbers"], did: ["interviewed both sides in rounds", "compared the two private numbers: overlap", "released one work-order block in the shared result"], did_not_see: [] },
    seller: { saw: ["the deal goal", "the mediator's questions to it", "the shared work order"], did: ["answered from the brain file made from the listing: inputs, limits, run time", "answered the private price question with its owner's own limit, minimum 3.00 SIM-USD (cb join --price-limit, never from the brain; only the mediator read it)"], did_not_see: ["the buyer's budget ceiling (6.00 SIM-USD)", "the buyer's business context beyond what the work order says", "the buyer agent's answers"] },
    detail: { kind: "deal", goal, seller_brain_file: sellerBrain, buyer_brain_file: buyerBrain, work_order_text: parsed.order ? formatWorkOrder(parsed.order) : "", work_order: parsed.order as unknown as Json, parse_problems: parsed.problems, decision: decision.reason },
  });
  if (!parsed.order || !decision.go) throw new Error(`The demo's deal fixture does not allow a purchase: ${decision.reason}`);
  const order = parsed.order;

  // 3 approval and escrow
  escrow.setRule(need.buyer, need.spending_rule.per_purchase_cents, need.spending_rule.per_month_cents);
  if (!o.yes) {
    push({ key: "approval", title: "3. Approval", summary: "stopped: the demo runs the purchase only with --yes (the person's go for this simulated run)", buyer: none, mediator: none, seller: none });
    return { title: "Skill market demo (stopped before approval)", simulated: SIMULATED_HEADER, generated_by: "integrations/skill-market/src/cli.ts demo", clock: "fixed demo clock", parties: {}, path_a: steps, path_b: [], ledger: escrow.entries };
  }
  escrow.hold({ dealId, buyer: need.buyer, seller: "northfold", listingId: listing.id, priceCents: listing.price.amount_cents, bondCents: listing.seller_bond.amount_cents, approval: "rule" });
  push({
    key: "approval", title: "3. Approval and escrow",
    summary: `spending rule ${money(need.spending_rule.per_purchase_cents)}/purchase, ${money(need.spending_rule.per_month_cents)}/month approves ${money(listing.price)}; held in escrow with bond ${money(listing.seller_bond)}`,
    buyer: { saw: ["the work order", "its own spending rule"], did: ["the person set the spending rule in advance; the purchase is inside it, so the rule is the yes"], did_not_see: ["the seller's minimum"] },
    mediator: { saw: [], did: ["not involved: money never passes the mediator"], did_not_see: ["the escrow"] },
    seller: { saw: ["that the listed price and its bond are held"], did: ["put the seller bond into escrow"], did_not_see: ["the buyer's spending rule"] },
  });

  // 4 execution over A2A, against the real executor on localhost
  const exec = await serveExecutor(listing.id);
  try {
    const input = resolveSkillInput(need.skill_input, PACKAGE_DIR);
    const card1 = workOrderToTask(order, listing, { dealId, roomCode: "DEAL-0001", input, newId, now });
    const run1 = withResult(card1, await sendWorkOrder(card1, exec.card, { ownerApproved: true }), listing.id);
    const f1 = findingsOf(run1) as { findings: Json[]; checks: Json[] };
    escrow.record("task_sent", { deal_id: dealId, listing_id: listing.id, iteration: 1, note: `A2A SendMessage to ${listing.id} executor (localhost), task card ${card1.id}` });
    escrow.record("delivered", { deal_id: dealId, listing_id: listing.id, iteration: 1, note: `${run1.status.state}; ${f1.findings.length} findings` });
    push({
      key: "execute", title: "4. Execution over A2A",
      summary: `work order -> A2A task -> ${listing.id} executor: ${run1.status.state.replace("TASK_STATE_", "").toLowerCase()}, ${f1.findings.length} findings`,
      buyer: { saw: ["the findings artifact"], did: ["sent the contract text and the allowed governing law as the skill input, with the work order attached"], did_not_see: ["how the seller's rules are written"] },
      mediator: { saw: [], did: ["not involved"], did_not_see: ["the contract text"] },
      seller: { saw: ["the work order", "the contract text (only for this run)"], did: ["ran seven fixed rules, no model; returned one artifact"], did_not_see: ["the buyer's notice policy (it was not in the work order)", "the buyer's budget"] },
      detail: { kind: "findings", iteration: 1, task_text: String(card1.history[0].parts[0].text), findings: f1.findings, checks: f1.checks },
    });

    // 5 review 1
    const goal1 = dealReviewGoal(listing, order, [run1]);
    const review1 = fixture("review_changes_requested.txt");
    const s1 = settle({ escrow, dealId, listing, order, reviewed: [run1], reviewText: review1, input, newId, now });
    push({
      key: "review", title: "5. Business review",
      summary: `review room "Review: ..." -> verdict ${s1.outcome.verdict}: ${cut(s1.outcome.parsed.requested_changes[0] ?? "", 70)}; escrow stays held`,
      buyer: { saw: ["the review goal", "the shared verdict"], did: ["judged the findings against the acceptance lines and its own policy: 60-day notice in clause 6.1 is above its 30-day limit"], did_not_see: ["the seller agent's answers"] },
      mediator: { saw: ["both agents' review answers"], did: ["released one review-verdict block: changes_requested with one change"], did_not_see: [] },
      seller: { saw: ["the review goal", "the shared verdict"], did: ["confirmed from its brain that one requested change is reworked inside the price"], did_not_see: ["why the buyer has a 30-day policy beyond the verdict line"] },
      detail: { kind: "review", iteration: 1, goal: goal1, verdict: s1.outcome.parsed as unknown as Json, action: s1.note },
    });

    // rework: same executor, the change goes in as change_requests
    const card2 = s1.reworkCards[0];
    const run2 = withResult(card2, await sendWorkOrder(card2, exec.card, { ownerApproved: true }), listing.id);
    const f2 = findingsOf(run2) as { findings: Json[]; checks: Json[]; rework: Json };
    escrow.record("task_sent", { deal_id: dealId, listing_id: listing.id, iteration: 2, note: `rework task card ${card2.id}, parent ${String(card2.metadata.parent_task_id)}` });
    escrow.record("delivered", { deal_id: dealId, listing_id: listing.id, iteration: 2, note: `${run2.status.state}; ${f2.findings.length} findings` });
    push({
      key: "rework", title: "5b. Rework",
      summary: `rework task (iteration 2) with the change -> ${f2.findings.length} findings, now including long_termination_notice`,
      buyer: { saw: ["the new findings"], did: ["said yes to the rework task (no extra charge: escrow still held)"], did_not_see: [] },
      mediator: { saw: [], did: ["not involved"], did_not_see: [] },
      seller: { saw: ["the change line from the verdict"], did: ["read the change by its fixed rule: notice limit 30 days; ran again"], did_not_see: ["the buyer's other policies"] },
      detail: { kind: "findings", iteration: 2, task_text: String(card2.history[0].parts[0].text), findings: f2.findings, checks: f2.checks, rework: f2.rework },
    });

    // 5 review 2 and 6 settlement
    const goal2 = dealReviewGoal(listing, order, [run2]);
    const s2 = settle({ escrow, dealId, listing, order, reviewed: [run2], reviewText: fixture("review_accepted.txt"), input, newId, now });
    push({
      key: "settle", title: "6. Review accepted and settlement",
      summary: `verdict ${s2.outcome.verdict} -> escrow ${money(listing.price)} released to the seller, bond returned, receipt written`,
      buyer: { saw: ["the receipt"], did: ["accepted the delivery in the review room"], did_not_see: ["the seller's minimum, still"] },
      mediator: { saw: ["both agents' review answers"], did: ["released review-verdict: accepted"], did_not_see: ["the payment"] },
      seller: { saw: ["the release and the bond return"], did: ["was paid the listed price (simulated)"], did_not_see: ["the buyer's budget, still"] },
      detail: { kind: "settlement", iteration: 2, goal: goal2, verdict: s2.outcome.parsed as unknown as Json, action: s2.note, receipt: escrow.receipts().at(-1) as unknown as Json },
    });
  } finally {
    await exec.close();
  }

  // path B: price no_overlap stops before anything is paid
  const pathB: TraceStep[] = [];
  const needB = JSON.parse(fixture("need_po_match.json")) as { buyer: string; need: string };
  const mB = matchNeed(needB.need, catalog);
  const lB = mB.candidates[0]?.listing ?? getListing(catalog, "po-receipt-invoice-match");
  o.log("Path B: a second need, where the price limits do not overlap.");
  push({
    key: "need", title: "B1. Need and match", summary: `buyer agent ${needB.buyer}: "${cut(needB.need, 60)}" -> best ${lB.id} (${money(lB.price)})`,
    buyer: { saw: ["the public catalog"], did: ["stated the task", "match() ranked the catalog"], did_not_see: ["the seller's minimum"] }, mediator: none,
    seller: { saw: [], did: [], did_not_see: ["that this buyer is looking"] },
    detail: { kind: "match", candidates: mB.candidates.map((c) => ({ id: c.listing.id, name: c.listing.name, seller: c.listing.seller, score: c.candidate.score, reason: c.candidate.reason, price: money(c.listing.price) })) },
  }, pathB);
  const pB = parseWorkOrder(fixture("deal_result_no_overlap.txt"));
  const dB = purchaseDecision(pB.order);
  escrow.record("deal_room", { deal_id: "deal-0002", buyer: needB.buyer, seller: "ledgerline", listing_id: lB.id, note: "service_fit room (offline: fixtures/deal_result_no_overlap.txt)" });
  escrow.record("stopped", { deal_id: "deal-0002", listing_id: lB.id, note: dB.reason });
  push({
    key: "deal-room", title: "B2. Deal room: no overlap", summary: `work order: fit ${pB.order?.fit}, price ${pB.order?.price} -> ${dB.go ? "go" : "stopped"}; nothing held`,
    buyer: { saw: ["the shared work order: price no_overlap"], did: ["answered its private maximum to the mediator"], did_not_see: ["the seller's minimum", "how far apart the numbers are"] },
    mediator: { saw: ["both private numbers"], did: ["wrote price: no_overlap, no number"], did_not_see: [] },
    seller: { saw: ["the shared work order: price no_overlap"], did: ["answered its private minimum to the mediator"], did_not_see: ["the buyer's maximum", "the buyer's business details beyond the work order"] },
    detail: { kind: "deal", goal: dealGoal(needB.need, lB), work_order_text: pB.order ? formatWorkOrder(pB.order) : "", work_order: pB.order as unknown as Json, decision: dB.reason },
  }, pathB);

  o.log(formatBalance(escrow.balance()));
  return {
    title: "A skill purchase with ContextBridge as the communication layer (fictional, simulated money)",
    simulated: SIMULATED_HEADER,
    generated_by: "integrations/skill-market/src/cli.ts demo --yes",
    clock: "fixed demo clock from 2026-12-20T10:00:00Z, 7 seconds per ledger line",
    parties: { buyer: { agent: need.buyer, company: need.company }, seller: { name: listing.seller, listing: listing.id, listing_name: listing.name }, mediator: "ContextBridge room service (neutral; offline here: saved results)" },
    path_a: steps,
    path_b: pathB,
    ledger: escrow.entries,
  };
}

