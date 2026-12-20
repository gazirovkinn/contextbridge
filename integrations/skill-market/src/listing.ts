// A marketplace listing: one skill a seller offers, with a closed shape that is checked on load.
// Two things are made from a listing here:
//   1. a registry entry for a2a/src/registry.ts, so that match() ranks listings for a buyer's need (no model);
//   2. a seller-side company brain file in the exact format `cb brain check` accepts
//      (context-bridge/contextbridge/brain/company_file.py), so that a seller agent can sit in a deal room
//      with `cb join` and answer the mediator from the listing alone.
// The seller's private minimum price is NOT part of the listing and NOT part of the seller's brain file: it is the
// seller's own setting, given to its agent as `cb join --price-limit` (priceLimitArg), which answers the mediator's
// private price question with it and never asks the brain (five live deal rooms: the brain's answer was unreliable).
// The mediator never shows that number to the buyer (contract of the work-order block: `price` says only overlap or not).
//
// All prices are SIMULATED units. No real money exists anywhere in this folder.

import { readFileSync } from "node:fs";
import { STATE } from "../../../a2a/src/a2a.ts";
import type { Task } from "../../../a2a/src/a2a.ts";
import { match, parseRegistry } from "../../../a2a/src/registry.ts";
import type { Candidate, Registry } from "../../../a2a/src/registry.ts";

export const CURRENCY = "SIM-USD";
export type Money = { amount_cents: number; currency: typeof CURRENCY };
export type ListingInput = { name: string; type: "text" | "json" | "string_list" | "number"; required: boolean; description: string };
export type Listing = {
  id: string;
  name: string;
  seller: string;
  category: "legal" | "finance-ops" | "integration";
  description: string;
  skill_id: string;
  tags: string[];
  keywords: string[];
  inputs: ListingInput[];
  returns: string[];
  limits: string[];
  price: Money;
  seller_bond: Money;
  typical_run_seconds: number;
  /** Where the executor's Agent Card is: a path from the repository root, or an http(s) URL. */
  agent_card: string;
};
export type Catalog = { version: 1; note?: string; listings: Listing[] };
export type SellerPrivate = { min_price: Money };

/** A private price as the runner's --price-limit value: one number and one currency ("3.00 SIM-USD"). */
export const priceLimitArg = (m: Money | number) => `${((typeof m === "number" ? m : m.amount_cents) / 100).toFixed(2)} ${CURRENCY}`;
/** One number (at most two decimals) and one currency token, the shape `cb join --price-limit` accepts. */
export const PRICE_LIMIT_RE = /^\d{1,9}(?:\.\d{1,2})? (?:[A-Z]{2,10}-)?[A-Z]{3}$/;

export const money = (m: Money | number) => {
  const cents = typeof m === "number" ? m : m.amount_cents;
  return `${(cents / 100).toFixed(2)} ${CURRENCY} (simulated)`;
};

// ---------- closed shape ----------

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown, max: number, min = 1) => typeof v === "string" && v.length >= min && v.length <= max && !/[\r\n]/.test(v);

function closed(v: Record<string, unknown>, keys: string[], optional: string[], at: string, p: string[]) {
  for (const k of keys) if (!(k in v)) p.push(`${at}: missing "${k}"`);
  for (const k of Object.keys(v)) if (!keys.includes(k) && !optional.includes(k)) p.push(`${at}: unknown field "${k.slice(0, 40)}"`);
}
function strList(v: unknown, at: string, p: string[], min: number, max: number, itemMax: number, re?: RegExp) {
  if (!Array.isArray(v) || v.length < min || v.length > max) return void p.push(`${at}: a list of ${min} to ${max} strings`);
  v.forEach((s, i) => { if (!str(s, itemMax) || (re && !re.test(s as string))) p.push(`${at}[${i}]: not a valid value`); });
}
function checkMoney(v: unknown, at: string, p: string[]) {
  if (!isObj(v)) return void p.push(`${at}: { amount_cents, currency }`);
  closed(v, ["amount_cents", "currency"], [], at, p);
  if (!Number.isInteger(v.amount_cents) || (v.amount_cents as number) < 0 || (v.amount_cents as number) > 1_000_000) p.push(`${at}.amount_cents: an integer from 0 to 1000000`);
  if (v.currency !== CURRENCY) p.push(`${at}.currency: must be "${CURRENCY}" (simulated units only)`);
}

export function validateListing(l: unknown, at = "listing"): string[] {
  const p: string[] = [];
  if (!isObj(l)) return [`${at}: must be an object`];
  closed(l, ["id", "name", "seller", "category", "description", "skill_id", "tags", "keywords", "inputs", "returns", "limits", "price", "seller_bond", "typical_run_seconds", "agent_card"], [], at, p);
  if (!str(l.id, 63) || !/^[a-z0-9][a-z0-9-]*$/.test(l.id as string)) p.push(`${at}.id: lowercase letters, digits and -`);
  if (!str(l.name, 80)) p.push(`${at}.name: 1 to 80 characters, one line`);
  if (!str(l.seller, 80)) p.push(`${at}.seller: 1 to 80 characters, one line`);
  if (!["legal", "finance-ops", "integration"].includes(l.category as string)) p.push(`${at}.category: legal, finance-ops or integration`);
  if (!str(l.description, 400, 20)) p.push(`${at}.description: 20 to 400 characters, one line`);
  if (!str(l.skill_id, 64) || !/^[a-z0-9_]+$/.test(l.skill_id as string)) p.push(`${at}.skill_id: lowercase letters, digits and _`);
  strList(l.tags, `${at}.tags`, p, 1, 12, 40, /^[a-z0-9-]+$/);
  strList(l.keywords, `${at}.keywords`, p, 0, 20, 60, /^[a-z0-9 -]+$/);
  if (!Array.isArray(l.inputs) || l.inputs.length < 1 || l.inputs.length > 8) p.push(`${at}.inputs: a list of 1 to 8 inputs`);
  else l.inputs.forEach((x, i) => {
    const a = `${at}.inputs[${i}]`;
    if (!isObj(x)) return void p.push(`${a}: must be an object`);
    closed(x, ["name", "type", "required", "description"], [], a, p);
    if (!str(x.name, 40) || !/^[a-z0-9_]+$/.test(x.name as string)) p.push(`${a}.name: lowercase letters, digits and _`);
    if (!["text", "json", "string_list", "number"].includes(x.type as string)) p.push(`${a}.type: text, json, string_list or number`);
    if (typeof x.required !== "boolean") p.push(`${a}.required: true or false`);
    if (!str(x.description, 200, 10)) p.push(`${a}.description: 10 to 200 characters`);
  });
  strList(l.returns, `${at}.returns`, p, 1, 6, 200);
  strList(l.limits, `${at}.limits`, p, 1, 6, 200);
  checkMoney(l.price, `${at}.price`, p);
  checkMoney(l.seller_bond, `${at}.seller_bond`, p);
  if (!Number.isInteger(l.typical_run_seconds) || (l.typical_run_seconds as number) < 1 || (l.typical_run_seconds as number) > 86_400) p.push(`${at}.typical_run_seconds: 1 to 86400`);
  const c = l.agent_card;
  const ok = typeof c === "string" && c.length <= 300 && (/^https?:\/\/[^\s]+$/.test(c) || (/^[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)*\.json$/.test(c) && !c.split("/").includes("..")));
  if (!ok) p.push(`${at}.agent_card: a relative .json path in this repository or an http(s) URL`);
  return p;
}

export function parseCatalog(raw: unknown): Catalog {
  const p: string[] = [];
  if (!isObj(raw)) throw new Error("catalog: must be an object");
  closed(raw, ["version", "listings"], ["note"], "catalog", p);
  if (raw.version !== 1) p.push("catalog.version: must be 1");
  if (!Array.isArray(raw.listings) || !raw.listings.length || raw.listings.length > 200) p.push("catalog.listings: 1 to 200 listings");
  else raw.listings.forEach((l, i) => p.push(...validateListing(l, `listings[${i}]`)));
  const ids = Array.isArray(raw.listings) ? raw.listings.map((l) => (isObj(l) ? l.id : null)) : [];
  if (new Set(ids).size !== ids.length) p.push("catalog.listings: ids must be unique");
  if (p.length) throw new Error(`The catalog breaks its shape: ${p.slice(0, 5).join("; ")}`);
  return raw as Catalog;
}

export const CATALOG_URL = new URL("../fixtures/catalog.json", import.meta.url);
export const loadCatalog = (path: URL | string = CATALOG_URL) => parseCatalog(JSON.parse(readFileSync(path, "utf8")));
export function getListing(c: Catalog, id: string): Listing {
  const l = c.listings.find((x) => x.id === id);
  if (!l) throw new Error(`No listing "${id.slice(0, 60)}" in the catalog.`);
  return l;
}

// ---------- matching (the a2a registry idea, reused as it is) ----------

/** The catalog as an a2a/ registry, so a2a/src/registry.ts match() ranks listings by the same plain rules. */
export function catalogToRegistry(c: Catalog): Registry {
  return parseRegistry({
    version: 1,
    note: "Made from the skill-market catalog. Prices are simulated.",
    services: c.listings.map((l) => ({
      id: l.id,
      name: `${l.name} by ${l.seller}`,
      agent_card: l.agent_card,
      protocol: "A2A-JSONRPC",
      state: "local",
      cost: `${money(l.price)} per run, seller bond ${money(l.seller_bond)}`,
      skills: [{
        id: l.skill_id,
        description: l.description,
        tags: l.tags,
        keywords: l.keywords,
        input: { required: l.inputs.filter((i) => i.required).map((i) => i.name), optional: l.inputs.filter((i) => !i.required).map((i) => i.name) },
      }],
    })),
  });
}

/** A buyer's need as an unstarted A2A task, so match() can read it. */
export function needTask(text: string, buyer: string): Task {
  const t = text.slice(0, 2000);
  return {
    id: "need-1",
    contextId: "need",
    status: { state: STATE.SUBMITTED, timestamp: "1970-01-01T00:00:00.000Z" },
    artifacts: [],
    history: [{ messageId: "need-m1", role: "ROLE_USER", parts: [{ text: t }] }],
    metadata: { room_code: "NEED", source: "need", buyer, auto_act: false },
  };
}

export type ListingMatch = { listing: Listing; candidate: Candidate };
/** Candidate listings for a need, best first. Inputs the need does not give are not "missing" here: the deal room asks for them. */
export function matchNeed(need: string, c: Catalog): { candidates: ListingMatch[]; reason: string } {
  const r = match(needTask(need, "buyer"), catalogToRegistry(c));
  return {
    candidates: r.candidates.map((candidate) => ({ listing: getListing(c, candidate.service_id), candidate })),
    reason: r.reason.replace("Nothing is sent without the person's yes.", "A deal room comes first; nothing is bought without the buyer's yes."),
  };
}

// ---------- the seller's brain file ----------

const fact = (s: string, source: string) => `- ${s.replace(/\s+/g, " ").trim().slice(0, 390)} | source: ${source}`;
export const typeWord = { text: "plain text", json: "a JSON object", string_list: "a list of short strings", number: "a number" } as const;

/**
 * A seller-side company brain file (format: context-bridge/docs/COMPANY_BRAIN_PROMPT.md) written from the listing
 * alone. The agent that answers from it knows what the skill does, needs, returns, cannot do and costs. The seller's
 * private minimum is not in it: a private limit has no place in a knowledge base that answers other questions; the
 * seller's runner gets it as --price-limit.
 */
export function listingToBrainFile(l: Listing, o: { writtenOn?: string } = {}): string {
  const src = "marketplace listing";
  const lines = [
    "# CONTEXTBRIDGE COMPANY BRAIN v1",
    `company: ${l.seller} - listing ${l.id}`,
    "website: none",
    `written_on: ${o.writtenOn ?? new Date().toISOString().slice(0, 10)}`,
    "## ABOUT",
    fact(`${l.seller} sells one skill on the marketplace here: ${l.name}.`, src),
    fact(l.description, src),
    "## OFFERS",
    ...l.returns.map((r) => fact(`One run of ${l.name} returns ${r.replace(/^[A-Z]/, (c) => c.toLowerCase())}`, `${src}, returns`)),
    fact(`The skill runs as an agent that takes one A2A task per run and returns its results as task artifacts.`, `${src}, executor`),
    "## PRICES",
    fact(`The listed price is ${money(l.price)} per run, paid into the marketplace escrow and released after the buyer accepts.`, `${src}, price`),
    fact(`We put a seller bond of ${money(l.seller_bond)} into escrow with every run; it comes back when the run is settled.`, `${src}, bond`),
    "## HOW_WE_WORK",
    ...l.inputs.map((i) => fact(`Input ${i.name} (${typeWord[i.type]}, ${i.required ? "required" : "optional"}): ${i.description}`, `${src}, inputs`)),
    fact(`A typical run takes about ${l.typical_run_seconds} seconds.`, `${src}, run time`),
    fact(`One requested change after review is reworked inside the same price, up to three review rounds in total.`, `${src}, rework`),
    "## FACTS",
    ...l.limits.map((x) => fact(`What the skill cannot do: ${x}`, `${src}, limits`)),
    "## LEFT_OUT",
    "- other buyers of this skill",
    "- how the rules were written",
  ];
  return lines.join("\n") + "\n";
}
