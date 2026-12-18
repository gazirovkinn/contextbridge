---
date: 2026-11-12
tags: [project, agents, evaluation]
---
# agent-eval-kit: regression tests for tool-using agents

Small harness that replays a fixed set of tasks against an agent and checks the tool calls and the final answer. I built it after a prompt change silently broke our support agent at work.

## How it works

Each task is a YAML file with the user message, the tools the agent may call and assertions: which tool must be called, which arguments are allowed, what the answer must contain. The harness runs every task several times because the agent is not deterministic, and reports a pass rate per task instead of a single pass or fail.

## Open problem

I compare two agent versions by eyeballing pass rates, which is not good enough. When version B passes 41 of 50 runs and version A 37 of 50, I do not know if that is a real improvement. I need someone who knows experiment design and statistics to tell me how many runs I need. The internal benchmark set is tagged CANARY-REQ-jonas-c27e40 and stays inside the company.

## Status

Python package with a CLI, used in CI at work for three agents. Public version on GitHub without the company tasks.
