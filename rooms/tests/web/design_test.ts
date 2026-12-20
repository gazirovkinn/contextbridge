// v6 web redesign: the result document parser, the new page hooks, and the design rules the stylesheet must keep.
import { assert, assertEquals } from "./_assert.ts";

const WEB = new URL("../../web/", import.meta.url);
const read = (p: string) => Deno.readTextFileSync(decodeURIComponent(new URL(p, WEB).pathname));

await import("../../web/js/i18n.js");
await import("../../web/js/core.js");
// deno-lint-ignore no-explicit-any
const CBR = (globalThis as any).CBR;

Deno.test("result text: paragraphs, headings, lists, the next-steps block and a whole build brief", () => {
  const text = [
    "Ana and Jonas fit best.",
    "Both said so.",
    "",
    "Your next steps:",
    "- Write to Ana.",
    "- Draft the tour.",
    "Ask your person before doing any of these.",
    "",
    "# What the room found",
    "- one tour",
    "```build-brief",
    "# Audio guide",
    "Stack: Deno.",
    "```",
    "After the brief.",
  ].join("\n");
  const b = CBR.core.parseResultText(text);
  assertEquals(b.map((x: { type: string }) => x.type), ["p", "steps", "h", "list", "brief", "p"]);
  assertEquals(b[0].text, "Ana and Jonas fit best.\nBoth said so.");
  assertEquals(b[1], { type: "steps", head: "Your next steps:", items: ["Write to Ana.", "Draft the tour."], tail: "Ask your person before doing any of these." });
  assertEquals(b[2].text, "What the room found");
  assertEquals(b[4].body, "# Audio guide\nStack: Deno.", "a heading inside the brief stays inside the brief");
  assertEquals(b[4].raw, "```build-brief\n# Audio guide\nStack: Deno.\n```", "the copy keeps the fence");
  assertEquals(b[5].text, "After the brief.");
});

Deno.test("result text: empty, plain and an unclosed brief", () => {
  assertEquals(CBR.core.parseResultText(""), []);
  assertEquals(CBR.core.parseResultText(null), []);
  assertEquals(CBR.core.parseResultText("One line."), [{ type: "p", text: "One line." }]);
  const open = CBR.core.parseResultText("Intro\n```build-brief\nStack: Deno.");
  assertEquals(open.map((x: { type: string }) => x.type), ["p", "brief"]);
  assertEquals(open[1].body, "Stack: Deno.");
  // text that only looks like markup is never turned into HTML: blocks hold plain strings
  const x = CBR.core.parseResultText("<b>bold</b>");
  assertEquals(x, [{ type: "p", text: "<b>bold</b>" }]);
});

Deno.test("the result is drawn with text nodes only (renderDoc), the brief has its own copy button", () => {
  const ui = read("js/ui.js");
  assert(/function renderDoc\(node, text\)/.test(ui));
  assert(/el\("pre", null, b\.body\)/.test(ui), "brief body as text");
  assert(/wireCopy\(btn, \(\) => b\.raw, "copy_brief"\)/.test(ui));
  const idx = read("js/page-index.js");
  assert(/renderDoc\(node, text\)/.test(idx), "result parts go through renderDoc");
});

Deno.test("v6 hooks on the pages: stage track, reload, copy buttons, options box, conversation", () => {
  const html = read("index.html");
  for (const id of ["stage-track", "reload-btn", "copy-code", "copy-join", "copy-result-for-you", "copy-result-shared", "copy-result-contact", "more-options"]) {
    assertEquals((html.match(new RegExp(`id="${id}"`, "g")) ?? []).length, 1, id);
  }
  // the advanced choices sit inside the options box; the basics do not
  const more = html.slice(html.indexOf('id="more-options"'), html.indexOf("</details>"));
  for (const id of ['name="stance"', 'id="f-auto-act"', 'id="f-max"', 'id="f-key"']) assert(more.includes(id), id + " in the options box");
  for (const id of ['id="f-title"', 'id="f-goal"', 'id="f-name"', 'name="template"']) assert(!more.includes(id), id + " outside the options box");
  const idx = read("js/page-index.js");
  assert(/\$\("more-options"\)\.open = true/.test(idx), "an error inside the box opens it");
  const my = read("my.html");
  for (const k of ["my_private", "my_lead", "my_refresh"]) assert(my.includes(`data-i18n="${k}"`), k);
  assert(my.includes('id="my-live"'));
  for (const k of ["my_asked", "my_answered", "my_live", "my_live_stopped", "my_unknown_short", "stage_join", "stage_interview", "stage_result", "copy_link", "copy_code", "copy_text", "copy_brief", "result_brief", "btn_reload"]) {
    assert(CBR.I18N.en[k] && CBR.I18N.ru[k], k);
  }
});

Deno.test("stylesheet: light and dark, reduced motion, visible focus, system fonts only", () => {
  const css = read("styles.css");
  assert(/@media \(prefers-color-scheme: dark\)/.test(css), "dark scheme");
  assert(/@media \(prefers-reduced-motion: no-preference\)/.test(css), "motion only when allowed");
  assert(!/animation:[^;]+;/.test(css.split("@media (prefers-reduced-motion: no-preference)")[0]), "no animation outside the motion query");
  assert(/:focus-visible \{ outline: 3px solid var\(--focus\)/.test(css), "focus ring");
  assert(!/@font-face|url\(|@import/.test(css), "nothing loaded");
  assert(!/linear-gradient|radial-gradient|backdrop-filter/.test(css), "no gradients or glass");
});

Deno.test("host page follows the room: one count without a repeated label, compact invite, one new-room button", () => {
  const ui = read("js/ui.js");
  assert(/setText\(\$\(prefix \+ "-count"\), String\(count\)\)/.test(ui), "the count is a number next to its label");
  const idx = read("js/page-index.js");
  assert(/function renderLayout\(\)/.test(idx));
  assert(/\["result-panel", "room-grid", "invite-card"\]/.test(idx), "result first once ready");
  assert(/show\(\$\("self-panel"\), phase !== "result"\)/.test(idx), "take part yourself hidden after the result");
  assert(/show\(\$\("new-room-bottom"\), !\(lastStatus && lastStatus\.state === "closed"\)\)/.test(idx), "one new-room button");
  const html = read("index.html");
  for (const id of ["invite-card", "room-grid", "join-qr-figure", "join-box", "explain-code", "new-room-bottom", "new-room-top-hint"]) assert(html.includes(`id="${id}"`), id);
});
