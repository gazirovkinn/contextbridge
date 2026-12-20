// The three executor skills by listing id, and a helper that serves one on 127.0.0.1 with a2a/src/server.ts.

import http from "node:http";
import type { AddressInfo } from "node:net";
import { createA2AServer } from "../../../../a2a/src/server.ts";
import type { Json } from "../../../../a2a/src/mcp.ts";
import { SkillAgent, skillAgentCard } from "./agent.ts";
import type { Skill } from "./agent.ts";
import { contractScannerSkill } from "./contract_scanner.ts";
import { threeWayMatchSkill } from "./three_way_match.ts";
import { webhookNormalizerSkill } from "./webhook_normalizer.ts";

export const EXECUTORS: Record<string, { skill: Skill; seller: string; port: number }> = {
  "contract-risk-scanner": { skill: contractScannerSkill, seller: "Northfold Clause Tools (fictional)", port: 8811 },
  "po-receipt-invoice-match": { skill: threeWayMatchSkill, seller: "Ledgerline Ops (fictional)", port: 8812 },
  "webhook-normalizer": { skill: webhookNormalizerSkill, seller: "Pipewright Labs (fictional)", port: 8813 },
};

export function executorFor(listingId: string) {
  const e = EXECUTORS[listingId];
  if (!e) throw new Error(`No executor for listing "${listingId.slice(0, 60)}".`);
  return e;
}

/** Serves the listing's executor on 127.0.0.1 (port 0 = any free port). Returns its base URL, Agent Card and close(). */
export async function serveExecutor(listingId: string, port = 0): Promise<{ base: string; card: Json; server: http.Server; close: () => Promise<void> }> {
  const e = executorFor(listingId);
  const card: Json = {};
  const server = createA2AServer(new SkillAgent(e.skill), card);
  await new Promise<void>((r) => server.listen(port, "127.0.0.1", r));
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  Object.assign(card, skillAgentCard(e.skill, { publicUrl: base, seller: e.seller }));
  const close = async () => {
    server.closeAllConnections();
    await new Promise<void>((r) => server.close(() => r()));
  };
  return { base, card, server, close };
}
