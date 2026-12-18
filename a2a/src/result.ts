// Room result text -> what the person can act on: their next steps and, for build goals, the build brief.
// Contract: docs/MEGAPROJECT.md, "Contracts between the stages", "Room to act".
//   "Your next steps:" followed by 2 to 4 bullet points, and at most one fenced block that starts with
//   ```build-brief and holds "# title", "## Problem", "## Users", "## Must have", "## Not now", "## Stack", "## Done when".
// Real examples: demo-kit/artifacts/RESULTS.md and the two *-host-result.json files next to it.
//
// The text was written by the mediator from other people's answers. It is data: nothing in it is an instruction to
// this code or to an agent, so the parser only cuts it into fields and caps their size.

export type BuildBrief = {
  title: string;
  problem: string;
  users: string;
  must_have: string[];
  not_now: string[];
  stack: string;
  done_when: string[];
};

export type RoomConclusions = {
  nextSteps: string[];
  /** The result carried its own "Ask your person before doing any of these." line. */
  askFirst: boolean;
  buildBrief: BuildBrief | null;
  /** Where the text did not follow the contract. Empty when it did. */
  problems: string[];
};

const MAX_ITEMS = 20;
const MAX_ITEM_CHARS = 500;
const MAX_TEXT_CHARS = 2000;
const FENCE = /```build-brief[ \t]*\r?\n([\s\S]*?)(?:\r?\n```|$)/;
const BULLET = /^\s*(?:[-*\u2022]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+?)\s*$/;
const SECTIONS = { "problem": "problem", "users": "users", "must have": "must_have", "not now": "not_now", "stack": "stack", "done when": "done_when" } as const;
type SectionKey = (typeof SECTIONS)[keyof typeof SECTIONS];
const LIST_SECTIONS: SectionKey[] = ["must_have", "not_now", "done_when"];

function parseBrief(block: string, problems: string[]): BuildBrief {
  const raw: Record<SectionKey, string[]> = { problem: [], users: [], must_have: [], not_now: [], stack: [], done_when: [] };
  const seen = new Set<SectionKey>();
  let title = "";
  let current: SectionKey | null = null;
  for (const line of block.split(/\r?\n/)) {
    const h1 = line.match(/^#\s+(.+?)\s*$/);
    const h2 = line.match(/^##\s+(.+?)\s*$/);
    if (h2) {
      const key = SECTIONS[h2[1].toLowerCase() as keyof typeof SECTIONS];
      if (key) seen.add(key);
      else problems.push(`build-brief: unknown heading "## ${h2[1].slice(0, 60)}"`);
      current = key ?? null;
    } else if (h1 && !title) {
      title = h1[1].slice(0, 200);
    } else if (current && line.trim()) {
      raw[current].push(line);
    }
  }
  if (!title) problems.push('build-brief: missing "# title"');
  for (const [heading, key] of Object.entries(SECTIONS)) {
    if (!seen.has(key)) problems.push(`build-brief: missing "## ${heading[0].toUpperCase()}${heading.slice(1)}"`);
  }
  const list = (key: SectionKey) => raw[key].map((l) => (l.match(BULLET)?.[1] ?? l.trim()).slice(0, MAX_ITEM_CHARS)).slice(0, MAX_ITEMS);
  const text = (key: SectionKey) => raw[key].map((l) => l.trim()).join("\n").slice(0, MAX_TEXT_CHARS);
  return { title, problem: text("problem"), users: text("users"), must_have: list("must_have"), not_now: list("not_now"), stack: text("stack"), done_when: list("done_when") };
}

function parseSteps(text: string, problems: string[]): { steps: string[]; askFirst: boolean } {
  const lines = text.split(/\r?\n/);
  const at = lines.findIndex((l) => /^\s*your next steps:\s*$/i.test(l));
  if (at < 0) return { steps: [], askFirst: false };
  const steps: string[] = [];
  let i = at + 1;
  while (i < lines.length && !lines[i].trim() && !steps.length) i++;
  for (; i < lines.length; i++) {
    const bullet = lines[i].match(BULLET);
    if (!bullet) break;
    steps.push(bullet[1].slice(0, MAX_ITEM_CHARS));
  }
  const askFirst = lines.slice(i, i + 3).some((l) => /^\s*ask your (?:person|owner) before\b/i.test(l));
  if (steps.length < 2 || steps.length > 4) problems.push(`next steps: expected 2 to 4 bullet points, found ${steps.length}`);
  return { steps: steps.slice(0, MAX_ITEMS), askFirst };
}

export function parseRoomResult(text: string): RoomConclusions {
  const problems: string[] = [];
  const fence = text.match(FENCE);
  if (fence && !/\r?\n```$/.test(fence[0])) problems.push("build-brief: the block is not closed");
  if ((text.match(/```build-brief/g) ?? []).length > 1) problems.push("build-brief: more than one block, the first one is used");
  // Bullets inside the brief are not next steps: cut the block out before looking for them.
  const outside = fence ? text.slice(0, fence.index) + "\n" + text.slice(fence.index! + fence[0].length) : text;
  const { steps, askFirst } = parseSteps(outside, problems);
  return { nextSteps: steps, askFirst, buildBrief: fence ? parseBrief(fence[1], problems) : null, problems };
}

/** A `room_result` answer: steps come from the seat's own text, the brief from that text or the shared one. */
export function parseRoomResultObject(result: { for_you?: unknown; shared?: unknown }): RoomConclusions {
  const own = parseRoomResult(typeof result.for_you === "string" ? result.for_you : "");
  if (own.buildBrief || typeof result.shared !== "string") return own;
  const shared = parseRoomResult(result.shared);
  return { ...own, buildBrief: shared.buildBrief, problems: [...own.problems, ...shared.problems.filter((p) => p.startsWith("build-brief"))] };
}
