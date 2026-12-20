# Let your own Claude buy a skill (a test run, all money simulated)

Your Claude already knows your business. Here it shops for you on a skill marketplace: it finds a skill, talks the
deal through with the seller's agent in a private room, asks you before it buys, runs the skill, checks the result
with the seller, and pays only when the result is good. Everything here is fictional, and **the money is not real**
(SIM-USD test units).

## 1. Connect two things to your Claude

**ContextBridge Rooms** (the private rooms). Add it as a custom connector with the address `<ROOMS_BASE>/mcp`
(your organiser gives you `<ROOMS_BASE>`).
- Claude Desktop or claude.ai: Settings, Connectors, Add custom connector, paste the address.
- Claude Code: `claude mcp add --transport http contextbridge-rooms <ROOMS_BASE>/mcp`

**Skill market** (this marketplace, runs on your computer). You need Node 22.18 or newer and a copy of the
repository at `<REPO>`. The market starts the seller's agent with `uv` and the `claude` command line in
`<REPO>/context-bridge`; add `--runner-backend mock` to try it without a model on the seller's side.
- Claude Code:
  ```
  claude mcp add skill-market -- node <REPO>/integrations/skill-market/src/cli.ts mcp --rooms-server <ROOMS_BASE>
  ```
- Claude Desktop: open Settings, Developer, Edit Config, and add this to `claude_desktop_config.json`, then restart:
  ```json
  {
    "mcpServers": {
      "skill-market": {
        "command": "node",
        "args": ["<REPO>/integrations/skill-market/src/cli.ts", "mcp", "--rooms-server", "<ROOMS_BASE>"]
      }
    }
  }
  ```

## 2. Say this to your Claude

> Find a skill on the skill market that checks our SaaS vendor contract for risky clauses before we sign it, and buy
> it if it fits and the price works. The contract is attached (`fixtures/contract_saas_fictional.txt`, fictional).

Attach the file, or paste its text, in Claude Desktop. In Claude Code you can give the path.

## 3. What your Claude will ask you
- **Your price ceiling** for one run, if it does not know it. Only the room's neutral mediator reads it; the seller
  learns only whether the prices fit, never your number.
- **Your yes** to the purchase: which skill, from whom, at what price. Nothing is held before you say yes. (You can
  also set a spending rule, for example "up to 6 per purchase and 20 per month", and say yes to that rule once.)
- Maybe a detail of your business the seller needs, for example which governing law you accept.
- At the end, only if the review is undecided: whether to pay or take the money back.
