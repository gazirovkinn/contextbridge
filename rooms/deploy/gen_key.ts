// Makes the mediator key: 32 random bytes, base64url, written to ./.mediator_key (mode 600, no newline).
// Prints ONLY the SHA-256 hex of the key and the SQL line that stores that hash. Never prints the key.
// Run from rooms/: deno run --allow-write=.mediator_key --allow-read=.mediator_key deploy/gen_key.ts [--force]
// The hash form (lower-case hex SHA-256 of the exact token string) is what Rooms.mediatorAuth compares.

const PATH = ".mediator_key";
const force = Deno.args.includes("--force");
const unknown = Deno.args.filter((a) => a !== "--force");
if (unknown.length) {
  console.error("Usage: deno run --allow-write=.mediator_key --allow-read=.mediator_key deploy/gen_key.ts [--force]");
  Deno.exit(2);
}

let exists = false;
try {
  await Deno.lstat(PATH);
  exists = true;
} catch (e) {
  if (!(e instanceof Deno.errors.NotFound)) throw e;
}
if (exists && !force) {
  console.error(`${PATH} exists already; not overwritten. Use --force to replace it (the old key stops working once its hash row is replaced).`);
  Deno.exit(1);
}
if (exists) await Deno.remove(PATH);

const bytes = crypto.getRandomValues(new Uint8Array(32));
const key = btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
bytes.fill(0);

await Deno.writeTextFile(PATH, key, { mode: 0o600, createNew: true });
await Deno.chmod(PATH, 0o600);

const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(key)));
const hex = [...digest].map((b) => b.toString(16).padStart(2, "0")).join("");

console.log(hex);
console.log(
  `insert into public.cbr_config(key, value) values ('mediator_key_hash', '${hex}') on conflict (key) do update set value = excluded.value;`,
);
