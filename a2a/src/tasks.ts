// Room conclusions -> A2A tasks ("task cards"), one per next step and one for the build brief.
// Mapping: a2a/README.md. Task, Message and Part shapes: A2A 1.0, section 4.1 of
// https://a2a-protocol.org/latest/specification/ (read 18.12.2026).
//
// A card is a task nobody has started. It stays TASK_STATE_SUBMITTED until the person says yes and an agent
// takes it (see dispatch.ts). `auto_act` is copied from the room result so the receiver knows what the host allowed.

import { randomUUID } from "node:crypto";
import { STATE } from "./a2a.ts";
import type { Task } from "./a2a.ts";
import type { RoomConclusions } from "./result.ts";

export type CardOptions = {
  roomCode: string;
  /** The room's `auto_act` flag, false when the result does not carry it. */
  autoAct?: boolean;
  contextId?: string;
  newId?: () => string;
  now?: () => string;
};

export function toTaskCards(c: RoomConclusions, o: CardOptions): Task[] {
  const newId = o.newId ?? randomUUID;
  const timestamp = (o.now ?? (() => new Date().toISOString()))();
  const contextId = o.contextId ?? newId();
  const autoAct = o.autoAct === true;
  const card = (source: "next_step" | "build_brief", index: number, parts: Task["history"][0]["parts"]): Task => {
    const id = newId();
    return {
      id,
      contextId,
      status: { state: STATE.SUBMITTED, timestamp },
      artifacts: [],
      history: [{ messageId: newId(), role: "ROLE_USER", parts, taskId: id, contextId }],
      metadata: { room_code: o.roomCode, source, index, auto_act: autoAct },
    };
  };
  const cards = c.nextSteps.map((step, i) => card("next_step", i + 1, [{ text: step }]));
  if (c.buildBrief) {
    cards.push(card("build_brief", 1, [
      { text: `Build the MVP from this build brief: ${c.buildBrief.title || "untitled"}` },
      { data: c.buildBrief, mediaType: "application/json" },
    ]));
  }
  return cards;
}

export const cardText = (card: Task): string => card.history[0]?.parts.find((p) => typeof p.text === "string")?.text ?? "";

export function formatCards(cards: Task[], problems: string[] = []): string {
  if (!cards.length) return "No task cards: the result has no next steps and no build brief.";
  const meta = cards[0].metadata;
  const lines = [
    `Room ${meta.room_code}: ${cards.length} task card${cards.length === 1 ? "" : "s"}, auto_act ${meta.auto_act ? "on" : "off"}. Nothing starts without the person's yes.`,
  ];
  cards.forEach((card, i) => {
    const brief = card.history[0].parts.find((p) => p.data)?.data as { must_have?: unknown[]; done_when?: unknown[] } | undefined;
    const extra = brief ? ` (${brief.must_have?.length ?? 0} must-haves, ${brief.done_when?.length ?? 0} done-when checks)` : "";
    lines.push(`${String(i + 1).padStart(2)}. [${card.status.state.replace("TASK_STATE_", "").toLowerCase()}] ${String(card.metadata.source).padEnd(11)} ${cardText(card)}${extra}`);
    lines.push(`    id ${card.id}`);
  });
  for (const p of problems) lines.push(`Note: ${p}`);
  return lines.join("\n");
}
