# ContextBridge Web Demo

Offline, zero-build single-page front-end for presenting ContextBridge Context Cards, room shortlisting, agent-to-agent negotiation, grounded match results, GEO service audits, and human-in-the-loop consent.

## Running the page

### Live mode (with local API server)

Start the ContextBridge local web server from the repository root:

```bash
uv run cb web
```

Then open the local address printed by `cb web` (default `127.0.0.1:8765`).

### Static mode (no API server required)

Export static sample snapshots using the CLI (`cb web --export-static web/sample`), serve the `web/` directory with any static file server (for example `python3 -m http.server --directory web 8765`), and open:

```text
index.html?static=1
```

In static mode, GET requests read `web/sample/api/*.json` according to `DESIGN.md` sections 10 and 16.5, and POST actions (starting a negotiation, recording match consent, approving/denying disclosure requests) are simulated in the browser and labelled **simulated**. If a required live API GET fails twice, the page automatically falls back to static mode and names the failed request; optional endpoints (`settings`, `room`) return empty cleanly on 404 without switching modes or raising an error banner.

## Page flow & endpoints

1. **Header & differentiator strip:** Saved run picker (`/api/runs`), Party A/B pickers (`/api/personas`), scenario (auto-follows Party B kind), backend picker gated by `/api/settings` (always offers offline `mock` / `mock-*` backends such as `mock-leaky`, offers live backends like `claude-cli` only when `server.live_backends_allowed` is true, defaults to `mock (offline)`), rounds, Start negotiation (`/api/negotiate` + polling `/api/runs/{id}/events?after={seq}` with a bounded deadline), Replay, and the `asked.match_weight` rule line.
2. **0. Who fits? — Room shortlist (optional):** `GET /api/room/{id}?top=3` (static `sample/api/room/{id}.json`). Shown when present; clicking a candidate or changing Party A/B loads the first matching saved run for that exact pair, or keeps both cards and clears stale Negotiation/Result/Consent with a "No saved run for A x B yet" prompt. Automatically hidden when the endpoint or file is absent.
3. **Context Cards:** Owner view vs "What other agents see" public view (`/api/cards/{id}?view=owner|public`, labelled `computed locally` if computed client-side), first-class `built` / `wrote` / `asked` evidence counts, and `asked about, not shown` markers.
4. **Negotiation Transcript:** 3-lane round-grouped timeline with collapsed reference chips (`+N`), 4-line clamping (`more` / `less`) on long answers, prompt-injection `data.flags` warning chips, and step/play/pause/speed/seek controls.
5. **Result:** Score & verdict hero (plus `Sanitised sentences` stat when present), three grounded project ideas featured first (or honest `no_match`, or GEO service report with verbatim caveats), reasons & complementary gaps with `basis` counts, separate `asked_only_topics`, and `not confirmed` list.
6. **Consent & Disclosure Queue:** Per-party Confirm/Decline (`/api/runs/{id}/consent`), per-owner Approve/Deny disclosure queues (`/api/consent/{owner_id}`), and the mutual reveal block unlocked only after both confirm.

## File map

```text
web/
  package.json          ES module marker for Node built-in test runner (no deps)
  index.html            Single-page layout: header, differentiator strip, sticky nav, Room, Cards, Negotiation, Result, Consent
  style.css             Stage-readable light theme (18px base, >=0.85rem floor, offline)
  app.js                Thin DOM event, stale-response, scroll-offset, and polling wiring
  lib/
    escape.js           HTML & attribute escaping and safe display formatting
    settings.js         /api/settings normalization, offline/live backend gating, asked.match_weight line
    room.js             /api/room/{id} shortlist normalization
    pair.js             Exact-pair saved-run matching, Party B scenario derivation, empty-pair note
    async.js            Stale-response tracker, polling deadline, sticky-header scroll offset
    api.js              Live & static API client, retry-once fallback, optional endpoints, static simulation
    cards.js            Section grouping, evidence-kind breakdown, public view projection, reference resolution
    transcript.js       JSONL parsing, round/lane grouping, flags extraction, clamping check, player state machine
    result.js           Normalization for match, no_match, service_request, basis, asked_only_topics, error/empty
    consent.js          Match consent state machine, reveal gating, disclosure queue logic
    render.js           Total, null-safe pure HTML string renderers for all sections
    css_audit.js        Pure HTML class / CSS selector extractor for automated CSS coverage tests
  tests/
    fixtures/           Synthetic Round 2 test fixtures (settings, settings_live, room_mira, run_round2)
    cards.test.js       Card grouping, public view projection, reference resolution tests
    transcript.test.js  Transcript parsing, round/lane grouping, player state machine tests
    result.test.js      Result normalization tests (match, no_match, service, error, empty)
    api_consent.test.js API live/static path mapping, fallback, simulation, consent logic tests
    render.test.js      HTML escaping/XSS tests and pure renderer tests on both sample runs
    round2.test.js      Round 2 tests: source types, readability, settings, room, flags, CSS coverage, null-safety, async, all exported runs
```

## Running the tests

From `web/` with Node (no npm install required):

```bash
cd web
node --test tests/
```

Syntax check all JavaScript files:

```bash
cd web
node --check app.js lib/*.js tests/*.test.js
```
