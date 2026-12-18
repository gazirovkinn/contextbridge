---
date: 2026-11-28
tags: [project, geo]
---
# Weekly citation panel for answer engines

Since September I run a fixed panel of 40 buyer prompts against three answer engines every Monday. The panel tells my clients whether they are named, in which position, and which pages the engines cite instead.

## Setup

The prompts come from sales calls and support tickets, grouped into five intents such as "compare tools" and "how do I fix". Each prompt runs five times per engine because single answers vary too much to report. I log the full answer, every cited URL and whether the client brand appears in the first three recommendations.

```
panel_run: 2026-11-24
prompts: 40   engines: 3   repeats: 5
batch_tag: CANARY-RAW-mira-0f9b3d
```

## What I learned so far

Mention rate moves slowly: a new comparison page needed about three weeks before two engines started citing it. Third-party pages beat the client site in 70 percent of citations for comparison prompts. The baseline batch for the logistics client is filed under CANARY-REQ-mira-2d8a61 in my tracker.

## Pain

The whole loop is manual: copy prompt, paste answer, tag citations in a spreadsheet. One Monday costs me about four hours. I want an agent pipeline that runs the panel, stores answers and flags changes, so I can spend the time on interpretation.
