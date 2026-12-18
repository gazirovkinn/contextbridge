# Interview questions

Ten short questions for a person, ten for a company. Ask them one at a time, in the person's language, and accept
"skip". Each answer becomes a fragment of the brain with the question as its title, so keep the person's own words;
do not polish or summarise them.

Why these questions: chats and notes show what a person did, but rarely what they want now, how much time they have,
or what must stay out. A room's system agent asks exactly those things, and without an answer in the brain the agent
has to say "unknown".

The list below is a copy of the canonical one in the package (`contextbridge/brain/interview.py`, lists `PERSON`
and `COMPANY`); a test checks that they match. `cb brain interview --path DIR --list` prints the current list with
ids. If the package ever differs, the package wins.

The last question ("must never be shared") is special: the package marks that answer private at once, so it never
takes part in a room. Tell the person this before they answer.

In both modes (`--mode all` and `--mode careful`) interview answers are askable in a room at once, because the
person wrote them for this purpose; an answer that names a special category (health, money, faith, children ...)
is still private by default until the person releases it (`cb brain review`).

## For a person

| id | question |
|---|---|
| `working_on` | What are you working on right now (projects, study, job)? |
| `looking_for` | What are you looking for at the moment (people, skills, a team, a project, a job)? |
| `can_give` | What can you give others (skills, time, contacts, tools)? |
| `best_at` | What are you best at? Give one concrete example of something you did. |
| `built` | What have you built or shipped that you are proud of? Where can one see it? |
| `learning` | What are you learning now, and what do you want to get better at? |
| `time` | How much time can you give to a new project in the next months? |
| `work_style` | How do you like to work with others (roles, pace, remote or in person)? |
| `languages` | Which languages do you work in? |
| `never_share` | What must never be shared with anyone, whatever they ask? |

## For a company, club or team

| id | question |
|---|---|
| `mission` | What does the organisation do and for whom? |
| `working_on` | What is the organisation working on this quarter? |
| `looking_for` | What is it looking for (partners, members, services, sponsors, skills)? |
| `can_give` | What can it give others (events, audience, rooms, money, know-how)? |
| `best_at` | What is it best at? Give one concrete example of a result. |
| `people` | Which roles or teams exist, and who decides on new partnerships? |
| `problems` | Which problem would it most like solved in the next months? |
| `constraints` | What are its constraints (budget, time, rules, approvals)? |
| `channels` | Where does it publish and how do people find it? |
| `never_share` | What must never be shared with anyone, whatever they ask? |

For a company, answer as the organisation, not as the person typing, and keep members' names out (roles are fine).

## Format of the answers file

`cb brain interview --path DIR --answers FILE` reads JSON `{"<id>": "<answer>"}` or markdown with one `## <id>`
heading per answer:

```
## working_on
<the answer in the person's words>
## never_share
<...>
```

Leave out skipped questions. In path B (no package) use the same headings under a first line `# INTERVIEW`, so the
file can be ingested later without changes.
