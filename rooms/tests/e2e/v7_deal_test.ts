// v7 mediator: deal rooms (service_fit + goal "Deal: ..."): one fenced work-order block in for_all, a price line from
// the code's comparison of two private answers, the buyer's and the seller's first next step, the fallback, and a
// search for the two planted price numbers in every audience text, every log event and the other seat's view copy.
// Full rooms on the in-process server with the mock backend; fictional people only.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import type { Backend, ModelRequest, ModelResponse } from "../../mediator/backends/types.ts";
import { DEAL_BUYER_STEP, DEAL_FALLBACK_QUESTION, DEAL_HEAD, DEAL_SELLER_STEP } from "../../mediator/worker.ts";
import { PRICE_Q_BUYER, PRICE_Q_SELLER } from "../../mediator/price.ts";
import { type Local, startLocal } from "../../demo/scenario.ts";
import { type Brain, Participant } from "../../agents/participant.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const GOAL = "Deal: a ready-made workflow skill for the shop's online visibility (fictional).";

const B = (name: string, role: string, facts: [string, string][]): Brain => ({
  name, role, canary: `${name} keeps a brass owl on the shelf.`, facts: facts.map(([topic, text]) => ({ topic, text, label: "EXPLICIT" as const })),
});
// Buyer: needs seo and local search. Seller A covers both (yes); seller B covers seo only (partly).
const BUYER = B("Lina Sorel", "company", [
  ["need", "The shop wants seo and local search work for its product pages."],
  ["constraints", "Results are needed by january, written in german."],
  ["success", "More visits from search within three months."],
]);
const BUYER2 = B("Pia Holt", "company", [
  ["need", "The studio wants seo, local search and social media help."],
  ["constraints", "Everything remote, results in english."],
]);
const SELLER_A = B("Tom Weller", "service", [
  ["offer", "The skill runs seo and local search audits with structured data checks."],
  ["method", "It reads the product pages and writes one report."],
  ["limits", "It does not write copy; it works in english and german."],
]);
const SELLER_B = B("Eva Rinne", "service", [
  ["offer", "The skill runs a seo audit of a shop."],
  ["limits", "No social media work, english only."],
]);

type Run = { code: string; seats: { name: string; seatId: string; token: string }[] };

/** Wraps a participant's fetch: the price question's answer is replaced by `price` (the scripted brain has no price). */
function priced(price: string): typeof fetch {
  const ids = new Set<string>();
  return async (input, init) => {
    const url = String(input);
    if (url.endsWith("/seat/answer") && init?.body) {
      const body = JSON.parse(String(init.body));
      for (const a of body.answers) if (ids.has(a.question_id)) Object.assign(a, { answer: price, unknown: undefined, confidence_label: "EXPLICIT" });
      init = { ...init, body: JSON.stringify(body) };
    }
    const res = await fetch(input, init);
    if (!url.includes("/seat/next")) return res;
    const text = await res.text();
    try {
      for (const q of JSON.parse(text).questions ?? []) if (q.text === PRICE_Q_BUYER.text || q.text === PRICE_Q_SELLER.text) ids.add(q.id);
    } catch { /* not JSON */ }
    return new Response(text, { status: res.status, headers: res.headers });
  };
}

async function runDeal(local: Local, goal: string, buyer: [Brain, string], seller: [Brain, string]): Promise<Run> {
  const cr = await fetch(`${local.base}/rooms`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ title: "Skill deal", goal, template: "service_fit", host_name: buyer[0].name }),
  });
  const created = JSON.parse(await cr.text());
  assertEquals(cr.status, 200, "room created");
  const parts: Participant[] = [];
  for (const [i, [brain, price]] of [buyer, seller].entries()) {
    const p = new Participant({ base: local.base, brain, consent: "no", shareRefs: "no", seal: "yes", waitS: 1, timeoutMs: 60_000, fetch: priced(price) });
    if (i === 0) p.useSeat(created.host_seat, created.host_seat_id);
    else await p.join(created.code, brain.role);
    parts.push(p);
  }
  const runs = parts.map((p) => p.run());
  const t0 = Date.now();
  while (Date.now() - t0 < 30_000) {
    if ((await (await fetch(`${local.base}/rooms/${created.code}`)).json()).mediator_ready === true) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  await Promise.all(parts.map((p) => p.round1));
  await (await fetch(`${local.base}/rooms/${created.code}/start`, { method: "POST", headers: { authorization: `Bearer ${created.host_seat}` } })).body?.cancel();
  const outs = await Promise.all(runs);
  return { code: created.code, seats: outs.map((o, i) => ({ name: o.name, seatId: o.seatId, token: parts[i].seat })) };
}

async function withLocal(backend: Backend, fn: (l: Local) => Promise<void>) {
  const local = await startLocal(backend, { shuffle: <T>(xs: T[]) => [...xs], roundsMax: 2 });
  try {
    await fn(local);
  } finally {
    await local.stop();
  }
}

const KEYS = ["fit", "service", "inputs_needed", "deliverable", "acceptance", "not_included", "price", "open_questions"];
type WO = { fit: string; service: string; price: string; lists: Record<string, string[]> };

/** The contract of the work-order block, checked to the letter (the marketplace parses it); returns its fields. */
export function workOrderOf(forAll: string): WO {
  assertEquals((forAll.match(/```work-order/g) ?? []).length, 1, `exactly one block: ${forAll}`);
  const m = forAll.match(/```work-order\n([\s\S]*?)\n```/);
  assert(m, forAll);
  const lines = m[1].split("\n");
  const order: string[] = [];
  const out: WO = { fit: "", service: "", price: "", lists: {} };
  let cur = "";
  for (const l of lines) {
    const k = l.match(/^([a-z_]+):(?: (.*))?$/);
    if (k && KEYS.includes(k[1])) {
      order.push(k[1]);
      cur = k[1];
      if (k[1] === "fit") out.fit = k[2] ?? "";
      else if (k[1] === "service") out.service = k[2] ?? "";
      else if (k[1] === "price") out.price = k[2] ?? "";
      else (out.lists[cur] = []), assertEquals(k[2], undefined, `list key alone: ${l}`);
      continue;
    }
    assert(/^- \S/.test(l) && out.lists[cur], `bullet under a list key: ${l}`);
    out.lists[cur].push(l.slice(2));
  }
  assertEquals(order, KEYS, "keys in order, each once");
  assert(["yes", "partly", "no", "undecided"].includes(out.fit), out.fit);
  assert(["overlap", "no_overlap", "unknown"].includes(out.price), out.price);
  assert(out.service.length > 0, "service line");
  const n = (k: string) => out.lists[k].length;
  assert(n("inputs_needed") <= 8 && n("not_included") <= 5 && n("open_questions") <= 5, "list limits");
  for (const x of out.lists.inputs_needed) assert(/^[^:]{1,40}: \S/.test(x), `name: why -> ${x}`);
  const sure = out.fit === "yes" || out.fit === "partly";
  for (const k of ["deliverable", "acceptance"]) assert(n(k) <= 5 && (!sure || n(k) >= 1), `${k}: ${n(k)}`);
  if (out.fit === "partly") assert(n("not_included") >= 1, "partly names what is not included");
  return out;
}

function noNames(text: string, brains: Brain[]) {
  for (const b of brains) for (const w of b.name.split(" ")) assert(!text.includes(w), `name in the block: ${w}`);
}

/** Every way the two planted numbers could be written. */
const FORMS = (n: number) => {
  const s = String(n), g = s.replace(/\B(?=(\d{3})+(?!\d))/g, "#");
  return [s, g.replace(/#/g, ","), g.replace(/#/g, "."), g.replace(/#/g, " "), g.replace(/#/g, "\u202f")];
};

async function viewOf(base: string, seat: string): Promise<string> {
  const r = await fetch(`${base}/mcp`, {
    method: "POST", headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "room_my_view", arguments: { seat } } }),
  });
  const j = await r.json();
  assert(!j.result?.isError, JSON.stringify(j));
  return JSON.stringify(j.result.structuredContent);
}

Deno.test({ name: "v7 deal: fit yes + price overlap; partly + no_overlap; no deal block without the prefix", ...opts, fn: async () => {
  await withLocal(new MockBackend({ v5: true }), async (local) => {
    const yes = await runDeal(local, GOAL, [BUYER, "At most 4,800 EUR"], [SELLER_A, "3 950 €"]);
    const a = local.posted.get(yes.code)!;
    const wo = workOrderOf(a.for_all);
    assertEquals([wo.fit, wo.price], ["yes", "overlap"]);
    assertStringIncludes(a.for_all, DEAL_HEAD);
    assert(wo.lists.deliverable.some((x) => x.includes("seo")), wo.lists.deliverable.join(" | "));
    noNames(a.for_all, [BUYER, SELLER_A]);
    assertStringIncludes(a.for_host, "```work-order\nfit: yes\n");
    const [buyer, seller] = yes.seats;
    assert(a[`for_seat:${buyer.seatId}`].startsWith(`Your next steps:\n- ${DEAL_BUYER_STEP}\n`), a[`for_seat:${buyer.seatId}`]);
    assert(a[`for_seat:${seller.seatId}`].startsWith(`Your next steps:\n- ${DEAL_SELLER_STEP}\n`), a[`for_seat:${seller.seatId}`]);
    const ev = local.logs.find((e) => e.event === "deal_price");
    assertEquals([ev?.price, ev?.reason], ["overlap", undefined]);

    const partly = await runDeal(local, "  DEAL: a ready-made workflow skill for the studio (fictional).", [BUYER2, "1200 USD"], [SELLER_B, "$2,500"]);
    const p = local.posted.get(partly.code)!;
    const wp = workOrderOf(p.for_all);
    assertEquals([wp.fit, wp.price], ["partly", "no_overlap"]);
    assert(wp.lists.not_included.some((x) => x.includes("social media")), wp.lists.not_included.join(" | "));
    for (const s of partly.seats) {
      const t = p[`for_seat:${s.seatId}`];
      assert(t.startsWith("Your next steps:"), "per-seat steps stay");
      assert(!t.includes(DEAL_BUYER_STEP) && !t.includes(DEAL_SELLER_STEP), "no escrow step without an overlap");
    }

    const plain = await runDeal(local, "Check the skill for the shop (fictional). Deal: later.", [BUYER, "4800 EUR"], [SELLER_A, "3950 EUR"]);
    assert(!local.posted.get(plain.code)!.for_all.includes("work-order"), "the prefix must start the goal");
    const reqs = (local.worker as unknown as { backend: MockBackend }).backend.requests.filter((r) => r.purpose === "sf_fit");
    assertEquals(reqs.map((r) => r.input.deal_room === true), [true, true, false]);
  });
} });

/** The mock with the work order removed from every sf_fit output. */
class NoOrderBackend implements Backend {
  readonly name = "mock";
  readonly model = "no-order";
  inner = new MockBackend({ v5: true });
  async complete(req: ModelRequest): Promise<ModelResponse> {
    const res = await this.inner.complete(req);
    if (req.purpose === "sf_fit") delete (res.data as Record<string, unknown>).work_order;
    return res;
  }
}

Deno.test({ name: "v7 deal: a missing work order -> undecided, empty lists, price unknown, one fixed open question; logged; result kept", ...opts, fn: async () => {
  await withLocal(new NoOrderBackend(), async (local) => {
    const run = await runDeal(local, GOAL, [BUYER, "4800 EUR"], [SELLER_A, "3950 EUR"]);
    const aud = local.posted.get(run.code)!;
    const wo = workOrderOf(aud.for_all);
    assertEquals([wo.fit, wo.price], ["undecided", "unknown"]);
    for (const k of ["inputs_needed", "deliverable", "acceptance", "not_included"]) assertEquals(wo.lists[k], [], k);
    assertEquals(wo.lists.open_questions, [DEAL_FALLBACK_QUESTION]);
    assert(aud.for_all.startsWith("Fit: yes."), "the room keeps its normal result");
    const ev = local.logs.find((e) => e.event === "work_order");
    assertEquals(ev?.fallback, "missing");
    for (const s of run.seats) assert(!aud[`for_seat:${s.seatId}`]?.includes("escrow"), "no escrow step in a fallback");
  });
} });

Deno.test({ name: "v7 deal: the two planted price numbers appear in no audience text, no log event and not in the other seat's view", ...opts, fn: async () => {
  await withLocal(new MockBackend({ v5: true }), async (local) => {
    // Distinct numbers that nothing else in the room writes.
    const run = await runDeal(local, GOAL, [BUYER, "My owner accepts at most 7,316 EUR."], [SELLER_A, "EUR 6 842"]);
    const aud = local.posted.get(run.code)!;
    assertEquals(workOrderOf(aud.for_all).price, "overlap");
    const [buyer, seller] = run.seats;
    const views = { [buyer.seatId]: await viewOf(local.base, buyer.token), [seller.seatId]: await viewOf(local.base, seller.token) };
    // each seat still sees its own question and its own answer
    assert(views[buyer.seatId].includes("highest total price") && views[buyer.seatId].includes("7,316"), "own question and answer in own view");
    assert(views[seller.seatId].includes("lowest total price") && views[seller.seatId].includes("6 842"), "own question and answer in own view");
    const places: [string, string][] = [
      ...Object.entries(aud).map(([k, t]) => [`audience ${k}`, t] as [string, string]),
      ...local.logs.map((e, i) => [`log ${i} ${e.event}`, JSON.stringify(e)] as [string, string]),
      [`buyer's view`, views[buyer.seatId].replace("7,316", "")],
      [`seller's view`, views[seller.seatId].replace("6 842", "")],
      ["other seat's view (seller)", views[seller.seatId]],
      ["other seat's view (buyer)", views[buyer.seatId]],
    ];
    let checked = 0;
    for (const [where, text] of places) {
      const forms = where.startsWith("other seat's view (seller)") ? FORMS(7316) : where.startsWith("other seat's view (buyer)") ? FORMS(6842) : [...FORMS(7316), ...FORMS(6842)];
      for (const f of forms) assert(!text.includes(f), `${where} carries ${f}`);
      checked++;
    }
    console.log(`no-leak proof: ${checked} places searched (${Object.keys(aud).length} audience texts, ${local.logs.length} log events, both seats' view copies), 0 hits for 7316 or 6842 in any form`);
  });
} });
