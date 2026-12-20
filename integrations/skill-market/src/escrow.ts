// SIMULATED ESCROW. No real money, no wallet, no key, no network, no payment provider of any kind.
// Every amount here is a number in a JSON file, in "SIM-USD" units, and is labelled simulated in every output.
//
// What it models, per deal: the listed price is held in escrow with a seller bond after the buyer's yes (or the
// buyer's spending rule); rework keeps the escrow held; accepted releases the price to the seller and returns the
// bond, with a receipt; a refund returns the price to the buyer. A spending rule per buyer agent caps one purchase
// and the sum per calendar month (UTC). Every state change is one JSON line appended to a ledger file; the state is
// rebuilt by reading the lines again, so the file is the whole truth.

import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { dirname } from "node:path";
import { CURRENCY, money } from "./listing.ts";

export const SIMULATED_HEADER = "SIMULATED MONEY: no real payment, no wallet, no key, no network. Amounts are SIM-USD test units.";

export type EntryKind =
  | "rule_set" | "deal_room" | "work_order" | "stopped" | "refused" | "approved" | "escrow_hold" | "bond_hold"
  | "task_sent" | "delivered" | "review" | "rework_hold" | "escrow_release" | "bond_return" | "receipt" | "refund" | "bond_forfeit" | "people_decide";
export type Entry = {
  seq: number;
  at: string;
  kind: EntryKind;
  simulated: true;
  deal_id?: string;
  buyer?: string;
  seller?: string;
  listing_id?: string;
  amount_cents?: number;
  currency?: typeof CURRENCY;
  iteration?: number;
  note?: string;
  per_purchase_cents?: number;
  per_month_cents?: number;
};
export type DealState = "none" | "held" | "released" | "refunded";
export type Deal = { deal_id: string; state: DealState; buyer: string; seller: string; listing_id: string; price_cents: number; bond_cents: number; held_at: string; iteration: number };

export class LimitRefused extends Error {}
export class EscrowStateError extends Error {}
export class ApprovalMissing extends Error {
  constructor() { super("No yes from the buyer's person and no spending rule that covers this purchase. Nothing was held."); }
}

const ID = /^[a-z0-9][a-z0-9_-]{0,62}$/i;
const MAX_NOTE = 300;
const monthOf = (iso: string) => iso.slice(0, 7);

export class Escrow {
  entries: Entry[] = [];
  path: string | null;
  now: () => string;

  /** path null: in memory only (tests). Otherwise the ledger file is read if it exists and appended to. */
  constructor(path: string | null, o: { now?: () => string } = {}) {
    this.path = path;
    this.now = o.now ?? (() => new Date().toISOString());
    if (path && existsSync(path)) {
      this.entries = readFileSync(path, "utf8").split("\n").filter(Boolean).map((l, i) => {
        const e = JSON.parse(l) as Entry;
        if (e.simulated !== true || typeof e.kind !== "string" || e.seq !== i + 1) throw new Error(`ledger line ${i + 1} is not a simulated ledger entry in order`);
        return e;
      });
    }
  }

  private add(e: Omit<Entry, "seq" | "at" | "simulated">): Entry {
    for (const k of ["deal_id", "buyer", "seller", "listing_id"] as const) {
      const v = e[k];
      if (v !== undefined && !ID.test(v)) throw new Error(`${k}: letters, digits, - and _ only, up to 63 characters`);
    }
    if (e.amount_cents !== undefined && (!Number.isInteger(e.amount_cents) || e.amount_cents < 0)) throw new Error("amount_cents: a whole number, not negative");
    const entry: Entry = { seq: this.entries.length + 1, at: this.now(), simulated: true, ...e, ...(e.amount_cents !== undefined ? { currency: CURRENCY } : {}), ...(e.note ? { note: e.note.replace(/\s+/g, " ").slice(0, MAX_NOTE) } : {}) };
    this.entries.push(entry);
    if (this.path) {
      mkdirSync(dirname(this.path), { recursive: true });
      appendFileSync(this.path, JSON.stringify(entry) + "\n");
    }
    return entry;
  }

  /** A non-money event of a deal (deal room opened, work order read, task sent, review ...). One ledger line. */
  record(kind: EntryKind, fields: { deal_id?: string; buyer?: string; seller?: string; listing_id?: string; iteration?: number; note?: string }): Entry {
    return this.add({ kind, ...fields });
  }

  setRule(buyer: string, perPurchaseCents: number, perMonthCents: number): Entry {
    if (!Number.isInteger(perPurchaseCents) || !Number.isInteger(perMonthCents) || perPurchaseCents < 0 || perMonthCents < perPurchaseCents) {
      throw new Error("A spending rule needs whole cents, and the monthly limit must be at least the limit per purchase.");
    }
    return this.add({ kind: "rule_set", buyer, per_purchase_cents: perPurchaseCents, per_month_cents: perMonthCents, note: `spending rule: ${money(perPurchaseCents)} per purchase, ${money(perMonthCents)} per month` });
  }

  ruleOf(buyer: string): { per_purchase_cents: number; per_month_cents: number } | null {
    const r = [...this.entries].reverse().find((e) => e.kind === "rule_set" && e.buyer === buyer);
    return r ? { per_purchase_cents: r.per_purchase_cents!, per_month_cents: r.per_month_cents! } : null;
  }

  deal(dealId: string): Deal | null {
    let d: Deal | null = null;
    for (const e of this.entries) {
      if (e.deal_id !== dealId) continue;
      if (e.kind === "escrow_hold") d = { deal_id: dealId, state: "held", buyer: e.buyer!, seller: e.seller!, listing_id: e.listing_id!, price_cents: e.amount_cents!, bond_cents: 0, held_at: e.at, iteration: 1 };
      else if (d && e.kind === "bond_hold") d.bond_cents = e.amount_cents!;
      else if (d && e.kind === "rework_hold") d.iteration = e.iteration ?? d.iteration + 1;
      else if (d && e.kind === "escrow_release") d.state = "released";
      else if (d && e.kind === "refund") d.state = "refunded";
    }
    return d;
  }

  /** Sum of the buyer's holds in the month of `at` that were not refunded. */
  spentInMonth(buyer: string, at: string = this.now()): number {
    const deals = new Set(this.entries.filter((e) => e.kind === "escrow_hold" && e.buyer === buyer && monthOf(e.at) === monthOf(at)).map((e) => e.deal_id!));
    let sum = 0;
    for (const id of deals) {
      const d = this.deal(id);
      if (d && d.state !== "refunded") sum += d.price_cents;
    }
    return sum;
  }

  /** Why a purchase of this size is refused by the buyer's rule, or null when the rule allows it (or there is none). */
  limitProblem(buyer: string, priceCents: number): string | null {
    const r = this.ruleOf(buyer);
    if (!r) return null;
    if (priceCents > r.per_purchase_cents) return `the price ${money(priceCents)} is above the limit per purchase ${money(r.per_purchase_cents)}`;
    const spent = this.spentInMonth(buyer);
    if (spent + priceCents > r.per_month_cents) return `this month ${money(spent)} is already held or paid; with ${money(priceCents)} more it would pass the monthly limit ${money(r.per_month_cents)}`;
    return null;
  }

  /**
   * Holds the listed price and the seller bond. Approval: `person` needs personYes true; `rule` needs a spending rule
   * for this buyer. With a rule in place its limits hold in both cases; above them the hold is refused.
   */
  hold(p: { dealId: string; buyer: string; seller: string; listingId: string; priceCents: number; bondCents: number; approval: "person" | "rule"; personYes?: boolean }): Entry[] {
    const existing = this.deal(p.dealId);
    if (existing) throw new EscrowStateError(`Deal ${p.dealId} is already ${existing.state}; a deal is held once.`);
    const rule = this.ruleOf(p.buyer);
    if (p.approval === "person" && p.personYes !== true) throw new ApprovalMissing();
    if (p.approval === "rule" && !rule) throw new ApprovalMissing();
    const problem = this.limitProblem(p.buyer, p.priceCents);
    const ids = { deal_id: p.dealId, buyer: p.buyer, seller: p.seller, listing_id: p.listingId };
    if (problem) {
      this.add({ kind: "refused", ...ids, amount_cents: p.priceCents, note: `spending rule: ${problem}. Nothing was held.` });
      throw new LimitRefused(`Refused by the spending rule: ${problem}. Nothing was held.`);
    }
    return [
      this.add({ kind: "approved", ...ids, amount_cents: p.priceCents, note: p.approval === "person" ? "the buyer's person said yes" : "within the buyer's spending rule set in advance" }),
      this.add({ kind: "escrow_hold", ...ids, amount_cents: p.priceCents, note: "listed price held in escrow until delivery is accepted or refunded" }),
      this.add({ kind: "bond_hold", ...ids, amount_cents: p.bondCents, note: "seller bond held with the deal" }),
    ];
  }

  private held(dealId: string): Deal {
    const d = this.deal(dealId);
    if (!d) throw new EscrowStateError(`Deal ${dealId} has nothing in escrow.`);
    if (d.state !== "held") throw new EscrowStateError(`Deal ${dealId} is already ${d.state}.`);
    return d;
  }

  /** Changes were requested: the escrow stays held for the next iteration. */
  reworkHold(dealId: string, iteration: number, note: string): Entry {
    const d = this.held(dealId);
    return this.add({ kind: "rework_hold", deal_id: dealId, buyer: d.buyer, seller: d.seller, listing_id: d.listing_id, amount_cents: d.price_cents, iteration, note });
  }

  /** Accepted (or the people chose release): the price goes to the seller, the bond back, and a receipt is written. */
  release(dealId: string, reason: string): Entry[] {
    const d = this.held(dealId);
    const ids = { deal_id: dealId, buyer: d.buyer, seller: d.seller, listing_id: d.listing_id };
    return [
      this.add({ kind: "escrow_release", ...ids, amount_cents: d.price_cents, note: `released to the seller: ${reason}` }),
      this.add({ kind: "bond_return", ...ids, amount_cents: d.bond_cents, note: "seller bond returned" }),
      this.add({ kind: "receipt", ...ids, amount_cents: d.price_cents, iteration: d.iteration, note: `receipt: ${d.listing_id} for ${d.buyer}, ${money(d.price_cents)}, ${d.iteration} iteration${d.iteration > 1 ? "s" : ""}` }),
    ];
  }

  /** The people chose a refund: the price goes back to the buyer. The bond returns to the seller unless forfeited. */
  refund(dealId: string, reason: string, o: { forfeitBond?: boolean } = {}): Entry[] {
    const d = this.held(dealId);
    const ids = { deal_id: dealId, buyer: d.buyer, seller: d.seller, listing_id: d.listing_id };
    return [
      this.add({ kind: "refund", ...ids, amount_cents: d.price_cents, note: `refunded to the buyer: ${reason}` }),
      this.add({ kind: o.forfeitBond ? "bond_forfeit" : "bond_return", ...ids, amount_cents: d.bond_cents, note: o.forfeitBond ? "seller bond paid to the buyer" : "seller bond returned" }),
    ];
  }

  receipts(): Entry[] {
    return this.entries.filter((e) => e.kind === "receipt");
  }

  balance(): { simulated: true; currency: string; in_escrow_cents: number; bonds_held_cents: number; paid_to_sellers_cents: number; refunded_to_buyers_cents: number; deals: Record<string, DealState> } {
    const out = { simulated: true as const, currency: CURRENCY, in_escrow_cents: 0, bonds_held_cents: 0, paid_to_sellers_cents: 0, refunded_to_buyers_cents: 0, deals: {} as Record<string, DealState> };
    for (const id of new Set(this.entries.filter((e) => e.kind === "escrow_hold").map((e) => e.deal_id!))) {
      const d = this.deal(id)!;
      out.deals[id] = d.state;
      if (d.state === "held") { out.in_escrow_cents += d.price_cents; out.bonds_held_cents += d.bond_cents; }
      if (d.state === "released") out.paid_to_sellers_cents += d.price_cents;
      if (d.state === "refunded") out.refunded_to_buyers_cents += d.price_cents;
    }
    return out;
  }
}

export function formatEntry(e: Entry): string {
  const amount = e.amount_cents !== undefined ? ` ${money(e.amount_cents)}` : "";
  return `#${String(e.seq).padStart(2, "0")} ${e.at} ${e.kind.padEnd(14)}${e.deal_id ? ` ${e.deal_id}` : ""}${amount}${e.note ? `  ${e.note}` : ""}`;
}

export function formatBalance(b: ReturnType<Escrow["balance"]>): string {
  return `Balance (simulated): in escrow ${money(b.in_escrow_cents)}, bonds held ${money(b.bonds_held_cents)}, paid to sellers ${money(b.paid_to_sellers_cents)}, refunded to buyers ${money(b.refunded_to_buyers_cents)}`;
}
