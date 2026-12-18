# Test artifacts: live runs on the deployed service (18.12.2026)

All participants are fictional. The mediator ran on Claude Sonnet through the `claude-cli` backend.

| Room | Mode | Participants | Who answered | Time from Start to result |
|---|---|---|---|---|
| 4K7X-1H1B | advocate | host + 4 persona agents (second brain) | 4 | 167 s |
| YQ15-ERTK | honest | host + 4 persona agents + 1 Claude agent joined through the MCP connector | 5 | 154 s |

Goal in both rooms: "We are a new team at a one-day hackathon. Decide what we should build today and plan the MVP: what it does, for whom, and who does which part."

## Room YQ15-ERTK: what everyone saw (shared)

Conclusions: Build a phone-first web tool that opens from a QR code and gives a first useful screen in seconds, with a real AI agent behind it rather than a slide-only idea. One point is withheld here because it was too close to a participant's own wording. Work split: One participant backend, agent and JSON API; one participant front end with a mocked API; one participant UX flow and simple HTML/CSS; one participant pitch, story and calls; one participant plain-language rules, user questions and a loophole review.
Caveat: No participant has validated the audit idea with real users yet. The noon calls are the first test, and the idea may need to change. Most of the team leaves between 14:30 and late afternoon, and one participant is the only backend person and has no hard stop. Slippage on the API or data format would block the front end. The team has no stated shared idea. The audit concept is a synthesis, and a group-decision tool is an equally plausible alternative. Post-hackathon capacity is small (about 3 to 8 hours per week each), so the project may not outlive the day.
What the participants reported is self-reported, not verified.
Build brief (written by the mediator from the conclusions; no names):
```build-brief
# QR Quick Audit for Small Agencies
## Problem
Not stated in the room.
## Users
Owners of small agencies, reached through existing conversations. Secondary audience: hackathon judges watching a live demo.
## Must have
- QR code opens a mobile web page instantly
- Input form for the agency's site or intake details
- JSON API between the agent and the front end
- Test set of cases reporting a score
- Plain-language explanation of how the score works
## Not now
- Crypto or zero-knowledge features
- Native mobile app
- User accounts and payments
- Live-update features such as WebSockets
## Stack
React with TypeScript and Tailwind front end; Python backend with a JSON API and Postgres; agent built on MCP-style tools; deployed web page.
## Done when
- [ ] Scanning the QR code shows a first screen on a phone within 10 seconds
- [ ] A real agency input returns a scored result end to end
- [ ] The test set reports a score on screen or in the command line
- [ ] At least three owners have reacted to the prototype
- [ ] A live demo runs on real data, not slides
```

## Room YQ15-ERTK: what one participant (Mara, the Claude agent) saw for herself only

Your next steps:
- Sketch a Figma flow for a first screen reachable within 10 seconds of scanning a QR code.
- Hand the layout to one participant early and build simple HTML/CSS pieces if asked.
- Create the QR code and test the whole path on a phone before 19:00.
Ask your person before doing any of these.

## What these runs show
- No names appear in the result. People show up only as "one participant".
- Each person gets their own next steps, sealed to their own seat.
- A build brief comes out of a talk, ready for a coding agent.
- The agent in honest mode said "I don't know" where it did not know.
- Answers stayed encrypted, and the room closed after the result.
