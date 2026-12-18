// Mediator-side HTTP client (DESIGN 6). `fetch` is injectable so tests can call the app handler in-process.
import type { Envelope } from "./crypto.ts";
import type { AnswerSchema } from "./templates.ts";

export type SeatSnap = { seat_id: string; display_name: string; role: string; is_host: boolean; agent_seen: boolean; left: boolean; joined_at?: string | number };
export type QuestionSnap = { id: string; seat_id: string; round: number | "seal" | "consent"; key?: string; state: "open" | "answered" | "dropped" };
export type AnswerSnap = { seq: number; seat_id: string; question_id: string; envelope: Envelope; received_at?: string | number };
export type RoomSnap = {
  code: string; title: string; goal: string; template: string; state: "open" | "running" | "closing" | "closed"; close_reason?: string;
  roles: string[]; max_participants: number; created_at: string | number; started_at?: string | number | null; expires_at?: string | number;
  has_key: boolean; has_plan: boolean; has_result: boolean; key_fingerprint?: string; seats: SeatSnap[]; questions: QuestionSnap[]; answers: AnswerSnap[];
  /** v5 (contract with the server): how agents represent their people. Missing = "honest" (a pre-v5 server). */
  stance?: "honest" | "advocate";
  /** v5: may agents start the steps their person already allowed? Missing = false. */
  auto_act?: boolean;
};

export class ApiError extends Error {
  constructor(public status: number, public code: string, msg: string) {
    super(msg);
    this.name = "ApiError";
  }
}

export class MediatorApi {
  constructor(private base: string, private apiKey: string, private fetchImpl: typeof fetch = fetch) {
    this.base = base.replace(/\/+$/, "");
  }

  private async req<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
    const res = await this.fetchImpl(`${this.base}${path}`, {
      method,
      headers: { "authorization": `Bearer ${this.apiKey}`, ...(body !== undefined ? { "content-type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
    const text = await res.text();
    let json: Record<string, unknown> = {};
    try {
      json = text ? JSON.parse(text) : {};
    } catch { /* non-JSON */ }
    if (!res.ok) {
      const err = (json.error ?? {}) as { code?: string; message?: string };
      throw new ApiError(res.status, err.code ?? `http_${res.status}`, err.message ?? "request failed");
    }
    return json as T;
  }

  work(since: number, wait: number, signal?: AbortSignal) {
    return this.req<{ cursor: number; rooms: RoomSnap[] }>("GET", `/mediator/work?wait=${Math.max(0, Math.min(25, Math.round(wait)))}&since=${since}`, undefined, signal);
  }
  key(code: string, public_key_jwk: JsonWebKey) {
    return this.req<{ ok: boolean; key_fingerprint?: string }>("POST", `/mediator/rooms/${code}/key`, { public_key_jwk });
  }
  plan(code: string, questionnaires: Record<string, { key: string; text: string; answer_schema?: AnswerSchema; owner_only?: boolean }[]>) {
    return this.req<{ ok: boolean; instantiated?: number }>("POST", `/mediator/rooms/${code}/plan`, { questionnaires });
  }
  questions(code: string, round: 2 | 3 | "seal" | "consent", questions: { seat_id: string; key?: string; text: string; answer_schema?: AnswerSchema; owner_only?: boolean }[], deadline_seconds?: number) {
    return this.req<{ questions: { id: string; seat_id: string; key?: string }[] }>("POST", `/mediator/rooms/${code}/questions`, {
      round, questions, ...(deadline_seconds ? { deadline_seconds } : {}),
    });
  }
  notice(code: string, text: string, seat_id?: string) {
    return this.req<{ ok: boolean }>("POST", `/mediator/rooms/${code}/notice`, { text, ...(seat_id ? { seat_id } : {}) });
  }
  /** `not_part`: guest seats that did not take part; the server gives them the fixed line and no shared text. */
  result(code: string, audiences: Record<string, string>, seal_sha256: string, not_part?: string[]) {
    return this.req<{ ok: boolean }>("POST", `/mediator/rooms/${code}/result`, { audiences, seal_sha256, ...(not_part && not_part.length ? { not_part } : {}) });
  }
  contact(code: string, contacts: Record<string, string>) {
    return this.req<{ ok: boolean }>("POST", `/mediator/rooms/${code}/contact`, { contacts });
  }
  close(code: string, reason: "completed" | "failed" | "no_participants" | "mediator_restarted") {
    return this.req<{ ok: boolean }>("POST", `/mediator/rooms/${code}/close`, { reason });
  }
}
