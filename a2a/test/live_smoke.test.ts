// The only test that touches the live service. It calls contextbridge_help and nothing else:
// no room is created or joined. Runs only with A2A_BRIDGE_LIVE=1 (npm run test:live).

import assert from "node:assert/strict";
import { test } from "node:test";
import { createMcpClient } from "../src/mcp.ts";

const LIVE_URL = process.env.ROOMS_MCP_URL ?? "https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp";

test("live: contextbridge_help answers", { skip: process.env.A2A_BRIDGE_LIVE !== "1" }, async () => {
  const help = await createMcpClient(LIVE_URL).callTool("contextbridge_help", {});
  assert.equal(typeof help, "object");
  assert.ok(Object.keys(help).length > 0, "help returned an empty object");
  console.log(`live help keys: ${Object.keys(help).join(", ")}`);
});
