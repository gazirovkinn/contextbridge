// The loop (stage 5, second half): read a review room's result and act on its verdict.
//
// Contract (set with the mediator, v6): the shared part of a review room's result holds exactly one fenced block
//
//   ```review-verdict
//   verdict: accepted | changes_requested | undecided
//   reasons:
//   - one short line each, 1 to 5 lines
//   requested_changes:
//   - one short line each, 0 to 5 lines
//   ```
//
// The text was written by the mediator from other people's answers. It is data: the parser cuts it into fields and
// caps their size, reports a note where it breaks the contract, and never guesses. A broken block counts as no
// decision. What happens next:
//   accepted           the reviewed tasks are marked accepted in their metadata; nothing new is created
//   changes_requested  one new task card per requested change (state submitted, source "review", iteration n+1);
//                      they go through the same match() and the same dispatch() rule: the person's yes for each
//   undecided, broken  nothing new; the people must decide
// An iteration cap (default 3, a choice of this prototype) stops the loop: at the cap no new tasks are created.

import { randomUUID } from "node:crypto";
import { STATE } from "./a2a.ts";
import type { Task } from "./a2a.ts";
import { askedLine, iterationOf } from "./report.ts";
import { cardText } from "./tasks.ts";

export const VERDICTS = ["accepted", "changes_requested", "undecided"] as const;
export type Verdict = (typeof VERDICTS)[number];
export type ParsedVerdict = {
  /** null when the block is missing or breaks the contract so that no decision can be read. */
  verdict: Verdict | null;
  reasons: string[];
  requested_changes: string[];
  /** Where the text did not follow the contract. Empty when it did. */
  problems: string[];
};

export const DEFAULT_MAX_ITERATIONS = 3;
const MAX_TEXT_CHARS = 50_000;
const MAX_LINES = 5;
const MAX_LINE_CHARS = 300;
const OPEN = /```review-verdict[ \t]*\r?\n/g;
const BLOCK = /```review-verdict[ \t]*\r?\n([\s\S]*?)\r?\n```/;

export function parseVerdict(input: string): ParsedVerdict {
  const text = input.slice(0, MAX_TEXT_CHARS);
  const out: ParsedVerdict = { verdict: null, reasons: [], requested_changes: [], problems: [] };
  const opens = (text.match(OPEN) ?? []).length;
  if (opens === 0) return { ...out, problems: ["no review-verdict block"] };
  if (opens > 1) return { ...out, problems: [`${opens} review-verdict blocks, the contract allows exactly one`] };
  const m = text.match(BLOCK);
  if (!m) return { ...out, problems: ["the review-verdict block is not closed"] };

  let verdict: string | null = null;
  let section: "reasons" | "requested_changes" | null = null;
  const seen = new Set<string>();
  const fatal: string[] = [];
  for (const raw of m[1].split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const v = line.match(/^verdict:\s*(.*)$/i);
    const head = line.match(/^(reasons|requested_changes):\s*(.*)$/i);
    const bullet = line.match(/^[-*]\s+(.+)$/);
    if (v) {
      if (verdict !== null) fatal.push("verdict is given twice");
      verdict = v[1].trim().toLowerCase();
      section = null;
    } else if (head) {
      const key = head[1].toLowerCase() as "reasons" | "requested_changes";
      if (seen.has(key)) fatal.push(`${key} is given twice`);
      seen.add(key);
      section = key;
      if (head[2].trim()) out.problems.push(`${key}: ignored text after the heading: "${head[2].trim().slice(0, 40)}"`);
    } else if (bullet && section) {
      const item = bullet[1].trim();
      if (item.length > MAX_LINE_CHARS) out.problems.push(`${section}: a line longer than ${MAX_LINE_CHARS} characters was cut`);
      out[section].push(item.slice(0, MAX_LINE_CHARS));
    } else {
      out.problems.push(`ignored a line outside the contract: "${line.slice(0, 60)}"`);
    }
  }
  for (const key of ["reasons", "requested_changes"] as const) {
    if (out[key].length > MAX_LINES) {
      out.problems.push(`${key}: ${out[key].length} lines, the contract allows ${MAX_LINES}; the first ${MAX_LINES} are used`);
      out[key] = out[key].slice(0, MAX_LINES);
    }
  }
  if (verdict === null) fatal.push('missing "verdict:" line');
  else if (!(VERDICTS as readonly string[]).includes(verdict)) fatal.push(`unknown verdict "${verdict.slice(0, 40)}"`);
  if (!out.reasons.length) out.problems.push("reasons: none given, the contract asks for 1 to 5");
  if (verdict === "changes_requested" && !out.requested_changes.length) fatal.push("changes_requested without any requested change");
  if (verdict === "accepted" && out.requested_changes.length) fatal.push("accepted, but changes are listed: the two contradict each other");
  if (verdict === "undecided" && out.requested_changes.length) {
    out.problems.push("undecided: the listed changes are not turned into tasks");
    out.requested_changes = [];
  }
  out.problems.push(...fatal);
  if (!fatal.length) out.verdict = verdict as Verdict;
  return out;
}

// ---------- tying a change to one task ----------

const STOP = new Set(["with", "from", "that", "this", "then", "than", "into", "under", "over", "again", "also", "only", "before", "after", "about", "should", "would", "could", "their", "there", "these", "those", "which", "where", "when", "what", "have", "make", "more", "less", "same", "each", "page", "first", "task", "step", "result", "item"]);
const contentWords = (s: string) =>
  new Set((s.replace(/https?:\/\/\S+/g, " ").toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []).filter((w) => w.length >= 4 && !STOP.has(w)));

/**
 * Which reviewed task a change is about, by plain rules in this order: it holds a task id; it names one number
 * ("result 1", "step 2", "task 3", "#4") from the numbered list in the review goal; it shares at least two content
 * words with exactly one task, more than with any other. Otherwise the change belongs to the room.
 */
export function parentOf(change: string, tasks: Task[]): { task: Task | null; reason: string } {
  const byId = tasks.find((t) => change.includes(t.id));
  if (byId) return { task: byId, reason: "names the task id" };
  const nums = [...change.matchAll(/(?:\b(?:task|step|result|item)\s*#?\s*|#)(\d{1,2})\b/gi)].map((x) => Number(x[1]));
  const distinct = [...new Set(nums)];
  if (distinct.length === 1 && distinct[0] >= 1 && distinct[0] <= tasks.length) return { task: tasks[distinct[0] - 1], reason: `names number ${distinct[0]} of the review list` };
  if (distinct.length > 1) return { task: null, reason: `names several numbers (${distinct.join(", ")}), so it belongs to the room` };
  const words = contentWords(change);
  const scored = tasks.map((t) => {
    const shared = [...contentWords(`${cardText(t)} ${askedLine(t, new Set())}`)].filter((w) => words.has(w));
    return { t, shared };
  }).sort((a, b) => b.shared.length - a.shared.length);
  if (scored[0] && scored[0].shared.length >= 2 && (scored[1]?.shared.length ?? 0) < scored[0].shared.length) {
    return { task: scored[0].t, reason: `shares the words ${scored[0].shared.join(", ")}` };
  }
  return { task: null, reason: "not tied to one task, so it belongs to the room" };
}

// ---------- acting on the verdict ----------

export type LoopOutcome = {
  verdict: Verdict | "broken";
  /** The iteration that was reviewed. */
  iteration: number;
  maxIterations: number;
  parsed: ParsedVerdict;
  /** The reviewed tasks; finished ones carry metadata.review. */
  tasks: Task[];
  /** New task cards from requested changes. Empty unless the verdict is changes_requested and the cap allows. */
  newTasks: Task[];
  /** true when the results are accepted and the loop is over. */
  done: boolean;
  notes: string[];
};

export type LoopOptions = { maxIterations?: number; newId?: () => string; now?: () => string };

export function applyReview(reviewed: Task[], reviewText: string, o: LoopOptions = {}): LoopOutcome {
  const maxIterations = o.maxIterations ?? DEFAULT_MAX_ITERATIONS;
  const newId = o.newId ?? randomUUID;
  const timestamp = (o.now ?? (() => new Date().toISOString()))();
  const parsed = parseVerdict(reviewText);
  const iteration = iterationOf(reviewed);
  const notes = parsed.problems.map((p) => `review-verdict: ${p}`);
  const stamp = (word: string) =>
    reviewed.map((t) => (t.status.state === STATE.COMPLETED ? { ...structuredClone(t), metadata: { ...t.metadata, review: word, review_iteration: iteration } } : structuredClone(t)));
  const base = { iteration, maxIterations, parsed, newTasks: [] as Task[], done: false };

  if (parsed.verdict === null || parsed.verdict === "undecided") {
    notes.push(parsed.verdict === null
      ? "No valid verdict could be read. Nothing new is created: the people must decide in the room."
      : "The review room did not decide. Nothing new is created: the people must decide.");
    return { ...base, verdict: parsed.verdict ?? "broken", tasks: reviewed.map((t) => structuredClone(t)), notes };
  }

  const open = reviewed.filter((t) => t.status.state !== STATE.COMPLETED).length;
  if (parsed.verdict === "accepted") {
    if (open) notes.push(`${open} task${open > 1 ? "s" : ""} had no result and ${open > 1 ? "are" : "is"} not marked accepted.`);
    notes.push("Accepted. Nothing new is created.");
    return { ...base, verdict: "accepted", tasks: stamp("accepted"), done: true, notes };
  }

  const tasks = stamp("changes_requested");
  if (iteration >= maxIterations) {
    notes.push(`Iteration cap reached (${iteration} of ${maxIterations}): no new tasks. The people decide in the room what happens next.`);
    return { ...base, verdict: "changes_requested", tasks, notes };
  }
  const contextId = reviewed[0]?.contextId ?? newId();
  const roomCode = reviewed[0]?.metadata?.room_code ?? "UNKNOWN";
  const newTasks = parsed.requested_changes.map((change, i): Task => {
    const id = newId();
    const { task: parent, reason } = parentOf(change, reviewed);
    return {
      id,
      contextId,
      status: { state: STATE.SUBMITTED, timestamp },
      artifacts: [],
      history: [{ messageId: newId(), role: "ROLE_USER", parts: [{ text: change }], taskId: id, contextId }],
      metadata: {
        room_code: roomCode,
        source: "review",
        index: i + 1,
        iteration: iteration + 1,
        ...(parent ? { parent_task_id: parent.id } : { parent_room_code: roomCode }),
        parent_reason: reason,
        auto_act: (parent ?? reviewed[0])?.metadata?.auto_act === true,
      },
    };
  });
  notes.push(`${newTasks.length} new task${newTasks.length > 1 ? "s" : ""} for iteration ${iteration + 1}. Each needs its person's yes before it is sent.`);
  return { ...base, verdict: "changes_requested", tasks, newTasks, notes };
}

export function formatOutcome(out: LoopOutcome): string {
  const lines = [`Review verdict: ${out.verdict} (iteration ${out.iteration}, at most ${out.maxIterations})`];
  if (out.parsed.reasons.length) lines.push("Reasons:", ...out.parsed.reasons.map((r) => `- ${r}`));
  if (out.parsed.requested_changes.length) lines.push("Requested changes:", ...out.parsed.requested_changes.map((r) => `- ${r}`));
  for (const n of out.notes) lines.push(`Note: ${n}`);
  if (out.verdict === "accepted") {
    const ok = out.tasks.filter((t) => t.metadata.review === "accepted");
    lines.push(`Accepted tasks: ${ok.length ? ok.map((t) => t.id).join(", ") : "none"}`);
  }
  return lines.join("\n");
}
