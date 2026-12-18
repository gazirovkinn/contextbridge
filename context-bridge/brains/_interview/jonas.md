<!-- Fictional interview answers of the demo persona Jonas Brandt (F5). Consistent with personas/jonas; no real person. -->
## working_on
At work I am replacing an old Celery setup with a small Postgres-backed job queue with row locks and idempotent handlers; email jobs already run on it in staging and the nightly data pipeline is next. For the Vienna hackathon I am preparing an MCP server template that a team can start from in the first hour. On weekends I write a log filter in Rust.

## looking_for
For the hackathon a domain expert with a real, repeated workflow that an agent could automate, ideally from marketing, SEO or GEO, or user research, who has real data and can tell me within minutes whether the output is useful. I also need someone who knows experiment design, because I compare agent versions by eyeballing pass rates.

## can_give
Building MCP servers, tool-using agents and the Python backend: the agent, the tools, the storage, a small data pipeline and the tests in one day, deployed in Docker so that it keeps running after the event. I also review MCP server designs.

## best_at
Building tool-using agents and read-only MCP servers. Example: my Postgres MCP server has three tools instead of thirty thin wrappers, a SELECT-only database role, a 5 second statement timeout and a 200 row cap, so safety does not depend on the prompt.

## built
agent-eval-kit, a harness that replays tasks against a tool-using agent and reports a pass rate per task; a read-only MCP server for Postgres; a Postgres-backed job queue; and a Rust log filter that handles a 2 GB file in 6 seconds instead of 48. The code is in my GitHub repositories.

## learning
Rust, next async with tokio, and enough statistics to know how many runs per task tell a real regression from noise.

## time
I have a full-time job, so evenings and the hackathon day on 18 December; after the event about four to six hours per week, Central European time. Saturday mornings stay reserved for Rust.

## work_style
Small steps: a short written plan, pair programming in the first hour, then async in chat. Tests before features. The person with the real user problem decides what is useful, I decide how it is built. Calm pace, no all-nighters; remote is fine after the event.

## languages
English and German; Python, SQL and some Rust.

## never_share
My salary and anything about where I will live next.
