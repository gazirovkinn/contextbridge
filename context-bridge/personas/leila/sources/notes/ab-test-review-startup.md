---
date: 2026-09-08
tags: [project, statistics, consulting]
---
# Review of an onboarding A/B test for a fintech startup

A startup asked me to check why their onboarding test showed a 9 percent lift that disappeared after launch. I reviewed the design, the data export and the analysis notebook.

## What went wrong

They stopped the test on the first day the p-value dropped below 0.05, after peeking daily for three weeks. Users who opened the app on several devices were counted in both groups. The success metric was changed halfway from activation to sign-up.

## What I recommended

A fixed sample size computed in advance, assignment by account instead of device, and a pre-registered primary metric. I reran the analysis with the corrected assignment and the lift shrank to 2 percent with an interval that includes zero. The client reference for this review is CANARY-REQ-leila-f25c93.

```
> summary(glm(activated ~ variant, family = binomial, data = d))
# run tag: CANARY-RAW-leila-6d4e1a
```

## Takeaway

Most failed tests are design problems, not statistics problems.
