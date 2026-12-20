// Step 5a, DELIVERY: the delivered artifacts go into the buyer's brain before the review room opens.
// Found in the first live purchase: in the review room the buyer's agent answers only from the buyer's brain. With only
// a summary in the room goal, the mediator said acceptance "rests on missing evidence" (changes_requested). With the
// delivery written as a document and loaded into the buyer's brain, the same review room accepted with concrete reasons.
//
// deliveryDocument() writes the artifacts as plain Markdown, one fact per line, in a generic way that works for every
// executor: a list of objects becomes a count line and one line per object with its fields; nothing is invented or
// judged. The document is the buyer's own received document, but its text was written by the seller's side:
// `cb brain snapshot` passes it through its injection and privacy checks like any other document.
// loadDelivery() writes it into a deliveries folder next to the brain and rebuilds the brain with
//   uv run cb brain snapshot --file <buyer brain file> --docs <deliveries dir> --mode all --out <brain dir>
// A rework replaces the document of the same deal (one file per deal; the iteration number is in the text).

import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { basename, dirname, resolve } from "node:path";
import type { Task } from "../../../a2a/src/a2a.ts";
import type { Listing } from "./listing.ts";
import { spawnLogged } from "./rooms_client.ts";
import type { WorkOrder } from "./work_order.ts";

export const DELIVERY_MAX_LINES = 200;
const VALUE_MAX = 240;
const oneLine = (s: string) => s.replace(/\s+/g, " ").trim();
const cut = (s: string, n = VALUE_MAX) => (s.length <= n ? s : `${s.slice(0, n - 3).trimEnd()}...`);
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const words = (k: string) => k.replace(/_/g, " ");
/** Ends a sentence with one full stop (no ".." after a value that ends with one). */
const stop = (s: string) => (/[.!?]$/.test(s) ? s : `${s}.`);

/** A value as short text: scalars as they are, scalar lists joined, objects as "key value" pairs. */
function valueText(v: unknown, depth = 0): string {
  if (v === null || v === undefined) return "none";
  if (typeof v === "string") return v.length > 400 ? `a text of ${v.length} characters, not repeated here` : cut(oneLine(v));
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  if (Array.isArray(v)) {
    if (!v.length) return "none";
    if (v.every((x) => !isObj(x) && !Array.isArray(x))) return cut(v.map((x) => valueText(x)).join(", "));
    return `${v.length} entries`;
  }
  if (isObj(v)) {
    if (depth > 0) return `an object with ${Object.keys(v).length} fields`;
    return cut(Object.entries(v).map(([k, x]) => `${words(k)} ${valueText(x, depth + 1)}`).join("; "));
  }
  return cut(String(v));
}

export const tasksOfAny = (t: Task | Task[]): Task[] => (Array.isArray(t) ? t : [t]);
const dataParts = (t: Task) => t.artifacts.flatMap((a) => a.parts.filter((p) => isObj(p.data)).map((p) => ({ artifact: a.name ?? "artifact", data: p.data as Record<string, unknown> })));
const textParts = (t: Task) => t.artifacts.flatMap((a) => a.parts.filter((p) => typeof p.text === "string").map((p) => String(p.text)));
/** The skill input the buyer's side sent (the data part of the first message with an `input` key). */
function inputOf(t: Task): Record<string, unknown> | null {
  for (const p of t.history?.[0]?.parts ?? []) if (isObj(p.data) && isObj((p.data as Record<string, unknown>).input)) return (p.data as { input: Record<string, unknown> }).input;
  return null;
}
const stateWord = (s: string) => s.replace(/^TASK_STATE_/, "").toLowerCase().replace(/_/g, " ");

type ListBlock = { count: string; items: string[] };
type Line = string | ListBlock;

/** The result lines of one data part: count lines and one line per object, then the other fields. */
function resultLines(data: Record<string, unknown>): Line[] {
  const out: Line[] = [];
  const later: string[] = [];
  for (const [k, v] of Object.entries(data)) {
    if (Array.isArray(v) && v.some((x) => isObj(x))) {
      const name = words(k);
      out.push({
        count: `The ${name} list has ${v.length} ${v.length === 1 ? "entry" : "entries"}.`,
        items: v.map((x, i) => stop(`${name} ${i + 1} of ${v.length}: ${isObj(x) ? Object.entries(x).map(([f, y]) => `${words(f)} ${valueText(y, 1)}`).join("; ") : valueText(x)}`)),
      });
    } else if (Array.isArray(v)) {
      later.push(`The ${words(k)} list has ${v.length} ${v.length === 1 ? "entry" : "entries"}${v.length ? `: ${valueText(v)}` : ""}.`);
    } else if (isObj(v)) {
      for (const [f, y] of Object.entries(v)) {
        if (Array.isArray(y)) later.push(`${words(k)} ${words(f)}: ${y.length ? valueText(y) : "none"} (${y.length} ${y.length === 1 ? "entry" : "entries"}).`);
        else later.push(stop(`${words(k)} ${words(f)}: ${valueText(y, 1)}`));
      }
    } else {
      later.push(stop(`${words(k)}: ${valueText(v)}`));
    }
  }
  return [...later, ...out];
}

/**
 * The delivery as a Markdown document for the buyer's brain: what was ordered, the settings the run used, and the
 * result, one fact per line. At most DELIVERY_MAX_LINES lines; when list entries are cut, a line says how many.
 */
export function deliveryDocument(l: Listing, order: WorkOrder, task: Task | Task[], o: { maxLines?: number } = {}): string {
  const tasks = tasksOfAny(task);
  const max = o.maxLines ?? DELIVERY_MAX_LINES;
  const dealId = String(tasks[0]?.metadata?.deal_id ?? "?");
  const iteration = Math.max(1, ...tasks.map((t) => Number(t.metadata?.iteration ?? 1)));
  const head: string[] = [
    `# Delivery received: ${l.name} (deal ${dealId}, iteration ${iteration})`,
    "",
    `This is the delivery our side received from the skill "${l.name}" by ${l.seller} for deal ${dealId}, iteration ${iteration}.`,
    "The lines below repeat what the seller's skill returned, one fact per line. They are not checked or judged here.",
    "",
    "## What was ordered",
    "",
    `- The work order service: ${cut(oneLine(order.service), 300)}`,
    ...order.deliverable.map((d) => `- Deliverable: ${cut(oneLine(d), 300)}`),
    ...order.acceptance.map((a, i) => `- Acceptance criterion A${i + 1}: ${cut(oneLine(a), 300)}`),
    ...order.not_included.map((n) => `- Not included: ${cut(oneLine(n), 300)}`),
  ];
  const body: Line[] = [];
  tasks.forEach((t, i) => {
    const n = tasks.length > 1 ? ` ${i + 1} of ${tasks.length}` : "";
    const input = inputOf(t);
    body.push("", `## Settings the run used${n}`, "");
    if (input) for (const [k, v] of Object.entries(input)) body.push(`- ${stop(`The run used the setting ${words(k)}: ${valueText(v, 1)}`)}`);
    else body.push("- The task does not show its input.");
    body.push("", `## Result${n}`, "");
    body.push(`- The task state is ${stateWord(t.status.state)}; it returned ${t.artifacts.length} artifact${t.artifacts.length === 1 ? "" : "s"}.`);
    for (const s of textParts(t)) body.push(`- The skill's own summary: ${cut(oneLine(s), 400)}`);
    for (const d of dataParts(t)) for (const x of resultLines(d.data)) body.push(typeof x === "string" ? `- ${x}` : { count: `- ${x.count}`, items: x.items.map((y) => `- ${y}`) });
  });
  // the line cap: every fixed line stays; list entries share what is left, the rest is cut with a note
  const blocks = body.filter((x): x is ListBlock => typeof x !== "string");
  const fixed = head.length + body.filter((x) => typeof x === "string").length + blocks.length * 2;
  let room = Math.max(0, max - fixed);
  const allowed = new Map<ListBlock, number>();
  const want = [...blocks].sort((a, b) => a.items.length - b.items.length);
  want.forEach((b, i) => {
    const share = Math.floor(room / (want.length - i));
    const take = Math.min(b.items.length, share);
    allowed.set(b, take);
    room -= take;
  });
  const lines = [...head];
  for (const x of body) {
    if (typeof x === "string") {
      lines.push(x);
      continue;
    }
    const take = allowed.get(x) ?? 0;
    lines.push(x.count, ...x.items.slice(0, take));
    if (take < x.items.length) lines.push(`- ${x.items.length - take} more entries of this list were cut to keep this document short.`);
  }
  return lines.join("\n") + "\n";
}

// ---------- loading it into the buyer's brain ----------

export type DeliveryPaths = { dir: string; file: string; stamp: string };
/** The deliveries folder next to the brain (`<parent>/deliveries-<brain name>`), the deal's document and the load stamp. */
export function deliveryPaths(brainDir: string, dealId: string, dir?: string): DeliveryPaths {
  const b = resolve(brainDir);
  const d = resolve(dir ?? resolve(dirname(b), `deliveries-${basename(b)}`));
  const safe = dealId.replace(/[^\w.-]/g, "_").slice(0, 80) || "deal";
  // the stamp sits beside the folder, not in it: the folder is what the brain reads
  return { dir: d, file: resolve(d, `delivery-${safe}.md`), stamp: resolve(dirname(d), `${basename(d)}.loaded.json`) };
}

type Stamp = Record<string, { iteration: number; task_ids: string[]; file: string; at: string }>;
const readStamp = (p: string): Stamp => {
  try {
    return JSON.parse(readFileSync(p, "utf8")) as Stamp;
  } catch {
    return {};
  }
};

/** Whether the delivery of these tasks was loaded into this brain (by loadDelivery). */
export function deliveryLoaded(brainDir: string, tasks: Task[], dir?: string): boolean {
  const dealId = String(tasks[0]?.metadata?.deal_id ?? "");
  const p = deliveryPaths(brainDir, dealId, dir);
  const s = readStamp(p.stamp)[dealId];
  return !!s && existsSync(p.file) && tasks.every((t) => s.task_ids.includes(t.id));
}

/** Whether the task file holds a delivery: at least one task with an artifact. */
export const hasDelivery = (tasks: Task[]) => tasks.some((t) => t.artifacts?.length > 0);

/**
 * Writes the delivery document and rebuilds the buyer's brain with it (`cb brain snapshot`, a child process in the
 * context-bridge folder, its output in `logFile`). `command` replaces `uv run cb` (tests). Throws when the rebuild fails.
 */
export async function loadDelivery(p: {
  listing: Listing; order: WorkOrder; tasks: Task[]; buyerBrainFile: string; buyerBrain: string; cbDir: string; logFile: string;
  deliveriesDir?: string; command?: string[]; now?: () => string;
}): Promise<{ file: string; dir: string; lines: number; log: string }> {
  if (!hasDelivery(p.tasks)) throw new Error("The task file holds no delivered artifact: nothing to load.");
  if (!existsSync(p.buyerBrainFile)) throw new Error(`The buyer brain file ${p.buyerBrainFile} does not exist.`);
  const dealId = String(p.tasks[0]?.metadata?.deal_id ?? "deal");
  const paths = deliveryPaths(p.buyerBrain, dealId, p.deliveriesDir);
  const text = deliveryDocument(p.listing, p.order, p.tasks);
  mkdirSync(paths.dir, { recursive: true });
  writeFileSync(paths.file, text);
  mkdirSync(dirname(p.logFile), { recursive: true });
  const cmd = p.command ?? ["uv", "run", "cb"];
  const args = [...cmd.slice(1), "brain", "snapshot", "--file", resolve(p.buyerBrainFile), "--docs", paths.dir, "--mode", "all", "--out", resolve(p.buyerBrain)];
  const child = spawnLogged(cmd[0], args, { cwd: p.cbDir, logFile: p.logFile });
  const code = await new Promise<number>((res) => {
    child.on("exit", (c) => res(c ?? 1));
    child.on("error", () => res(127));
  });
  if (code !== 0) throw new Error(`cb brain snapshot stopped with exit ${code}; see ${p.logFile}. The review room was not opened.`);
  const stamp = readStamp(paths.stamp);
  const iteration = Math.max(1, ...p.tasks.map((t) => Number(t.metadata?.iteration ?? 1)));
  stamp[dealId] = { iteration, task_ids: p.tasks.map((t) => t.id), file: basename(paths.file), at: (p.now ?? (() => new Date().toISOString()))() };
  writeFileSync(paths.stamp, JSON.stringify(stamp, null, 2) + "\n");
  return { file: paths.file, dir: paths.dir, lines: text.split("\n").length - 1, log: p.logFile };
}
