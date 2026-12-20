// Service registry and matcher: a small stand-in for the marketplace (stage 4 of docs/MEGAPROJECT.md).
// The registry is a JSON file (registry/registry.json) with a closed shape, checked on load. match() ranks the
// registered services for one task card by plain word rules, with a reason for each candidate. No model is called.
//
// A real marketplace can replace this module: what the rest of a2a/ uses is the answer of match(),
// { candidates: [{ service_id, skill_id, input, missing, dispatchable, reason, ... }], reason }.
//
// The task text is data written from other people's answers. It is only cut into words here.

import { readFileSync } from "node:fs";
import type { Task } from "./a2a.ts";
import type { SkillMatch } from "./dispatch.ts";
import type { Json } from "./mcp.ts";
import { cardText } from "./tasks.ts";

export type SkillEntry = {
  id: string;
  description: string;
  tags: string[];
  keywords: string[];
  input: { required: string[]; optional: string[] };
};
export type ServiceEntry = {
  id: string;
  name: string;
  /** A path from the repository root, or an http(s) URL of the Agent Card. */
  agent_card: string;
  /** How the service is reached. Only A2A-JSONRPC services can take a card through dispatch(). */
  protocol: "A2A-JSONRPC" | "MCP";
  state: "mock" | "local" | "live";
  cost: string;
  skills: SkillEntry[];
};
export type Registry = { version: 1; note?: string; services: ServiceEntry[] };

export type Candidate = {
  service_id: string;
  service_name: string;
  skill_id: string;
  state: ServiceEntry["state"];
  protocol: ServiceEntry["protocol"];
  score: number;
  /** "full": the task text itself fits. "part": only the data part (for example a build brief) mentions it. */
  fit: "full" | "part";
  input: Json;
  /** Required input fields that the task does not give. */
  missing: string[];
  dispatchable: boolean;
  reason: string;
};
export type MatchResult = { task_id: string; text: string; candidates: Candidate[]; reason: string };

export const REGISTRY_URL = new URL("../registry/registry.json", import.meta.url);
export const REPO_ROOT = new URL("../../", import.meta.url);

const PROTOCOLS = ["A2A-JSONRPC", "MCP"];
const STATES = ["mock", "local", "live"];
const STATE_RANK: Record<string, number> = { live: 0, local: 1, mock: 2 };

// ---------- closed shape ----------

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown, max: number, min = 1) => typeof v === "string" && v.length >= min && v.length <= max;

function closed(v: Record<string, unknown>, required: string[], optional: string[], at: string, problems: string[]) {
  for (const k of required) if (!(k in v)) problems.push(`${at}: missing "${k}"`);
  for (const k of Object.keys(v)) if (!required.includes(k) && !optional.includes(k)) problems.push(`${at}: unknown field "${k.slice(0, 40)}"`);
}

function strList(v: unknown, at: string, problems: string[], o: { min: number; max: number; itemMax: number; pattern?: RegExp }) {
  if (!Array.isArray(v) || v.length < o.min || v.length > o.max) return void problems.push(`${at}: must be a list of ${o.min} to ${o.max} strings`);
  v.forEach((s, i) => {
    if (!str(s, o.itemMax) || (o.pattern && !o.pattern.test(s as string))) problems.push(`${at}[${i}]: not a valid value`);
  });
}

function checkSkill(s: unknown, at: string, problems: string[]) {
  if (!isObj(s)) return void problems.push(`${at}: must be an object`);
  closed(s, ["id", "description", "tags", "keywords", "input"], [], at, problems);
  if (!str(s.id, 64) || !/^[a-z0-9_]+$/.test(s.id as string)) problems.push(`${at}.id: lowercase letters, digits and _ only`);
  if (!str(s.description, 500)) problems.push(`${at}.description: a string of 1 to 500 characters`);
  strList(s.tags, `${at}.tags`, problems, { min: 1, max: 20, itemMax: 40, pattern: /^[a-z0-9-]+$/ });
  strList(s.keywords, `${at}.keywords`, problems, { min: 0, max: 20, itemMax: 60, pattern: /^[a-z0-9 -]+$/ });
  if (!isObj(s.input)) return void problems.push(`${at}.input: must be { required, optional }`);
  closed(s.input, ["required", "optional"], [], `${at}.input`, problems);
  strList(s.input.required, `${at}.input.required`, problems, { min: 0, max: 20, itemMax: 40, pattern: /^[a-z0-9_]+$/ });
  strList(s.input.optional, `${at}.input.optional`, problems, { min: 0, max: 20, itemMax: 40, pattern: /^[a-z0-9_]+$/ });
}

function checkService(e: unknown, at: string, problems: string[]) {
  if (!isObj(e)) return void problems.push(`${at}: must be an object`);
  closed(e, ["id", "name", "agent_card", "protocol", "state", "cost", "skills"], [], at, problems);
  if (!str(e.id, 63) || !/^[a-z0-9][a-z0-9-]*$/.test(e.id as string)) problems.push(`${at}.id: lowercase letters, digits and - only`);
  if (!str(e.name, 120)) problems.push(`${at}.name: a string of 1 to 120 characters`);
  const card = e.agent_card;
  const isUrl = typeof card === "string" && /^https?:\/\/[^\s]+$/.test(card);
  const isPath = typeof card === "string" && /^[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)*\.json$/.test(card) && !card.split("/").includes("..");
  if (!str(card, 300) || !(isUrl || isPath)) problems.push(`${at}.agent_card: a relative .json path in this repository or an http(s) URL`);
  if (!PROTOCOLS.includes(e.protocol as string)) problems.push(`${at}.protocol: one of ${PROTOCOLS.join(", ")}`);
  if (!STATES.includes(e.state as string)) problems.push(`${at}.state: one of ${STATES.join(", ")}`);
  if (!str(e.cost, 300)) problems.push(`${at}.cost: a string of 1 to 300 characters`);
  if (!Array.isArray(e.skills) || !e.skills.length || e.skills.length > 20) return void problems.push(`${at}.skills: a list of 1 to 20 skills`);
  e.skills.forEach((s, i) => checkSkill(s, `${at}.skills[${i}]`, problems));
  const ids = e.skills.map((s) => (isObj(s) ? s.id : undefined));
  if (new Set(ids).size !== ids.length) problems.push(`${at}.skills: skill ids must be unique`);
}

/** Checks the closed shape. Returns the problems; the registry is usable only when there are none. */
export function validateRegistry(raw: unknown): string[] {
  const problems: string[] = [];
  if (!isObj(raw)) return ["registry: must be an object"];
  closed(raw, ["version", "services"], ["note"], "registry", problems);
  if (raw.version !== 1) problems.push("registry.version: must be 1");
  if (raw.note !== undefined && !str(raw.note, 500, 0)) problems.push("registry.note: a string of up to 500 characters");
  if (!Array.isArray(raw.services) || !raw.services.length || raw.services.length > 100) return [...problems, "registry.services: a list of 1 to 100 services"];
  raw.services.forEach((e, i) => checkService(e, `services[${i}]`, problems));
  const ids = raw.services.map((e) => (isObj(e) ? e.id : undefined));
  if (new Set(ids).size !== ids.length) problems.push("registry.services: service ids must be unique");
  return problems;
}

export class RegistryError extends Error {
  problems: string[];
  constructor(problems: string[]) {
    super(`The registry breaks its shape: ${problems.slice(0, 5).join("; ")}${problems.length > 5 ? ` (and ${problems.length - 5} more)` : ""}`);
    this.problems = problems;
  }
}

export function parseRegistry(raw: unknown): Registry {
  const problems = validateRegistry(raw);
  if (problems.length) throw new RegistryError(problems);
  return raw as Registry;
}

export const loadRegistry = (url: URL | string = REGISTRY_URL): Registry => parseRegistry(JSON.parse(readFileSync(url, "utf8")));

/** For entries whose card is a file here: each registered skill must be on the card with the same tags. Reads files only. */
export function cardProblems(reg: Registry, root: URL = REPO_ROOT): string[] {
  const problems: string[] = [];
  for (const e of reg.services) {
    if (/^https?:/.test(e.agent_card)) continue;
    let card: Json;
    try {
      card = JSON.parse(readFileSync(new URL(e.agent_card, root), "utf8")) as Json;
    } catch {
      problems.push(`${e.id}: no readable Agent Card at ${e.agent_card}`);
      continue;
    }
    const skills = (Array.isArray(card.skills) ? card.skills : []) as Json[];
    for (const s of e.skills) {
      const on = skills.find((c) => c.id === s.id);
      if (!on) problems.push(`${e.id}: skill ${s.id} is not on the card`);
      else if (JSON.stringify([...(on.tags as string[])].sort()) !== JSON.stringify([...s.tags].sort())) problems.push(`${e.id}: tags of ${s.id} differ from the card`);
    }
  }
  return problems;
}

// ---------- matching ----------

const MAX_TEXT = 4000;
const URL_RE = /https?:\/\/[^\s<>"')]+/g;
/** Lowercase, URLs taken out (their words are not the task), every non-letter run is one space, padded for phrase search. */
const norm = (s: string) => ` ${s.replace(URL_RE, " ").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim()} `;
const has = (text: string, phrase: string) => phrase.trim() !== "" && text.includes(norm(phrase));

function dataStrings(v: unknown, out: string[], depth = 0) {
  if (depth > 6 || out.join(" ").length > MAX_TEXT) return;
  if (typeof v === "string") out.push(v);
  else if (Array.isArray(v)) v.forEach((x) => dataStrings(x, out, depth + 1));
  else if (isObj(v)) Object.values(v).forEach((x) => dataStrings(x, out, depth + 1));
}

/** The task's instruction text and the strings of its data parts, both capped. */
export function taskTexts(task: Task): { text: string; data: string } {
  const out: string[] = [];
  for (const p of task.history?.[0]?.parts ?? []) if (p.data !== undefined) dataStrings(p.data, out);
  return { text: cardText(task).slice(0, MAX_TEXT), data: out.join("\n").slice(0, MAX_TEXT) };
}

const firstUrl = (s: string) => s.match(URL_RE)?.[0].replace(/[.,;:!?]+$/, "");

type Hits = { id: boolean; tags: string[]; keywords: string[] };
function hits(skill: SkillEntry, text: string): Hits {
  return { id: has(text, skill.id), tags: skill.tags.filter((t) => has(text, t)), keywords: skill.keywords.filter((k) => has(text, k)) };
}
const fits = (h: Hits) => h.id || h.tags.length + h.keywords.length >= 2;

function describe(h: Hits, where: string): string[] {
  const out: string[] = [];
  if (h.id) out.push(`${where} names the skill`);
  if (h.tags.length) out.push(`${where} has tag${h.tags.length > 1 ? "s" : ""} ${h.tags.join(", ")}`);
  if (h.keywords.length) out.push(`${where} has keyword${h.keywords.length > 1 ? "s" : ""} "${h.keywords.join('", "')}"`);
  return out;
}

/**
 * Ranks the services that could do this task. Rules, in order:
 * a skill is a candidate when the task names its id, or when at least two of its tags and keywords appear.
 * The task text counts more than its data part (id 10 against 4, tag 2 against 1, keyword 1). Ties go to
 * live, then local, then mock services, then by id. Nothing fits: an empty list with the reason.
 */
export function match(task: Task, reg: Registry): MatchResult {
  const { text, data } = taskTexts(task);
  const t = norm(text);
  const d = norm(data);
  const url = firstUrl(text) ?? firstUrl(data);
  const candidates: Candidate[] = [];
  for (const e of reg.services) {
    for (const s of e.skills) {
      const ht = hits(s, t);
      const hd = hits(s, d);
      const inText = fits(ht);
      const all: Hits = { id: ht.id || hd.id, tags: [...new Set([...ht.tags, ...hd.tags])], keywords: [...new Set([...ht.keywords, ...hd.keywords])] };
      if (!inText && !fits(all)) continue;
      const score = (ht.id ? 10 : hd.id ? 4 : 0) + 2 * ht.tags.length + hd.tags.filter((x) => !ht.tags.includes(x)).length + all.keywords.length;
      const input: Json = {};
      if (url && [...s.input.required, ...s.input.optional].includes("url")) input.url = url;
      const missing = s.input.required.filter((k) => !(k in input));
      const dispatchable = e.protocol === "A2A-JSONRPC" && missing.length === 0;
      const why = [...describe(ht, "the task text"), ...describe({ id: hd.id && !ht.id, tags: hd.tags.filter((x) => !ht.tags.includes(x)), keywords: hd.keywords.filter((x) => !ht.keywords.includes(x)) }, "the data part")];
      if (!inText) why.push("only a part of the task fits (the data part), not the whole task");
      why.push(missing.length ? `missing input: ${missing.join(", ")}` : url && input.url ? `input url ${url}` : "no input needed");
      why.push(e.protocol === "MCP" ? "served over MCP, not A2A: dispatch() cannot send it, a person runs it" : dispatchable ? "can be sent over A2A after the person's yes" : "cannot be sent until the input is complete");
      why.push(`${e.state}; cost: ${e.cost}`);
      candidates.push({ service_id: e.id, service_name: e.name, skill_id: s.id, state: e.state, protocol: e.protocol, score, fit: inText ? "full" : "part", input, missing, dispatchable, reason: why.join("; ") });
    }
  }
  candidates.sort((a, b) => b.score - a.score || (a.fit === b.fit ? 0 : a.fit === "full" ? -1 : 1) || STATE_RANK[a.state] - STATE_RANK[b.state] || a.service_id.localeCompare(b.service_id));
  const reason = candidates.length
    ? `${candidates.length} candidate${candidates.length > 1 ? "s" : ""}, best first. Nothing is sent without the person's yes.`
    : "No candidate: no skill id, and not two tags or keywords, of any registered service appear in the task text or its data part. A person does this task, or a service is added to the registry.";
  return { task_id: task.id, text, candidates, reason };
}

export function formatMatches(results: MatchResult[], tasks: Task[]): string {
  const lines: string[] = [];
  results.forEach((r, i) => {
    const task = tasks.find((x) => x.id === r.task_id);
    lines.push(`Task ${i + 1} (${String(task?.metadata?.source ?? "?")}): ${r.text.slice(0, 200)}`);
    if (!r.candidates.length) lines.push(`   ${r.reason}`);
    r.candidates.forEach((c, j) => {
      lines.push(`   ${j + 1}. ${c.service_id} / ${c.skill_id} [${c.state}, ${c.protocol}] score ${c.score}, fit ${c.fit}${c.dispatchable ? ", dispatchable" : ""}`);
      lines.push(`      reason: ${c.reason}`);
    });
  });
  return lines.join("\n");
}

/** The first candidate that dispatch() can send to, or null. */
export const firstDispatchable = (r: MatchResult): Candidate | null => r.candidates.find((c) => c.dispatchable && c.fit === "full") ?? null;

/** The shape dispatch() takes, for a candidate whose Agent Card has been read (from the file or the running agent). */
export const toSkillMatch = (c: Candidate, agentCard: Json): SkillMatch => ({ agentCard, skillId: c.skill_id, input: c.input });
