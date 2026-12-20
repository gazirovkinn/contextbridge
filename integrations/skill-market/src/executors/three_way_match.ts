// Skill 2: three-way match of a purchase order, a delivery receipt and invoices, given as JSON. No model.
// Checks, by line (sku):
//   qty_over_received   an invoice bills more than was received (summed over all invoices for the line)
//   unit_price          an invoice's unit price differs from the order's by more than the tolerance
//   line_total          qty x unit price on an invoice line differs from its stated line total
//   invoice_total       the sum of an invoice's lines differs from its stated total
//   not_on_order        an invoice or receipt line whose sku is not on the order
//   not_received        an order line nothing was received for
//   not_invoiced        a received line no invoice bills (reported as info)
//   duplicate_invoice   the same invoice number appears twice
//   po_number           a receipt or invoice names another order number
// Tolerance: tolerance_pct (default 0) of the order's unit price, and at least tolerance_abs (default 0.00).
// Amounts are compared in whole cents.

import type { Json } from "../../../../a2a/src/mcp.ts";
import { isObj, unknownField } from "./agent.ts";
import type { Skill } from "./agent.ts";

type Line = { sku: string; description?: string; qty: number; unit_price?: number; line_total?: number };
type Doc = { number: string; po_number: string; lines: Line[]; total?: number };
export type MatchIssue = { check: string; severity: "high" | "medium" | "info"; document: string; sku: string | null; detail: string };

const cents = (x: number) => Math.round(x * 100);
const fmt = (c: number) => (c / 100).toFixed(2);
const MAX_LINES = 200;
const MAX_INVOICES = 20;

function lineProblem(l: unknown, at: string, price: boolean): string | null {
  if (!isObj(l)) return `${at}: must be an object`;
  const u = unknownField(l, ["sku", "description", "qty", "unit_price", "line_total"]);
  if (u) return `${at}: ${u}`;
  if (typeof l.sku !== "string" || !/^[A-Za-z0-9._-]{1,40}$/.test(l.sku)) return `${at}.sku: 1 to 40 letters, digits, . _ -`;
  if (l.description !== undefined && (typeof l.description !== "string" || l.description.length > 200)) return `${at}.description: up to 200 characters`;
  if (typeof l.qty !== "number" || !Number.isFinite(l.qty) || l.qty < 0 || l.qty > 1e7) return `${at}.qty: a number from 0 to 10000000`;
  if (price && (typeof l.unit_price !== "number" || !Number.isFinite(l.unit_price) || l.unit_price < 0 || l.unit_price > 1e9)) return `${at}.unit_price: a number`;
  if (l.line_total !== undefined && (typeof l.line_total !== "number" || !Number.isFinite(l.line_total))) return `${at}.line_total: a number`;
  return null;
}
function docProblem(d: unknown, at: string, o: { price: boolean; total: boolean }): string | null {
  if (!isObj(d)) return `${at}: must be an object`;
  const u = unknownField(d, ["number", "po_number", "lines", ...(o.total ? ["total"] : [])]);
  if (u) return `${at}: ${u}`;
  if (typeof d.number !== "string" || !/^[A-Za-z0-9._\/-]{1,40}$/.test(d.number)) return `${at}.number: 1 to 40 letters, digits, . _ / -`;
  if (typeof d.po_number !== "string" || d.po_number.length > 40) return `${at}.po_number: up to 40 characters`;
  if (!Array.isArray(d.lines) || !d.lines.length || d.lines.length > MAX_LINES) return `${at}.lines: 1 to ${MAX_LINES} lines`;
  for (let i = 0; i < d.lines.length; i++) {
    const p = lineProblem(d.lines[i], `${at}.lines[${i}]`, o.price);
    if (p) return p;
  }
  if (o.total && d.total !== undefined && (typeof d.total !== "number" || !Number.isFinite(d.total))) return `${at}.total: a number`;
  return null;
}

export function checkInput(input: Json): string | null {
  const u = unknownField(input, ["purchase_order", "receipt", "invoices", "tolerance_pct", "tolerance_abs"]);
  if (u) return u;
  return docProblem(input.purchase_order, "purchase_order", { price: true, total: false })
    ?? docProblem(input.receipt, "receipt", { price: false, total: false })
    ?? (!Array.isArray(input.invoices) || !input.invoices.length || input.invoices.length > MAX_INVOICES ? `invoices: 1 to ${MAX_INVOICES} invoices` : null)
    ?? (input.invoices as unknown[]).map((d, i) => docProblem(d, `invoices[${i}]`, { price: true, total: true })).find(Boolean)
    ?? (input.tolerance_pct !== undefined && (typeof input.tolerance_pct !== "number" || input.tolerance_pct < 0 || input.tolerance_pct > 50) ? "tolerance_pct: a number from 0 to 50" : null)
    ?? (input.tolerance_abs !== undefined && (typeof input.tolerance_abs !== "number" || input.tolerance_abs < 0 || input.tolerance_abs > 1000) ? "tolerance_abs: a number from 0 to 1000" : null);
}

export function threeWayMatch(input: { purchase_order: Doc; receipt: Doc; invoices: Doc[]; tolerance_pct?: number; tolerance_abs?: number }) {
  const po = input.purchase_order;
  const tolPct = input.tolerance_pct ?? 0;
  const tolAbs = cents(input.tolerance_abs ?? 0);
  const issues: MatchIssue[] = [];
  const add = (check: string, severity: MatchIssue["severity"], document: string, sku: string | null, detail: string) => issues.push({ check, severity, document, sku, detail });
  const ordered = new Map(po.lines.map((l) => [l.sku, l]));
  const received = new Map<string, number>();
  for (const l of input.receipt.lines) received.set(l.sku, (received.get(l.sku) ?? 0) + l.qty);
  const billed = new Map<string, number>();

  if (input.receipt.po_number !== po.number) add("po_number", "high", `receipt ${input.receipt.number}`, null, `names order ${input.receipt.po_number}, not ${po.number}`);
  for (const l of input.receipt.lines) if (!ordered.has(l.sku)) add("not_on_order", "high", `receipt ${input.receipt.number}`, l.sku, "received, but not on the order");

  const seen = new Map<string, number>();
  for (const inv of input.invoices) {
    const doc = `invoice ${inv.number}`;
    seen.set(inv.number, (seen.get(inv.number) ?? 0) + 1);
    if (seen.get(inv.number) === 2) { add("duplicate_invoice", "high", doc, null, "the same invoice number appears more than once; the copy is not counted again"); continue; }
    if ((seen.get(inv.number) ?? 0) > 2) continue;
    if (inv.po_number !== po.number) add("po_number", "high", doc, null, `names order ${inv.po_number}, not ${po.number}`);
    let sum = 0;
    for (const l of inv.lines) {
      const lt = cents(l.qty * (l.unit_price ?? 0));
      sum += l.line_total !== undefined ? cents(l.line_total) : lt;
      if (l.line_total !== undefined && Math.abs(cents(l.line_total) - lt) > 1) add("line_total", "medium", doc, l.sku, `${l.qty} x ${fmt(cents(l.unit_price ?? 0))} = ${fmt(lt)}, the line says ${fmt(cents(l.line_total))}`);
      const o = ordered.get(l.sku);
      if (!o) { add("not_on_order", "high", doc, l.sku, "billed, but not on the order"); continue; }
      billed.set(l.sku, (billed.get(l.sku) ?? 0) + l.qty);
      const diff = Math.abs(cents(l.unit_price ?? 0) - cents(o.unit_price ?? 0));
      const allowed = Math.max(tolAbs, Math.round(cents(o.unit_price ?? 0) * tolPct / 100));
      if (diff > allowed) add("unit_price", "medium", doc, l.sku, `unit price ${fmt(cents(l.unit_price ?? 0))}, the order says ${fmt(cents(o.unit_price ?? 0))} (tolerance ${fmt(allowed)})`);
    }
    if (inv.total !== undefined && Math.abs(cents(inv.total) - sum) > 1) add("invoice_total", "medium", doc, null, `the lines add up to ${fmt(sum)}, the invoice total says ${fmt(cents(inv.total))}`);
  }
  for (const [sku, q] of billed) {
    const r = received.get(sku) ?? 0;
    if (q > r) add("qty_over_received", "high", "invoices", sku, `billed ${q}, received ${r}`);
  }
  for (const l of po.lines) {
    if (!received.has(l.sku)) add("not_received", "medium", `order ${po.number}`, l.sku, `ordered ${l.qty}, nothing received`);
    else if (!billed.has(l.sku)) add("not_invoiced", "info", `order ${po.number}`, l.sku, `received ${received.get(l.sku)}, not billed yet`);
  }
  const rank = { high: 0, medium: 1, info: 2 };
  issues.sort((a, b) => rank[a.severity] - rank[b.severity]);
  return {
    matched: issues.filter((i) => i.severity !== "info").length === 0,
    issues,
    counts: { order_lines: po.lines.length, receipt_lines: input.receipt.lines.length, invoices: input.invoices.length },
    tolerance: { pct: tolPct, abs: fmt(tolAbs) },
  };
}

export const threeWayMatchSkill: Skill = {
  id: "three_way_match",
  name: "PO, receipt and invoice match",
  description: "Matches a purchase order, a delivery receipt and invoices given as JSON: quantity, unit price and total mismatches, missing lines, duplicate invoice numbers, with a tolerance.",
  tags: ["finance-ops", "invoice", "purchase-order", "accounts-payable"],
  example: '{ "skill": "three_way_match", "input": { "purchase_order": {...}, "receipt": {...}, "invoices": [...], "tolerance_pct": 1 } }',
  check: checkInput,
  run(input) {
    const r = threeWayMatch(input as unknown as Parameters<typeof threeWayMatch>[0]);
    return {
      name: "three-way-match-report",
      description: "Mismatches between order, receipt and invoices, by line.",
      summary: `${r.matched ? "Matched" : "Not matched"}: ${r.issues.filter((i) => i.severity === "high").length} high, ${r.issues.filter((i) => i.severity === "medium").length} medium, ${r.issues.filter((i) => i.severity === "info").length} info issues across ${r.counts.invoices} invoices.`,
      data: r as unknown as Json,
    };
  },
};
