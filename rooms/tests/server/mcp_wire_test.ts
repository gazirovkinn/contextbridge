// MCP wire: raw JSON-RPC against POST /mcp (discover, initialize revisions, notifications, ping, tools, origin, sizes).
import { createRoom, eq, J, newApp, ok, PLAN, req, rpc, TestMediator, tool } from "./_helpers.ts";

const NAMES = ["contextbridge_help", "room_create", "room_join", "room_next", "room_answer", "room_status", "room_result", "room_start", "room_leave", "room_lock", "room_remove", "room_my_view"]; // SEC: two host tools added; v5: room_my_view

function closed(schema: J, where: string): void {
  if (schema?.type !== "object") return;
  eq(schema.additionalProperties, false, `${where} is not closed`);
  for (const [k, v] of Object.entries(schema.properties ?? {})) {
    const p = v as J;
    closed(p, `${where}.${k}`);
    if (p.type === "array") closed(p.items, `${where}.${k}[]`);
  }
}

Deno.test("MCP: discover, initialize revisions, notification, ping, unknown method, GET/DELETE", async () => {
  const app = await newApp();
  const d = await rpc(app, "server/discover", {});
  eq(d.status, 200);
  eq(d.json.result.resultType, "complete");
  for (const v of ["2025-06-18", "2025-11-25", "2026-07-28"]) ok(d.json.result.supportedVersions.includes(v));
  ok(typeof d.json.result.instructions === "string");

  for (const v of ["2025-06-18", "2025-11-25", "2026-07-28"]) {
    const r = await rpc(app, "initialize", { protocolVersion: v, capabilities: {}, clientInfo: { name: "t", version: "1" } });
    eq([r.status, r.json.result.protocolVersion], [200, v]);
    ok(r.json.result.capabilities.tools && r.json.result.serverInfo.name === "contextbridge-rooms");
  }
  for (const v of ["2024-11-05", "1999-01-01"]) {
    eq((await rpc(app, "initialize", { protocolVersion: v, capabilities: {} })).json.result.protocolVersion, "2026-07-28");
  }
  const n = await req(app, "POST", "/mcp", { body: { jsonrpc: "2.0", method: "notifications/initialized" } });
  eq([n.status, n.text], [202, ""]);
  const p = await rpc(app, "ping");
  eq([p.status, p.json.jsonrpc, typeof p.json.result], [200, "2.0", "object"]);
  const pm = await rpc(app, "ping", undefined, { "mcp-protocol-version": "2026-07-28" });
  eq(pm.json.result.resultType, "complete");
  const um = await rpc(app, "resources/list");
  eq(um.json.error.code, -32601);
  const bad = await rpc(app, "tools/list", { _meta: { "io.modelcontextprotocol/protocolVersion": "2001-01-01" } });
  eq(bad.json.error.code, -32022);
  eq((await req(app, "POST", "/mcp", { raw: "{oops", headers: { "content-type": "application/json" } })).json.error.code, -32700);
  eq((await req(app, "POST", "/mcp", { body: { jsonrpc: "1.0", id: 1, method: "ping" } })).json.error.code, -32600);
  for (const m of ["GET", "DELETE"]) eq((await req(app, m, "/mcp")).status, 405);
});

Deno.test("MCP: tools/list has twelve closed tools whose descriptions say what and when", async () => {
  const app = await newApp();
  const r = await rpc(app, "tools/list", {});
  const tools = r.json.result.tools as J[];
  eq(tools.map((t) => t.name).sort(), [...NAMES].sort());
  for (const t of tools) {
    closed(t.inputSchema, t.name);
    const lines = (t.description as string).split("\n");
    ok(lines.length >= 2 && lines[0].length > 20, `${t.name}: what`);
    ok(/^Call it\b/.test(lines[1]), `${t.name}: when`);
    ok(typeof t.title === "string" && t.title.length > 0);
  }
  ok(r.text.length < 40_000, "tools/list small");
  const modern = await rpc(app, "tools/list", {}, { "mcp-protocol-version": "2026-07-28" });
  eq(modern.json.result.resultType, "complete");
});

Deno.test("MCP: Origin rule and CORS", async () => {
  const app = await newApp();
  for (const origin of [undefined, "https://claude.ai", "https://claude.com", "http://127.0.0.1:8788", "http://localhost:3000", "http://127.0.0.1:8787"]) {
    const r = await rpc(app, "ping", undefined, origin ? { origin } : {});
    eq(r.status, 200, String(origin));
  }
  for (const origin of ["https://evil.example", "null", "https://claude.ai.evil.example", "http://127.0.0.1.evil.example"]) {
    eq((await rpc(app, "ping", undefined, { origin })).status, 403, origin);
  }
  for (const path of ["/mcp", "/rooms/ABCDEFGH"]) {
    const o = await req(app, "OPTIONS", path, { headers: { origin: "https://anything.example" } });
    eq(o.status, 204);
    eq(o.headers.get("access-control-allow-origin"), "*");
    eq(o.headers.get("access-control-allow-credentials"), null);
  }
  const g = await req(app, "GET", "/rooms/ABCDEFGH");
  eq([g.status, g.headers.get("access-control-allow-origin"), g.headers.get("access-control-allow-credentials")], [404, "*", null]);
});

Deno.test("MCP: every tool result has next (success and error) and stays small", async () => {
  const app = await newApp();
  const med = await TestMediator.make(app);
  const outs: J[] = [];
  const call = async (name: string, args: J, wantError: boolean) => {
    const r = await tool(app, name, args);
    eq(r.isError, wantError, `${name} ${JSON.stringify(r.out).slice(0, 200)}`);
    ok(typeof r.out.next === "string" && r.out.next.length > 10, `${name} has next`);
    ok(r.res.text.length < 20_000, `${name} small`);
    outs.push(r.out);
    return r.out;
  };
  await call("contextbridge_help", {}, false);
  await call("contextbridge_help", { x: 1 }, true);
  const c = await call("room_create", { title: "Wire room", goal: "Test the wire.", template: "teammate_match", host_name: "Mira Host" }, false);
  await call("room_create", { title: "Wire room", goal: "Test", template: "teammate_match", host_name: "Mira", visibility: "public" }, true);
  await call("room_create", { title: "Wire room", goal: "Test", template: "teammate_match", host_name: "Mira", roles: ["boss"] }, true);
  await med.ready(c.code, { participant: PLAN.participant });
  const j = await call("room_join", { code: c.code, display_name: "Alva Guest" }, false);
  await call("room_join", { code: "NOPE", display_name: "Bo" }, true);
  await call("room_join", { code: c.code, display_name: "Bo", hidden: true }, true);
  await call("room_status", { seat: j.seat }, false);
  const nx = await call("room_next", { seat: j.seat, wait_seconds: 0 }, false);
  await call("room_next", { seat: j.seat, wait_seconds: 26 }, true);
  await call("room_answer", { seat: j.seat, question_id: nx.questions[0].id, answer: "Transects" }, false);
  await call("room_answer", { seat: j.seat, question_id: nx.questions[0].id, answer: "Again" }, true);
  await call("room_result", { seat: j.seat }, false);
  await call("room_start", { seat: j.seat }, true);
  await call("room_start", { seat: c.host_seat }, false);
  await call("room_leave", { seat: j.seat }, false);
  await call("room_leave", { seat: j.seat }, true);
  await call("room_status", { seat: "x".repeat(30) }, true);
  const unknownTool = await rpc(app, "tools/call", { name: "room_delete", arguments: {} });
  ok(unknownTool.json.error || unknownTool.json.result?.isError, "unknown tool refused");
  // a seat token is never part of an error
  for (const o of outs) if (o.error) ok(!JSON.stringify(o).includes(j.seat));
  // REST status for the same room is consistent
  eq((await req(app, "GET", `/rooms/${c.code}`)).json.state, "running");
  await createRoom(app); // server still healthy
});
