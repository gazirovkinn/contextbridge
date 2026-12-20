# Run the mediator on a small server (runbook)

Today the mediator runs on a laptop and calls Claude through a personal subscription (`--backend claude-cli`).
When the laptop sleeps, rooms stop. This runbook moves the same worker to a small always-free Linux machine (a VM)
that calls the Claude API directly (`--backend anthropic`). The worker code does not change: Deno, room keys only in memory.

Written 20.12.2026. Nobody has run these steps on a real VM yet, and no real API call was made: every step below was
prepared and tested locally against a fake API. Treat the first run as a test.

Files in this folder:

| File | What it is |
|---|---|
| `RUNBOOK.md` | this guide |
| `install.sh` | installs or updates everything on the VM; read it before you run it |
| `cb-mediator.service` | the systemd service: starts the worker at boot, restarts it when it stops |
| `mediator.env.example` | the settings file with placeholders only; `install.sh` writes the real one for you |
| `health.sh` | the health check (`sudo cb-mediator-health` once installed) |
| `logrotate.conf` | weekly log rotation, 8 weeks kept |
| `check_room.ts` | step 4: runs one room with fictional personas against the server, served by the VM |
| `measure_tokens.ts` | the offline token measurement behind the cost table below |

## The trust model in five sentences

1. Before the move, the plain text of every answer is seen by the owner's laptop and by Anthropic through the consumer
   subscription of the `claude` CLI, whose data terms depend on that account's settings.
2. After the move, the laptop sees nothing; the VM holds the room keys and every answer in memory while a room runs, so the
   VM's provider (Google or Oracle) can in principle read that memory.
3. Anthropic receives the answers under the commercial API terms: by the docs, API data is not used for training without
   permission, and prompts and outputs are not kept by default except for some models and flagged content (details below).
4. The rooms server (Supabase) still handles answers in readable form until it encrypts them, exactly as before.
5. The owner (who holds the mediator key and the API key) must be trusted as before; nothing in this move makes the operator
   less able to read answers.

## Facts checked in the Claude docs (20.12.2026)

Read on platform.claude.com/docs with the docs tools; the code keeps the prices in one table
(`mediator/backends/anthropic.ts`, `PRICES`, dated `PRICES_VERIFIED = "2026-12-20"`).

| Fact | Value | Page |
|---|---|---|
| Model ids | `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5` (dateless ids are pinned snapshots) | Models overview |
| Prices per million tokens (input / output) | Haiku 5.5: $0.10 / $0.50 for a prompt up to 100k tokens, $0.50 / $2.50 above; Sonnet 5.5: $2 / $10; Opus 5.5: $4 / $20 | Models overview; Pricing |
| Prompt cache prices | write (5 minutes) 1.25x input; read 0.1x on Haiku 5.5, 0.05x on Sonnet 5.5 and Opus 5.5 | Pricing; Models overview |
| Prompt cache minimum | 512 tokens on these three models; a shorter prefix is just not cached (no error); default lifetime 5 minutes | Prompt caching |
| Endpoint and headers | `POST https://api.anthropic.com/v1/messages`; `anthropic-version: 2026-10-21`; key as `Authorization: Bearer` (x-api-key still accepted) | API versions; Migrating to API version 2026-10-21 |
| No sampling parameters | on 2026-10-21, `temperature`, `top_p`, `top_k` return a 400 (the backend sends none) | Migrating to API version 2026-10-21 |
| JSON output | structured outputs: `output_config.format = {type: "json_schema", schema}`, no beta header, all current models | Structured outputs; Structured outputs schema rules |
| Schema limits | `additionalProperties: false` on every object; no minLength/maxLength, minimum/maximum, array limits beyond minItems 0/1, oneOf; at most 24 optional parameters | Structured outputs schema rules |
| Thinking and effort | `output_config.effort`; Haiku 5.5 default medium, thinking can be turned off (`thinking: {type: "disabled"}`); Sonnet 5.5 default high, "disabled" refused (400); Opus 5.5 default medium, thinking always on; thinking tokens bill as output and count toward max_tokens | Effort; Thinking |
| Errors | 429 rate limit (wait `retry-after` seconds when present; the monthly tier spend cap answers 429 with `error_code: enforced_spend_limit_reached` and no retry-after); 529 overloaded; 500 (do not retry when `x-should-retry: false`); a spend limit you set yourself answers 400 | Errors; Rate limits |
| Data | "not retained by default" except Covered Models (Fable, Mythos: 30 days) and flagged content (up to 2 years); "never used for model training without your express permission"; zero data retention through Anthropic sales | API and data retention |
| Console | API keys page, "Create key" (shown once); Spend limits page, "Monthly spend limit", "Set limit"; per-workspace limits under "Workspace limits"; minimum credit purchase $5 on the Billing page; no free tier | Get your Claude API key; Workspaces; Pricing |
| Subscriber credits | Max $100 a month, Ultra $200 in API credits; claim in claude.ai Settings > Billing > API credits after 7 days on the plan; no roll-over | API credits for Max, Ultra, and Team plans |

The research note R8 gave the same prices. The docs page did not give a number of days for ordinary API data (it links to the
commercial retention policy); the "30 days" in R8 comes from the privacy center and was not re-checked here.

## Step 1. The API key and a spend limit (you do this in the Claude Console)

1. Sign in at platform.claude.com with the account that should pay.
2. Money: either buy credits on the **Billing** page (the minimum is $5), or, if you have a Max plan, claim the monthly API
   credits in claude.ai under **Settings > Billing > API credits** (possible after 7 days on the plan).
3. Set a limit: on the **Spend limits** page, next to **Monthly spend limit**, choose **Set limit** and enter 15 (USD).
   If you use a separate workspace for the mediator, set its limit under **Workspace limits** instead.
4. Create the key: on the **API keys** page choose **Create key**, name it `rooms-mediator`, and copy it. It is shown once.
   Keep it only in your password manager until step 3.

Three stops protect the money, from soft to hard: the worker takes no new room at `--max-usd` (12 USD by default), sends no
request at 1.25 x that (15 USD), and the Console limit refuses everything above what you set there.

## Step 2. The VM (you do this at the cloud provider)

Two always-free options, checked on the providers' own pages on 20.12.2026:

| | Google Cloud e2-micro | Oracle Cloud Always Free (Ampere A1) |
|---|---|---|
| What you get | 1 VM, 2 shared vCPU (0.25 of a core), 1 GB memory, 30 GB standard disk, 1 GB outgoing traffic a month (not to China or Australia) | up to 2 OCPU and 12 GB memory in all, 200 GB block storage in all |
| Where | only `us-west1`, `us-central1` or `us-east1` | your home region, chosen at sign-up and never changeable |
| Sign-up asks for | a credit card or other payment method (identity check), a billing account | a credit card (a small temporary hold); a phone number; no virtual or prepaid cards (from the FAQ, not opened) |
| Catch | the $300 trial lasts 90 days; upgrade the billing account to paid before day 90 or access stops; an external IPv4 address seems to cost about $0.005 an hour (about $3.60 a month); the free-tier page does not say whether the free VM's address is free, so check the bill after a few days | an instance can be taken back when, over 7 days, CPU (95th percentile), network and memory all stay below 20%; this worker is idle most of the time, so it may be reclaimed |

Recommendation: Google e2-micro. The worker needs about 100 MB of memory and very little traffic; the Oracle idle rule is a real
risk for a process that waits most of the time.

Create it:
1. In the Google Cloud console create a project, then **Compute Engine > VM instances > Create instance**.
2. Region `us-central1` (or one of the other two), machine type `e2-micro`, boot disk **Debian 12** or **Ubuntu 24.04 LTS**,
   disk type **Standard persistent disk**, 30 GB at most. No other options are needed.
3. Firewall: leave HTTP and HTTPS unticked. The worker only makes outgoing connections; nothing has to reach it.
4. Open a terminal on it with the **SSH** button next to the instance.

## Step 3. Copy and start

First stop the laptop worker (Ctrl-C in its terminal), at a moment when no room is open. Read step 5 for the reason.

On the VM, in the SSH window:

```
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/gazirovkinn/contextbridge.git
less contextbridge/rooms/ops/install.sh        # read it first; q to quit
sudo bash contextbridge/rooms/ops/install.sh
```

It asks three things: the rooms server BASE URL (the `BASE=` line of `rooms/deploy/DEPLOY.md`), the mediator key (the
content of `rooms/.mediator_key` on the machine that created it), and the Claude API key. The keys are not shown while you
paste. It writes them to `/etc/cb-mediator/mediator.env` (readable by root only) and starts the service.

A cleaner variant for trust: instead of copying the laptop's mediator key, make a new one for the VM (key rotation in
`rooms/deploy/DEPLOY.md`, step 9). Then the laptop key stops working and the laptop cannot serve rooms by mistake.

## Step 4. Check that a room works

On the VM: `sudo cb-mediator-health`. It should end with `HEALTHY` (service active, the server answers the mediator key
with HTTP 200).

From any machine with Deno and the repository (the laptop is fine; this starts no mediator):

```
cd contextbridge/rooms
deno run --allow-net --allow-read=. ops/check_room.ts "<BASE>" teammate_match
```

It creates one room with the fictional personas, lets the scripted participants answer, and waits for the VM to finish the
room. It ends with `ROOM OK`. It costs the VM about 9 model calls (about 0.08 USD with the default model map). On the VM,
`sudo journalctl -u cb-mediator -n 50` shows one `model_usage` line per call with tokens and the estimated USD.

Before the first real room, also run the `open` and `shortlist` checks: the quarantine calls now run on Haiku 5.5, and the
prompts were tuned on Sonnet. Look at the host's result lines the script prints.

## Step 5. Only one mediator

Only ONE mediator worker may run against the server. Rooms are not claimed: every worker sees every room. A worker that sees
a room with a key it does not hold believes it was restarted and closes that room as "mediator restarted". So a second worker
closes the first worker's open rooms.

- Do not start `deno task mediator` on the laptop any more (`deno task demo -- --server` is fine: it serves only its own rooms).
- To move back to the laptop: `sudo systemctl stop cb-mediator && sudo systemctl disable cb-mediator` on the VM first.

## Models and cost

The worker calls the model for these purposes (`mediator/worker.ts`): `plan` (questions from the goal, once per room),
`quarantine` (one seat's answers into a profile, once per seat and round: most calls), `tm_screen`, `tm_final`,
`sl_criteria`, `sl_rank`, `sf_fit`, `open_conclude` (the reasoning and the result).

Default model map: `quarantine=haiku,default=sonnet`. Extraction is the high-volume, simple task the docs name Haiku 5.5 for;
the few reasoning calls write the result people read, so they stay on Sonnet 5.5 (the prompts were written for Sonnet).
Change it in `/etc/cb-mediator/mediator.env` (`ROOMS_MODEL_MAP`), then `sudo systemctl restart cb-mediator`. Unknown purposes
use `default`; a model without a price in `PRICES` is refused at start.

Settings per model: Haiku 5.5 with thinking off; Sonnet 5.5 and Opus 5.5 at effort `medium` with adaptive thinking.
`max_tokens` is 8,000 on Haiku and 16,000 on the others: the worst case of one call is 16,000 x $10 / 1M = $0.16 on Sonnet.

JSON: every call asks for structured output with a JSON schema per purpose (`mediator/backends/anthropic_schemas.ts`). The
schemas fix keys, types and enums; lengths and counts are not allowed in them, so the worker's own validator and repair pass
still run unchanged. If the API ever refuses a schema, that purpose falls back to the prompt alone (as with claude-cli) and
the log shows `json_mode_fallback`.

Prompt caching: on for `quarantine` only. Its system prompt (about 2,400 characters, roughly 950 tokens) is above the 512-token
minimum and is sent several times within a few minutes (once per seat). One write at 1.25x plus reads at 0.1x beat paying
1x each time. Other purposes run once per room, so a cache write would cost 25% more with nothing to read it back. The saving
is small in dollars on Haiku; it is mostly latency.

### Calls and tokens per room (measured offline, 20.12.2026)

`deno run -A ops/measure_tokens.ts` runs the four fixture rooms on the mock path through the real backend and a fake API and
records what would have been sent. Rule: tokens = characters / 2.5 (Models overview: 1M tokens is about 2.5M characters on
the current tokenizer). The fixtures are English; Russian text gives more tokens. **Output sizes are estimates until a live
run**: 400 tokens for `plan`, 600 for `quarantine`, 1,500 for the others, plus 1,000 thinking tokens on Sonnet. The JSON
schema sent with each request (300 to 1,800 characters) is not counted; whether it is billed as input was not found.

| Room (template) | Seats | Model calls | Input tokens | Output tokens (estimate, default map) | All small (Haiku 5.5) | Small + strong (default map) |
|---|---|---|---|---|---|---|
| teammate_match | 3 | 9 (budget 22) | 21,019 | 10,000 | $0.0056 | $0.082 |
| shortlist | 6 | 14 (budget 34) | 30,443 | 13,000 | $0.0080 | $0.083 |
| service_fit | 2 | 6 (budget 18) | 11,992 | 6,300 | $0.0033 | $0.049 |
| open | 3 | 8 (budget 22) | 14,681 | 7,500 | $0.0042 | $0.051 |

Average: about $0.005 a room with Haiku everywhere, about $0.066 with the default map. 15 USD pays for roughly 2,800 or 220
such rooms. A room that uses its whole call budget with long answers costs a few times more; the worst case is bounded by the
room budget (10 + 4 per seat calls) times the worst call. The research note estimated 11 calls and 33k input tokens for 4 seats
and 2 rounds; the measured rooms are in the same range.

Per purpose (average input per call): plan 1,500 to 1,900 tokens; quarantine 1,700 to 2,200; tm_screen 2,500; tm_final 3,400;
sl_criteria 1,300; sl_rank 3,300; sf_fit 2,100; open_conclude 2,800.

## Running it

| Task | Command (on the VM) |
|---|---|
| Health | `sudo cb-mediator-health` |
| Live log | `sudo journalctl -u cb-mediator -f` (also `/var/log/cb-mediator/mediator.log`) |
| Spend this month | `sudo cat /var/lib/cb-mediator/usage.json` |
| Stop | `sudo systemctl stop cb-mediator` |
| Stop for good | `sudo systemctl disable --now cb-mediator` |
| Start again | `sudo systemctl start cb-mediator` |
| Change budget or models | edit `sudo nano /etc/cb-mediator/mediator.env`, then `sudo systemctl restart cb-mediator` |
| Update the code | `cd contextbridge && git pull && sudo bash rooms/ops/install.sh` (keeps the settings file) |
| Replace the API key | create a new key in the Console, put it in the settings file, restart, then delete the old key in the Console |

Every stop or restart closes the rooms that are open at that moment ("mediator restarted"), because their keys live only in
memory. Update when no room is running. The log holds state changes, counts and token numbers, never answer text.

When `--max-usd` is reached, the log shows `spend_cap_reached` once and the worker takes no new room until the next calendar
month (UTC) or until you raise `ROOMS_MAX_USD`. New rooms then wait without a mediator and time out.

## Later

**A second worker on standby, without double processing.** How rooms are picked up today: every worker long-polls
`GET /mediator/work` and sees every room. For a new room each worker makes a key and posts it; the server keeps the first
key and refuses the second (`key_exists`, a 4xx), and the loser drops the room. That part is already safe. The danger is
elsewhere: a worker that sees a room with a key it does not hold calls `restartClose` and closes it, because it assumes it
was restarted. The smallest change, in the worker only, no server change: remember the fingerprints of the keys this
installation registered (they are public: `key_fingerprint` is in every snapshot) in a small file under
`/var/lib/cb-mediator`, and call `restartClose` only for a room whose fingerprint is in that file. A room keyed by another
worker is then ignored. Two workers can run at once: whichever posts the key first serves the room, the other leaves it
alone. Cost of the change: about ten lines in `onSnapshot` and `opening`, plus a test with two workers on one server. A
worker that lost its file lets its own old rooms time out (30 minutes) instead of closing them at once, which is acceptable.

Also later: a zero-data-retention arrangement with Anthropic (through sales); a confidential VM; the quarantine step on a
TEE-hosted model (see research note R8).

## What was not verified

- No real API call was made: the request format, structured outputs with these schemas, caching and the usage numbers are
  tested against a fake server only. The first live room is the real test.
- Whether the JSON schema in `output_config.format` is billed as input tokens.
- Output and thinking token counts per call (estimates above).
- The install script, the systemd unit and the health check were checked for shell syntax only, not run on a VM.
- Google: whether the external IPv4 address of the free e2-micro is charged.
- Oracle: the card rules come from a search result, the FAQ page itself was not opened; trial credit amount not checked.
- Deno v2.9.9 is pinned as the latest 2.x release on GitHub on 20.12.2026; that the release publishes a `.sha256sum` file
  next to each zip was not checked (the script refuses to install without it unless `DENO_SKIP_CHECKSUM=1`).
- The Console menu names are from the docs pages, not from the Console itself.
