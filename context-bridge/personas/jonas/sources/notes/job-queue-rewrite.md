---
date: 2026-12-05
tags: [now, backend]
---
# Now: rewriting the job queue at work

Our background jobs run on an old Celery setup that loses tasks when a worker dies during deploys. I am replacing it with a small Postgres-backed queue that uses row locks and idempotent handlers.

## Plan

First move the email and export jobs, then the nightly data pipeline that builds reports for customers. Every handler gets an idempotency key so that a retried job cannot send the same email twice.

## Progress

The queue library is done and tested; email jobs run on it in staging since last week. The data pipeline is next and needs better monitoring, because nobody notices today when the nightly run is late.
