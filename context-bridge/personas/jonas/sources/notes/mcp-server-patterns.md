---
date: 2026-09-21
tags: [guide, mcp]
---
# MCP server patterns I keep reusing

Notes from building four MCP servers this year: what worked, what I would not do again. Most of them expose internal data to an agent in a read-only way.

## Tools, not endpoints

An MCP tool should match one question the agent actually asks, not one REST endpoint. My Postgres server has three tools (list tables, describe table, run read-only query) instead of thirty thin wrappers. Fewer tools gave noticeably better tool choice from the model.

## Safety by construction

The database role used by the server can only SELECT, and every query runs in a read-only transaction with a 5 second statement timeout. I never rely on the prompt to stop writes. Results are capped at 200 rows and the server says so in the response.

## Transport

Stdio for local clients, streamable HTTP when a remote agent needs access. I put the HTTP version behind a reverse proxy with a token check and log every tool call with its arguments.

## Testing

Each tool has a pytest suite that calls the handler directly, plus one end-to-end test that starts the server and talks to it through the official Python client.
