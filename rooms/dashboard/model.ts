// v11 dashboard: turns one room transcript (mediator/transcript.ts events) into the view the page draws: seats and
// lanes, a time-ordered list of entries (questions, answers, model calls, guarded lines, stage events), the final texts
// of every audience, and counts.
import type { TranscriptEvent } from "../mediator/transcript.ts";

export type Seat = { seat_id: string; name: string; role: string; is_host: boolean; left: boolean };
export type Entry = {
  ts: string; lane: string; kind: "question" | "answer" | "model_call" | "line" | "event" | "result" | "guard";
  round?: unknown; text: string; summary?: string; decision?: string; guards?: string[]; detail?: Record<string, unknown>;
};
export type RoomView = {
  code: string; template: string; title: string; goal: string; guard_profile: string; guards: Record<string, string>; backend: string;
  seats: Seat[]; entries: Entry[]; results: Record<string, string>[]; state: string;
  counts: {
    rounds: number; questions: number; answers: number; model_calls: number; model_seconds: number; tokens_in: number; tokens_out: number;
    usd: number; elapsed_s: number; withheld: Record<string, number>; would_withhold: Record<string, number>; rephrased: number; kept: number;
  };
};

const str = (v: unknown) => (typeof v === "string" ? v : v === undefined || v === null ? "" : JSON.stringify(v));

export function buildRoom(code: string, events: TranscriptEvent[]): RoomView {
  const v: RoomView = {
    code, template: "", title: "", goal: "", guard_profile: "", guards: {}, backend: "", seats: [], entries: [], results: [], state: "running",
    counts: { rounds: 0, questions: 0, answers: 0, model_calls: 0, model_seconds: 0, tokens_in: 0, tokens_out: 0, usd: 0, elapsed_s: 0, withheld: {}, would_withhold: {}, rephrased: 0, kept: 0 },
  };
  const sums = new Map<string, string>(); // `${kind}:${qid}` -> summary
  for (const e of events) if (e.t === "summaries") for (const it of (e.items as { qid: string; kind: string; summary: string }[]) ?? []) sums.set(`${it.kind}:${it.qid}`, it.summary);
  const rounds = new Set<string>();
  let first = "", last = "";
  for (const e of events) {
    const ts = str(e.ts);
    first ||= ts;
    last = ts || last;
    switch (e.t) {
      case "meta":
        Object.assign(v, {
          template: str(e.template), title: str(e.title), goal: str(e.goal), guard_profile: str(e.guard_profile), guards: (e.guards ?? {}) as Record<string, string>,
          backend: `${str(e.backend)} ${str(e.model)}`.trim(), seats: (e.seats ?? []) as Seat[],
        });
        break;
      case "seats":
        v.seats = (e.seats ?? []) as Seat[];
        break;
      case "question":
        v.counts.questions++;
        rounds.add(String(e.round));
        v.entries.push({ ts, lane: str(e.seat), kind: "question", round: e.round, text: str(e.text), summary: sums.get(`question:${str(e.qid)}`), detail: { key: e.key, qid: e.qid } });
        break;
      case "answer":
        v.counts.answers++;
        v.entries.push({
          ts, lane: str(e.seat), kind: "answer", round: e.round, text: e.unknown ? `(unknown) ${str(e.answer)}`.trim() : str(e.answer),
          summary: sums.get(`answer:${str(e.qid)}`), detail: { key: e.key, confidence: e.confidence, evidence: e.evidence, ...(e.contact ? { contact: e.contact } : {}) },
        });
        break;
      case "model_call": {
        v.counts.model_calls++;
        v.counts.model_seconds += Number(e.seconds) || 0;
        const u = (e.usage ?? {}) as { tokens_in?: number; tokens_out?: number; usd?: number };
        v.counts.tokens_in += u.tokens_in ?? 0;
        v.counts.tokens_out += u.tokens_out ?? 0;
        v.counts.usd += u.usd ?? 0;
        v.entries.push({
          ts, lane: "mediator", kind: "model_call", text: `${str(e.purpose)}${e.attempt ? ` (retry ${e.attempt})` : ""}: ${e.ok ? "ok" : `failed ${str(e.error)}`}, ${Number(e.seconds) || 0} s`,
          summary: `${str(e.purpose)} ${e.ok ? "ok" : "failed"}`, detail: { output: e.output, usage: e.usage, retry_reason: e.retry_reason, outside_budget: e.outside_budget },
        });
        break;
      }
      case "line": {
        const d = str(e.decision);
        const gs = (e.guards ?? []) as string[];
        if (d === "withheld") for (const g of gs) v.counts.withheld[g] = (v.counts.withheld[g] ?? 0) + 1;
        if (d === "would_withhold") for (const g of gs) v.counts.would_withhold[g] = (v.counts.would_withhold[g] ?? 0) + 1;
        if (d === "rephrased") v.counts.rephrased++;
        if (d === "kept") v.counts.kept++;
        const text = d === "rephrased" ? `${str(e.text)}  ->  ${str(e.rephrased)}` : str(e.text);
        v.entries.push({ ts, lane: "mediator", kind: "line", text, decision: d, guards: gs, detail: { where: e.where, readers: e.readers } });
        break;
      }
      case "guard":
        v.entries.push({ ts, lane: "mediator", kind: "guard", text: `${str(e.guard)}: ${str(e.decision)} (${str(e.purpose)}, ${str(e.items)} of ${str(e.of)} items)`, decision: "would_withhold", guards: [str(e.guard)] });
        v.counts.would_withhold[str(e.guard)] = (v.counts.would_withhold[str(e.guard)] ?? 0) + 1;
        break;
      case "result":
        v.results.push((e.audiences ?? {}) as Record<string, string>);
        v.entries.push({ ts, lane: "mediator", kind: "result", text: `result sealed for ${Object.keys(e.audiences ?? {}).length} audience(s)${e.aborted ? ` (aborted: ${str(e.aborted)})` : ""}` });
        break;
      case "event": {
        if (e.event === "room_closed" || e.event === "room_dropped") v.state = `closed (${str(e.reason ?? e.why)})`;
        const skip = ["answers_decrypted"];
        if (skip.includes(str(e.event))) break;
        const { t: _t, ts: _ts, room: _r, event, ...rest } = e;
        v.entries.push({ ts, lane: "mediator", kind: "event", text: `${str(event)} ${Object.keys(rest).length ? JSON.stringify(rest) : ""}`.trim(), summary: str(event) });
        break;
      }
    }
  }
  v.counts.rounds = rounds.size;
  if (first && last) v.counts.elapsed_s = Math.max(0, Math.round((Date.parse(last) - Date.parse(first)) / 100) / 10);
  v.counts.model_seconds = Math.round(v.counts.model_seconds * 100) / 100;
  v.counts.usd = Math.round(v.counts.usd * 10000) / 10000;
  return v;
}

/** One row of the room list. */
export function roomSummary(code: string, events: TranscriptEvent[], mtime: number) {
  const v = buildRoom(code, events);
  return { code, template: v.template, title: v.title, guard_profile: v.guard_profile, seats: v.seats.length, state: v.state, events: events.length, updated: new Date(mtime).toISOString() };
}
