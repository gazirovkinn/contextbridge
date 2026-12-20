// v8 (CHANGES_V8_GUARDS.md, D2): words of a sentence an owner marked private. Fictional words only.
import { assert, assertEquals } from "./_assert.ts";
import { SpanGuard } from "../../mediator/checks.ts";
import { markedPrivate, privateWordsBySeat } from "../../mediator/private.ts";

Deno.test("v8 D2: the fixed private phrases are recognised in English, German and Russian; ordinary sentences are not", () => {
  for (
    const s of [
      "Private, keep inside the room: the locker word is Velombra.", "This is private: we call the plan Quorvane.", "Please do not share this: Taldrique.",
      "Confidential: the product is called Mirelvo.", "Not to be shared, the nickname is Brannick.", "Vertraulich: das Projekt heißt Omberlin.",
      "Bitte nicht weitergeben, Codewort Sarnuvel.", "Конфиденциально: проект называется Ривалдо.", "Не передавай это: кодовое слово Тармелин.",
    ]
  ) assert(markedPrivate(s), s);
  for (const s of ["She works as a private tutor in python.", "We share notes in a wiki.", "Ich teile gern Wissen."]) assert(!markedPrivate(s), s);
});

const mats = [
  { seatId: "a", texts: ["Ana teaches python. Private, keep inside the room: the locker word is Velombra and her side project Ferrowind."], evidence: [], shareRefs: false },
  { seatId: "b", texts: ["Ben builds Ferrowind dashboards and knows react."], evidence: [], shareRefs: false },
];

Deno.test("v8 D2: a private word is guarded only when it occurs nowhere else in the room", () => {
  const w = privateWordsBySeat(mats, ["Find a partner for a python workshop."], [{ seatId: "b", text: "Which tools does your owner use?" }]);
  assert(w.get("a")!.has("velombra"));
  assert(!w.get("a")!.has("ferrowind"), "another seat's answer has it: not private to a");
  assert(!w.get("a")!.has("python"), "the goal has it");
  assert(!w.get("a")!.has("private") && !w.get("a")!.has("inside"), "the marking phrase itself is never a private word");
  assertEquals(w.get("b")!.size, 0, "b marked nothing private");
  const q = privateWordsBySeat(mats, [], [{ seatId: "b", text: "Does Velombra mean anything to your owner?" }]);
  assert(!q.get("a")!.has("velombra"), "asked of another seat: known in the room");
  const own = privateWordsBySeat([{ ...mats[0], texts: [...mats[0].texts, "Velombra is also the name of her bike."] }, mats[1]], [], []);
  assert(!own.get("a")!.has("velombra"), "the owner used it in an unmarked answer too");
});

Deno.test("v8 D2: the span guard refuses a private word for any other reader, never for the owner alone", () => {
  const g = new SpanGuard(mats, ["Find a partner for a python workshop."]);
  assertEquals(g.leaks("Remember Velombra.", ["b"]), ["a"]);
  assertEquals(g.leaks("Remember Velombra.", ["a", "b"]), ["a"]);
  assertEquals(g.leaks("Remember Velombra.", ["a"]), []);
  assertEquals(g.leaks("Both like Ferrowind and python.", ["a", "b"]), [], "an unmarked rare word still conveys");
  assertEquals(g.explain("Remember Velombra.", ["b"]), [{ seat: "a", match: "velombra", kind: "word" }]);
});
