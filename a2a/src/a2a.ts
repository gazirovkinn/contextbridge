// Shared A2A 1.0 names: task states, roles, JSON-RPC error codes, object shapes.
// Checked on 18.12.2026 against https://a2a-protocol.org/latest/specification/ (sections 4.1 data model,
// 5.4 errors, 9 JSON-RPC binding) and https://raw.githubusercontent.com/a2aproject/A2A/main/specification/a2a.proto
// JSON field names are camelCase, enum values are written by name (TASK_STATE_*, ROLE_*).

import type { Json } from "./mcp.ts";

export const A2A_VERSION = "1.0";

export const STATE = {
  SUBMITTED: "TASK_STATE_SUBMITTED",
  WORKING: "TASK_STATE_WORKING",
  COMPLETED: "TASK_STATE_COMPLETED",
  FAILED: "TASK_STATE_FAILED",
  CANCELED: "TASK_STATE_CANCELED",
  INPUT_REQUIRED: "TASK_STATE_INPUT_REQUIRED",
  REJECTED: "TASK_STATE_REJECTED",
} as const;
export const TERMINAL: Set<string> = new Set([STATE.COMPLETED, STATE.FAILED, STATE.CANCELED, STATE.REJECTED]);
/** Terminal, or waiting for the person: the point where a blocking call or a stream ends. */
export const isSettled = (state: string) => TERMINAL.has(state) || state === STATE.INPUT_REQUIRED;

// The A2A codes -32001 to -32009 are as the spec's error table lists them (section 5.4).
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

/** A Part holds exactly one of text, raw, url, data. `data` is any JSON value (google.protobuf.Value). */
export type Part = { text?: string; data?: unknown; mediaType?: string; filename?: string; metadata?: Json };
export type Message = { messageId: string; role: "ROLE_USER" | "ROLE_AGENT"; parts: Part[]; taskId?: string; contextId?: string; metadata?: Json };
export type Artifact = { artifactId: string; name?: string; description?: string; parts: Part[]; metadata?: Json };
export type Task = {
  id: string;
  contextId: string;
  status: { state: string; message?: Message; timestamp: string };
  artifacts: Artifact[];
  history: Message[];
  metadata: Json;
};

export type Listener = (event: Json) => void;

/** What the HTTP front needs from an agent. The room bridge and the mock GEO Lab agent both implement it. */
export type A2AAgent = {
  sendMessage(params: Json, opts?: { immediate?: boolean; listener?: Listener }): Promise<Json>;
  getTask(id: unknown, historyLength?: unknown): Json;
  listTasks(): Json;
  cancelTask(id: unknown): Promise<Json>;
  subscribe(id: unknown, listener: Listener): { task: Json; off: () => void };
  unsubscribe(id: string, listener: Listener): void;
};
