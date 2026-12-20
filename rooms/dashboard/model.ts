// v11 dashboard: turns one room transcript (mediator/transcript.ts events) into the view the page draws: seats and
// lanes, a time-ordered list of entries (questions, answers, model calls, guarded lines, stage events), the final texts
// of every audience, and counts.
import type { TranscriptEvent } from "../mediator/transcript.ts";

export type Seat = { seat_id: string; name: string; role: string; is_host: boolean; left: boolean };
export type Entry = {
  ts: string; lane: string; kind: "question" | "answer" | "model_call" | "line" | "event" | "result" | "guard";
  round?: unknown; text: string; summary?: string; decision?: string; guards?: string[]; detail?: Record<string, unknown>;
};
/** v11 send-back: a question and its answer as one card. */
export type QA = {
  qid: string; key: string; ts: string; question: string; answer: string | null; unknown: boolean; q_summary?: string; a_summary?: string;
  detail?: Record<string, unknown>;
};
/** One round: the mediator's events before it (a strip of chips) and each seat's cards. */
export type RoundBlock = { round: string; strip: { ts: string; label: string; text: string; kind: string }[]; seats: Record<string, QA[]> };
export type Decision = { ts: string; where: string; audience: string; guards: string[]; decision: string; original: string; out: string };
export type RoomView = {
  code: string; template: string; title: string; goal: string; guard_profile: string; guards: Record<string, string>; backend: string;
  seats: Seat[]; entries: Entry[]; results: Record<string, string>[]; state: string;
  rounds: RoundBlock[]; tail: RoundBlock["strip"]; decisions: Decision[]; kept: { where: string; audience: string; text: string }[];
  counts: {
    rounds: number; questions: number; answers: number; model_calls: number; model_seconds: number; tokens_in: number; tokens_out: number;
    usd: number; elapsed_s: number; withheld: Record<string, number>; would_withhold: Record<string, number>; rephrased: number; kept: number;
    rephrased_by: Record<string, number>;
  };
};

const str = (v: unknown) => (typeof v === "string" ? v : v === undefined || v === null ? "" : JSON.stringify(v));

export function buildRoom(code: string, events: TranscriptEvent[]): RoomView {
  const v: RoomView = {
    code, template: "", title: "", goal: "", guard_profile: "", guards: {}, backend: "", seats: [], entries: [], results: [], state: "running",
    rounds: [], tail: [], decisions: [], kept: [],
    counts: { rounds: 0, questions: 0, answers: 0, model_calls: 0, model_seconds: 0, tokens_in: 0, tokens_out: 0, usd: 0, elapsed_s: 0, withheld: {}, would_withhold: {}, rephrased: 0, kept: 0, rephrased_by: {} },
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
        if (d === "rephrased") {
          v.counts.rephrased++;
          for (const g of gs) if (g !== "rephrase") v.counts.rephrased_by[g] = (v.counts.rephrased_by[g] ?? 0) + 1;
        }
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
  layout(v, events, sums);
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

const roundKey = (r: unknown) => String(r ?? "?");

/** Who a line was composed for, in words: all participants, the host, or one seat's name. */
function audienceOf(v: RoomView, readers: unknown, where: string): string {
  const rd = Array.isArray(readers) ? readers as string[] : [];
  if (!rd.length) return where.startsWith("weak_note_host") ? "host" : "-";
  const live = v.seats.filter((s) => !s.left).length;
  if (rd.length > 1 || (live === 1 && rd.length === 1 && where !== "seat_line")) return rd.length >= live ? "all" : `${rd.length} seats`;
  const s = v.seats.find((x) => x.seat_id === rd[0]);
  return s ? s.name || s.seat_id : rd[0];
}

/**
 * v11 send-back: the round-based layout. Each question with its answer is one card in its seat's column of its round;
 * the mediator's events and model calls between rounds become a strip of chips; lines go to the decisions table
 * (withheld, would_withhold, rephrased) or the kept list.
 */
function layout(v: RoomView, events: TranscriptEvent[], sums: Map<string, string>) {
  const blocks = new Map<string, RoundBlock>();
  const cards = new Map<string, QA>();
  let strip: RoundBlock["strip"] = [];
  const block = (r: string): RoundBlock => {
    let b = blocks.get(r);
    if (!b) {
      b = { round: r, strip, seats: {} };
      strip = [];
      blocks.set(r, b);
    }
    return b;
  };
  for (const e of events) {
    const ts = str(e.ts);
    if (e.t === "question" || e.t === "answer") {
      const qid = str(e.qid);
      let c = cards.get(qid);
      if (!c) {
        c = { qid, key: str(e.key), ts, question: e.t === "question" ? str(e.text) : str(e.question), answer: null, unknown: false };
        cards.set(qid, c);
        const b = block(roundKey(e.round));
        (b.seats[str(e.seat)] ??= []).push(c);
      }
      if (e.t === "question") c.q_summary = sums.get(`question:${qid}`);
      else {
        c.answer = str(e.answer);
        c.unknown = !!e.unknown;
        c.a_summary = sums.get(`answer:${qid}`);
        c.detail = { confidence: e.confidence, evidence: e.evidence, ...(e.contact ? { contact: e.contact } : {}) };
      }
    } else if (e.t === "line") {
      const d = str(e.decision), where = str(e.where);
      const audience = audienceOf(v, e.readers, where);
      if (d === "kept") v.kept.push({ where, audience, text: str(e.text) });
      else {
        v.decisions.push({
          ts, where, audience, guards: (e.guards ?? []) as string[], decision: d, original: str(e.text),
          out: d === "rephrased" ? str(e.rephrased) : d === "would_withhold" ? str(e.text) : "(left out)",
        });
      }
    } else if (e.t === "model_call") {
      strip.push({ ts, kind: "model", label: `${str(e.purpose)}${e.ok ? "" : " failed"}`, text: `${str(e.purpose)}: ${e.ok ? "ok" : `failed ${str(e.error)}`}, ${Number(e.seconds) || 0} s${e.attempt ? `, retry ${e.attempt}` : ""}` });
    } else if (e.t === "event" && e.event !== "answers_decrypted") {
      const { t: _t, ts: _ts, room: _r, event, ...rest } = e;
      strip.push({ ts, kind: "event", label: str(event), text: `${str(event)} ${Object.keys(rest).length ? JSON.stringify(rest) : ""}`.trim() });
    } else if (e.t === "guard") {
      v.decisions.push({ ts, where: str(e.purpose), audience: "-", guards: [str(e.guard)], decision: "would_withhold", original: `${str(e.items)} of ${str(e.of)} items (${str(e.why)})`, out: "(output used as is)" });
    } else if (e.t === "result") {
      strip.push({ ts, kind: "result", label: "result sealed", text: `result sealed for ${Object.keys(e.audiences ?? {}).length} audience(s)` });
    }
  }
  v.rounds = [...blocks.values()];
  v.tail = strip;
}
