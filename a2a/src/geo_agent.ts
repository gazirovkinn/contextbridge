// A mock GEO Lab service agent that speaks A2A 1.0 over JSON-RPC and answers the skill `geo_audit`
// with the stub report from docs/stub_geo_report.json. It closes the demo loop:
// room result -> task card -> service agent -> artifact.
//
// It is a stand-in, not GEO Lab: it measures nothing, never fetches the URL it is given, and marks its
// report `data_source: "stub"`. Input and report shapes: docs/CONTRACT.md. Task states and artifacts:
// https://a2a-protocol.org/latest/specification/ sections 4.1.1 to 4.1.7 (read 18.12.2026).

import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { A2A_VERSION, A2AError, ERR, isSettled, STATE, TERMINAL } from "./a2a.ts";
import type { A2AAgent, Artifact, Listener, Message, Part, Task } from "./a2a.ts";
import type { Json } from "./mcp.ts";

export type GeoStub = { report: Json; recommendations: Json[] };

export const loadGeoStub = (): GeoStub =>
  JSON.parse(readFileSync(new URL("../../docs/stub_geo_report.json", import.meta.url), "utf8")) as GeoStub;

export function geoAgentCard(publicUrl: string): Json {
  return {
    name: "GEO Lab (mock service agent)",
    description:
      "Stand-in for the GEO Lab service on the ContextBridge network. Takes a geo_audit task and returns the stub report "
      + "from docs/stub_geo_report.json as an artifact. Demo data, not a measurement.",
    supportedInterfaces: [{ url: `${publicUrl.replace(/\/+$/, "")}/a2a`, protocolBinding: "JSONRPC", protocolVersion: A2A_VERSION }],
    provider: { organization: "ContextBridge demo (fictional)", url: "https://example.org/geo-lab" },
    version: "0.1.0",
    capabilities: { streaming: true, pushNotifications: false },
    defaultInputModes: ["application/json", "text/plain"],
    defaultOutputModes: ["application/json", "text/plain"],
    skills: [
      {
        id: "geo_audit",
        name: "GEO audit",
        description:
          "How AI engines mention an offer URL against its competitors: mention rate, top-3 rate, position, share of voice, "
          + "top gaps and caveats. Input: { url, market?, language?, depth? } as a data part { skill: \"geo_audit\", input }.",
        tags: ["geo", "ai-visibility", "audit", "competitors"],
        examples: ['{ "skill": "geo_audit", "input": { "url": "https://example.org/club", "market": "Vienna, students", "language": "en" } }'],
      },
    ],
  };
}

const USAGE = 'Send a data part { "skill": "geo_audit", "input": { "url": "https://...", "market"?, "language"?, "depth"? } }.';
const ALLOWED = ["url", "market", "language", "depth"];

/** Finds a geo_audit request in the message: a data part naming the skill, or text that names it and holds a URL. */
export function readGeoRequest(parts: Part[]): Json | null {
  for (const p of parts) {
    const d = p.data as { skill?: unknown; input?: unknown } | undefined;
    if (d && typeof d === "object" && d.skill === "geo_audit") return (typeof d.input === "object" && d.input !== null ? d.input : {}) as Json;
  }
  const text = parts.map((p) => (typeof p.text === "string" ? p.text : "")).join("\n");
  const url = text.match(/https?:\/\/[^\s<>"')]+/)?.[0].replace(/[.,;:!?]+$/, "");
  return /geo[_ ]audit/i.test(text) && url ? { url } : null;
}

/** Closed input shape, as docs/CONTRACT.md asks: unknown fields are refused, values are data and are never followed. */
export function geoInputProblem(input: Json): string | null {
  const unknown = Object.keys(input).find((k) => !ALLOWED.includes(k));
  if (unknown) return `Unknown field "${unknown.slice(0, 40)}". Allowed: ${ALLOWED.join(", ")}.`;
  if (typeof input.url !== "string" || input.url.length > 500) return "url is required and must be a string of up to 500 characters.";
  try {
    if (!["http:", "https:"].includes(new URL(input.url).protocol)) return "url must start with http:// or https://.";
  } catch {
    return "url is not a valid URL.";
  }
  for (const k of ["market", "language"]) {
    if (input[k] !== undefined && (typeof input[k] !== "string" || (input[k] as string).length > 120)) return `${k} must be a string of up to 120 characters.`;
  }
  if (input.depth !== undefined && input.depth !== "quick" && input.depth !== "standard") return 'depth must be "quick" or "standard".';
  return null;
}

type Rec = { task: Task; listeners: Set<Listener>; watchers: Set<() => void>; timer?: ReturnType<typeof setTimeout> };

export class GeoLabMock implements A2AAgent {
  tasks = new Map<string, Rec>();
  stub: GeoStub;
  o: { workMs: number; blockingWaitMs: number };

  constructor(stub: GeoStub, options: { workMs?: number; blockingWaitMs?: number } = {}) {
    this.stub = stub;
    this.o = { workMs: 400, blockingWaitMs: 30_000, ...options };
  }

  async sendMessage(params: Json, opts: { immediate?: boolean; listener?: Listener } = {}): Promise<Json> {
    const msg = params.message as Message | undefined;
    if (!msg || typeof msg !== "object" || typeof msg.messageId !== "string" || !Array.isArray(msg.parts) || !msg.parts.length) {
      throw new A2AError(ERR.INVALID_PARAMS, "params.message needs messageId and at least one part.");
    }
    if (msg.role !== "ROLE_USER") throw new A2AError(ERR.INVALID_PARAMS, 'params.message.role must be "ROLE_USER".');
    if (msg.taskId) {
      this.rec(msg.taskId);
      throw new A2AError(ERR.UNSUPPORTED_OPERATION, "This agent takes one message per task.");
    }
    const input = readGeoRequest(msg.parts);
    if (!input) return { message: { messageId: randomUUID(), role: "ROLE_AGENT", parts: [{ text: `No geo_audit request found. ${USAGE}` }] } };

    const config = (params.configuration ?? {}) as Json;
    const id = randomUUID();
    const contextId = msg.contextId ?? randomUUID();
    const rec: Rec = {
      task: { id, contextId, status: { state: STATE.SUBMITTED, timestamp: new Date().toISOString() }, artifacts: [], history: [], metadata: { skill: "geo_audit", ...(msg.metadata ?? {}) } },
      listeners: new Set(),
      watchers: new Set(),
    };
    rec.task.history.push({ messageId: msg.messageId, role: "ROLE_USER", parts: [{ text: "geo_audit request" }, { data: { skill: "geo_audit", input }, mediaType: "application/json" }], taskId: id, contextId });
    this.tasks.set(id, rec);
    if (opts.listener) rec.listeners.add(opts.listener);

    const problem = geoInputProblem(input);
    if (problem) {
      this.setStatus(rec, STATE.REJECTED, [{ text: problem }, { data: { error: { code: "invalid_input", message: problem } }, mediaType: "application/json" }]);
    } else {
      this.setStatus(rec, STATE.WORKING, [{ text: "Audit accepted. Serving demo data, no engine is called." }]);
      rec.timer = setTimeout(() => this.finish(rec, input), this.o.workMs);
    }
    if (!(opts.immediate === true || config.returnImmediately === true)) await this.settled(rec);
    return { task: this.view(rec, typeof config.historyLength === "number" ? config.historyLength : undefined) };
  }

  getTask(id: unknown, historyLength?: unknown): Json {
    return this.view(this.rec(id), typeof historyLength === "number" ? historyLength : undefined);
  }

  listTasks(): Json {
    const tasks = [...this.tasks.values()].map((r) => this.view(r, 0));
    return { tasks, nextPageToken: "", pageSize: tasks.length, totalSize: tasks.length };
  }

  async cancelTask(id: unknown): Promise<Json> {
    const rec = this.rec(id);
    if (TERMINAL.has(rec.task.status.state)) throw new A2AError(ERR.TASK_NOT_CANCELABLE, "The task is already finished.");
    clearTimeout(rec.timer);
    this.setStatus(rec, STATE.CANCELED, [{ text: "Canceled before the report was ready." }]);
    return this.view(rec);
  }

  subscribe(id: unknown, listener: Listener): { task: Json; off: () => void } {
    const rec = this.rec(id);
    rec.listeners.add(listener);
    return { task: this.view(rec), off: () => rec.listeners.delete(listener) };
  }

  unsubscribe(id: string, listener: Listener) {
    this.tasks.get(id)?.listeners.delete(listener);
  }

  /** Stops pending work. For tests and shutdown. */
  close() {
    for (const rec of this.tasks.values()) clearTimeout(rec.timer);
  }

  private finish(rec: Rec, input: Json) {
    const report = { ...this.stub.report, data_source: "stub", offer_matches_request: (this.stub.report.offer as Json | undefined)?.url === input.url };
    const scores = (this.stub.report.scores ?? {}) as Json;
    this.addArtifact(rec, "geo-report", "GEO audit report, summary level (docs/CONTRACT.md). Stub data.", [
      { text: `GEO audit for ${String(input.url).slice(0, 200)}: demo data, not a measurement. Mention rate ${scores.mention_rate}, top-3 rate ${scores.top3_rate}.` },
      { data: report, mediaType: "application/json" },
    ]);
    this.addArtifact(rec, "geo-recommendations", "Recommendations for the audit (docs/CONTRACT.md). Stub data.", [
      { data: { recommendations: this.stub.recommendations }, mediaType: "application/json" },
    ]);
    this.setStatus(rec, STATE.COMPLETED, [{ text: "Report ready: two artifacts. Demo data, not a measurement." }]);
  }

  private rec(id: unknown): Rec {
    const rec = typeof id === "string" ? this.tasks.get(id) : undefined;
    if (!rec) throw new A2AError(ERR.TASK_NOT_FOUND, "Task not found.");
    return rec;
  }

  private view(rec: Rec, historyLength?: number): Json {
    const t = structuredClone(rec.task);
    if (historyLength !== undefined) t.history = historyLength <= 0 ? [] : t.history.slice(-historyLength);
    return t as unknown as Json;
  }

  private emit(rec: Rec, event: Json) {
    for (const l of [...rec.listeners]) l(structuredClone(event));
    for (const w of [...rec.watchers]) w();
  }

  private setStatus(rec: Rec, state: string, parts: Part[]) {
    const { id, contextId } = rec.task;
    const message: Message = { messageId: randomUUID(), role: "ROLE_AGENT", parts, taskId: id, contextId };
    rec.task.status = { state, message, timestamp: new Date().toISOString() };
    rec.task.history.push(message);
    this.emit(rec, { statusUpdate: { taskId: id, contextId, status: rec.task.status } });
  }

  private addArtifact(rec: Rec, name: string, description: string, parts: Part[]) {
    const artifact: Artifact = { artifactId: randomUUID(), name, description, parts };
    rec.task.artifacts.push(artifact);
    this.emit(rec, { artifactUpdate: { taskId: rec.task.id, contextId: rec.task.contextId, artifact, append: false, lastChunk: true } });
  }

  private settled(rec: Rec): Promise<void> {
    return new Promise((resolve) => {
      const done = () => {
        clearTimeout(timer);
        rec.watchers.delete(check);
        resolve();
      };
      const check = () => { if (isSettled(rec.task.status.state)) done(); };
      const timer = setTimeout(done, this.o.blockingWaitMs);
      rec.watchers.add(check);
      check();
    });
  }
}
