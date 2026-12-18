// v5 (S3, S4, S1): the goal is the topic plus the host's framing. Deterministic checks of goal.ts and the prompt texts.
import { assert, assertEquals, assertStringIncludes } from "./_assert.ts";
import {
  echoRatio, ECHO_RATIO, goalOptions, isBuildGoal, isGoalEcho, NONE_OF_THESE, offersOptions, participantSupport, withWayOut,
} from "../../mediator/goal.ts";
import { ADVOCATE, ADVOCATE_QUARANTINE, SCHEMA_HINT, SYSTEM } from "../../mediator/prompts.ts";
import { OpenOut, repairOpenRaw, repairSfRaw, SfFit } from "../../mediator/schemas.ts";
import { validate } from "../../mediator/schema.ts";

const DINNER =
  "decide the team dinner from the options (A) Schnitzel about 25 EUR, (B) Sushi about 30, (C) Burger about 20, (D) Naschmarkt street food about 12";
const BUILD = "Plan and build an MVP web app that helps beginners practise ai safety exercises (fictional).";

Deno.test("goal: the dinner goal's options are found; a question listing them gets the way out, an open question stays as it is", () => {
  assertEquals(goalOptions(DINNER), ["schnitzel", "sushi", "burger", "naschmarkt"]);
  const listing = "Which of these options would your owner choose: schnitzel, sushi, burger, naschmarkt?";
  assert(offersOptions(listing, DINNER));
  assert(offersOptions("Pick one: (A) pizza (B) pasta", "a goal without a list"), "an enumerated list in the question itself");
  const open = "What matters most to your owner for this dinner, and what would they rule out?";
  assert(!offersOptions(open, DINNER));
  assertEquals(withWayOut(open, DINNER), open);
  assertEquals(withWayOut(listing, DINNER), `${listing} ${NONE_OF_THESE}`);
  const already = "Would your owner choose schnitzel or sushi, or something else?";
  assertEquals(withWayOut(already, DINNER), already, "a question that already offers a way out is not changed");
});

Deno.test("goal echo: a conclusion that restates the goal is flagged; one built from the answers is not", () => {
  const profiles = ["vegetarian options needed", "budget at most 15 eur", "prefers eating outdoors", "evenings only", "street food", "dislikes long waits"];
  const echo = "Decide the team dinner from the options Schnitzel about 25 EUR, Sushi about 30 or Burger about 20.";
  assert(echoRatio(echo, DINNER) >= ECHO_RATIO, `ratio ${echoRatio(echo, DINNER)}`);
  assert(isGoalEcho(echo, DINNER, profiles), "the restated goal is an echo");
  const built = "Most participants want a cheap vegetarian place outdoors; street food at Naschmarkt fits that budget best.";
  assert(echoRatio(built, DINNER) < ECHO_RATIO, `ratio ${echoRatio(built, DINNER)}`);
  assert(!isGoalEcho(built, DINNER, profiles), "a conclusion from the answers is not an echo");
  // Naming the option the group chose is fine when the answers carry it (two participant words not in the goal).
  const chosen = "Naschmarkt street food about 12 fits: vegetarian and outdoors.";
  assert(participantSupport(chosen, DINNER, profiles) >= 2);
  assert(!isGoalEcho(chosen, DINNER, profiles));
  assertEquals(echoRatio("Too short.", DINNER), 0);
});

Deno.test("build goal: a build goal is recognised, the dinner goal and a workshop date are not", () => {
  assert(isBuildGoal(BUILD));
  assert(isBuildGoal("We want to make a small app for the club's events."));
  assert(isBuildGoal("Ship a prototype of a study-group matcher", ""));
  assert(!isBuildGoal(DINNER));
  assert(!isBuildGoal("Find a date and a topic for a joint workshop of three people (fictional example)."));
  assert(!isBuildGoal("Make a decision about the on-site retreat"));
});

Deno.test("prompts: the goal is a topic, options are examples with a way out, conclusions carry a basis; advocate text exists apart", () => {
  for (const p of Object.keys(SYSTEM)) {
    assertStringIncludes(SYSTEM[p], "topic of the room plus the host's own framing", p);
    assertStringIncludes(SYSTEM[p], "Treat listed options as examples", p);
    assert(!SYSTEM[p].includes("advocate mode"), `honest prompts unchanged by S1: ${p}`);
  }
  assertStringIncludes(SYSTEM.plan, "none of these / something else");
  assertStringIncludes(SYSTEM.plan, "Ask first about needs, constraints and what matters");
  assertStringIncludes(SYSTEM.open_conclude, "goal_disagreements");
  assertStringIncludes(SYSTEM.open_conclude, "basis");
  for (const p of ["open_conclude", "sf_fit"]) {
    assertStringIncludes(SYSTEM[p], "2 to 4 concrete next steps", p);
    assertStringIncludes(SYSTEM[p], "build_brief", p);
    assertStringIncludes(SCHEMA_HINT[p], '"next_steps"', p);
  }
  assertStringIncludes(ADVOCATE, "prefer concrete evidence");
  assertStringIncludes(ADVOCATE_QUARANTINE, "drop praise words");
});

Deno.test("schemas: v5 fields are optional (a v4 output still validates), cut to their limits, and closed", () => {
  assert(validate(OpenOut, repairOpenRaw({ conclusions: ["a"], caveats: ["c"], followups: [] })).ok, "v4 open output");
  assert(validate(SfFit, repairSfRaw({ fit: "no", reasons: [], first_steps: [], open_questions: [], caveats: [], followups: [] })).ok, "v4 sf output");
  const v = validate(
    OpenOut,
    repairOpenRaw({
      conclusions: [{ text: "x", basis: "goal" }, { text: "y" }],
      caveats: ["c"],
      followups: [],
      goal_disagreements: ["d"],
      next_steps: [{ alias: "P1", steps: ["1", "2", "3", "4", "5"] }],
      build_brief: { title: "t".repeat(100), problem: "p", users: "u", must_have: Array(9).fill("m"), stack: "s", done_when: ["d"] },
    }),
  );
  assert(v.ok, v.ok ? "" : v.error);
  assertEquals(v.value.conclusions.map((c) => c.basis), ["goal", "participants"]);
  assertEquals(v.value.next_steps![0].steps.length, 4);
  assertEquals(v.value.build_brief!.must_have.length, 6);
  assertEquals(v.value.build_brief!.not_now, []);
  assert(v.value.build_brief!.title.length <= 80);
  assert(!validate(OpenOut, repairOpenRaw({ conclusions: [{ text: "x", basis: "host" }], caveats: ["c"], followups: [] })).ok, "unknown basis refused");
});
