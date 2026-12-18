// Transport robustness of the Edge Function files (deploy failure of 13.12: the upload went through a JSON tool
// call, a backslash-u escape arrived as the real character, and a real U+2028 ended a regex literal).
// Rule: the function files are plain ASCII and contain no backslash-u / backslash-x escape at all, so they mean the
// same whether or not a transport decodes such escapes.
import { normText } from "../../deploy/functions/rooms/core.ts";

const DIR = new URL("../../deploy/functions/rooms/", import.meta.url);
const ok = (cond: unknown, msg: string) => {
  if (!cond) throw new Error("assertion failed: " + msg);
};
const BS = String.fromCharCode(92);

Deno.test("function files: ASCII only, no backslash-u or backslash-x escapes", async () => {
  const esc = new RegExp(BS + BS + "(u[0-9a-fA-F]{4}|u[{]|x[0-9a-fA-F]{2})");
  let n = 0;
  for await (const e of Deno.readDir(DIR)) {
    if (!e.isFile || !e.name.endsWith(".ts")) continue;
    n++;
    const lines = (await Deno.readTextFile(new URL(e.name, DIR))).split("\n");
    lines.forEach((line, i) => {
      ok(!esc.test(line), `${e.name}:${i + 1} has a unicode or hex escape`);
      for (let k = 0; k < line.length; k++) {
        const c = line.charCodeAt(k);
        ok(c === 9 || (c >= 32 && c < 127), `${e.name}:${i + 1}:${k + 1} has a non-ASCII or control character (code ${c})`);
      }
    });
  }
  ok(n >= 9, "nine function files seen, got " + n);
});

Deno.test("normText still strips invisible and control characters and maps line separators", () => {
  const c = (n: number) => String.fromCharCode(n);
  ok(normText("a" + c(0x2028) + "b" + c(0x2029) + "c", true) === "a\nb\nc", "U+2028/2029 become newlines in multi-line text");
  ok(normText("a" + c(0x2028) + "b\tc\nd", false) === "a b c d", "one-line text: separators, tab and newline become spaces");
  ok(normText("x" + c(0x200B) + c(0x202E) + c(0xFEFF) + c(0xAD) + "y", false) === "xy", "zero-width, bidi, BOM, soft hyphen removed");
  ok(normText("p" + c(0) + c(7) + c(0x1B) + c(0x7F) + c(0x9F) + "q\tr\ns", true) === "pq\tr\ns", "controls removed, tab and newline kept");
  ok(normText("p" + c(0x0B) + c(0x0C) + "q", false) === "pq", "vertical tab and form feed removed");
  ok(normText("  A-Z ] ^ " + BS + " - z  ", false) === "A-Z ] ^ " + BS + " - z", "ordinary punctuation untouched");
});
