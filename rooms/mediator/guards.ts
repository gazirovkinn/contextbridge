// v11: guard profiles for the testing phase. Every content restriction the mediator applies to what it prints is named
// here as a switch. `strict` (the default) is the behaviour of v10. `shadow`: every switchable guard still evaluates and
// its decision is recorded (transcript), but the text goes out as if the guard were off. `open`: the switchable guards
// are off and not evaluated. Per-switch overrides: `--guards copy=off,rephrase=off` (values on | shadow | off).
// The fixed list below says what is never switched, and why.

export type GuardMode = "on" | "shadow" | "off";
export type ProfileName = "strict" | "shadow" | "open";

export const GUARD_SWITCHES = {
  copy: "Copy guard: a result line that repeats 20+ characters or a distinctive token of another seat's answers is withheld (SpanGuard windows and tokens).",
  private: "Private-term filter (v8 D2): a word from a sentence an answer marked private is withheld from every other reader.",
  filter: "Instruction filter on result lines and texts: a line that tells the reading agent what to do or asks for secrets is withheld (contact details stay blocked: see fixed).",
  names: "No-name rule: a model line that carries a participant's display name is withheld from lines that must carry no names (next steps, profile lines, blocks).",
  price: "Price privacy (v7): amounts from the two private price answers are withheld from every line, and the answers never reach the quarantine call.",
  money: "Work-order money rule (v7): a work-order line that talks about money (amount with currency, price or budget words) is left out.",
  echo: "Goal-echo rule (v5, v8 L1): a conclusion, reason, step or work-order line that only restates the room goal is repaired once, then dropped.",
  rephrase: "Rephrase pass (v9): one extra model call per final stage that restates lines the copy guard would withhold. Runs only when copy is on.",
  instruction: "Instruction-item handling (v8 D3): an output item with an instruction gets one retry; an output whose own sentence is an instruction is refused.",
  weak: "Weak-agent notes (v6, v8): the host's count of agents with little usable input (3+ guests) and the weak seat's own line.",
} as const;
export type GuardName = keyof typeof GUARD_SWITCHES;
export const GUARD_NAMES = Object.keys(GUARD_SWITCHES) as GuardName[];

/** Restrictions that stay as they are under every profile, with the reason. */
export const FIXED_GUARDS: { name: string; why: string }[] = [
  { name: "contact details in results", why: "The server refuses a result that carries contact details (core.ts findContact), so the room would end in the fallback; contacts travel only through the consent step." },
  { name: "consent before a contact exchange", why: "Owner-only, both sides must say yes; a protocol rule of the server, not a text guard." },
  { name: "black box (one seat per quarantine call, aliases, shuffled order)", why: "The structure of the pipeline: the reasoning calls are built on profiles, there is no other input to give them." },
  { name: "question filter on model-written questions", why: "Questions go to agents that act on them; the server checks questions too. A bad question cannot be shadowed: it is either asked or not." },
  { name: "not-part line for seats that did not take part", why: "The server is told (not_part) and keeps the shared text out of their view; switching it in the worker alone would not change what they see." },
  { name: "result format (blocks, keys, fences, de-aliasing, the price line)", why: "Parsers downstream (A2A loop, skill market) read it; the price line itself is a code comparison, never a number." },
  { name: "schema validation, caveat rule, call budgets and spend caps", why: "Crash and cost guards: without them a bad output stops the room or spends money; they restrict no participant content." },
  { name: "owner-only permissions (share_refs, owner confirmation)", why: "The server enforces them on the answer itself." },
];

export type GuardProfile = { profile: ProfileName; modes: Record<GuardName, GuardMode>; overrides: string[] };

const BASE: Record<ProfileName, GuardMode> = { strict: "on", shadow: "shadow", open: "off" };

/** `--guard strict|shadow|open` and `--guards name=on|shadow|off,...`. Unknown names or values are an error. */
export function parseGuardProfile(profile = "strict", overrides = ""): GuardProfile {
  if (!(profile in BASE)) throw new Error(`--guard must be one of strict, shadow, open (got "${String(profile).slice(0, 20)}")`);
  const p = profile as ProfileName;
  const modes = Object.fromEntries(GUARD_NAMES.map((n) => [n, BASE[p]])) as Record<GuardName, GuardMode>;
  const applied: string[] = [];
  for (const part of overrides.split(",").map((x) => x.trim()).filter(Boolean)) {
    const m = part.match(/^([a-z]+)=(on|shadow|off)$/);
    if (!m) throw new Error(`--guards entries look like name=on|shadow|off (got "${part.slice(0, 30)}")`);
    if (!(GUARD_NAMES as string[]).includes(m[1])) throw new Error(`--guards: unknown guard ${m[1]} (use ${GUARD_NAMES.join(", ")})`);
    modes[m[1] as GuardName] = m[2] as GuardMode;
    applied.push(`${m[1]}=${m[2]}`);
  }
  return { profile: p, modes, overrides: applied };
}

export const STRICT: GuardProfile = parseGuardProfile("strict");

/** One line for logs and the start-up print: `strict (copy=off)` plus the modes. */
export function profileLabel(g: GuardProfile): string {
  return g.overrides.length ? `${g.profile} (${g.overrides.join(", ")})` : g.profile;
}

/** The table printed at start-up: one line per switch with its mode, then the fixed list. */
export function profileTable(g: GuardProfile): string {
  const w = Math.max(...GUARD_NAMES.map((n) => n.length));
  const lines = [`guard profile: ${profileLabel(g)}`];
  for (const n of GUARD_NAMES) lines.push(`  ${n.padEnd(w)}  ${g.modes[n].padEnd(6)}  ${GUARD_SWITCHES[n]}`);
  lines.push("  fixed (every profile): " + FIXED_GUARDS.map((f) => f.name).join("; "));
  return lines.join("\n");
}
