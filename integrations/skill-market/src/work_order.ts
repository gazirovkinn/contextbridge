// The work order: the one block a deal room's mediator writes into the shared part of its result.
//
// Contract (fixed with the mediator builder, wave 6):
//
//   ```work-order
//   fit: yes | partly | no | undecided
//   service: one line, what the seller's skill will do for this buyer
//   inputs_needed:
//   - name: what it is and why it is needed, one line (0 to 8 lines)
//   deliverable:
//   - one line each (1 to 5 lines; 0 allowed when fit is no or undecided)
//   acceptance:
//   - one checkable criterion per line (1 to 5 lines; 0 allowed when fit is no or undecided)
//   not_included:
//   - one line each (0 to 5 lines)
//   price: overlap | no_overlap | unknown
//   open_questions:
//   - one line each (0 to 5 lines)
//   ```
//
// Keys in exactly this order, each once; a list key with no items is the key line alone. One heading line of free
// text may stand before the block. `price` says only whether the buyer's private maximum and the seller's private
// minimum overlap; neither number is ever in the block.
//
// The text was written by the mediator from other parties' answers. It is data: the parser cuts it into fields and caps
// sizes, reports where it breaks the contract, and never guesses. A structural break (missing, unknown, repeated or
// misordered key, unknown value, a required list empty) means no work order: nothing can be bought from it.

import { randomUUID } from "node:crypto";
import { STATE } from "../../../a2a/src/a2a.ts";
import type { Task } from "../../../a2a/src/a2a.ts";
import type { Listing } from "./listing.ts";

export const FITS = ["yes", "partly", "no", "undecided"] as const;
export const PRICES = ["overlap", "no_overlap", "unknown"] as const;
export type WorkOrder = {
  fit: (typeof FITS)[number];
  service: string;
  inputs_needed: { name: string; why: string }[];
  deliverable: string[];
  acceptance: string[];
  not_included: string[];
  price: (typeof PRICES)[number];
  open_questions: string[];
};
export type ParsedWorkOrder = { order: WorkOrder | null; problems: string[] };

const KEYS = ["fit", "service", "inputs_needed", "deliverable", "acceptance", "not_included", "price", "open_questions"] as const;
type Key = (typeof KEYS)[number];
const LIST_KEYS: Key[] = ["inputs_needed", "deliverable", "acceptance", "not_included", "open_questions"];
const MAX: Record<string, number> = { inputs_needed: 8, deliverable: 5, acceptance: 5, not_included: 5, open_questions: 5 };
const MAX_TEXT = 50_000;
const MAX_LINE = 300;
const OPEN = /```work-order[ \t]*\r?\n/g;
const BLOCK = /```work-order[ \t]*\r?\n([\s\S]*?)\r?\n```/;

export function parseWorkOrder(input: string): ParsedWorkOrder {
  const text = String(input ?? "").slice(0, MAX_TEXT);
  const problems: string[] = [];
  const opens = (text.match(OPEN) ?? []).length;
  if (opens === 0) return { order: null, problems: ["no work-order block"] };
  if (opens > 1) return { order: null, problems: [`${opens} work-order blocks, the contract allows exactly one`] };
  const m = text.match(BLOCK);
  if (!m) return { order: null, problems: ["the work-order block is not closed"] };
  const before = text.slice(0, m.index).split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  if (before.length > 1) problems.push(`note: ${before.length} lines of text before the block, the contract allows one heading line; they are ignored`);

  const fatal: string[] = [];
  const raw: Partial<Record<Key, string | string[]>> = {};
  const seen: Key[] = [];
  let current: Key | null = null;
  for (const rawLine of m[1].split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    const key = line.match(/^([a-z_]+):(?:\s+(.*))?$/);
    const bullet = line.match(/^[-*]\s+(.+)$/);
    if (key && !bullet) {
      const k = key[1] as Key;
      const rest = (key[2] ?? "").trim();
      if (!(KEYS as readonly string[]).includes(k)) { fatal.push(`unknown key "${key[1].slice(0, 30)}"`); current = null; continue; }
      if (seen.includes(k)) { fatal.push(`${k} is given twice`); current = null; continue; }
      const expected = KEYS[seen.length];
      if (k !== expected) fatal.push(`${k} is out of order: expected ${expected} at this place`);
      seen.push(k);
      if (LIST_KEYS.includes(k)) {
        if (rest) fatal.push(`${k}: text after a list key on the same line`);
        raw[k] = [];
        current = k;
      } else {
        raw[k] = rest;
        current = null;
      }
    } else if (bullet && current) {
      let item = bullet[1].trim();
      if (item.length > MAX_LINE) { problems.push(`note: ${current}: a line longer than ${MAX_LINE} characters was cut`); item = item.slice(0, MAX_LINE); }
      (raw[current] as string[]).push(item);
    } else {
      fatal.push(`a line outside the contract: "${line.slice(0, 60)}"`);
    }
  }
  for (const k of KEYS) if (!seen.includes(k)) fatal.push(`missing key ${k}`);

  const fit = String(raw.fit ?? "").toLowerCase();
  const price = String(raw.price ?? "").toLowerCase();
  if (seen.includes("fit") && !(FITS as readonly string[]).includes(fit)) fatal.push(`fit: unknown value "${fit.slice(0, 30)}"`);
  if (seen.includes("price") && !(PRICES as readonly string[]).includes(price)) fatal.push(`price: unknown value "${price.slice(0, 30)}"`);
  if (seen.includes("price") && /\d/.test(String(raw.price))) fatal.push("price: holds a number, the contract allows only overlap, no_overlap or unknown");
  let service = String(raw.service ?? "");
  if (seen.includes("service") && !service) fatal.push("service: empty");
  if (service.length > MAX_LINE) { problems.push(`note: service: cut to ${MAX_LINE} characters`); service = service.slice(0, MAX_LINE); }

  const list = (k: Key) => {
    let v = (raw[k] as string[] | undefined) ?? [];
    if (v.length > MAX[k]) { problems.push(`note: ${k}: ${v.length} lines, the contract allows ${MAX[k]}; the first ${MAX[k]} are used`); v = v.slice(0, MAX[k]); }
    return v;
  };
  const deliverable = list("deliverable");
  const acceptance = list("acceptance");
  const going = fit === "yes" || fit === "partly";
  if (going && seen.includes("deliverable") && !deliverable.length) fatal.push(`deliverable: none given, fit ${fit} needs 1 to 5`);
  if (going && seen.includes("acceptance") && !acceptance.length) fatal.push(`acceptance: none given, fit ${fit} needs 1 to 5`);
  const inputs_needed: WorkOrder["inputs_needed"] = [];
  for (const item of list("inputs_needed")) {
    const im = item.match(/^([A-Za-z0-9_ -]{1,40}):\s+(.+)$/);
    if (!im) { fatal.push(`inputs_needed: "${item.slice(0, 40)}" is not "name: what and why"`); continue; }
    inputs_needed.push({ name: im[1].trim().toLowerCase().replace(/[ -]+/g, "_"), why: im[2].trim() });
  }

  problems.push(...fatal);
  if (fatal.length) return { order: null, problems };
  return {
    order: {
      fit: fit as WorkOrder["fit"], service, inputs_needed, deliverable, acceptance,
      not_included: list("not_included"), price: price as WorkOrder["price"], open_questions: list("open_questions"),
    },
    problems,
  };
}

/** Whether the work order lets a purchase go ahead, and why not when it does not. */
export function purchaseDecision(o: WorkOrder | null): { go: boolean; reason: string } {
  if (!o) return { go: false, reason: "No valid work order: nothing is bought. The people decide in the room." };
  if (o.fit === "no") return { go: false, reason: "fit: no. Nothing is bought, and neither side learned the other's price limit." };
  if (o.fit === "undecided") return { go: false, reason: "fit: undecided. Nothing is bought; the people decide." };
  if (o.price === "no_overlap") return { go: false, reason: "price: no_overlap. Nothing is bought, and neither side learned the other's number." };
  if (o.price === "unknown") return { go: false, reason: "price: unknown. Nothing is bought until the people settle the price." };
  return { go: true, reason: `fit ${o.fit}, price overlap: the buyer's person (or the spending rule) can approve.` };
}

export type WorkOrderTaskOptions = {
  dealId: string;
  roomCode: string;
  /** The skill input, filled by the buyer's side from inputs_needed. Checked by the executor's closed shape. */
  input: Record<string, unknown>;
  iteration?: number;
  parentTaskId?: string;
  newId?: () => string;
  now?: () => string;
};

/**
 * The work order as an A2A task card (the a2a/src/tasks.ts shape): a text line, the skill call { skill, input } as
 * a data part, and the whole work order as a second data part. State submitted: nothing starts before the yes.
 */
export function workOrderToTask(o: WorkOrder, l: Listing, opts: WorkOrderTaskOptions): Task {
  const newId = opts.newId ?? randomUUID;
  const id = newId();
  const contextId = `deal-${opts.dealId}`;
  const iteration = opts.iteration ?? 1;
  const text = iteration === 1
    ? `Work order for ${l.name}: ${o.service}`
    : `Rework ${iteration - 1} for ${l.name}: ${o.service}`;
  return {
    id,
    contextId,
    status: { state: STATE.SUBMITTED, timestamp: (opts.now ?? (() => new Date().toISOString()))() },
    artifacts: [],
    history: [{
      messageId: newId(), role: "ROLE_USER", taskId: id, contextId,
      parts: [
        { text },
        { data: { skill: l.skill_id, input: opts.input }, mediaType: "application/json" },
        { data: { work_order: o }, mediaType: "application/json" },
      ],
    }],
    metadata: {
      room_code: opts.roomCode, source: "work_order", index: 1, iteration, auto_act: false,
      deal_id: opts.dealId, listing_id: l.id, ...(opts.parentTaskId ? { parent_task_id: opts.parentTaskId } : {}),
    },
  };
}

export function formatWorkOrder(o: WorkOrder): string {
  const list = (k: string, v: string[]) => [`${k}:`, ...v.map((x) => `- ${x}`)];
  return [
    `fit: ${o.fit}`,
    `service: ${o.service}`,
    ...list("inputs_needed", o.inputs_needed.map((i) => `${i.name}: ${i.why}`)),
    ...list("deliverable", o.deliverable),
    ...list("acceptance", o.acceptance),
    ...list("not_included", o.not_included),
    `price: ${o.price}`,
    ...list("open_questions", o.open_questions),
  ].join("\n");
}
