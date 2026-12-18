---
date: 2026-11-25
tags: [opinion, agents, ai]
---
# If there is no real agent in it, it is only a slide

My strong opinion: a one-day project should be AI-heavy in the middle. The interesting thing is an agent that really calls tools, stores what it did and can be replayed and measured. A beautiful interface on top of a fixed script is a mock-up, and a jury or a client sees through it in a minute.

## What I would build

- One real agent loop with at least two tools and stored runs.
- A tiny test set so we can say "it got 8 of 10 right" in the demo.
- A plain API so any interface (web, chat, command line) can sit on top.

## What worries me about simple ideas

A simple idea without real AI inside is easy to copy and has no moat. I would rather build something hard and half-polished than something easy and perfect. I also dislike the mobile app idea for one day: it hides the agent behind store plumbing.
