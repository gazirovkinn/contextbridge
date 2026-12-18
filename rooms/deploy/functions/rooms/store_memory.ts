// In-memory Store for the dev server, tests and the local Edge proof. dump() returns everything it holds.
import type { AnswerRow, NewAnswer, RoomDoc, RoomRow, Store } from "./core.ts";

export class MemoryStore implements Store {
  private seq = 0;
  private rooms = new Map<string, RoomRow>();
  private seats = new Map<string, { code: string; seat_id: string }>();
  private answers: AnswerRow[] = [];
  private config: Record<string, string>;
  private rates = new Map<string, { windowStart: number; n: number }>();

  constructor(config: Record<string, string> = {}) {
    this.config = { ...config };
  }

  getRoom(code: string): Promise<RoomRow | null> {
    const r = this.rooms.get(code);
    return Promise.resolve(r ? structuredClone(r) : null);
  }
  createRoom(doc: RoomDoc): Promise<RoomRow | null> {
    if (this.rooms.has(doc.code)) return Promise.resolve(null);
    const row = { code: doc.code, version: 1, seq: ++this.seq, doc: structuredClone(doc) };
    this.rooms.set(doc.code, row);
    return Promise.resolve(structuredClone(row));
  }
  updateRoom(code: string, version: number, doc: RoomDoc): Promise<RoomRow | null> {
    const cur = this.rooms.get(code);
    if (!cur || cur.version !== version) return Promise.resolve(null);
    const row = { code, version: version + 1, seq: ++this.seq, doc: structuredClone(doc) };
    this.rooms.set(code, row);
    return Promise.resolve(structuredClone(row));
  }
  listActiveRooms(): Promise<RoomRow[]> {
    return Promise.resolve([...this.rooms.values()].filter((r) => r.doc.state !== "closed").map((r) => structuredClone(r)));
  }
  changes(since: number, closedAfter: number): Promise<{ rooms: RoomRow[]; answers: AnswerRow[]; cursor: number }> {
    const answers = this.answers.filter((a) => a.seq > since);
    const withAnswers = new Set(answers.map((a) => a.code));
    const rooms = [...this.rooms.values()].filter((r) =>
      since === 0
        ? r.doc.state !== "closed" || (r.doc.closed_at ?? 0) >= closedAfter
        : r.seq > since || withAnswers.has(r.code)
    );
    const codes = new Set(rooms.map((r) => r.code));
    return Promise.resolve({
      rooms: rooms.map((r) => structuredClone(r)),
      answers: answers.filter((a) => codes.has(a.code)).map((a) => structuredClone(a)),
      cursor: this.seq,
    });
  }
  insertSeat(tokenHash: string, code: string, seatId: string): Promise<boolean> {
    if (this.seats.has(tokenHash)) return Promise.resolve(false);
    this.seats.set(tokenHash, { code, seat_id: seatId });
    return Promise.resolve(true);
  }
  findSeat(tokenHash: string): Promise<{ code: string; seat_id: string } | null> {
    const s = this.seats.get(tokenHash);
    return Promise.resolve(s ? { ...s } : null);
  }
  insertAnswers(rows: NewAnswer[]): Promise<AnswerRow[] | null> {
    const taken = new Set(this.answers.map((a) => `${a.code}|${a.question_id}`));
    const keys = rows.map((r) => `${r.code}|${r.question_id}`);
    if (keys.some((k) => taken.has(k)) || new Set(keys).size !== keys.length) return Promise.resolve(null);
    const out = rows.map((r) => ({ ...structuredClone(r), seq: ++this.seq }));
    this.answers.push(...out);
    return Promise.resolve(structuredClone(out));
  }
  getConfig(): Promise<Record<string, string>> {
    return Promise.resolve({ ...this.config });
  }
  deleteAnswers(code: string): Promise<void> {
    this.answers = this.answers.filter((a) => a.code !== code);
    return Promise.resolve();
  }
  listPurgeDue(closedBefore: number): Promise<RoomRow[]> {
    const out = [...this.rooms.values()].filter((r) => r.doc.state === "closed" && !r.doc.purged_at && (r.doc.closed_at ?? 0) < closedBefore);
    return Promise.resolve(out.slice(0, 50).map((r) => structuredClone(r)));
  }
  rateHit(bucket: string, windowStart: number, limit: number): Promise<boolean> {
    for (const [k, v] of this.rates) if (v.windowStart < windowStart) this.rates.delete(k);
    const cur = this.rates.get(bucket);
    const n = (cur && cur.windowStart === windowStart ? cur.n : 0) + 1;
    this.rates.set(bucket, { windowStart, n });
    return Promise.resolve(n <= limit);
  }
  setConfig(key: string, value: string): void {
    this.config[key] = value;
  }
  /** Everything the store holds, as plain JSON (for the black-box test). */
  dump(): { seq: number; rooms: RoomRow[]; seats: { token_hash: string; code: string; seat_id: string }[]; answers: AnswerRow[]; config: Record<string, string>; rates: { bucket: string; windowStart: number; n: number }[] } {
    return structuredClone({
      rates: [...this.rates.entries()].map(([bucket, v]) => ({ bucket, ...v })),
      seq: this.seq,
      rooms: [...this.rooms.values()],
      seats: [...this.seats.entries()].map(([token_hash, s]) => ({ token_hash, ...s })),
      answers: this.answers,
      config: this.config,
    });
  }
}
