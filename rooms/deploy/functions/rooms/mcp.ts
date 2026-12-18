// ContextBridge Rooms: MCP endpoint (POST /mcp). Hand-written JSON-RPC, stateless Streamable HTTP,
// JSON responses only. Dual-era: `server/discover` (2026-07-28) and `initialize` (2025-06-18, 2025-11-25).
// Tools return the same objects as REST (rooms.ts), as text and as structuredContent.
import { ApiError, err, LABELS, Limits, STANCES, TEMPLATES, validateObj } from "./core.ts";
import { Json, Rooms } from "./rooms.ts";
import { TOOL_TEXTS } from "./texts.ts";
import { errorBody, readJson, toApiError } from "./http.ts";

export const MODERN = "2026-07-28";
export const SUPPORTED = ["2026-07-28", "2025-11-25", "2025-06-18"];
const SERVER_INFO = { name: "contextbridge-rooms", version: "0.1.0" };
const META_VERSION = "io.modelcontextprotocol/protocolVersion";

const HEADERS = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, POST, OPTIONS",
  "access-control-allow-headers": "authorization, content-type, mcp-protocol-version, accept, mcp-method, mcp-name",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
  "content-type": "application/json; charset=utf-8",
};
const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: HEADERS });
const rpcError = (status: number, id: unknown, code: number, message: string, data?: unknown) =>
  reply(status, { jsonrpc: "2.0", id: id ?? null, error: data === undefined ? { code, message } : { code, message, data } });

// ---------- tool schemas (closed) ----------
const str = (max: number, min = 1) => ({ type: "string", minLength: min, maxLength: max });
const seat = { seat: { ...str(200, 20) } };
function schema(name: string, props: Record<string, Json>, required: string[]): Json {
  const f = TOOL_TEXTS.tools[name].fields;
  const properties: Record<string, Json> = {};
  for (const [k, v] of Object.entries(props)) properties[k] = f[k] ? { ...v, description: f[k] } : v;
  return { type: "object", properties, required, additionalProperties: false };
}
const ANSWER_PROPS: Record<string, Json> = {
  question_id: str(40),
  answer: str(4000, 0),
  evidence: { type: "array", items: str(300), maxItems: 10 },
  confidence_label: { type: "string", enum: LABELS },
  unknown: { type: "boolean" },
  contact: str(80),
  confidence: { type: "number" },
  owner_confirmation: {
    type: "object",
    properties: { source: { type: "string", enum: ["owner_message", "owner_preset"] }, words: str(200) },
    required: ["source", "words"],
    additionalProperties: false,
  },
};
const TOOL_SCHEMAS: Record<string, Json> = {
  contextbridge_help: schema("contextbridge_help", {}, []),
  room_create: schema("room_create", {
    title: str(120), goal: str(2000), template: { type: "string", enum: TEMPLATES }, host_name: str(30),
    max_participants: { type: "integer", minimum: 2, maximum: 100 },
    roles: { type: "array", items: str(40), minItems: 1, maxItems: 10 }, // S2: rooms.createRoom accepts it, so the closed schema lists it
    create_key: str(200), // SEC: the organiser's passphrase, when the server asks for one
    stance: { type: "string", enum: STANCES }, // v5
    auto_act: { type: "boolean" }, // v5
  }, ["title", "goal", "template", "host_name"]),
  room_join: schema("room_join", { code: str(20), display_name: str(30), role: str(40) }, ["code", "display_name"]),
  room_next: schema("room_next", { ...seat, wait_seconds: { type: "integer", minimum: 0, maximum: 25 } }, ["seat"]),
  room_answer: schema("room_answer", {
    ...seat,
    answers: {
      type: "array", minItems: 1, maxItems: 24,
      items: { type: "object", properties: ANSWER_PROPS, required: ["question_id"], additionalProperties: false },
    },
    ...ANSWER_PROPS,
  }, ["seat"]),
  room_status: schema("room_status", seat, ["seat"]),
  room_result: schema("room_result", seat, ["seat"]),
  room_start: schema("room_start", seat, ["seat"]),
  room_leave: schema("room_leave", seat, ["seat"]),
  // SEC: host controls
  room_lock: schema("room_lock", { ...seat, locked: { type: "boolean" } }, ["seat"]),
  room_remove: schema("room_remove", { ...seat, seat_id: { type: "string", pattern: "^s_[a-z0-9]{6}$" } }, ["seat", "seat_id"]),
  room_my_view: schema("room_my_view", seat, ["seat"]), // v5
};
export const TOOLS = Object.keys(TOOL_SCHEMAS).map((name) => ({
  name,
  title: TOOL_TEXTS.tools[name].title,
  description: TOOL_TEXTS.tools[name].description,
  inputSchema: TOOL_SCHEMAS[name],
  annotations: {
    // SEC (finding 13): room_next is not read-only (it marks the seat as seen and questions as delivered).
    readOnlyHint: ["contextbridge_help", "room_status", "room_result", "room_my_view"].includes(name),
    openWorldHint: false,
  },
}));

const SEAT_ONLY = { seat: { t: "str", min: 0, max: 200, opt: true } } as const;

async function callTool(rooms: Rooms, lim: Limits, name: string, args: Json, caller: string): Promise<Json> {
  const rest = (a: Json, ...drop: string[]) => {
    const o = { ...a };
    for (const d of drop) delete o[d];
    return o;
  };
  switch (name) {
    case "contextbridge_help":
      validateObj(args, {}, "arguments");
      return rooms.help();
    case "room_create":
      return rooms.createRoom(args, caller);
    case "room_join": {
      if (typeof args.code !== "string") throw err("invalid_body", "Field code must be the 8-character room code.");
      return rooms.join(args.code, rest(args, "code"), caller);
    }
    case "room_next": {
      const a = validateObj(args, { ...SEAT_ONLY, wait_seconds: { t: "int", min: 0, max: lim.waitMaxSeconds, opt: true } }, "arguments");
      return rooms.next(a.seat, (a.wait_seconds as number | undefined) ?? lim.waitDefaultSeconds);
    }
    case "room_answer":
      return rooms.answer(args.seat, rest(args, "seat"));
    case "room_status":
      return rooms.status(validateObj(args, SEAT_ONLY, "arguments").seat);
    case "room_result":
      return rooms.result(validateObj(args, SEAT_ONLY, "arguments").seat);
    case "room_start":
      return rooms.start(validateObj(args, SEAT_ONLY, "arguments").seat);
    case "room_leave":
      return rooms.leave(validateObj(args, SEAT_ONLY, "arguments").seat);
    case "room_lock":
      return rooms.lock(args.seat, undefined, rest(args, "seat"));
    case "room_remove":
      return rooms.remove(args.seat, undefined, rest(args, "seat"));
    case "room_my_view":
      return rooms.myViewBySeat(validateObj(args, SEAT_ONLY, "arguments").seat);
  }
  throw err("not_found", "No such tool.");
}

function originAllowed(origin: string, siteUrl: string): boolean {
  if (origin === "https://claude.ai" || origin === "https://claude.com") return true;
  if (/^http:\/\/(127\.0\.0\.1|localhost)(:\d{1,5})?$/.test(origin)) return true;
  try {
    return origin === new URL(siteUrl).origin;
  } catch {
    return false;
  }
}

export async function handleMcp(req: Request, rooms: Rooms, lim: Limits, caller = "direct"): Promise<Response> {
  if (req.method !== "POST") {
    return new Response(JSON.stringify(errorBody(err("method_not_allowed", "Use POST for /mcp."))), {
      status: 405,
      headers: { ...HEADERS, allow: "POST, OPTIONS" },
    });
  }
  const origin = req.headers.get("origin");
  if (origin !== null && !originAllowed(origin, (await rooms.settings()).siteUrl)) {
    return rpcError(403, null, -32600, "Origin not allowed.");
  }
  let msg: unknown;
  try {
    msg = await readJson(req, lim.maxBodyBytes);
  } catch (e) {
    const ae = toApiError(e, "/mcp");
    return ae.code === "too_large" ? rpcError(413, null, -32600, "Request too large.") : rpcError(400, null, -32700, "Parse error.");
  }
  const m = msg as Json | undefined;
  if (!m || m.jsonrpc !== "2.0" || typeof m.method !== "string") return rpcError(400, null, -32600, "Invalid request.");
  const isRequest = "id" in m && (typeof m.id === "string" || typeof m.id === "number");
  if ("id" in m && !isRequest) return rpcError(400, null, -32600, "Invalid request id.");
  const id = m.id;
  const method = m.method;
  if (!isRequest) return new Response(null, { status: 202, headers: { ...HEADERS } }); // notifications/* and friends

  const params = (typeof m.params === "object" && m.params !== null && !Array.isArray(m.params) ? m.params : {}) as Json;
  const meta = (typeof params._meta === "object" && params._meta !== null ? params._meta : {}) as Json;
  const metaVersion = typeof meta[META_VERSION] === "string" ? meta[META_VERSION] as string : undefined;
  const headerVersion = req.headers.get("mcp-protocol-version") ?? undefined;
  const headerMethod = req.headers.get("mcp-method");
  const headerName = req.headers.get("mcp-name");

  // header/body consistency (2026-07-28 server validation); missing headers are tolerated for older clients
  if (metaVersion && headerVersion && metaVersion !== headerVersion) return rpcError(400, id, -32020, "Header mismatch: MCP-Protocol-Version.");
  if (headerMethod !== null && headerMethod !== method) return rpcError(400, id, -32020, "Header mismatch: Mcp-Method.");
  if (method === "tools/call" && headerName !== null && !headerName.startsWith("=?base64?") && headerName !== params.name) {
    return rpcError(400, id, -32020, "Header mismatch: Mcp-Name.");
  }
  if (metaVersion && !SUPPORTED.includes(metaVersion)) {
    return rpcError(400, id, -32022, "Unsupported protocol version", { supported: SUPPORTED, requested: metaVersion.slice(0, 40) });
  }
  const version = metaVersion ?? (headerVersion && SUPPORTED.includes(headerVersion) ? headerVersion : undefined);
  const modern = version === MODERN || method === "server/discover";
  const done = (result: Json) => reply(200, { jsonrpc: "2.0", id, result: modern ? { resultType: "complete", ...result } : result });

  switch (method) {
    case "initialize": {
      const asked = typeof params.protocolVersion === "string" ? params.protocolVersion : "";
      return reply(200, {
        jsonrpc: "2.0",
        id,
        result: {
          protocolVersion: SUPPORTED.includes(asked) ? asked : MODERN,
          capabilities: { tools: { listChanged: false } },
          serverInfo: SERVER_INFO,
          instructions: TOOL_TEXTS.server_instructions,
        },
      });
    }
    case "server/discover":
      return done({
        supportedVersions: SUPPORTED,
        capabilities: { tools: {} },
        _meta: { "io.modelcontextprotocol/serverInfo": SERVER_INFO },
        instructions: TOOL_TEXTS.server_instructions,
        ttlMs: 3_600_000,
        cacheScope: "public",
      });
    case "ping":
      return done({});
    case "tools/list":
      return done({ tools: TOOLS });
    case "tools/call": {
      const name = params.name;
      if (typeof name !== "string" || !(name in TOOL_SCHEMAS)) return rpcError(modern ? 400 : 200, id, -32602, "Unknown tool.");
      const args = params.arguments ?? {};
      let out: Json;
      let isError = false;
      if (typeof args !== "object" || args === null || Array.isArray(args)) {
        out = errorBody(err("invalid_body", "Field arguments must be an object."));
        isError = true;
      } else {
        try {
          out = await callTool(rooms, lim, name, args as Json, caller);
        } catch (e) {
          out = errorBody(e instanceof ApiError ? e : toApiError(e, `/mcp ${name}`));
          isError = true;
        }
      }
      const result: Json = { content: [{ type: "text", text: JSON.stringify(out) }], structuredContent: out };
      if (isError) result.isError = true;
      return done(result);
    }
  }
  return rpcError(modern ? 404 : 200, id, -32601, "Method not found.");
}

