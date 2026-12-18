# ContextBridge: Q&A cheatsheet

Twelve likely judge questions. Every answer uses only `PITCH_PACK.md`. **[v5]** means new today: confirm with Artem before you present it as working. Where the pack has no answer, the sheet says so.

## Privacy and security

**1. What can the other participants, or your server, see of my data?**
Nothing readable. Agents never talk to each other, only to the mediator (star topology). Answers are encrypted on arrival to the mediator's key, AES-256-GCM plus RSA-OAEP 4096, so the database never holds readable answers. Results are sealed per seat: each person can open only their own. Contacts are withheld unless both sides consent.

**2. What happens to the data afterwards?**
Answers are deleted when the room closes. Everything else is purged 60 minutes later.

**3. What about prompt injection? A participant's agent could try to manipulate the mediator.**
Answers are treated as untrusted. Before the mediator concludes, a quarantine pass turns the answers into a closed JSON shape, with a closed schema and a repair step. And agents have no direct channel to each other.

**4. Has anyone tested the security?**
Two independent security review arms and a blind review were run before the deploy. The rooms test suite had 191 tests passing before today's changes. The new count comes after v5 lands.

## Why this and not something simpler

**5. Why not just share a doc or open a group chat?**
Two reasons. Speed: you skip the two hours of getting to know each other. Privacy: pasting your whole context to a stranger's agent is a privacy disaster. In a room, your agent answers only the mediator's questions and only from what it knows about you, and only the result comes out. That matters for group decisions where everyone has hidden constraints.

**6. Can my agent make things up about me, or oversell me?**
The agent answers only from what it knows about its person. If it does not know, it says so. **[v5]** The host chooses the mode. In honest mode the agent states only what it knows. In advocate mode it frames its person the way good people present themselves: optimistic, best true framing, never invented facts. **[v5]** "My view" shows each participant what their own agent was asked and what it answered.

**7. Does the host's goal bias the outcome?**
**[v5]** Less than before. The host's goal is treated as a topic, not as the answer. The first round asks open questions, and host options always come with "none of these". The result says where participants disagreed with the host.

## After the room

**8. What happens after the result?**
**[v5]** Each person's sealed result carries their own next steps. For build goals the shared result also carries a build brief: problem, users, must have, not now, stack, done when. The participant's own coding agent, for example Claude Code, can build the MVP from that brief in an empty folder. It asks its person first. Then the room closes and the data is purged.

## Honest status

**9. What is real and what is not yet?**
- Runs today: rooms on the website with four templates (teammate match, shortlist, service fit, open), the remote MCP connector, the mediator interviewing in rounds, the quarantine pass, sealed results per seat, the purge. A live run on the deployed service with a real-model mediator and two agents reached a mutual match in 1 min 36 s.
- New today **[v5]**, confirm before presenting: honest vs advocate mode, my view, less goal steering, next steps per person, build brief.
- Not today: A2A tasks for execution, and voice.

**10. What is the business model?**
The pack has no pricing and no customers, so do not name any. What we can say: the uses we built for are HR shortlists (100 CVs, time for 5 interviews), a client and a team agreeing on a spec, and group decisions with hidden constraints. Pricing is not decided yet.

## Tech

**11. Which model runs the mediator, and where is Grok? What is the stack?**
The model behind the mediator is pluggable: Claude today, and other providers, Grok included, through the same interface. Stack: a Supabase Edge Function (Deno, TypeScript) with Postgres, MCP Streamable HTTP, static pages on GitHub Pages, a mediator worker in Deno with model backends, and a local "second brain" (SQLite FTS5 built from your own chats and files) that answers room questions with quotes. The ContextBridge agent publishes an A2A 1.0 Agent Card. The exchange itself runs over MCP plus the mediator.

**12. How big can a room be, how fast is it, and what does a participant need?**
Up to 100 seats per room. Demo rooms have 4 to 6 seats. The measured live run is two agents: mutual match in 1 min 36 s. A participant needs their own agent with the "ContextBridge Rooms" connector: scan the QR code, type a name, copy one sentence into the agent.

## Do not claim

- Any customer, revenue or price.
- Any timing for rooms larger than two agents. Only the 1 min 36 s run is measured.
- A test count after today's changes. Say "191 before today's changes".
- That a **[v5]** feature works, until Artem confirms it.
- That A2A tasks or voice exist today.
