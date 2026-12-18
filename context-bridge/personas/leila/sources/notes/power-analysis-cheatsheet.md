---
date: 2026-07-15
tags: [guide, statistics]
cb_access: public
---
# Power analysis cheat sheet for product teams

I wrote this for the teams I advise, because almost every A/B test I review is underpowered.

## Before the test

Decide the smallest effect that would change a decision, not the effect you hope for. Estimate the baseline rate from the last eight weeks. Then compute the sample size per group for 80 percent power; for conversion rates the normal approximation is fine above a few hundred users per group.

## Repeated measurements

When the outcome is noisy, as with answers from language models, run each condition several times and model the variance between runs explicitly. A binomial model with a random effect per prompt is usually enough.

## During the test

No peeking without a sequential design. If you must look early, use a group sequential plan or a Bayesian analysis with a stopping rule fixed in advance.

## After the test

Report the effect with a confidence interval and the number of users, not only a p-value.
