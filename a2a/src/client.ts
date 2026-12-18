// A small A2A 1.0 client for the JSON-RPC binding: read an Agent Card, send a message, follow a task.
// Method names and the A2A-Version header: https://a2a-protocol.org/latest/specification/ (read 18.12.2026).

import { A2A_VERSION, A2AError, isSettled } from "./a2a.ts";
import type { Task } from "./a2a.ts";
import type { Json } from "./mcp.ts";

let nextId = 0;

export async function a2aCall(url: string, method: string, params: Json, f: typeof fetch = fetch): Promise<Json> {
  const res = await f(url, {
    method: "POST",
    headers: { "content-type": "application/json", "a2a-version": A2A_VERSION },
    body: JSON.stringify({ jsonrpc: "2.0", id: ++nextId, method, params }),
  });
  const body = (await res.json()) as { result?: Json; error?: { code?: number; message?: string } };
  if (body.error) throw new A2AError(Number(body.error.code), String(body.error.message ?? "A2A error"));
  return body.result ?? {};
}

export async function fetchAgentCard(baseUrl: string, f: typeof fetch = fetch): Promise<Json> {
  const res = await f(`${baseUrl.replace(/\/+$/, "")}/.well-known/agent-card.json`);
  if (!res.ok) throw new Error(`No Agent Card at ${baseUrl} (HTTP ${res.status}).`);
  return (await res.json()) as Json;
}

/** The URL of the card's JSON-RPC interface for this protocol version. */
export function jsonRpcUrl(card: Json): string {
  const interfaces = Array.isArray(card.supportedInterfaces) ? (card.supportedInterfaces as Json[]) : [];
  const hit = interfaces.find((i) => i.protocolBinding === "JSONRPC" && i.protocolVersion === A2A_VERSION);
  if (!hit || typeof hit.url !== "string") throw new Error(`The card "${String(card.name)}" offers no JSONRPC ${A2A_VERSION} interface.`);
  return hit.url;
}

export async function waitForTask(
  url: string,
  id: string,
  o: { timeoutMs?: number; pollMs?: number; onState?: (task: Task) => void } = {},
  f: typeof fetch = fetch,
): Promise<Task> {
  const until = Date.now() + (o.timeoutMs ?? 30_000);
  let last = "";
  for (;;) {
    const task = (await a2aCall(url, "GetTask", { id }, f)) as unknown as Task;
    if (task.status.state !== last) {
      last = task.status.state;
      o.onState?.(task);
    }
    if (isSettled(task.status.state) || Date.now() >= until) return task;
    await new Promise((r) => setTimeout(r, o.pollMs ?? 200));
  }
}
