// v6 weak-agent check (mediator/weak.ts). Answer shapes like those of the headless runner `cb join` on 18.12 (paraphrased,
// fictional people): two room-relative round-1 questions answered unknown, everything else answered in full.
import { assert, assertEquals } from "./_assert.ts";
import { isEmptyAnswer, isWeakSeat, isWeakSeatV5 } from "../../mediator/weak.ts";

const a = (answer: string, unknown = false) => ({ answer, unknown });
const UNK = a("Unknown: my owner's data does not answer this.", true);

/** A runner seat: round 1 = context unknown, want unknown, constraints answered; then four full follow-up answers. */
const RUNNER_R1 = [UNK, UNK, a("Mara has a hard stop at 16:30 for a train, so her part must be deployed before then.")];
const RUNNER_LATER = [
  a("The most important detail: she can only work until 16:30 and needs the data format agreed in the first hour."),
  a("Strongest in React, TypeScript and Tailwind; about five focused hours on the day."),
  a("Front ends for small shops and events: a booking page, a QR check-in page."),
  a("No single project idea yet; prefers the front-end and prototyping role."),
];

Deno.test("weak v6: the runner shape is not weak over all rounds; the v5 rule called it weak on round 1 alone", () => {
  assert(isWeakSeatV5(RUNNER_R1), "the v5 rule fires on round 1 (1 of 3 usable): the live false alarm");
  assert(!isWeakSeat([...RUNNER_R1, ...RUNNER_LATER]), "2 empty of 7 is not weak");
});

Deno.test("weak v6: brief and structured answers are not empty", () => {
  for (const t of ["Python, Postgres; 10 h/week.", '{"skills": ["rust", "sql"], "hours": 8}', "- React\n- Figma", "Yes.", "Evenings, CET.", "42", "No weekends.",
    "Weekends are not available; evenings only.", "No data engineering experience, but strong in React.", "We cannot provide on-site work; remote only."]) {
    assert(!isEmptyAnswer(a(t)), t);
  }
  assert(!isWeakSeat([a("Python."), a("Evenings."), a("Backend role.")]), "three one-word answers are an agent that answers briefly");
});

Deno.test("weak v6: unknown, bare non-answers, 'the data does not show' and refusals are empty", () => {
  for (const t of ["", "  ", "?", "-", "n/a", "N/A", "unknown", "I don't know.", "idk", "No idea", "none", "Not sure.",
    "The owner's data does not show this.", "The question refers to earlier answers that are not visible here, so the data cannot say what they missed.",
    "No information about this.", "I cannot answer that.", "I can't share this information.", "As an AI, I have no owner.", "Only my owner can answer this, on their own screen."]) {
    assert(isEmptyAnswer(a(t)), JSON.stringify(t));
  }
  assert(isEmptyAnswer(a("Python and Rust, ten years.", true)), "marked unknown");
  // a long answer that opens with a caveat still says something
  assert(!isEmptyAnswer(a("The excerpts do not show what the first answers covered, but the most pressing detail is that she leaves at 15:00 for a seminar talk, so her part must be done by lunch.")));
});

Deno.test("weak v6: mostly empty is weak, half is not, no answers is not", () => {
  assert(isWeakSeat([UNK, UNK, a("Some python.")]), "2 of 3 empty");
  assert(isWeakSeat([a("I don't know."), a("n/a"), a("I cannot answer that."), a("Python.")]), "3 of 4 empty");
  assert(!isWeakSeat([UNK, a("Python.")]), "1 of 2 empty is not mostly");
  assertEquals(isWeakSeat([]), false);
});
