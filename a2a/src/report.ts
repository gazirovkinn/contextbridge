// Report back (stage 5, first half): the tasks of one room, some finished with artifacts, become
//   1. the goal text of a review room: it starts with the line "Review:" (the mediator treats such an open room
//      as a review room and adds a review-verdict block to its result), then what was asked and what came back;
//   2. a plain status table for the people.
// The code does not create the room: a person pastes the goal into the room site.
//
// Everything in the goal is short and factual. Personal data stays out: URLs other than the measured offer's own
// URL, e-mail addresses and phone numbers are replaced, competitors appear as numbers only, never by name.
// Room goals are capped at 2,000 characters (rooms/DESIGN.md), so the goal is cut to fit.

import { STATE } from "./a2a.ts";
import type { Task } from "./a2a.ts";
import type { Json } from "./mcp.ts";
import { cardText } from "./tasks.ts";

export const GOAL_MAX = 2000;
const URL_RE = /https?:\/\/[^\s<>"')\]]+/g;
const EMAIL_RE = /[\p{L}\p{N}._%+-]+@[\p{L}\p{N}.-]+\.[\p{L}]{2,}/gu;
const PHONE_RE = /\+?\d[\d\s().\/-]{6,}\d/g;

const cut = (s: string, n: number) => (s.length <= n ? s : `${s.slice(0, n - 3).trimEnd()}...`);

/** Takes out what the review room must not see. `allowed` are the URLs that may stay (the measured offer). */
export function scrub(s: string, allowed: Set<string>): string {
  return s
    .replace(EMAIL_RE, "[contact removed]")
    .replace(URL_RE, (u) => {
      const bare = u.replace(/[.,;:!?]+$/, "");
      return (allowed.has(bare) ? bare : "[link removed]") + u.slice(bare.length);
    })
    .replace(PHONE_RE, (p) => ((p.match(/\d/g) ?? []).length >= 8 ? "[contact removed]" : p))
    .replace(/\s+/g, " ")
    .trim();
}

type GeoReport = {
  offer?: { url?: unknown };
  data_source?: unknown;
  offer_matches_request?: unknown;
  engines?: unknown[];
  sample?: { prompts?: unknown; runs?: unknown };
  scores?: Record<string, unknown> & { ci95?: Record<string, unknown> };
  competitors?: { mention_rate?: unknown }[];
  top_gaps?: { criterion?: unknown }[];
  caveats?: unknown[];
};
type Rec = { action?: unknown; effort?: unknown };

const dataParts = (t: Task): unknown[] => t.artifacts.flatMap((a) => a.parts.filter((p) => p.data !== undefined).map((p) => p.data));
const geoReport = (t: Task) => dataParts(t).find((d) => !!d && typeof d === "object" && "scores" in d && "offer" in d) as GeoReport | undefined;
const geoRecs = (t: Task) => (dataParts(t).find((d) => !!d && typeof d === "object" && Array.isArray((d as Json).recommendations)) as { recommendations: Rec[] } | undefined)?.recommendations ?? [];

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? String(v) : "not measured");
const ci = (v: unknown) => (Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === "number") ? ` (95% CI ${v[0]}-${v[1]})` : "");

/** The measured offer URLs of all GEO reports in the set: the only URLs that may appear in the goal. */
export function offerUrls(tasks: Task[]): Set<string> {
  const out = new Set<string>();
  for (const t of tasks) {
    const u = geoReport(t)?.offer?.url;
    if (typeof u === "string" && /^https?:\/\//.test(u) && u.length <= 300) out.add(u);
  }
  return out;
}

/** Headline numbers and top recommendations of a GEO report, stub data marked as such. */
export function geoSummary(r: GeoReport, recs: Rec[], allowed: Set<string>): string {
  const s = r.scores ?? {};
  const source = typeof r.data_source === "string" ? r.data_source : "";
  const mark = source === "measurement" ? "measured data" : source ? `${source.toUpperCase()} DATA, not a measurement` : "data source not stated";
  const url = typeof r.offer?.url === "string" ? scrub(r.offer.url, allowed) : "the offer";
  const parts = [
    `GEO audit of ${url} (${mark}${r.offer_matches_request === false ? "; the report is for another URL than the one asked" : ""}):`,
    `mention rate ${num(s.mention_rate)}${ci(s.ci95?.mention_rate)}, top-3 rate ${num(s.top3_rate)}${ci(s.ci95?.top3_rate)}, average position ${num(s.avg_position)}, share of voice ${num(s.share_of_voice)};`,
    `${Array.isArray(r.engines) ? r.engines.length : 0} engines, ${num(r.sample?.prompts)} prompts, ${num(r.sample?.runs)} runs.`,
  ];
  const rates = (r.competitors ?? []).map((c) => c?.mention_rate).filter((x): x is number => typeof x === "number");
  if (rates.length) parts.push(`Best competitor mention rate ${Math.max(...rates)} (${rates.length} compared).`);
  const gaps = (r.top_gaps ?? []).map((g) => (typeof g?.criterion === "string" ? cut(scrub(g.criterion, allowed), 60) : "")).filter(Boolean).slice(0, 3);
  if (gaps.length) parts.push(`Top gaps: ${gaps.join("; ")}.`);
  const top = recs.filter((x) => typeof x?.action === "string").slice(0, 3)
    .map((x, i) => `(${i + 1}) ${cut(scrub(x.action as string, allowed), 110)}${typeof x.effort === "string" ? ` [effort ${cut(x.effort, 10)}]` : ""}`);
  if (top.length) parts.push(`Top recommendations: ${top.join(" ")}`);
  return parts.join(" ");
}

/** What was asked: the step text, or the title of the build brief. */
export function askedLine(t: Task, allowed: Set<string>): string {
  const brief = t.history?.[0]?.parts.find((p) => p.data)?.data as { title?: unknown } | undefined;
  if (t.metadata?.source === "build_brief" && typeof brief?.title === "string") return `Build brief: ${cut(scrub(brief.title, allowed), 150)}`;
  return cut(scrub(cardText(t), allowed), 200);
}

const stateWord = (state: string) => state.replace("TASK_STATE_", "").toLowerCase().replace("_", " ");

/** One factual line on what came back for a task. */
export function resultLine(t: Task, allowed: Set<string>): string {
  const who = typeof t.metadata?.service === "string" ? ` by ${cut(String(t.metadata.service), 40)}` : "";
  if (t.status.state !== STATE.COMPLETED) {
    const why = t.status.message?.parts.find((p) => typeof p.text === "string")?.text;
    return `Not done (${stateWord(t.status.state)})${who}${why && t.status.state !== STATE.SUBMITTED ? `: ${cut(scrub(why, allowed), 120)}` : "."}`;
  }
  const geo = geoReport(t);
  if (geo) return `Done${who}. ${geoSummary(geo, geoRecs(t), allowed)}`;
  const texts = t.artifacts.map((a) => a.parts.find((p) => typeof p.text === "string")?.text ?? a.name ?? "").filter(Boolean).slice(0, 2);
  return `Done${who}. ${texts.length ? texts.map((x) => cut(scrub(x, allowed), 200)).join(" / ") : "No artifact came back."}`;
}

export const iterationOf = (tasks: Task[]) => Math.max(1, ...tasks.map((t) => (typeof t.metadata?.iteration === "number" ? t.metadata.iteration : 1)));

/** The review room goal. Starts with the line "Review:", stays under the room's goal limit. */
export function reviewGoal(tasks: Task[], o: { maxChars?: number } = {}): string {
  const max = Math.min(o.maxChars ?? GOAL_MAX, GOAL_MAX);
  const allowed = offerUrls(tasks);
  const rooms = [...new Set(tasks.map((t) => String(t.metadata?.room_code ?? "")).filter(Boolean))];
  const head = [
    "Review:",
    `Results of room ${rooms.join(", ") || "unknown"}, iteration ${iterationOf(tasks)}.`,
    "What was asked:",
    ...tasks.map((t, i) => `${i + 1}. ${askedLine(t, allowed)}`),
    "What came back:",
  ];
  const foot = "Decide together: accept the results, or name up to 5 concrete changes. Each change becomes a new task, and nothing is sent without its person's yes.";
  let budget = max - head.join("\n").length - foot.length - 2;
  const body: string[] = [];
  tasks.forEach((t, i) => {
    const line = `${i + 1}. ${resultLine(t, allowed)}`;
    const room = Math.max(0, budget - (tasks.length - i - 1) * 40 - 1);
    const fitted = line.length <= room ? line : room >= 20 ? cut(line, room) : `${i + 1}. (cut to fit)`;
    body.push(fitted);
    budget -= fitted.length + 1;
  });
  const text = [...head, ...body, foot].join("\n");
  return text.length <= max ? text : cut(text, max);
}

/** Plain text status table for the people. */
export function statusTable(tasks: Task[]): string {
  const rows = tasks.map((t, i) => [
    String(i + 1),
    stateWord(t.status.state),
    String(t.metadata?.source ?? ""),
    String(t.metadata?.iteration ?? 1),
    typeof t.metadata?.service === "string" ? t.metadata.service : "-",
    String(t.artifacts.length),
    typeof t.metadata?.review === "string" ? t.metadata.review : "-",
    cut(t.metadata?.source === "build_brief" ? askedLine(t, new Set()) : cardText(t), 70),
  ]);
  const header = ["#", "state", "source", "iter", "service", "artifacts", "review", "task"];
  const widths = header.map((h, c) => Math.max(h.length, ...rows.map((r) => r[c].length)));
  const fmt = (r: string[]) => r.map((x, c) => (c === r.length - 1 ? x : x.padEnd(widths[c]))).join("  ");
  return [fmt(header), fmt(widths.map((w) => "-".repeat(w))), ...rows.map(fmt)].join("\n");
}

export function buildReview(tasks: Task[], o: { maxChars?: number } = {}): { goal: string; table: string } {
  return { goal: reviewGoal(tasks, o), table: statusTable(tasks) };
}

/** Copies what a service agent returned onto the room's task card: state, artifacts, and which service did it. */
export function withResult(card: Task, remote: Task, serviceId: string): Task {
  return {
    ...structuredClone(card),
    status: structuredClone(remote.status),
    artifacts: structuredClone(remote.artifacts),
    metadata: { ...card.metadata, service: serviceId, remote_task_id: remote.id },
  };
}
