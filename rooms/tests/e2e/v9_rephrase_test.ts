// v9 rephrase pass: a model that copies answer wording into its deal-room output gets one rephrase call for the lines
// the copy guard holds back only because of a verbatim span. Paraphrased lines come back; lines copied again stay
// withheld with ONE counted sentence; a line with a hard-rule problem (money talk) is never asked; no call is left -> no
// pass. Full deal rooms on the in-process server with a scripted backend; fictional people only; zero model calls.
import { assert, assertEquals } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import type { Backend, ModelRequest, ModelResponse } from "../../mediator/backends/types.ts";
import { DEAL_WITHHELD, withheldNote } from "../../mediator/worker.ts";
import { PRICE_Q_BUYER, PRICE_Q_SELLER } from "../../mediator/price.ts";
import { canon } from "../../mediator/text.ts";
import { type Local, startLocal } from "../../demo/scenario.ts";
import { type Brain, Participant } from "../../agents/participant.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const GOAL = "Deal: a ready-made workflow skill for the shop's online visibility (fictional).";
const B = (name: string, role: string, facts: [string, string][]): Brain => ({
  name, role, canary: `${name} keeps a brass owl on the shelf.`, facts: facts.map(([topic, text]) => ({ topic, text, label: "EXPLICIT" as const })),
});
const BUYER = B("Lina Sorel", "company", [
  ["need", "The shop wants seo and local search work for its product pages."],
  ["constraints", "Results are needed by january, written in german."],
]);
const SELLER = B("Tom Weller", "service", [
  ["offer", "The skill runs seo and local search audits with structured data checks."],
  ["method", "It reads the product pages and writes one report."],
  ["limits", "It does not write copy; it works in english and german."],
]);

// What the copying model writes (each line repeats 20+ characters of an answer) and how it restates it when asked.
const COPY = {
  reason: "The skill runs seo and local search audits with structured data checks.",
  step: "It reads the product pages and writes one report first.",
  open: "Are results needed by january, written in german?",
  service: "Runs seo and local search audits for the shop.",
  input: "It reads the product pages and writes one report.",
};
const PARA: Record<string, string> = {
  [COPY.reason]: "The service audits search visibility and markup.",
  [COPY.step]: "Review the shop pages, then deliver one audit.",
  [COPY.open]: "Is the january deadline fixed?",
  [COPY.service]: "Audits search visibility for the shop.",
  [`pages: ${COPY.input}`]: "pages: the audit source.",
};
const MONEY = "It reads the product pages and writes one report at a fixed price.";

/** The mock, with copied lines in sf_fit and its work order; in the rephrase call it paraphrases or copies again. */
class Copier implements Backend {
  readonly name = "copier";
  readonly model = "copy-v9";
  private inner = new MockBackend({ v5: true });
  calls: string[] = [];
  asked: string[][] = [];
  constructor(private again: boolean) {}
  async complete(req: ModelRequest): Promise<ModelResponse> {
    this.calls.push(req.purpose);
    if (req.purpose === "rephrase") {
      const items = (req.input as { untrusted_items: { text: string; note: string }[] }).untrusted_items;
      this.asked.push(items.map((x) => x.text));
      return { ok: true, data: { rephrased: items.map((x) => (this.again ? x.text : PARA[x.text] ?? "")) }, seconds: 0, engine: this.name, model: this.model };
    }
    const r = await this.inner.complete(req);
    if (req.purpose !== "sf_fit") return r;
    const d = structuredClone(r.data) as Record<string, unknown> & { work_order: Record<string, unknown> };
    Object.assign(d, { reasons: [COPY.reason, ...(d.reasons as string[])].slice(0, 4), first_steps: [COPY.step], open_questions: [COPY.open] });
    Object.assign(d.work_order, {
      service: COPY.service, inputs_needed: [{ name: "pages", why: COPY.input }], deliverable: [...(d.work_order.deliverable as string[]), MONEY].slice(0, 5),
    });
    return { ...r, data: d };
  }
}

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

async function deal(backend: Copier, roomCallsMax?: number): Promise<{ local: Local; aud: Record<string, string> }> {
  const local = await startLocal(backend, { shuffle: <T>(xs: T[]) => [...xs], roundsMax: 2, ...(roomCallsMax ? { roomCallsMax } : {}) });
  try {
    const cr = await fetch(`${local.base}/rooms`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ title: "Skill deal", goal: GOAL, template: "service_fit", host_name: BUYER.name }),
    });
    const created = JSON.parse(await cr.text());
    const parts: Participant[] = [];
    for (const [i, [brain, price]] of ([[BUYER, "4800 EUR"], [SELLER, "3950 EUR"]] as [Brain, string][]).entries()) {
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
    await Promise.all(runs);
    return { local, aud: local.posted.get(created.code)! };
  } finally {
    await local.stop();
  }
}

const block = (forAll: string, key: string) => forAll.match(new RegExp(`\\n${key}:(.*)\\n((?:- .*\\n)*)`))!;
const ev = (l: Local) => l.logs.filter((e) => e.event === "rephrase");
let callsBeforeRephrase = 0;

Deno.test({ name: "v9 rephrase: copied lines come back paraphrased; a money line is never asked; no withheld sentence", ...opts, fn: async () => {
  const be = new Copier(false);
  const { local, aud } = await deal(be);
  callsBeforeRephrase = be.calls.indexOf("rephrase");
  assertEquals(be.calls.filter((c) => c === "rephrase").length, 1, "one rephrase call for the stage");
  assertEquals(be.asked[0].length, 5, `asked: ${be.asked[0].join(" | ")}`);
  assert(!be.asked[0].some((x) => x.includes("fixed price")), "a money line gets no second chance");
  const all = aud.for_all;
  for (const p of Object.values(PARA)) assert(all.includes(p.replace(/^pages: /, "")), `paraphrase missing: ${p}\n${all}`);
  assert(!all.includes("left out here"), all);
  assertEquals(block(all, "service")[1].trim(), PARA[COPY.service]);
  assertEquals(block(all, "inputs_needed")[2].trim(), `- ${PARA[`pages: ${COPY.input}`]}`);
  assert(!all.includes("fixed price"), "the money line stays out");
  for (const c of Object.values(COPY)) assert(!canon(JSON.stringify(aud)).includes(canon(c).slice(0, 30)), `copied wording reached a text: ${c}`);
  assertEquals(ev(local).map((e) => [e.stage, e.asked, e.kept, e.still_withheld]), [["sf_fit", 5, 5, 0]]);
  for (const e of local.logs) for (const p of Object.values(PARA)) assert(!JSON.stringify(e).includes(p), "a log event holds a line");
} });

Deno.test({ name: "v9 rephrase: a model that copies again -> still withheld, one counted sentence at the end of the part", ...opts, fn: async () => {
  const be = new Copier(true);
  const { local, aud } = await deal(be);
  const all = aud.for_all;
  assertEquals(all.match(/left out here because/g)?.length, 1, all);
  const lines = all.split("\n");
  const i = lines.indexOf(withheldNote(3));
  assert(i > 0 && lines[i - 1].startsWith("Caveat:") && lines[i + 1].startsWith("What each side reported"), all);
  assertEquals(block(all, "service")[1].trim(), DEAL_WITHHELD, "the required key keeps its fixed line");
  assertEquals(block(all, "inputs_needed")[2], "");
  for (const c of Object.values(COPY)) assert(!canon(all).includes(canon(c).slice(0, 30)), `copied wording reached for_all: ${c}`);
  assertEquals(ev(local).map((e) => [e.stage, e.asked, e.kept, e.still_withheld]), [["sf_fit", 5, 0, 5]]);
} });

Deno.test({ name: "v9 rephrase: no call left in the room budget -> no rephrase call, lines withheld as before", ...opts, fn: async () => {
  assert(callsBeforeRephrase > 0, "the first test ran");
  const be = new Copier(false);
  const { local, aud } = await deal(be, callsBeforeRephrase);
  assertEquals(be.calls.filter((c) => c === "rephrase").length, 0);
  assertEquals(ev(local).map((e) => [e.asked, e.kept, e.skipped]), [[5, 0, "budget"]]);
  assert(aud.for_all.includes(withheldNote(3)), aud.for_all);
} });
