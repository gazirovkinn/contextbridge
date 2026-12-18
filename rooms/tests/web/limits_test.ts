// The honest limits: on every page, in both languages, with the points the owner named.
import { assert, assertEquals } from "./_assert.ts";

await import("../../web/js/i18n.js");
// deno-lint-ignore no-explicit-any
const I18N = (globalThis as any).CBR.I18N;
const WEB = new URL("../../web/", import.meta.url);
const KEYS = ["limits_title", ...Array.from({ length: 14 }, (_, i) => `limits_${i + 1}`), "limits_shortlist"];

Deno.test("every page carries the full honest-limits block", async () => {
  for (const page of ["index.html", "join.html", "connect.html", "my.html"]) {
    const html = await Deno.readTextFile(new URL(page, WEB));
    for (const k of KEYS) assert(html.includes(`data-i18n="${k}"`), `${page} shows ${k}`);
    assertEquals((html.match(/id="shortlist-note"/g) ?? []).length, 1, `${page}: one shortlist note`);
  }
});

Deno.test("the limits say what the owner asked for, in English and Russian", () => {
  const en = KEYS.map((k) => I18N.en[k]).join(" ");
  const ru = KEYS.map((k) => I18N.ru[k]).join(" ");
  for (const k of KEYS) assert(I18N.en[k] && I18N.ru[k], `${k} in both languages`);
  for (const must of [
    "provider of that model", "Anthropic", "must be trusted", "word for word", "hosting provider (Supabase)", "GitHub Pages", "60 minutes",
    "next time someone opens", "What stays", "were not checked", "only gate", "remove a seat", "lock the room", "seat token",
    "work out that the other side did not", "self-reported, not verified", "person must judge", "shapes the questions", "nobody's data",
    "must not decide for you", "the answer is no", "phone's browser", "one custom connector", "workspace owner", "chat is open", "cb join",
    "EU AI Act", "02.12.2027", "fictional",
  ]) assert(en.includes(must), `English limits mention "${must}"`);
  for (const must of [
    "провайдер этой модели", "Оператору нужно доверять", "дословно", "Supabase", "GitHub Pages", "60 минут", "кто-нибудь откроет комнату",
    "Что остаётся", "не проверялись", "единственный барьер", "удалить место", "закрыть комнату для входа", "токен места", "не проверено",
    "человек", "ни в чьих данных", "решать за вас", "ответ — нет", "браузере телефона", "один пользовательский коннектор", "владелец",
    "открыт его чат", "cb join", "EU AI Act", "02.12.2027", "вымышленных",
  ]) assert(ru.includes(must), `Russian limits mention "${must}"`);
  // no key still claims that names are public or that a person "never sees" another's answers
  for (const k of Object.keys(I18N.en)) assert(!/never see another/i.test(I18N.en[k]), `${k}: old claim`);
  for (const k of KEYS) assert(!/revolutionary|seamless|magic|guarantee/i.test(I18N.en[k]), `${k}: no marketing words`);
});

Deno.test("the hidden attribute wins over display rules in the stylesheet (Start row after start)", async () => {
  const css = await Deno.readTextFile(new URL("styles.css", WEB));
  assert(/\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}/.test(css), "[hidden] { display: none !important }");
});
