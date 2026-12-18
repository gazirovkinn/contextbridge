// A scripted stand-in for the ContextBridge Rooms MCP endpoint. Fictional data only.

import http from "node:http";
import type { AddressInfo } from "node:net";

type Json = Record<string, unknown>;
export const SEAT = "seat_FICTIONAL_TOKEN_0123456789abcdef";
export const HOST_SEAT = "host_FICTIONAL_TOKEN_0123456789abcdef";

export type MockScript = {
  /** Items room_next hands out in order. A questions item stays until all its ids are answered. */
  next: Json[];
  /** What room_result returns once the script reached result_ready. */
  result?: Json;
  /** Tool name -> error code: the tool answers with isError. */
  refuse?: Record<string, string>;
};

export type Mock = { url: string; calls: { name: string; args: Json }[]; close: () => Promise<void> };

export async function startMockRooms(script: MockScript): Promise<Mock> {
  const calls: { name: string; args: Json }[] = [];
  const queue = structuredClone(script.next);
  const answered = new Set<string>();

  const tool = (name: string, args: Json): Json => {
    switch (name) {
      case "contextbridge_help":
        return { how: "A neutral mediator interviews each agent.", next: "Call room_join." };
      case "room_join":
        return { seat: SEAT, seat_id: "s_abc123", room: { code: args.code, title: "Fictional room", goal: "Test", template: "open" }, agent_instructions: "Answer only from your owner's data." };
      case "room_create":
        return { code: "WXYZ2345", join_url: "https://example.invalid/join.html?code=WXYZ2345", host_seat: HOST_SEAT, host_seat_id: "s_host01", mediator_needed: true, share_sentence: 'Join my ContextBridge room "Fictional room".' };
      case "room_start":
        return { state: "running" };
      case "room_leave":
        return { ok: true };
      case "room_answer": {
        const list = (args.answers as Json[] | undefined) ?? [];
        for (const a of list) answered.add(String(a.question_id));
        return { ok: true, accepted: list.length, remaining: 0 };
      }
      case "room_next": {
        for (;;) {
          const head = queue[0];
          if (!head) return { type: "wait", retry_after_seconds: 0 };
          if (head.type === "questions") {
            const open = (head.questions as Json[]).filter((q) => !answered.has(String(q.id)));
            if (open.length) return { ...head, questions: open };
            queue.shift();
            continue;
          }
          if (head.type === "result_ready") return head;
          return queue.shift() as Json;
        }
      }
      case "room_result":
        return script.result ?? { state: "running" };
    }
    return { error: { code: "not_found", message: "No such tool." } };
  };

  const server = http.createServer((req, res) => {
    let raw = "";
    req.on("data", (c) => (raw += c));
    req.on("end", () => {
      const m = JSON.parse(raw) as { id: number; params: { name: string; arguments: Json } };
      const { name, arguments: args } = m.params;
      calls.push({ name, args });
      const refused = script.refuse?.[name];
      const out = refused ? { error: { code: refused, message: "Refused by the script." } } : tool(name, args);
      const result: Json = { content: [{ type: "text", text: JSON.stringify(out) }], structuredContent: out };
      if (refused) result.isError = true;
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ jsonrpc: "2.0", id: m.id, result }));
    });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const { port } = server.address() as AddressInfo;
  return { url: `http://127.0.0.1:${port}/mcp`, calls, close: () => new Promise((r) => { server.closeAllConnections(); server.close(() => r()); }) };
}
