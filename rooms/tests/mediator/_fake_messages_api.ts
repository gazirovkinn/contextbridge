// Test helper (also used by rooms/ops/measure_tokens.ts): a fake Claude Messages API on 127.0.0.1. In mode "mock" it
// answers each request with the mock backend's output for the same purpose and input (read back out of the rendered
// prompt) and checks that output against the JSON schema the request carried; in mode "overloaded" it answers 529.
import { MockBackend } from "../../mediator/backends/mock.ts";
import { OUTPUT_RULE } from "../../mediator/backends/types.ts";

/** A small JSON Schema check for the subset anthropic_schemas.ts uses (type, enum, properties, required, items). */
export function schemaErrors(v: unknown, s: Record<string, unknown>, path = "$"): string[] {
  const t = s.type;
  if (s.enum && !(s.enum as unknown[]).includes(v)) return [`${path}: not in enum`];
  if (t === "string") return typeof v === "string" ? [] : [`${path}: not a string`];
  if (t === "integer") return Number.isInteger(v) ? [] : [`${path}: not an integer`];
  if (t === "array") {
    if (!Array.isArray(v)) return [`${path}: not an array`];
    return v.flatMap((x, i) => schemaErrors(x, s.items as Record<string, unknown>, `${path}[${i}]`));
  }
  if (t === "object") {
    if (!v || typeof v !== "object" || Array.isArray(v)) return [`${path}: not an object`];
    const props = s.properties as Record<string, Record<string, unknown>>;
    const rec = v as Record<string, unknown>;
    const out: string[] = [];
    for (const k of Object.keys(rec)) if (!(k in props)) out.push(`${path}.${k}: not allowed`);
    for (const k of s.required as string[]) if (!(k in rec)) out.push(`${path}.${k}: missing`);
    for (const [k, sub] of Object.entries(props)) if (k in rec) out.push(...schemaErrors(rec[k], sub, `${path}.${k}`));
    return out;
  }
  return [];
}

/** Read the purpose, system prompt and input back out of a Messages API request body built by AnthropicBackend. */
export function unpack(body: Record<string, unknown>): { purpose: string; system: string; input: Record<string, unknown> } {
  const sys = ((body.system as { text: string }[])[0].text).replace(`\n\n${OUTPUT_RULE}`, "");
  const user = (body.messages as { content: string }[])[0].content;
  const parts = user.split("\n\n");
  const purpose = parts[0].replace(/^TASK: /, "");
  return { purpose, system: sys, input: JSON.parse(parts[3]) };
}

/** Fake API: mode "mock" answers like the mock backend; mode "overloaded" always answers 529. */
export function fakeMessagesApi(mode: "mock" | "overloaded", onRequest?: (body: Record<string, unknown>, reply: string) => void) {
  const mock = new MockBackend();
  let requests = 0;
  const errors: string[] = [];
  const server = Deno.serve({ hostname: "127.0.0.1", port: 0, onListen() {} }, async (req) => {
    const body = await req.json();
    requests++;
    if (mode === "overloaded") return new Response(JSON.stringify({ type: "error", error: { type: "overloaded_error", message: "busy" } }), { status: 529 });
    const u = unpack(body);
    const r = await mock.complete({ purpose: u.purpose, system: u.system, input: u.input });
    const text = JSON.stringify(r.data ?? {});
    const format = (body.output_config as Record<string, unknown> | undefined)?.format as Record<string, unknown> | undefined;
    if (format) errors.push(...schemaErrors(r.data, format.schema as Record<string, unknown>).map((e) => `${u.purpose} ${e}`));
    onRequest?.(body, text);
    const chars = JSON.stringify(body.system).length + JSON.stringify(body.messages).length;
    return Response.json({
      type: "message", role: "assistant", content: [{ type: "text", text }], stop_reason: "end_turn",
      usage: { input_tokens: Math.ceil(chars / 2.5), output_tokens: Math.ceil(text.length / 2.5) },
    });
  });
  return { base: `http://127.0.0.1:${server.addr.port}`, requests: () => requests, schemaErrors: () => errors, stop: () => server.shutdown() };
}

