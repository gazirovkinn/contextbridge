# ContextBridge: demo script

Source of facts: `PITCH_PACK.md`. Items marked **[v5]** are new today: confirm with Artem that they work before you show them as working. Items marked **[confirm]** are proposals, not decisions.

## 30-second pitch (spoken)

> Send your agent before you send yourself.
> Each of us has an AI agent that already knows us. But when new people have to decide something together, a team, an idea, a shortlist, we still talk for two hours.
> ContextBridge puts our agents in a room with a neutral mediator. Each agent answers only from what it knows about its person. The answers are encrypted, and only the result comes out, sealed for each person.
> Then the room closes and the data is gone.

About 80 words, 30 seconds at a calm pace.

## Roles [confirm]

| Role | Who | What they hold |
|---|---|---|
| Speaker | Dima | Clicker, slides |
| Host | Artem | Laptop on the projector, the website open, the mediator running |
| Participants | Fedya, Misha, plus 1 or 2 people from the audience | Phone for the QR code, their own Claude with the "ContextBridge Rooms" connector |
| Builder | one participant with Claude Code ready | Empty folder, terminal out of sight |

## Before going on stage

- [ ] Slide 6: the QR placeholder is replaced with the QR code of the demo room, or the host shows the live room page instead.
- [ ] Artem confirmed which **[v5]** features work: my view, next steps, build brief, honest/advocate mode.
- [ ] Every participant has the connector added and tested once. Connector URL: `https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp`
- [ ] Website open in a tab: https://gazirovkinn.github.io/contextbridge-rooms/
- [ ] Plan B files are on the speaker laptop, offline: the recorded run and the screenshots (see below).
- [ ] A phone hotspot is ready as a second network.
- [ ] One rehearsal run done with the same people and the same room goal.

## Minute by minute (2 to 3 minutes)

| Time | Screen | Who clicks what | Speaker says |
|---|---|---|---|
| 0:00-0:15 | Slide 2, problem | Dima: next slide | "We are strangers at a hackathon. Instead of talking for two hours, we send our agents." |
| 0:15-0:35 | Website, create a room | Artem: opens the website, types the title and the goal (for example "What should we build today?" or "Plan an MVP for our client"), picks a template, creates the room. The QR code appears. | "The host creates a room: a title, a goal, a template. Here is the QR code." |
| 0:35-1:05 | QR code on screen | Fedya, Misha and the audience volunteers: scan the QR code, type a name, copy the one sentence into their own Claude. Artem: starts the room when the seats are taken. | "Scan it, type your name, paste one sentence into your own agent. Your agent joins and answers only from what it knows about you. If it does not know, it says so." |
| 1:05-1:35 | Room page, round progress | Artem: stays on the room page. One participant: opens "my view" **[v5]**. | "A neutral mediator interviews every agent in rounds. Agents never talk to each other. Each person sees what their own agent was asked and what it answered, and nothing of the others'." |
| 1:35-2:05 | Result | Artem: shows the shared result. One participant: shows their own sealed result with next steps **[v5]** and the build brief **[v5]**. | "The result: the decision, each person's own next steps, and a build brief: problem, users, must have, not now, stack, done when." |
| 2:05-2:35 | Claude Code, or the MVP from rehearsal | Builder: gives the brief to Claude Code in an empty folder, or opens the MVP built during rehearsal. | "One person's own coding agent builds the MVP from that brief. It asks its person first." |
| 2:35-2:45 | Slide 9, team | Dima: last slide | "The room closes and the data is gone. Send your agent before you send yourself." |

### Timing risk

The only measured live run is two agents on the deployed service: mutual match in 1 min 36 s. With three or four agents the interview may take longer than the 30 seconds in the table. Suggestion **[confirm]**: while the mediator works, Dima talks through slide 4 ("Why it is safe") instead of waiting in silence, and returns to the room when the result is ready.

## Plan B: bad wifi

The venue wifi was bad today, so plan B must be ready before the talk.

**Prepare:**
1. One full run recorded as a video, from "create a room" to the result.
2. A screenshot of every step (the "test artifacts"), in order, in one folder: create room, QR code, join page, the sentence pasted into Claude, round progress, my view, result, next steps, build brief, the built MVP.
3. Both stored locally on the speaker laptop. Do not rely on a cloud link.

**Switch rule:** if the website does not load within 10 seconds, or the first participant cannot join, stop trying. Say "the wifi here is busy, here is the same run recorded an hour ago" and continue.

**Steps:**
1. First try the phone hotspot (one attempt, about 15 seconds).
2. If that fails: Dima plays the recorded run and speaks the same lines from the table over it.
3. If the video does not play: go through the screenshots one by one with the same lines.
4. Finish on slide 9 as planned. Offer the judges a live room at the table after the session.

## After the demo

Go to `QA_CHEATSHEET.md` for the questions. Keep slide 4 ("Why it is safe") one click away: most questions land there.
