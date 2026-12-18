// Hands a task card to a service agent that offers a matching skill, and only after the person's yes.
// Safety rule (docs/MEGAPROJECT.md): an agent acts on its person's behalf only after that person's yes.
// This prototype is stricter than the room flag: even with auto_act on, dispatch() wants an explicit approval,
// because sending a step to another agent is contacting someone.

import { randomUUID } from "node:crypto";
import { a2aCall, jsonRpcUrl } from "./client.ts";
import type { Task } from "./a2a.ts";
import type { Json } from "./mcp.ts";
import { cardText } from "./tasks.ts";

export type SkillMatch = { agentCard: Json; skillId: string; input: Json };

export class OwnerApprovalRequired extends Error {
  constructor() {
    super("The person has not said yes to this task. Nothing was sent.");
  }
}

const words = (s: string) => new Set(s.toLowerCase().match(/[\p{L}\p{N}_]+/gu) ?? []);

/** Picks the first skill the step names (by id) or clearly describes (two of its tags). The only input read from the text is a URL. */
export function matchSkill(card: Task, agentCards: Json[]): SkillMatch | null {
  const text = cardText(card);
  const have = words(text);
  for (const agentCard of agentCards) {
    for (const skill of (Array.isArray(agentCard.skills) ? agentCard.skills : []) as Json[]) {
      const id = String(skill.id ?? "");
      const tags = (Array.isArray(skill.tags) ? skill.tags : []).map((t) => String(t).toLowerCase());
      const named = id.length > 0 && (have.has(id.toLowerCase()) || text.toLowerCase().includes(id.toLowerCase().replace(/_/g, " ")));
      if (!named && tags.filter((t) => have.has(t)).length < 2) continue;
      const url = text.match(/https?:\/\/[^\s<>"')]+/)?.[0].replace(/[.,;:!?]+$/, "");
      return { agentCard, skillId: id, input: url ? { url } : {} };
    }
  }
  return null;
}

/** Sends the card to the matched agent as a new A2A task there. Returns that remote task. */
export async function dispatch(card: Task, match: SkillMatch, o: { ownerApproved: boolean; fetch?: typeof fetch }): Promise<Task> {
  if (o.ownerApproved !== true) throw new OwnerApprovalRequired();
  const message = {
    messageId: randomUUID(),
    role: "ROLE_USER",
    parts: [{ text: cardText(card) }, { data: { skill: match.skillId, input: match.input }, mediaType: "application/json" }],
    metadata: { room_code: card.metadata.room_code, source: card.metadata.source, task_card_id: card.id },
  };
  const result = await a2aCall(jsonRpcUrl(match.agentCard), "SendMessage", { message, configuration: { returnImmediately: true } }, o.fetch);
  if (!result.task) throw new Error("The service agent answered with a message, not a task.");
  return result.task as unknown as Task;
}
