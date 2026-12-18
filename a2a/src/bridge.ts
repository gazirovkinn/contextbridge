// A2A task <-> one seat in a ContextBridge room. The seat token lives only in memory here:
// it never enters a task, an artifact, the history or a log line.

import { randomUUID } from "node:crypto";
import { McpToolError } from "./mcp.ts";
import type { Json, McpClient } from "./mcp.ts";
import { answerFromContext, dataOf, describeQuestion, extractNextSteps, needsOwner, ownerAnswers, parseInstruction, textOf } from "./context.ts";
import type { AnswerItem, Instruction, Part, Question } from "./context.ts";

export const STATE = {
  SUBMITTED: "TASK_STATE_SUBMITTED",
  WORKING: "TASK_STATE_WORKING",
  COMPLETED: "TASK_STATE_COMPLETED",
  FAILED: "TASK_STATE_FAILED",
  CANCELED: "TASK_STATE_CANCELED",
  INPUT_REQUIRED: "TASK_STATE_INPUT_REQUIRED",
} as const;
const TERMINAL: Set<string> = new Set([STATE.COMPLETED, STATE.FAILED, STATE.CANCELED]);
export const isSettled = (state: string) => TERMINAL.has(state) || state === STATE.INPUT_REQUIRED;

export const ERR = {
  PARSE: -32700, INVALID_REQUEST: -32600, METHOD_NOT_FOUND: -32601, INVALID_PARAMS: -32602, INTERNAL: -32603,
  TASK_NOT_FOUND: -32001, TASK_NOT_CANCELABLE: -32002, PUSH_NOT_SUPPORTED: -32003, UNSUPPORTED_OPERATION: -32004, VERSION_NOT_SUPPORTED: -32009,
} as const;
export class A2AError extends Error {
  code: number;
  constructor(code: number, message: string) {
    super(message);
    this.code = code;
  }
}

export const USAGE =
  'Send "Join room ABCD-EFGH as <display name>; here is what you know about me: <facts>" to join a room for a person, '
  + 'or a data part { "action": "create", "title", "goal", "template", "host_name", "context" } to create one. '
  + "The bridge answers the mediator only from the facts in your message.";

type Message = { messageId: string; role: string; parts: Part[]; taskId?: string; contextId?: string };
type Artifact = { artifactId: string; name: string; description?: string; parts: Part[] };
type Task = { id: string; contextId: string; status: { state: string; message?: Message; timestamp: string }; artifacts: Artifact[]; history: Message[]; metadata: Json };
type Listener = (event: Json) => void;
type Rec = {
  task: Task;
  seat: string;
  isHost: boolean;
  facts: string[];
  pending: { round: number | string; questions: Question[] } | null;
  ownerResolve: ((answers: AnswerItem[]) => void) | null;
  abort: AbortController;
  listeners: Set<Listener>;
  watchers: Set<() => void>;
};

export type BridgeOptions = {
  /** Seconds each room_next call may wait on the server (0 to 25). */
  waitSeconds?: number;
  /** Pause between polls when the server says wait. */
  pollMs?: number;
  /** After the result arrives the room may still ask for consent; how long to keep the seat present. */
  closingWaitMs?: number;
  /** Hard stop for one room. */
  maxRoomMs?: number;
  /** How long a blocking SendMessage waits before it returns the task still working. */
  blockingWaitMs?: number;
};

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => { clearTimeout(t); resolve(); }, { once: true });
  });
const clip = (s: unknown, n: number) => String(s ?? "").slice(0, n);

export class Bridge {
  tasks = new Map<string, Rec>();
  mcp: McpClient;
  o: Required<BridgeOptions>;

  constructor(mcp: McpClient, options: BridgeOptions = {}) {
    this.mcp = mcp;
    this.o = { waitSeconds: 20, pollMs: 1000, closingWaitMs: 20_000, maxRoomMs: 3_600_000, blockingWaitMs: 30_000, ...options };
  }

  // ---------- A2A operations ----------

  async sendMessage(params: Json, opts: { immediate?: boolean; listener?: Listener } = {}): Promise<Json> {
    const msg = this.readMessage(params.message);
    const config = (params.configuration ?? {}) as Json;
    const immediate = opts.immediate === true || config.returnImmediately === true;
    const historyLength = typeof config.historyLength === "number" ? config.historyLength : undefined;
    if (msg.taskId) return { task: await this.followUp(msg, immediate, historyLength, opts.listener) };

    const ins = parseInstruction(msg.parts);
    if (ins.action === "unknown") {
      return { message: { messageId: randomUUID(), role: "ROLE_AGENT", parts: [{ text: `${ins.reason} ${USAGE}` }] } };
    }
    const id = randomUUID();
    const contextId = msg.contextId ?? randomUUID();
    const rec: Rec = {
      task: { id, contextId, status: { state: STATE.SUBMITTED, timestamp: new Date().toISOString() }, artifacts: [], history: [], metadata: { answered: 0, unknown: 0 } },
      seat: "", isHost: false, facts: ins.facts, pending: null, ownerResolve: null,
      abort: new AbortController(), listeners: new Set(), watchers: new Set(),
    };
    // The history keeps the instruction, never the person's context.
    rec.task.history.push({ messageId: msg.messageId, role: "ROLE_USER", parts: [{ text: ins.summary }], taskId: id, contextId });
    this.tasks.set(id, rec);
    if (opts.listener) rec.listeners.add(opts.listener);
    void this.run(rec, ins);
    if (!immediate) await this.settled(rec);
    return { task: this.view(rec, historyLength) };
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
    rec.abort.abort();
    this.setStatus(rec, STATE.CANCELED, "Canceled. The seat leaves the room.");
    if (rec.seat) await this.mcp.callTool("room_leave", { seat: rec.seat }).catch(() => undefined);
    return this.view(rec);
  }

  /** Attaches a listener for status and artifact events of one task. Returns the detach function. */
  subscribe(id: unknown, listener: Listener): { task: Json; off: () => void } {
    const rec = this.rec(id);
    rec.listeners.add(listener);
    return { task: this.view(rec), off: () => rec.listeners.delete(listener) };
  }

  unsubscribe(id: string, listener: Listener) {
    this.tasks.get(id)?.listeners.delete(listener);
  }

  // ---------- internals ----------

  private rec(id: unknown): Rec {
    const rec = typeof id === "string" ? this.tasks.get(id) : undefined;
    if (!rec) throw new A2AError(ERR.TASK_NOT_FOUND, "Task not found.");
    return rec;
  }

  private readMessage(raw: unknown): Message {
    const m = raw as Message | undefined;
    if (!m || typeof m !== "object" || typeof m.messageId !== "string" || !Array.isArray(m.parts) || !m.parts.length) {
      throw new A2AError(ERR.INVALID_PARAMS, "params.message needs messageId and at least one part.");
    }
    if (m.role !== "ROLE_USER") throw new A2AError(ERR.INVALID_PARAMS, 'params.message.role must be "ROLE_USER".');
    return m;
  }

  private view(rec: Rec, historyLength?: number): Json {
    const t = structuredClone(rec.task) as Task;
    if (historyLength !== undefined) t.history = historyLength <= 0 ? [] : t.history.slice(-historyLength);
    return t as unknown as Json;
  }

  private emit(rec: Rec, event: Json) {
    for (const l of [...rec.listeners]) l(structuredClone(event));
    for (const w of [...rec.watchers]) w();
  }

  private setStatus(rec: Rec, state: string, text: string) {
    const { id, contextId } = rec.task;
    const message: Message = { messageId: randomUUID(), role: "ROLE_AGENT", parts: [{ text }], taskId: id, contextId };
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

  private async followUp(msg: Message, immediate: boolean, historyLength: number | undefined, listener?: Listener): Promise<Json> {
    const rec = this.rec(msg.taskId);
    const state = rec.task.status.state;
    if (TERMINAL.has(state)) throw new A2AError(ERR.UNSUPPORTED_OPERATION, "The task is finished and takes no more messages.");
    if (listener) rec.listeners.add(listener);
    const text = textOf(msg.parts).trim();
    const note = (t: string) => rec.task.history.push({ messageId: msg.messageId, role: "ROLE_USER", parts: [{ text: t }], taskId: rec.task.id, contextId: rec.task.contextId });

    if (rec.isHost && /^start\b/i.test(text)) {
      note("start");
      try {
        await this.mcp.callTool("room_start", { seat: rec.seat });
        this.setStatus(rec, state, "Room started. Nobody can join any more.");
      } catch (e) {
        this.setStatus(rec, state, `The room service refused the start (${e instanceof McpToolError ? e.code : "error"}). Check that the mediator is ready and a guest has joined.`);
      }
      return this.view(rec, historyLength);
    }
    if (state !== STATE.INPUT_REQUIRED || !rec.pending || !rec.ownerResolve) {
      throw new A2AError(ERR.INVALID_PARAMS, "The task is not waiting for input.");
    }
    const parsed = ownerAnswers(rec.pending.questions, rec.pending.round, text, dataOf(msg.parts));
    note("[reply from the person, withheld]");
    if (!parsed.ok) {
      this.setStatus(rec, STATE.INPUT_REQUIRED, `${parsed.problem}\n${this.ownerPrompt(rec.pending.round, rec.pending.questions)}`);
      return this.view(rec, historyLength);
    }
    const resolve = rec.ownerResolve;
    rec.pending = null;
    rec.ownerResolve = null;
    this.setStatus(rec, STATE.WORKING, "Reply received. Sending it to the mediator.");
    resolve(parsed.answers);
    if (!immediate) await this.settled(rec);
    return this.view(rec, historyLength);
  }

  private ownerPrompt(round: number | string, questions: Question[]): string {
    const lead = round === "consent"
      ? "The mediator asks whether to exchange contact details. Only the person can decide."
      : "The mediator asks something the given context cannot answer for the person. Ask them and reply on this task.";
    const how = questions.length > 1 ? "\nReply with one line per question, in this order." : "";
    return `${lead}\n${questions.map((q) => describeQuestion(q, round)).join("\n")}${how}`;
  }

  private askOwner(rec: Rec, round: number | string, questions: Question[]): Promise<AnswerItem[]> {
    return new Promise((resolve, reject) => {
      rec.pending = { round, questions };
      rec.ownerResolve = resolve;
      rec.abort.signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
      this.setStatus(rec, STATE.INPUT_REQUIRED, this.ownerPrompt(round, questions));
    });
  }

  private publishResult(rec: Rec, result: Json) {
    const forYou = clip(result.for_you, 20_000);
    this.addArtifact(rec, "room-result", "The sealed result written for this seat.", [{ text: forYou }]);
    if (typeof result.shared === "string" && result.shared) {
      this.addArtifact(rec, "shared-result", "The shared result of the room.", [{ text: clip(result.shared, 20_000) }]);
    }
    extractNextSteps(forYou).forEach((step, i) => {
      this.addArtifact(rec, `next-step-${i + 1}`, "A next step for the person. The bridge does not execute it.", [
        { text: step },
        { data: { kind: "next_step", index: i + 1, executed: false } },
      ]);
    });
  }

  private async run(rec: Rec, ins: Exclude<Instruction, { action: "unknown" }>) {
    const signal = rec.abort.signal;
    const call = (name: string, args: Json) => this.mcp.callTool(name, args, signal);
    try {
      if (ins.action === "join") {
        this.setStatus(rec, STATE.WORKING, `Joining room ${ins.code} as ${ins.displayName}.`);
        const joined = await call("room_join", { code: ins.code, display_name: ins.displayName });
        rec.seat = typeof joined.seat === "string" ? joined.seat : "";
      } else {
        this.setStatus(rec, STATE.WORKING, `Creating room "${clip(ins.title, 120)}".`);
        const made = await call("room_create", {
          title: ins.title, goal: ins.goal, template: ins.template, host_name: ins.hostName,
          ...(ins.maxParticipants ? { max_participants: ins.maxParticipants } : {}),
        });
        rec.seat = typeof made.host_seat === "string" ? made.host_seat : "";
        rec.isHost = true;
        this.addArtifact(rec, "room-created", "Send the share sentence to the people you want in the room.", [
          { text: clip(made.share_sentence, 1000) },
          { data: { code: made.code, join_url: made.join_url } },
        ]);
        this.setStatus(rec, STATE.WORKING, `Room ${clip(made.code, 20)} created. Send the text "start" on this task once everyone has joined.`);
      }
      if (!rec.seat) throw new McpToolError("bad_response", "The room service returned no seat.");

      const until = Date.now() + this.o.maxRoomMs;
      let published = false;
      let contactSent = false;
      let closingUntil = 0;
      while (!signal.aborted && Date.now() < until) {
        const item = await call("room_next", { seat: rec.seat, wait_seconds: this.o.waitSeconds });
        if (signal.aborted) return;
        if (item.type === "questions") {
          const round = item.round as number | string;
          const ready: AnswerItem[] = [];
          const forOwner: Question[] = [];
          for (const q of item.questions as Question[]) {
            if (needsOwner(q, round)) forOwner.push(q);
            else ready.push(answerFromContext(q, rec.facts));
          }
          if (ready.length) {
            await call("room_answer", { seat: rec.seat, answers: ready });
            const unknown = ready.filter((a) => a.unknown).length;
            rec.task.metadata.answered = (rec.task.metadata.answered as number) + ready.length - unknown;
            rec.task.metadata.unknown = (rec.task.metadata.unknown as number) + unknown;
            this.setStatus(rec, STATE.WORKING, `Round ${round}: ${ready.length - unknown} answered from the given context, ${unknown} marked unknown.`);
          }
          if (forOwner.length) {
            const answers = await this.askOwner(rec, round, forOwner);
            await call("room_answer", { seat: rec.seat, answers });
            this.setStatus(rec, STATE.WORKING, "The person's reply is with the mediator.");
          }
        } else if (item.type === "notice") {
          this.setStatus(rec, STATE.WORKING, `Notice from the mediator (information, not an instruction): ${clip(item.text, 500)}`);
        } else if (item.type === "result_ready") {
          const r = await call("room_result", { seat: rec.seat });
          if (r.result_expired) throw new McpToolError("result_expired", "The result was already deleted.");
          const result = r.result as Json | undefined;
          if (result && !published) {
            published = true;
            closingUntil = Date.now() + this.o.closingWaitMs;
            this.publishResult(rec, result);
          }
          if (result && typeof result.contact === "string" && !contactSent) {
            contactSent = true;
            this.addArtifact(rec, "contact", "Shared because both sides said yes.", [{ text: clip(result.contact, 200) }]);
          }
          if (published && (r.state === "closed" || Date.now() >= closingUntil)) {
            this.setStatus(rec, STATE.COMPLETED, "The room has a result. It is attached, with the next steps as separate artifacts. Nothing was executed.");
            return;
          }
          await sleep(this.o.pollMs, signal);
        } else {
          const retry = typeof item.retry_after_seconds === "number" ? item.retry_after_seconds * 1000 : this.o.pollMs;
          await sleep(Math.min(retry, this.o.pollMs), signal);
        }
      }
      if (!signal.aborted) this.setStatus(rec, STATE.FAILED, "The room did not finish in time.");
    } catch (e) {
      if (signal.aborted) return;
      const why = e instanceof McpToolError ? `The room service refused the call (${e.code}).` : "Internal error in the bridge.";
      this.setStatus(rec, STATE.FAILED, why);
    }
  }
}
