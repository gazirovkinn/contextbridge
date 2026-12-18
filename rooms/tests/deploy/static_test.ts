// (c) Static checks of the deploy bundle and a real run of gen_key.ts in a temp directory.
import { sha256Hex } from "../../deploy/functions/rooms/core.ts";

const DEPLOY = new URL("../../deploy/", import.meta.url);
const ok = (cond: unknown, msg: string) => {
  if (!cond) throw new Error("assertion failed: " + msg);
};

const sql = await Deno.readTextFile(new URL("migration.sql", DEPLOY));
const code = sql.replace(/--[^\n]*/g, ""); // statements without comments

Deno.test("migration: RLS enabled on every table it creates, no policy, no grant to anon/authenticated", () => {
  const tables = [...code.matchAll(/create\s+table\s+if\s+not\s+exists\s+([a-z_.]+)/gi)].map((m) => m[1]);
  ok(tables.length === 4, "four tables: " + tables.join(", "));
  for (const t of tables) {
    ok(t.startsWith("public.cbr_"), `schema-qualified cbr_ name: ${t}`);
    ok(new RegExp(`alter\\s+table\\s+${t.replace(".", "\\.")}\\s+enable\\s+row\\s+level\\s+security`, "i").test(code), `RLS on ${t}`);
    ok(new RegExp(`revoke\\s+all\\s+on\\s+table[^;]*${t.replace(".", "\\.")}[^;]*from\\s+anon,\\s*authenticated`, "i").test(code), `revoke on ${t}`);
  }
  ok(!/create\s+policy/i.test(code), "no policy");
  ok(!/disable\s+row\s+level\s+security/i.test(code), "RLS never disabled");
  ok(!/grant[^;]*\bto\s+[^;]*\b(anon|authenticated|public)\b/i.test(code), "no grant to anon, authenticated or public");
  ok(!/security\s+definer/i.test(code), "no security definer");
  ok(!/\bdrop\s+(table|sequence)\b/i.test(code), "no drop of data");
});

Deno.test("migration: functions pin search_path and are revoked from anon/authenticated/public", () => {
  const fns = [...code.matchAll(/create\s+or\s+replace\s+function\s+(public\.cbr_[a-z_]+)\(([^)]*)\)/gi)];
  ok(fns.length === 4, "four functions");
  const bodies = code.split(/create\s+or\s+replace\s+function/i).slice(1);
  for (const b of bodies) ok(/set\s+search_path\s*=\s*''/i.test(b.slice(0, 300)), "search_path pinned");
  for (const [, name] of fns) {
    ok(new RegExp(`revoke\\s+all\\s+on\\s+function\\s+${name.replace(".", "\\.")}\\([^)]*\\)\\s+from\\s+anon,\\s*authenticated,\\s*public`, "i").test(code), `revoke ${name}`);
    ok(new RegExp(`grant\\s+execute\\s+on\\s+function\\s+${name.replace(".", "\\.")}\\(`, "i").test(code), `grant ${name} to service_role`);
  }
  ok(/revoke\s+all\s+on\s+sequence\s+public\.cbr_seq\s+from\s+anon,\s*authenticated/i.test(code), "sequence revoked");
});

Deno.test("migration: idempotent forms, seed without mediator_key_hash", () => {
  for (const m of code.matchAll(/create\s+(table|sequence|index)\s+(?!if\s+not\s+exists)/gi)) ok(false, "not idempotent: " + m[0]);
  for (const m of code.matchAll(/create\s+function/gi)) ok(false, "function without or replace: " + m[0]);
  ok(/on\s+conflict\s+\(key\)\s+do\s+nothing/i.test(code), "seed does not overwrite");
  for (const k of ["site_url", "room_minutes", "idle_minutes"]) ok(code.includes(`'${k}'`), "seed " + k);
  ok(!code.includes("mediator_key_hash"), "no mediator_key_hash seed");
});

Deno.test("deploy/: no key, no JWT, no service-role value, no key file", async () => {
  const patterns: [RegExp, string][] = [
    [/eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\./, "JWT"],
    [/sb_(secret|publishable)_[A-Za-z0-9_-]{8,}/, "Supabase API key"],
    [/SUPABASE_SERVICE_ROLE_KEY\s*[=:]\s*["']?[A-Za-z0-9]/, "service-role key value"],
    [/service_role[^\n]{0,20}["'][A-Za-z0-9_.-]{30,}["']/, "service-role key value"],
    [/\b[0-9a-f]{64}\b/, "64-hex hash or key"],
    [/(?:^|[^A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])/, "43-char base64url token (mediator key shape)"],
  ];
  const files: string[] = [];
  const walk = async (dir: URL) => {
    for await (const e of Deno.readDir(dir)) {
      const u = new URL(e.name + (e.isDirectory ? "/" : ""), dir);
      if (e.isDirectory) await walk(u);
      else files.push(u.pathname);
    }
  };
  await walk(DEPLOY);
  ok(files.length >= 10, "walked deploy/: " + files.length);
  for (const f of files) {
    ok(!/\.mediator_key$|\.env$/.test(f), "secret file in deploy/: " + f);
    const text = await Deno.readTextFile(decodeURIComponent(f));
    for (const [re, what] of patterns) {
      const m = re.exec(text);
      // identifiers that happen to be 43 characters long are not tokens: allow only snake/camel words
      if (m && what.startsWith("43") && /^[^A-Za-z0-9_-]?[A-Za-z_]+$/.test(m[0]) && !/\d/.test(m[0])) continue;
      ok(!m, `${what} in ${f.split("/deploy/")[1]}: ${m?.[0].slice(0, 12)}...`);
    }
  }
});

Deno.test("gen_key.ts: writes a 600 file, prints only the hash and the SQL line, refuses to overwrite", async () => {
  const dir = await Deno.makeTempDir({ prefix: "cbr_genkey_" });
  const script = decodeURIComponent(new URL("gen_key.ts", DEPLOY).pathname);
  const run = (...extra: string[]) =>
    new Deno.Command(Deno.execPath(), {
      args: ["run", "--allow-write=.mediator_key", "--allow-read=.mediator_key", script, ...extra],
      cwd: dir,
      env: { NO_COLOR: "1", DENO_NO_UPDATE_CHECK: "1" },
      stdout: "piped",
      stderr: "piped",
    }).output();
  try {
    const r = await run();
    const out = new TextDecoder().decode(r.stdout);
    ok(r.success, "exit 0: " + new TextDecoder().decode(r.stderr));
    const keyPath = `${dir}/.mediator_key`;
    const st = await Deno.stat(keyPath);
    ok(((st.mode ?? 0) & 0o777) === 0o600, "mode 600: " + ((st.mode ?? 0) & 0o777).toString(8));
    const key = await Deno.readTextFile(keyPath);
    ok(/^[A-Za-z0-9_-]{43}$/.test(key), "43-char base64url key, no newline");
    const lines = out.trim().split("\n");
    ok(lines.length === 2, "two lines printed");
    ok(/^[0-9a-f]{64}$/.test(lines[0]), "64 lower-case hex");
    ok(lines[0] === await sha256Hex(key), "hash = SHA-256 hex of the file content (the form mediatorAuth compares)");
    ok(
      lines[1] === `insert into public.cbr_config(key, value) values ('mediator_key_hash', '${lines[0]}') on conflict (key) do update set value = excluded.value;`,
      "SQL line",
    );
    ok(!out.includes(key) && !new TextDecoder().decode(r.stderr).includes(key), "key never printed");

    const again = await run();
    ok(!again.success && again.code === 1, "refuses to overwrite");
    ok(await Deno.readTextFile(keyPath) === key, "file unchanged");

    const forced = await run("--force");
    ok(forced.success, "--force replaces");
    const key2 = await Deno.readTextFile(keyPath);
    ok(key2 !== key && ((await Deno.stat(keyPath)).mode! & 0o777) === 0o600, "new key, still 600");
    ok(new TextDecoder().decode(forced.stdout).startsWith(await sha256Hex(key2)), "new hash printed");
  } finally {
    await Deno.remove(dir, { recursive: true });
  }
});

Deno.test("index.ts: Edge entry imports only this folder", async () => {
  const src = await Deno.readTextFile(new URL("functions/rooms/index.ts", DEPLOY));
  const imports = [...src.matchAll(/from\s+"([^"]+)"/g)].map((m) => m[1]);
  ok(imports.length > 0 && imports.every((i) => /^\.\/[a-z_]+\.ts$/.test(i)), "relative imports only: " + imports.join(", "));
  ok(/basePath:\s*"\/rooms"/.test(src) && /Deno\.serve\(/.test(src) && /PgStore\.fromEnv\(\)/.test(src), "entry shape");
  for (const f of ["app.ts", "core.ts", "http.ts", "mcp.ts", "rooms.ts", "store_memory.ts", "store_pg.ts", "texts.ts"]) {
    const s = await Deno.readTextFile(new URL("functions/rooms/" + f, DEPLOY));
    for (const m of s.matchAll(/(?:from|import)\s*\(?\s*"([^"]+)"/g)) ok(/^\.\/[a-z_]+\.ts$/.test(m[1]), `${f} imports ${m[1]}`);
  }
});
