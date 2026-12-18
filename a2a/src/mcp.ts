// Minimal MCP client for the ContextBridge Rooms endpoint: stateless Streamable HTTP, JSON responses, tools/call only.

export type Json = Record<string, unknown>;

export class McpToolError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

export type McpClient = {
  callTool(name: string, args: Json, signal?: AbortSignal): Promise<Json>;
};

export function createMcpClient(url: string, f: typeof fetch = fetch): McpClient {
  let id = 0;
  return {
    async callTool(name, args, signal) {
      const res = await f(url, {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json", "mcp-protocol-version": "2025-06-18" },
        body: JSON.stringify({ jsonrpc: "2.0", id: ++id, method: "tools/call", params: { name, arguments: args } }),
        signal,
      });
      const text = await res.text();
      let body: Json;
      try {
        body = JSON.parse(text) as Json;
      } catch {
        throw new McpToolError("bad_response", `The room service answered HTTP ${res.status} without JSON.`);
      }
      const rpcError = body.error as { code?: unknown; message?: unknown } | undefined;
      if (rpcError) throw new McpToolError(`rpc_${String(rpcError.code)}`, String(rpcError.message ?? "MCP error"));
      const result = (body.result ?? {}) as Json;
      const out = (result.structuredContent ?? {}) as Json;
      if (result.isError) {
        const e = (out.error ?? {}) as { code?: unknown; message?: unknown };
        throw new McpToolError(String(e.code ?? "tool_error"), String(e.message ?? "The tool call failed."));
      }
      return out;
    },
  };
}
