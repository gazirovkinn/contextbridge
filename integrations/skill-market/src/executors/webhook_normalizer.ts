// Skill 3: webhook payload normalizer for three fictional providers. No model, no URL fetch.
// Every event becomes one documented shape:
//   { event_id, provider, type, occurred_at, subject_id, amount_cents?, currency?, unknown_fields: [paths] }
// type is one of: payment.succeeded, payment.failed, payment.refunded, shipment.dispatched, shipment.delivered,
// form.submitted, other. The provider is read from the payload's shape (or given):
//   alderpay   (payments)  { id, type: "charge.succeeded" | "charge.failed" | "charge.refunded", created (unix s),
//                            data: { object: { id, amount (minor units), currency } } }
//   quillship  (shipping)  { event_name: "parcel.dispatched" | "parcel.delivered", occurred_at (ISO),
//                            payload: { tracking_id, parcel_ref } , event_uid }
//   formbarn   (forms)     { kind: "submission", ts (ISO), form: { slug }, submission: { uid, fields } }
// Fields outside these known paths are reported in unknown_fields (dotted paths), never copied, never followed.

import type { Json } from "../../../../a2a/src/mcp.ts";
import { isObj, unknownField } from "./agent.ts";
import type { Skill } from "./agent.ts";

export const PROVIDERS = ["alderpay", "quillship", "formbarn"] as const;
type Provider = (typeof PROVIDERS)[number];
export type Normalized = { event_id: string | null; provider: Provider | "unknown"; type: string; occurred_at: string | null; subject_id: string | null; amount_cents?: number; currency?: string; unknown_fields: string[]; problems: string[] };

const KNOWN: Record<Provider, string[]> = {
  alderpay: ["id", "type", "created", "data", "data.object", "data.object.id", "data.object.amount", "data.object.currency"],
  quillship: ["event_uid", "event_name", "occurred_at", "payload", "payload.tracking_id", "payload.parcel_ref"],
  formbarn: ["kind", "ts", "form", "form.slug", "submission", "submission.uid", "submission.fields"],
};
const MAX_EVENTS = 50;
const MAX_EVENT_CHARS = 20_000;

const s = (v: unknown, max = 120) => (typeof v === "string" && v.length <= max ? v : null);
function paths(v: unknown, prefix = "", out: string[] = [], depth = 0): string[] {
  if (!isObj(v) || depth > 4) return out;
  for (const [k, x] of Object.entries(v)) {
    const p = prefix ? `${prefix}.${k.slice(0, 40)}` : k.slice(0, 40);
    out.push(p);
    if (p !== "submission.fields") paths(x, p, out, depth + 1);
  }
  return out;
}

export function detectProvider(e: Json): Provider | "unknown" {
  if (typeof e.type === "string" && isObj(e.data) && /^charge\./.test(e.type)) return "alderpay";
  if (typeof e.event_name === "string" && isObj(e.payload)) return "quillship";
  if (e.kind === "submission" && isObj(e.submission)) return "formbarn";
  return "unknown";
}

export function normalizeEvent(e: Json, given?: Provider): Normalized {
  const provider = given ?? detectProvider(e);
  const problems: string[] = [];
  const base: Normalized = { event_id: null, provider, type: "other", occurred_at: null, subject_id: null, unknown_fields: [], problems };
  if (provider === "unknown") return { ...base, unknown_fields: paths(e).filter((p) => !p.includes(".")), problems: ["shape of no known provider"] };
  base.unknown_fields = paths(e).filter((p) => !KNOWN[provider].includes(p) && !p.startsWith("submission.fields."));
  if (provider === "alderpay") {
    const o = (isObj(e.data) && isObj(e.data.object) ? e.data.object : {}) as Json;
    const map: Record<string, string> = { "charge.succeeded": "payment.succeeded", "charge.failed": "payment.failed", "charge.refunded": "payment.refunded" };
    base.event_id = s(e.id);
    base.type = map[String(e.type)] ?? "other";
    base.occurred_at = typeof e.created === "number" && Number.isFinite(e.created) ? new Date(e.created * 1000).toISOString() : null;
    base.subject_id = s(o.id);
    if (Number.isInteger(o.amount)) base.amount_cents = o.amount as number; else problems.push("data.object.amount is not a whole number of minor units");
    if (typeof o.currency === "string" && /^[a-z]{3}$/i.test(o.currency)) base.currency = o.currency.toUpperCase(); else problems.push("data.object.currency is not a 3-letter code");
  } else if (provider === "quillship") {
    const p = (isObj(e.payload) ? e.payload : {}) as Json;
    const map: Record<string, string> = { "parcel.dispatched": "shipment.dispatched", "parcel.delivered": "shipment.delivered" };
    base.event_id = s(e.event_uid);
    base.type = map[String(e.event_name)] ?? "other";
    base.occurred_at = s(e.occurred_at, 40) && !Number.isNaN(Date.parse(e.occurred_at as string)) ? new Date(e.occurred_at as string).toISOString() : null;
    base.subject_id = s(p.tracking_id) ?? s(p.parcel_ref);
  } else {
    const sub = (isObj(e.submission) ? e.submission : {}) as Json;
    base.event_id = s(sub.uid);
    base.type = "form.submitted";
    base.occurred_at = s(e.ts, 40) && !Number.isNaN(Date.parse(e.ts as string)) ? new Date(e.ts as string).toISOString() : null;
    base.subject_id = isObj(e.form) ? s(e.form.slug) : null;
  }
  if (!base.event_id) problems.push("no event id");
  if (!base.occurred_at) problems.push("no readable time");
  if (base.type === "other") problems.push("event type not mapped");
  return base;
}

export function checkInput(input: Json): string | null {
  const u = unknownField(input, ["events", "provider"]);
  if (u) return u;
  if (input.provider !== undefined && !(PROVIDERS as readonly string[]).includes(input.provider as string)) return `provider: one of ${PROVIDERS.join(", ")}, or leave it out to detect it`;
  if (!Array.isArray(input.events) || !input.events.length || input.events.length > MAX_EVENTS) return `events: a list of 1 to ${MAX_EVENTS} payload objects`;
  if (input.events.some((e) => !isObj(e) || JSON.stringify(e).length > MAX_EVENT_CHARS)) return `events: every event is an object of up to ${MAX_EVENT_CHARS} characters`;
  return null;
}

export const webhookNormalizerSkill: Skill = {
  id: "webhook_normalize",
  name: "Webhook payload normalizer",
  description: "Maps event payloads of three providers (payments, shipping, forms) to one documented event shape and reports unknown fields.",
  tags: ["webhook", "integration", "normalize", "events"],
  example: '{ "skill": "webhook_normalize", "input": { "events": [ { "id": "evt_1", "type": "charge.succeeded", "created": 1766224800, "data": { "object": { "id": "ch_1", "amount": 1200, "currency": "eur" } } } ] } }',
  check: checkInput,
  run(input) {
    const events = (input.events as Json[]).map((e) => normalizeEvent(e, input.provider as Provider | undefined));
    const unknown = events.reduce((n, e) => n + e.unknown_fields.length, 0);
    return {
      name: "normalized-events",
      description: "Events in the one documented shape, with unknown fields and problems per event.",
      summary: `${events.length} events normalized: ${PROVIDERS.map((p) => `${events.filter((e) => e.provider === p).length} ${p}`).join(", ")}; ${unknown} unknown fields reported.`,
      data: { events, shape: "event_id, provider, type, occurred_at, subject_id, amount_cents?, currency?, unknown_fields" } as unknown as Json,
    };
  },
};
