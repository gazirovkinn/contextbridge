// v6: --log-file. Masking of long runs, one JSON line per event, written at once (readable before close).
import { assert, assertEquals, assertThrows } from "./_assert.ts";
import { LogFile, maskLong } from "../../mediator/logfile.ts";
import { logSink, parseArgs } from "../../mediator/main.ts";

Deno.test("logfile: runs of 40+ characters of [A-Za-z0-9_-] become <long>, shorter ones stay", () => {
  const t40 = "a".repeat(20) + "B_-9".repeat(5);
  assertEquals(t40.length, 40);
  assertEquals(maskLong(t40), "<long>");
  assertEquals(maskLong("x".repeat(39)), "x".repeat(39));
  assertEquals(maskLong(`seat ${"Zz09_-".repeat(10)} done`), "seat <long> done");
  assertEquals(maskLong(`${"k".repeat(45)}.${"m".repeat(41)}`), "<long>.<long>", "a dot splits two runs");
  assertEquals(maskLong("room ABCD1234, fp 3f2a9c, 2026-12-20T00:29:23.000Z"), "room ABCD1234, fp 3f2a9c, 2026-12-20T00:29:23.000Z");
});

Deno.test("logfile: each event is one masked JSON line, on disk before the file is closed", async () => {
  const dir = await Deno.makeTempDir();
  const path = `${dir}/worker.log`;
  const file = LogFile.open(path);
  try {
    const sink = logSink(file);
    const orig = console.error;
    console.error = () => {};
    try {
      sink({ event: "room_closed", room: "ABCD1234" });
      sink({ event: "x", token: "t".repeat(64) });
    } finally {
      console.error = orig;
    }
    const lines = (await Deno.readTextFile(path)).trimEnd().split("\n");
    assertEquals(lines.length, 2);
    const a = JSON.parse(lines[0]), b = JSON.parse(lines[1]);
    assertEquals([a.event, a.room], ["room_closed", "ABCD1234"]);
    assert(typeof a.ts === "string");
    assertEquals(b.token, "<long>");
  } finally {
    file.close();
    await Deno.remove(dir, { recursive: true });
  }
});

Deno.test("logfile: --log-file takes a path", () => {
  assertEquals(parseArgs(["--log-file", "w.log"]).logFile, "w.log");
  assertEquals(parseArgs([]).logFile, undefined);
  assertThrows(() => parseArgs(["--log-file"]));
  assertThrows(() => parseArgs(["--log-file", "--once"]));
});
