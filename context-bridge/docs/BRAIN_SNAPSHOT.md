# Brain snapshot: a company brain in one step

Stage 0 of `docs/MEGAPROJECT.md`. The owner's brief: a company that has no "digital brain" presses one button and gets
one; a person uses their own knowledge base as it is. This page is about the company half. Until now every company
brain (for example `brains/aiclub`) was built by hand from prepared persona files.

The goal is narrow: the company's agent sits in a room, answers the mediator from the brain with a quote and its
source, and says "I don't know" for everything the brain does not hold.

## Three ways, and one more

| | (a) local command reads the website | (b) prompt pack in the company's own assistant | (c) hosted button on the rooms website |
|---|---|---|---|
| Steps for the company | Install and run one command: `cb brain snapshot --site URL --out DIR`. A terminal is the barrier. | Paste one prompt, answer the questions, read the file, save it. No install to write it. One command to load it. | Paste a URL, press a button. |
| Privacy | Only public pages. Runs on the company's computer, and the brain stays there. | The assistant already holds the data. The prompt makes it ask before any private source and leave out people's data. The owner reads the file. We cannot enforce what happens inside their account. | The service would store every company's brain. Today it stores none. It would become a data processor for all of them. |
| Answers in a room | Only what the website says. Websites rarely say what the company is looking for or can give. Code checks that every quote is verbatim. | Best coverage of LOOKING_FOR and CAN_GIVE, because the assistant asks the owner. Risk: an invented fact. Every line carries `source:`, and the owner's read is the check. | Same as (a), plus whatever the server adds. |
| Cost | Building makes no model calls. One model call per room question: 0.013 USD with Sonnet in the live run below. | Nothing for us. The company's own subscription pays. | Hosting, crawling and every room answer on our bill. |
| What breaks | Pages built by JavaScript have no text in their HTML (2 of the 3 pages in the live run). PDFs are skipped. Cookie walls and robots.txt can stop the crawl. | The assistant may ignore the format (`cb brain check` catches that) or invent a fact (only the owner catches that). | Anyone can press the button for someone else's website. That is impersonation unless ownership is proven (a DNS TXT record or a file under `/.well-known/`). The server fetching URLs is an SSRF risk (it must block private addresses and redirects). |

**(d) Combine (a) and (b) in one command.** The website gives the public base, with a source page for every item. The
assistant's file gives what websites never say. `cb brain snapshot --site URL --file company_brain.md --out DIR`
builds one brain from both. The ten company interview questions (`cb brain interview`, already built) are a third
input for owners who prefer typing answers to using an assistant.

**Rejected: let the agent read the website live in the room.** No brain at all, but every room question becomes a
fresh fetch of untrusted text with no source check, and the injection surface opens again on every question.

## How website text stays harmless

Website text is untrusted. Script, style, navigation, footer and hidden elements are not read (`hidden`,
`aria-hidden="true"`, `display:none`). Every sentence goes through `injection.sanitize_sentences`. A sentence that reads
like an instruction is dropped and listed in the report. The special-category pass runs as for every source, so a
contact page with e-mail addresses stays out of rooms. This is a filter, not the defence. The defence is structural:
the model gets the excerpts as data, and code keeps only verbatim quotes of retrieved chunks. The test
`test_injection_page_does_not_change_the_agent` builds two brains, one from a site with an injection page and one
from the same site without the injected text, and checks that six room questions get identical answers.

## Live run (one, 20.12.2026)

The public website of a public student organisation (named in the review report, not in this public repository),
page cap 10, robots.txt allowed everything. Three pages were found. The home page gave 7 chunks.
The imprint and privacy pages are built by JavaScript and gave no text. There were 5 questions and 5 model calls
(`claude -p --model sonnet`). The three questions the home page covers (what the club does, which workshops,
what it offers companies) were answered with verbatim quotes. The two it does not cover (number of members,
membership fee) got "I don't know". One answer came back in German to an English question. The run also showed glued
words (`minutesWorkshop`) between inline elements; that is fixed in the code since. Raw output is outside the
repository.

## Recommendation

For a small company with no technical person, start with the prompt pack (b). It is the only way without an install
to write the brain. It gets what websites never say: what the company is looking for and what it can give. Nothing
leaves the company's own assistant. Where someone can run one command (the owner, or a helper in ten minutes), load
the file together with the website snapshot (a) in the same command: `cb brain snapshot --site URL --file
company_brain.md --out DIR`. The code then makes the agent quote its sources and say "I don't know" for the rest. Do
not build the hosted button (c) yet. It would make the service store every company's brain and pay for its answers,
and without a proof of website ownership anyone could sit in a room as any company. Build it only after ownership
proof and a retention rule exist.

## What was built (branch `artem/brain-snapshot`)

- `cb brain snapshot --site URL [--docs DIR] [--file FILE] --out DIR`. It reuses the existing pipeline:
  `Brain.create` with kind company, the privacy pass before and after, `Store.ingest`, and the Drive reader for
  `--docs`. The crawler is `contextbridge/connectors/website.py`, standard library only, and lives outside `brain/` so
  the brain package still imports no network module. The rules: same origin, robots.txt (401, 403, 5xx or an
  unreachable file stop the crawl), a page cap (default 25), a 1 s delay (raised by Crawl-delay), 1 MB per page, and
  binary files skipped. Every chunk keeps its page URL. `snapshot_report.json` lists what was read and what was left
  out, and why.
- Privacy mode `careful`: the company's own public pages and its brain file can be asked at once. Document folders
  wait for review as before. This is my choice; with the old rule a website snapshot answered nothing until the owner
  released it.
- `docs/COMPANY_BRAIN_PROMPT.md` (the prompt pack), `cb brain check FILE` (the validator,
  `contextbridge/brain/company_file.py`) and a fictional sample in `fixtures/company_brain/`.
- Tests, offline: `tests/brain/test_brain_snapshot.py` (fictional fixture site `fixtures/snapshot_site`, served from a
  local server inside the test), `tests/brain/test_company_file.py` and `tests/rooms/test_snapshot_room.py`
  (a snapshot brain answers through the runner's own path and through a full `cb join` on the contract test server).
- The button, in the local web UI only: "Build a brain from a website" in the Second brain section (`cb web`). It sends
  `POST /api/snapshot` (launch token required) to the same `contextbridge.snapshot.snapshot()` and shows the pages
  read, what was left out and why, the dropped sentences, the pages kept private and every item with its page. It
  refuses hosts that resolve to loopback, private or link-local addresses. A redirect from a public host to a private
  one is not checked yet; (c) would need that check.
