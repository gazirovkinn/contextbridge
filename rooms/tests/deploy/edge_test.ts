// (b) The whole Edge entry path: createApp({ store: PgStore over the fake PostgREST, basePath: "/rooms" }),
// requests addressed the way Supabase forwards them (/functions/v1/rooms/... and /rooms/...).
import { createApp } from "../../deploy/functions/rooms/app.ts";
import { sha256Hex } from "../../deploy/functions/rooms/core.ts";
import { PgStore } from "../../deploy/functions/rooms/store_pg.ts";
import { FakePostgrest } from "./fake_postgrest.ts";

const KEY = "test-service-key-not-real";
const MEDIATOR = "test-mediator-key-0123456789abcdef";
const HOST = "https://fake-ref.supabase.co";

function ok(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error("assertion failed: " + msg);
}

async function setup() {
  const fake = new FakePostgrest(KEY, {
    site_url: "https://pages.example.test/rooms/web/",
    room_minutes: "30",
    idle_minutes: "10",
    mediator_key_hash: await sha256Hex(MEDIATOR),
  });
  const store = new PgStore({ url: "https://fake.supabase.test", key: KEY, fetch: fake.fetch, configCacheMs: 0 });
  const app = createApp({ store, basePath: "/rooms" });
  const call = async (method: string, path: string, body?: unknown, headers: Record<string, string> = {}) => {
    const res = await app.handler(new Request(HOST + path, {
      method,
      headers: { ...(body !== undefined ? { "content-type": "application/json" } : {}), ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
    }));
    const text = await res.text();
    return { status: res.status, type: res.headers.get("content-type") ?? "", body: text ? JSON.parse(text) : null };
  };
  return { fake, call };
}

Deno.test("edge path: service root, create, status, join over PgStore", async () => {
  const { fake, call } = await setup();
  const root = await call("GET", "/functions/v1/rooms");
  ok(root.status === 200 && root.body.service === "contextbridge-rooms", "service JSON at the function root");
  ok(root.type.startsWith("application/json"), "JSON, never HTML");

  const created = await call("POST", "/functions/v1/rooms/rooms", { title: "Edge test", goal: "Find a teammate.", template: "teammate_match", host_name: "Ana" });
  ok(created.status === 200, "create: " + JSON.stringify(created.body));
  const code = created.body.code as string;
  ok(/^[0-9A-Z]{8}$/.test(code.replace("-", "")), "room code");
  ok(String(created.body.join_url).startsWith("https://pages.example.test/rooms/web/"), "join_url from cbr_config.site_url");
  ok(fake.rooms.size === 1 && (fake.seats.size as number) === 1, "room row and host seat row stored through PostgREST");

  const status = await call("GET", `/rooms/rooms/${code}`);
  ok(status.status === 200 && status.body.state === "open", "status under /rooms/...: " + JSON.stringify(status.body));

  const joined = await call("POST", `/functions/v1/rooms/rooms/${code}/join`, { display_name: "Ben" });
  ok(joined.status === 200 && typeof joined.body.seat === "string", "join: " + JSON.stringify(joined.body));
  ok((fake.seats.size as number) === 2, "guest seat row stored");
  const stored = JSON.stringify([...fake.seats.keys()]);
  ok(!stored.includes(joined.body.seat) && !stored.includes(created.body.host_seat), "only token hashes stored");

  const me = await call("GET", "/functions/v1/rooms/seat/status", undefined, { authorization: `Bearer ${joined.body.seat}` });
  ok(me.status === 200, "seat auth through findSeat: " + JSON.stringify(me.body));
});

Deno.test("edge path: mediator key and work feed over PgStore", async () => {
  const { call } = await setup();
  const created = await call("POST", "/functions/v1/rooms/rooms", { title: "Work", goal: "G.", template: "open", host_name: "Ana" });
  const wrong = await call("GET", "/functions/v1/rooms/mediator/work?wait=0", undefined, { authorization: "Bearer wrong-key-wrong-key-wrong" });
  ok(wrong.status === 401, "wrong mediator key -> 401");
  const none = await call("GET", "/functions/v1/rooms/mediator/work?wait=0");
  ok(none.status === 401, "no mediator key -> 401");
  const work = await call("GET", "/functions/v1/rooms/mediator/work?wait=0", undefined, { authorization: `Bearer ${MEDIATOR}` });
  ok(work.status === 200, "work: " + JSON.stringify(work.body));
  const codes = (work.body.rooms as { code: string }[]).map((r) => r.code);
  ok(codes.includes(created.body.code.replace("-", "")) || codes.includes(created.body.code), "room in the work feed");
  ok(typeof work.body.cursor === "number" && work.body.cursor > 0, "cursor from cbr_changes");
  const again = await call("GET", `/functions/v1/rooms/mediator/work?wait=0&since=${work.body.cursor}`, undefined, { authorization: `Bearer ${MEDIATOR}` });
  ok(again.status === 200 && again.body.rooms.length === 0, "nothing new after the cursor");
});

Deno.test("edge path: MCP initialize and tools/list", async () => {
  const { call } = await setup();
  const h = { accept: "application/json, text/event-stream" };
  const init = await call("POST", "/functions/v1/rooms/mcp", {
    jsonrpc: "2.0", id: 1, method: "initialize",
    params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "edge-test", version: "1" } },
  }, h);
  ok(init.status === 200 && init.body.result?.serverInfo, "initialize: " + JSON.stringify(init.body));
  const list = await call("POST", "/functions/v1/rooms/mcp", { jsonrpc: "2.0", id: 2, method: "tools/list" }, { ...h, "mcp-protocol-version": "2025-06-18" });
  ok(list.status === 200 && Array.isArray(list.body.result?.tools) && list.body.result.tools.length > 0, "tools/list: " + JSON.stringify(list.body).slice(0, 300));
});

Deno.test("edge path: a store failure is a 500 with no detail", async () => {
  const { fake, call } = await setup();
  fake.failNext = 500;
  const r = await call("GET", "/functions/v1/rooms/rooms/AAAA-AAAA");
  ok(r.status === 500 && r.body.error.code === "internal", "internal: " + JSON.stringify(r.body));
  ok(!JSON.stringify(r.body).includes("secret") && !JSON.stringify(r.body).includes("cbr_"), "no SQL or row content in the response");
});
