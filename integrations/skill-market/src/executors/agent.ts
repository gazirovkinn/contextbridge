// A small A2A 1.0 service agent for one deterministic skill, served by a2a/src/server.ts (createA2AServer).
// It takes one message per task with a data part { skill, input } (and, from this integration, { work_order }),
// checks the input against the skill's closed shape, runs the skill, and completes the task with artifacts.
// It never fetches a URL and never runs code from its input: the input is data, read by fixed rules.
// Task shapes and states: https://a2a-protocol.org/latest/specification/ section 4.1 (as a2a/src/a2a.ts, read 18.12.2026).

import { randomUUID } from "node:crypto";
import { A2A_VERSION, A2AError, ERR, STATE, TERMINAL } from "../../../../a2a/src/a2a.ts";
import type { A2AAgent, Artifact, Listener, Message, Part, Task } from "../../../../a2a/src/a2a.ts";
import type { Json } from "../../../../a2a/src/mcp.ts";

export type SkillOutput = { summary: string; data: Json; name: string; description: string };
export type Skill = {
  id: string;
  name: string;
  description: string;
  tags: string[];
  example: string;
  /** Closed shape check. Returns a problem in plain words, or null. */
  check(input: Json): string | null;
  run(input: Json): SkillOutput;
};

export const MAX_MESSAGE_CHARS = 200_000;

export function skillAgentCard(skill: Skill, o: { publicUrl: string; seller: string }): Json {
  return {
    name: `${skill.name} (skill-market executor, fictional seller)`,
    description: `${skill.description} Deterministic rules, no model. Never fetches a URL and never runs code from its input.`,
    supportedInterfaces: [{ url: `${o.publicUrl.replace(/\/+$/, "")}/a2a`, protocolBinding: "JSONRPC", protocolVersion: A2A_VERSION }],
    provider: { organization: o.seller, url: "https://example.org/skill-market" },
    version: "0.1.0",
    capabilities: { streaming: false, pushNotifications: false },
    defaultInputModes: ["application/json"],
    defaultOutputModes: ["application/json", "text/plain"],
    skills: [{ id: skill.id, name: skill.name, description: skill.description, tags: skill.tags, examples: [skill.example] }],
  };
}

/** The { skill, input } data part for this skill, or null. */
export function readSkillCall(parts: Part[], skillId: string): Json | null {
  for (const p of parts) {
    const d = p.data as { skill?: unknown; input?: unknown } | undefined;
    if (d && typeof d === "object" && d.skill === skillId) return (typeof d.input === "object" && d.input !== null && !Array.isArray(d.input) ? d.input : {}) as Json;
  }
  return null;
}

export class SkillAgent implements A2AAgent {
  skill: Skill;
  tasks = new Map<string, Task>();

  constructor(skill: Skill) {
    this.skill = skill;
  }

  async sendMessage(params: Json): Promise<Json> {
    const msg = params.message as Message | undefined;
    if (!msg || typeof msg !== "object" || typeof msg.messageId !== "string" || !Array.isArray(msg.parts) || !msg.parts.length) {
      throw new A2AError(ERR.INVALID_PARAMS, "params.message needs messageId and at least one part.");
    }
    if (msg.role !== "ROLE_USER") throw new A2AError(ERR.INVALID_PARAMS, 'params.message.role must be "ROLE_USER".');
    if (msg.taskId) throw new A2AError(ERR.UNSUPPORTED_OPERATION, "This agent takes one message per task.");
    if (JSON.stringify(msg.parts).length > MAX_MESSAGE_CHARS) throw new A2AError(ERR.INVALID_PARAMS, `The message is larger than ${MAX_MESSAGE_CHARS} characters.`);
    const input = readSkillCall(msg.parts, this.skill.id);
    if (!input) return { message: { messageId: randomUUID(), role: "ROLE_AGENT", parts: [{ text: `No ${this.skill.id} call found. Send a data part { "skill": "${this.skill.id}", "input": {...} }.` }] } };

    const id = randomUUID();
    const contextId = msg.contextId ?? randomUUID();
    const workOrder = msg.parts.map((p) => (p.data as Json | undefined)?.work_order).find((w) => w !== undefined);
    const task: Task = {
      id, contextId,
      status: { state: STATE.SUBMITTED, timestamp: new Date().toISOString() },
      artifacts: [],
      history: [{ messageId: msg.messageId, role: "ROLE_USER", taskId: id, contextId, parts: [{ text: `${this.skill.id} request` }, { data: { skill: this.skill.id, input_fields: Object.keys(input), work_order_attached: workOrder !== undefined }, mediaType: "application/json" }] }],
      metadata: { skill: this.skill.id, ...(msg.metadata ?? {}) },
    };
    this.tasks.set(id, task);
    const problem = this.skill.check(input);
    if (problem) {
      this.status(task, STATE.REJECTED, [{ text: problem }, { data: { error: { code: "invalid_input", message: problem } }, mediaType: "application/json" }]);
      return { task: structuredClone(task) };
    }
    this.status(task, STATE.WORKING, [{ text: "Running by fixed rules, no model." }]);
    try {
      const out = this.skill.run(input);
      const artifact: Artifact = { artifactId: randomUUID(), name: out.name, description: out.description, parts: [{ text: out.summary }, { data: out.data, mediaType: "application/json" }] };
      task.artifacts.push(artifact);
      this.status(task, STATE.COMPLETED, [{ text: "Done: one artifact." }]);
    } catch {
      this.status(task, STATE.FAILED, [{ text: "The skill failed on this input." }]);
    }
    return { task: structuredClone(task) };
  }

  getTask(id: unknown): Json {
    return structuredClone(this.get(id)) as unknown as Json;
  }

  listTasks(): Json {
    const tasks = [...this.tasks.values()].map((t) => ({ ...structuredClone(t), history: [] }));
    return { tasks, nextPageToken: "", pageSize: tasks.length, totalSize: tasks.length };
  }

  async cancelTask(id: unknown): Promise<Json> {
    const t = this.get(id);
    if (TERMINAL.has(t.status.state)) throw new A2AError(ERR.TASK_NOT_CANCELABLE, "The task is already finished.");
    this.status(t, STATE.CANCELED, [{ text: "Canceled." }]);
    return structuredClone(t) as unknown as Json;
  }

  subscribe(id: unknown, _listener: Listener): { task: Json; off: () => void } {
    return { task: this.getTask(id), off: () => {} };
  }

  unsubscribe() {}

  private get(id: unknown): Task {
    const t = typeof id === "string" ? this.tasks.get(id) : undefined;
    if (!t) throw new A2AError(ERR.TASK_NOT_FOUND, "Task not found.");
    return t;
  }

  private status(t: Task, state: string, parts: Part[]) {
    const message: Message = { messageId: randomUUID(), role: "ROLE_AGENT", parts, taskId: t.id, contextId: t.contextId };
    t.status = { state, message, timestamp: new Date().toISOString() };
    t.history.push(message);
  }
}

// ---------- small closed-shape helpers shared by the skills ----------

export const isObj = (v: unknown): v is Json => typeof v === "object" && v !== null && !Array.isArray(v);
export function unknownField(v: Json, allowed: string[]): string | null {
  const k = Object.keys(v).find((x) => !allowed.includes(x));
  return k === undefined ? null : `Unknown field "${k.slice(0, 40)}". Allowed: ${allowed.join(", ")}.`;
}
