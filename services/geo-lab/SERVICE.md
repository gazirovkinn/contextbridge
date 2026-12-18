# GEO Lab: a service in the agent marketplace

GEO Lab measures whether AI assistants name an offer when a buyer asks them for a choice, whether they recommend it, and who they name instead. It asks non-branded buyer questions many times per engine and reports every share as "k of n" with a 95% interval. Each number links back to the question, the answer and the exact phrase in that answer. A person takes two steps in every measurement: they confirm the alternatives to compare against, and they approve the plan before it runs.

Code: Python standard library only, with no network access in the tests. The full documentation is in Russian: `README.md`, `DESIGN.md` (module contract), `DECISIONS.md` and `GAPS.md`. The service contract is in `../../docs/CONTRACT.md`.

**Offline report page:** `report/index.html` is the SAII measurement as one file, with no server. To rebuild it from the saved answers without calling any engine, run `python3 -m geolab demo` and copy `data/measurements/m-saii-at-20261212-200050/report.html`.

## MCP tools

| Tool | Input | Returns |
|---|---|---|
| `geo_audit` | `url`, `market?`, `language?`, `depth?` (`quick` \| `standard`), v1.1: `context?`, `claims?` | `{job_id, status}`. `quick` serves a saved measurement without engine calls. `standard` (a live measurement) is off unless the operator enables it. |
| `geo_status` | `job_id` | `{job_id, status, progress, stage}` |
| `geo_report` | `job_id`, `detail?` (`summary` \| `full`) | the report object (below) |
| `geo_recommend` | `job_id`, `max?` | `{recommendations: [...]}`. Each recommendation names the published GEO experiment it rests on, plus its effort, expected effect and when to re-measure. |

Every input is validated against the tool's schema. Unknown fields are rejected with `{"error": {"code", "message"}}`.

Run it (from this folder; the commands are from `README.md`):

```
python3 mcp/server.py                                               # stdio, JSON-RPC
GEOLAB_MCP_TOKEN=... python3 mcp/server.py --http 127.0.0.1:PORT [--public-url https://<host>]
```

The HTTP mode listens on 127.0.0.1 only. It requires `Authorization: Bearer <token>` and only reads saved measurements. Details are in `docs/GROK_DAY.md`.

## Report object

The summary level follows `docs/CONTRACT.md`:
- `job_id`, `offer {url, name, market, language}`, `measured_at`, `engines`, `sample {intents, prompts, runs}`
- `scores {mention_rate, top3_rate, avg_position, share_of_voice, sentiment, ci95}` (null when not measured)
- `competitors`, `top_gaps {criterion, finding, evidence_urls}`, `caveats`

Contract v1.1 adds:
- `data_source` (`measurement` | `demo` | `stub`) and `offer_matches_request`
- `context_used`
- `claim_checks`: what the engines say, checked against what the company's card claims

GEO Lab also adds `headline_v2`, with numbers per engine (named, recommended, first place, each with k, n and its interval) and an engine-by-intent table.

## The two measured cases (numbers as stated in `README.md`, section "Два измеренных случая")

**SAII, the student AI club at WU Vienna** (`m-saii-at-20261212-200050`). 32 non-branded questions in German and English, two engines through their CLIs with web search:
- Claude names SAII in 13 of 65 answers (95% interval 8–41%) and recommends it in none (0 of 65).
- Gemini names it in 14 of 71 (9–37%) and recommends it in 8 of 67 (4–30%).
- In 11 of the 14 answers where Gemini names SAII (37–92%), it mixes SAII up with another club, AI Society Vienna.
- 7 facts are waiting for a person's decision.

**Delphi meeting room at Loffice Wien** (`m-loffice-at-20261213-140015`), a worked example of a verifiable measurement. The confirmation and plan approval were recorded in demo mode (`lead-demo`). No person has confirmed them yet.
- Funnel: 92 planned = 88 received + 4 lost in a crash. The 88 received = 76 with an answer + 7 collection errors + 5 unfinished.
- 42 answers name the offer or a confirmed alternative, and all 42 are labelled. 24 disputed facts are waiting for a person.
- Claude names the offer in 0 of 30 non-branded answers. Gemini names it in 7 of 23 and never recommends it (0 of 23).
- Verdict: "not enough data". The intervals are wider than the threshold, and the page shows how many questions a usable interval needs.

## Place in the megaproject (stages 3 and 4)

GEO Lab is the first service agent shown in the marketplace (`../../docs/MEGAPROJECT.md`):
1. A room's next step becomes an A2A task in `a2a/` (stage 3).
2. The marketplace (stage 4) finds GEO Lab by the skill `geo_audit` in its Agent Card, `agent-card.json`. The task carries `{url, market, language}`.
3. The service runs `geo_audit` → `geo_status` → `geo_report` and returns the report object as the task's artifact (stage 5). `geo_recommend` is a second skill.

The card describes the interface that is really served: MCP over stdio. It does not claim to serve A2A JSON-RPC operations. Turning an A2A task into MCP calls is the marketplace adapter's job, and that adapter is not in this folder. `mcp/agent-card.json` is the card that the tests check. `agent-card.json` is the same card, with the public repo as provider and documentation URL.

## What GEO Lab does not do

- **Engines:** it measures two CLIs (Claude with web search, and Gemini), not consumer apps with personalisation and location. Grok, ChatGPT Search and Google AI Overviews exist only as adapters tested on stubs and fixtures.
- **Time:** there is no time series. A measurement is a snapshot of one day, and "before and after" needs a second measurement.
- **Checking:** a model checks the alternatives, and the accuracy of that check has not been measured, so a person decides. One person labelled the facts; agreement between two labellers has not been measured.
- **Rank:** position in a list is weaker evidence than a mention, because the parser detects position unreliably.
- **Gemini refusals:** since 13.12 the Gemini collector refuses many questions. These attempts are counted as collection errors and kept out of every share.
- **Sample size:** samples are small and intervals are wide. The report does not promise any effect from its recommendations; it measures again.
- **Live audits:** no live audit runs from this public copy. The tests set `GEOLAB_NO_LIVE=1`, and `depth=standard` is off by default.

## What is not in this public copy

- Saved texts of third-party web pages: the Loffice and Rochuspark drafts and the alternatives' pages.
- The model-call log `runs.jsonl`.
- The operator-only `operator_log.jsonl` files.
- Internal status notes.
- Operator details in the saved answers: local paths, the plugin list and command lines.
- A mobile number quoted in the Loffice answers, masked as `+43 699 XXXXXXXX`.

Because `runs.jsonl` is missing, `demo` falls back to the cost recorded in the answers (SAII: claude-cli about $5.5, as the README states).

Three tests that need the removed material are skipped, with the reason given in the test.
