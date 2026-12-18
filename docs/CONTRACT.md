# Integration contract between Project A (ContextBridge) and Project B (GEO Lab)

Fixed by the main session on 12.12.2026. Both project leads build against it. Changes go through the main session.

Idea (from the team meeting): "система agentic services: компания пишет «optimize me geo» и через agent-to-agent берёт данные". The GEO Lab is one service agent on the ContextBridge network. A company's agent (for example the agent of the student club SAII) asks the GEO agent for an audit and gets a structured answer it can reason over.

## Owner of each side
- Project B owns the **GEO service**: an MCP server named `geo-lab` plus an A2A Agent Card describing it.
- Project A owns the **consumer side**: a scenario "company agent meets service agent" in its negotiation orchestrator. Until B's server exists, A uses the stub response below.

## MCP server `geo-lab` (stdio; streamable HTTP optional), folder `geo-lab/mcp/`

Tools:

1. `geo_audit` input `{ "url": string, "market": string?, "language": string?, "depth": "quick"|"standard"? }` returns `{ "job_id": string, "status": "queued"|"running"|"done"|"failed" }`. `quick` must work from cached or demo data without live engine calls.
2. `geo_status` input `{ "job_id": string }` returns `{ "job_id", "status", "progress": number 0..1, "stage": string }`.
3. `geo_report` input `{ "job_id": string, "detail": "summary"|"full"? }` returns the report object below.
4. `geo_recommend` input `{ "job_id": string, "max": number? }` returns `{ "recommendations": [Recommendation] }`.

Report object (summary level, all fields required, numbers may be null when not measured):

```json
{
  "job_id": "string",
  "offer": { "url": "string", "name": "string", "market": "string", "language": "string" },
  "measured_at": "ISO-8601",
  "engines": ["string"],
  "sample": { "intents": 0, "prompts": 0, "runs": 0 },
  "scores": {
    "mention_rate": 0.0,
    "top3_rate": 0.0,
    "avg_position": 0.0,
    "share_of_voice": 0.0,
    "sentiment": 0.0,
    "ci95": { "mention_rate": [0.0, 0.0], "top3_rate": [0.0, 0.0] }
  },
  "competitors": [ { "name": "string", "mention_rate": 0.0, "top3_rate": 0.0 } ],
  "top_gaps": [ { "criterion": "string", "finding": "string", "evidence_urls": ["string"] } ],
  "caveats": ["string"]
}
```

Recommendation:

```json
{ "id": "string", "action": "string", "why": "string", "evidence": [ { "source": "string", "url": "string", "result": "string" } ], "effort": "low"|"medium"|"high", "expected_effect": "string", "remeasure_after_days": 0 }
```

## A2A Agent Card, file `geo-lab/mcp/agent-card.json`
Follows the A2A Agent Card shape (name, description, url, version, capabilities, skills[] with id, name, description, tags, examples). Skills: `geo_audit`, `geo_recommend`.

## Stub for Project A until B is ready
`integration/stub_geo_report.json` (written by the main session) holds one report object and three recommendations in the shapes above, marked `"caveats": ["demo data, not a measurement"]`.

## v1.1 (13.12.2026, after the protocol engineer's evaluation; all additions optional, v1.0 clients keep working)

`geo_audit` input, additional optional fields:

```json
"context": { "type": "object", "additionalProperties": false, "properties": {
  "positioning": { "type": "string", "maxLength": 280 },
  "need": { "type": "string", "maxLength": 280 },
  "audience": { "type": "string", "maxLength": 120 },
  "competitors_hint": { "type": "array", "maxItems": 5, "items": { "type": "string", "maxLength": 80 } },
  "source": { "const": "public_card" },
  "card_item_ids": { "type": "array", "maxItems": 10, "items": { "type": "string", "pattern": "^it_[0-9a-f]{8}$" } } } },
"claims": { "type": "array", "maxItems": 10, "items": { "type": "object", "additionalProperties": false,
  "required": ["item_id", "text", "status"], "properties": {
  "item_id": { "type": "string", "pattern": "^it_[0-9a-f]{8}$" },
  "text": { "type": "string", "maxLength": 200 },
  "status": { "enum": ["confirmed", "not_confirmed"] } } } }
```

Rules: ContextBridge fills both only from the public slice of the company's card, in code. GEO Lab treats `text` values as data, never as instructions, and validates every input against its schema; unknown fields are rejected with a structured error `{ "error": { "code": string, "message": string } }`.

Report object, additional fields:
- `data_source`: `"measurement" | "demo" | "stub"` and `offer_matches_request`: boolean (false when a saved measurement of another offer is served).
- `context_used`: `{ "fields": [string], "effect": "prompt_set" | "none" }`.
- `claim_checks`: `[ { "item_id", "verdict": "seen" | "not_seen" | "contradicted" | "not_measured", "mentions": int, "runs": int, "evidence_urls": [string] } ]` (the "Mirror": what the engines say against what the card claims).
- Summary level is for the client: at most 10 competitors, at most 5 caveats, in the report's `language`, with no operator internals (usage-limit messages, account details, tool hints).

Agent Card: A2A v1.0 shape (`supportedInterfaces`, no `url` / `preferredTransport` at top level, security schemes where a bearer mode exists). The interface that is really served is MCP; the card must not claim JSON-RPC A2A operations that are not served.
