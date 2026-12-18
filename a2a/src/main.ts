// Starts the bridge. The rooms endpoint is never a default: name it, so nobody talks to a live service by accident.
//   ROOMS_MCP_URL=http://127.0.0.1:8787/mcp node src/main.ts

import { Bridge } from "./bridge.ts";
import { createMcpClient } from "./mcp.ts";
import { createBridgeServer } from "./server.ts";

const mcpUrl = process.env.ROOMS_MCP_URL;
if (!mcpUrl) {
  console.error("Set ROOMS_MCP_URL to the ContextBridge Rooms MCP endpoint (for example http://127.0.0.1:8787/mcp).");
  process.exit(2);
}
const port = Number(process.env.PORT ?? 8790);
const host = process.env.HOST ?? "127.0.0.1";
const publicUrl = process.env.PUBLIC_URL ?? `http://${host}:${port}`;

const server = createBridgeServer(new Bridge(createMcpClient(mcpUrl)), { publicUrl });
server.listen(port, host, () => {
  console.log(`a2a-bridge: ${publicUrl}/.well-known/agent-card.json, JSON-RPC at ${publicUrl}/a2a`);
});
