// HTTP helpers shared by app.ts and mcp.ts: JSON responses, structured errors, capped body reading.
import { ApiError, err } from "./core.ts";
import type { Json } from "./rooms.ts";
import { NEXT } from "./texts.ts";

export const CORS: Record<string, string> = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, POST, OPTIONS",
  "access-control-allow-headers": "authorization, content-type, mcp-protocol-version, accept, mcp-method, mcp-name",
  "access-control-max-age": "600",
};
export const BASE_HEADERS: Record<string, string> = {
  ...CORS,
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};

export function json(status: number, body: unknown, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...BASE_HEADERS, "content-type": "application/json; charset=utf-8", ...extra },
  });
}
export function errorBody(e: ApiError): Json {
  return { error: { code: e.code, message: e.publicMessage }, next: NEXT[`err_${e.code}`] ?? NEXT.err_internal };
}

/** Converts anything thrown into a structured ApiError; unknown exceptions become `internal` with no detail. */
export function toApiError(e: unknown, where: string): ApiError {
  if (e instanceof ApiError) return e;
  const name = e instanceof Error ? e.name : typeof e;
  // S3: a StoreError message holds only the operation, the HTTP status and the error code (store_pg.ts), never SQL,
  // row content or keys: it is logged so the Supabase logs show which store call failed.
  if (e instanceof Error && e.name === "StoreError" && /^store [A-Za-z_]{1,40} failed \((?:\d{3}|unreachable|bad_response)(?: [0-9A-Z]{1,10})?\)$/.test(e.message)) {
    console.error(`internal error in ${where}: ${e.message}`);
    return err("internal", "Internal error.");
  }
  // stack frames only (the first line, which holds the message, is dropped): no request data in logs
  const frames = e instanceof Error && e.stack ? e.stack.split("\n").slice(1, 4).map((s) => s.trim()).join(" | ") : "";
  console.error(`internal error in ${where}: ${name} ${frames}`);
  return err("internal", "Internal error.");
}

/** Reads a JSON object body with a size cap. Empty body -> undefined. */
export async function readJson(req: Request, max: number): Promise<unknown> {
  const len = Number(req.headers.get("content-length") ?? "0");
  if (len > max) throw err("too_large", `The body is larger than ${Math.round(max / 1024)} KB.`);
  if (!req.body) return undefined;
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.length;
    if (size > max) {
      await reader.cancel().catch(() => {});
      throw err("too_large", `The body is larger than ${Math.round(max / 1024)} KB.`);
    }
    chunks.push(value);
  }
  if (size === 0) return undefined;
  const buf = new Uint8Array(size);
  let o = 0;
  for (const c of chunks) {
    buf.set(c, o);
    o += c.length;
  }
  let v: unknown;
  try {
    v = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(buf));
  } catch {
    throw err("invalid_json", "The body is not valid JSON.");
  }
  if (typeof v !== "object" || v === null || Array.isArray(v)) throw err("invalid_json", "The body must be a JSON object.");
  return v;
}

