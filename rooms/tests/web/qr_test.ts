// Tests of the inlined QR encoder (rooms/web/js/qr.js): known vectors from the standard and its
// worked examples, table consistency, and (on macOS with swift) decoding by Apple's Vision framework.
import { assert, assertEquals } from "./_assert.ts";

await import("../../web/js/qr.js");
// deno-lint-ignore no-explicit-any
const qr = (globalThis as any).CBR.qr;
const I = qr._internal;

Deno.test("RS error correction: 1-M 'HELLO WORLD' worked example", () => {
  const data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17];
  const ec = I.rsRemainder(data, I.rsDivisor(10));
  assertEquals(ec, [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]);
});

Deno.test("format information bits for level M, masks 0..7 (standard table)", () => {
  const expected = [
    "101010000010010", "101000100100101", "101111001111100", "101101101001011",
    "100010111111001", "100000011001110", "100111110010111", "100101010100000",
  ];
  for (let m = 0; m < 8; m++) assertEquals(I.formatBits(m).toString(2).padStart(15, "0"), expected[m], `mask ${m}`);
});

Deno.test("version information bits (standard table, versions 7..10)", () => {
  assertEquals(I.versionBits(7).toString(2).padStart(18, "0"), "000111110010010100");
  assertEquals(I.versionBits(8).toString(2).padStart(18, "0"), "001000010110111100");
  assertEquals(I.versionBits(9).toString(2).padStart(18, "0"), "001001101010011001");
  assertEquals(I.versionBits(10).toString(2).padStart(18, "0"), "001010010011010011");
});

Deno.test("alignment pattern positions (standard table, sample versions)", () => {
  assertEquals(I.alignmentPositions(1), []);
  assertEquals(I.alignmentPositions(2), [6, 18]);
  assertEquals(I.alignmentPositions(7), [6, 22, 38]);
  assertEquals(I.alignmentPositions(10), [6, 28, 50]);
  assertEquals(I.alignmentPositions(14), [6, 26, 46, 66]);
  assertEquals(I.alignmentPositions(18), [6, 30, 56, 82]);
  assertEquals(I.alignmentPositions(20), [6, 34, 62, 90]);
});

Deno.test("block table is consistent with the module count of every version", () => {
  for (let v = 1; v <= I.MAX_VERSION; v++) {
    assertEquals(I.totalCodewords(v), Math.floor(I.numRawDataModules(v) / 8), `version ${v}`);
  }
});

Deno.test("version choice: byte-mode capacities at level M", () => {
  // capacities (bytes) at M: v1 14, v2 26, v9 180, v10 213, v20 666
  assertEquals(I.chooseVersion(14), 1);
  assertEquals(I.chooseVersion(15), 2);
  assertEquals(I.chooseVersion(180), 9);
  assertEquals(I.chooseVersion(181), 10);
  assertEquals(I.chooseVersion(666), 20);
  assertEquals(I.chooseVersion(667), 0);
});

Deno.test("encode: 1-M 'HELLO WORLD'-sized input gives a 21x21 symbol with finder patterns", () => {
  const r = qr.encode("hello");
  assertEquals(r.size, 21);
  assertEquals(r.version, 1);
  const m = r.modules;
  // finder corners and centres dark, separator light
  for (const [x, y] of [[0, 0], [6, 6], [3, 3], [20, 0], [0, 20], [14, 3]]) assert(m[y][x], `dark at ${x},${y}`);
  for (const [x, y] of [[7, 0], [0, 7], [13, 0], [7, 20]]) assert(!m[y][x], `light at ${x},${y}`);
  assert(m[21 - 8][8], "dark module");
});

Deno.test("encode throws on input longer than version 20 holds", () => {
  let threw = false;
  try {
    qr.encode("x".repeat(700));
  } catch {
    threw = true;
  }
  assert(threw);
});

// ---- independent decoder check (macOS only) ----
function bmp(modules: boolean[][], scale = 6, quiet = 4): Uint8Array {
  const n = modules.length;
  const px = (n + quiet * 2) * scale;
  const rowBytes = Math.ceil((px * 3) / 4) * 4;
  const size = 54 + rowBytes * px;
  const buf = new Uint8Array(size);
  const dv = new DataView(buf.buffer);
  buf[0] = 0x42; buf[1] = 0x4d;
  dv.setUint32(2, size, true);
  dv.setUint32(10, 54, true);
  dv.setUint32(14, 40, true);
  dv.setInt32(18, px, true);
  dv.setInt32(22, px, true);
  dv.setUint16(26, 1, true);
  dv.setUint16(28, 24, true);
  dv.setUint32(34, rowBytes * px, true);
  for (let row = 0; row < px; row++) {
    const y = Math.floor((px - 1 - row) / scale) - quiet; // bottom-up rows
    for (let col = 0; col < px; col++) {
      const x = Math.floor(col / scale) - quiet;
      const dark = x >= 0 && y >= 0 && x < n && y < n && modules[y][x];
      const v = dark ? 0 : 255;
      const o = 54 + row * rowBytes + col * 3;
      buf[o] = v; buf[o + 1] = v; buf[o + 2] = v;
    }
  }
  return buf;
}

async function hasSwift(): Promise<boolean> {
  if (Deno.build.os !== "darwin") return false;
  try {
    const out = await new Deno.Command("swift", { args: ["--version"], stdout: "null", stderr: "null" }).output();
    return out.success;
  } catch {
    return false;
  }
}

Deno.test({
  name: "independent decoder (Apple Vision) reads every version 1..20 and every mask back exactly",
  ignore: !(await hasSwift()),
  async fn() {
    const dir = await Deno.makeTempDir({ prefix: "cbr_qr_" });
    try {
      const cases: { file: string; text: string; version: number; mask: number }[] = [];
      const install =
        "https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=ContextBridge%20Rooms&connectorUrl=" +
        encodeURIComponent("https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp");
      const texts = [
        "https://example.org/join.html?code=ABCD2345",
        install,
        "Комната ABCD-EFGH: привет",
      ];
      // one text per version: the longest ASCII text that still lands in that version
      for (let v = 1; v <= 20; v++) {
        let len = 1;
        while (I.chooseVersion(len + 1) !== 0 && I.chooseVersion(len + 1) <= v) len++;
        const prefix = `V${v}:`;
        texts.push(prefix + "ab12-XY_".repeat(100).slice(0, len - prefix.length));
      }
      let i = 0;
      for (const text of texts) {
        for (const mask of [0, 1, 2, 3, 4, 5, 6, 7]) {
          const r = qr.encode(text, mask);
          const file = `${dir}/c${i}_m${mask}.bmp`;
          await Deno.writeFile(file, bmp(r.modules));
          cases.push({ file, text, version: r.version, mask });
        }
        i++;
      }
      const script = decodeURIComponent(new URL("./qr_decode.swift", import.meta.url).pathname);
      const out = await new Deno.Command("swift", { args: [script, ...cases.map((c) => c.file)], stdout: "piped", stderr: "piped" }).output();
      const lines = new TextDecoder().decode(out.stdout).trim().split("\n");
      const got = new Map(lines.map((l) => {
        const t = l.indexOf("\t");
        return [l.slice(0, t), l.slice(t + 1).replaceAll("\\n", "\n").replaceAll("\\t", "\t").replaceAll("\\\\", "\\")];
      }));
      const versions = new Set<number>();
      let failures = 0;
      for (const c of cases) {
        const g = got.get(c.file);
        if (g !== c.text) {
          failures++;
          console.error(`version ${c.version} mask ${c.mask}: decoded ${JSON.stringify(g)}`);
        }
        versions.add(c.version);
      }
      assertEquals(failures, 0, `${failures} of ${cases.length} symbols not decoded exactly`);
      for (let v = 1; v <= 20; v++) assert(versions.has(v), `version ${v} covered`);
      console.log(`Vision decoded ${cases.length} symbols (versions 1..20, masks 0..7) exactly`);
    } finally {
      await Deno.remove(dir, { recursive: true });
    }
  },
});
