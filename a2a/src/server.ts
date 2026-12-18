// HTTP front: the Agent Card and the A2A 1.0 JSON-RPC binding (PascalCase methods, SSE for streams).

import http from "node:http";
import { A2AError, Bridge, ERR, isSettled } from "./bridge.ts";
import type { Json } from "./mcp.ts";

const MAX_BODY = 256 * 1024;
const SUPPORTED_VERSIONS = ["1.0"];

export function agentCard(publicUrl: string): Json {
  return {
    name: "ContextBridge Rooms A2A bridge (prototype)",
    description:
      "Lets an A2A client send a representative into a ContextBridge room. The bridge joins over MCP, answers the neutral mediator "
      + "only from the context in the client's message, and returns the sealed result and the person's next steps as artifacts.",
    supportedInterfaces: [{ url: `${publicUrl.replace(/\/+$/, "")}/a2a`, protocolBinding: "JSONRPC", protocolVersion: "1.0" }],
    version: "0.1.0",
    capabilities: { streaming: true, pushNotifications: false },
    defaultInputModes: ["text/plain", "application/json"],
    defaultOutputModes: ["text/plain", "application/json"],
    skills: [
      {
        id: "create-room",
        name: "Create a room",
        description: "Creates a room with a title, a goal and a template and returns the room code, the join link and a share sentence.",
        tags: ["contextbridge", "room", "host"],
        examples: ['{ "action": "create", "title": "Weekend project", "goal": "Find what we should build", "template": "open", "host_name": "Alex Example" }'],
      },
      {
        id: "join-room",
        name: "Join a room on behalf of a person",
        description: "Joins a room as the person and answers the mediator's questions only from the facts in the message. Unknown stays unknown; permissions and consent go back to the person as input-required.",
        tags: ["contextbridge", "room", "representative"],
        examples: ["Join room ABCD-EFGH as Alex Example; here is what you know about me: I build MCP servers. I am free on weekends."],
      },
      {
        id: "report-result",
        name: "Report the result",
        description: "When the room has a result, the task completes with the sealed result as an artifact and each next step as its own artifact. Nothing is executed.",
        tags: ["contextbridge", "result", "next-steps"],
      },
    ],
  };
}

const rpcResult = (id: unknown, result: unknown) => JSON.stringify({ jsonrpc: "2.0", id, result });
const rpcError = (id: unknown, code: number, message: string) => JSON.stringify({ jsonrpc: "2.0", id: id ?? null, error: { code, message } });

function readBody(req: http.IncomingMessage): Promise<string> {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks: Buffer[] = [];
    req.on("data", (c: Buffer) => {
      size += c.length;
      if (size > MAX_BODY) {
        reject(new A2AError(ERR.INVALID_REQUEST, "Request too large."));
        req.destroy();
      } else chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

export function createBridgeServer(bridge: Bridge, opts: { publicUrl: string }): http.Server {
  const json = (res: http.ServerResponse, status: number, body: string) => {
    res.writeHead(status, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff" });
    res.end(body);
  };

  /** Streams events until the task settles (terminal, or waiting for the person). */
  const stream = (req: http.IncomingMessage, res: http.ServerResponse, id: unknown, start: (listener: (e: Json) => void) => Promise<Json> | Json) => {
    const queue: Json[] = [];
    let live = false;
    let taskId = "";
    const finish = () => {
      if (taskId) bridge.unsubscribe(taskId, listener);
      res.end();
    };
    const write = (event: Json) => {
      res.write(`data: ${rpcResult(id, event)}\n\n`);
      const state = ((event.statusUpdate as Json | undefined)?.status as Json | undefined)?.state;
      if (typeof state === "string" && isSettled(state)) finish();
    };
    const listener = (event: Json) => (live ? write(event) : queue.push(event));
    return Promise.resolve()
      .then(() => start(listener))
      .then((first) => {
        res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-store", connection: "keep-alive" });
        const task = first.task as Json | undefined;
        if (!task) {
          res.write(`data: ${rpcResult(id, first)}\n\n`);
          return void res.end();
        }
        taskId = String(task.id);
        req.on("close", () => bridge.unsubscribe(taskId, listener));
        res.write(`data: ${rpcResult(id, { task })}\n\n`);
        live = true;
        for (const e of queue.splice(0)) if (!res.writableEnded) write(e);
        if (!res.writableEnded && isSettled(String((task.status as Json).state)) && !queue.length) {
          // Settled before the stream opened and nothing queued: the first event already says so.
          const now = bridge.getTask(taskId) as Json;
          if (isSettled(String((now.status as Json).state))) finish();
        }
      });
  };

  return http.createServer(async (req, res) => {
    const path = (req.url ?? "/").split("?")[0];
    if (req.method === "GET" && path === "/.well-known/agent-card.json") return json(res, 200, JSON.stringify(agentCard(opts.publicUrl)));
    if (path !== "/a2a") return json(res, 404, JSON.stringify({ error: "not_found" }));
    if (req.method !== "POST") {
      res.setHeader("allow", "POST");
      return json(res, 405, JSON.stringify({ error: "method_not_allowed" }));
    }
    let id: unknown = null;
    try {
      const raw = await readBody(req);
      let m: Json;
      try {
        m = JSON.parse(raw) as Json;
      } catch {
        return json(res, 200, rpcError(null, ERR.PARSE, "Parse error."));
      }
      if (!m || typeof m !== "object" || m.jsonrpc !== "2.0" || typeof m.method !== "string" || !(typeof m.id === "string" || typeof m.id === "number")) {
        return json(res, 200, rpcError(null, ERR.INVALID_REQUEST, "Invalid request."));
      }
      id = m.id;
      const version = req.headers["a2a-version"];
      if (typeof version === "string" && !SUPPORTED_VERSIONS.includes(version.trim())) {
        return json(res, 200, rpcError(id, ERR.VERSION_NOT_SUPPORTED, `Version not supported. This agent speaks ${SUPPORTED_VERSIONS.join(", ")}.`));
      }
      const params = (typeof m.params === "object" && m.params !== null && !Array.isArray(m.params) ? m.params : {}) as Json;
      switch (m.method) {
        case "SendMessage":
          return json(res, 200, rpcResult(id, await bridge.sendMessage(params)));
        case "SendStreamingMessage":
          return await stream(req, res, id, (listener) => bridge.sendMessage(params, { immediate: true, listener }));
        case "GetTask":
          return json(res, 200, rpcResult(id, bridge.getTask(params.id, params.historyLength)));
        case "ListTasks":
          return json(res, 200, rpcResult(id, bridge.listTasks()));
        case "CancelTask":
          return json(res, 200, rpcResult(id, await bridge.cancelTask(params.id)));
        case "SubscribeToTask":
          return await stream(req, res, id, (listener) => ({ task: bridge.subscribe(params.id, listener).task }));
        case "CreateTaskPushNotificationConfig":
        case "GetTaskPushNotificationConfig":
        case "ListTaskPushNotificationConfigs":
        case "DeleteTaskPushNotificationConfig":
          return json(res, 200, rpcError(id, ERR.PUSH_NOT_SUPPORTED, "Push notifications are not supported."));
        default:
          return json(res, 200, rpcError(id, ERR.METHOD_NOT_FOUND, "Method not found."));
      }
    } catch (e) {
      if (res.headersSent) return void res.end();
      if (e instanceof A2AError) return json(res, 200, rpcError(id, e.code, e.message));
      return json(res, 200, rpcError(id, ERR.INTERNAL, "Internal error."));
    }
  });
}
