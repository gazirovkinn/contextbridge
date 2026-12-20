// v11: the room transcript for the testing phase (`--transcript-dir DIR`, off by default). One JSONL file per room,
// appended while the room runs, in PLAINTEXT: room meta, every question and decrypted answer, every model call with its
// output, every result line with its guard decision, the sealed texts. It holds every participant's answers: use it only
// with testers who were told. Nothing here is sent anywhere; the dashboard (rooms/dashboard/) reads the files.

export type TranscriptEvent = { t: string; [k: string]: unknown };

export interface TranscriptSink {
  write(room: string, ev: TranscriptEvent): void;
}

/** File name of a room's transcript: the room code with anything but letters, digits, - and _ removed. */
export function transcriptFile(room: string): string {
  const safe = String(room).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 40) || "room";
  return `${safe}.jsonl`;
}

export class TranscriptWriter implements TranscriptSink {
  private enc = new TextEncoder();
  constructor(readonly dir: string, private now: () => number = Date.now) {
    Deno.mkdirSync(dir, { recursive: true });
  }

  /** One line per event, appended with one synchronous write (a reader never sees half a line of a finished write). */
  write(room: string, ev: TranscriptEvent): void {
    const line = JSON.stringify({ ts: new Date(this.now()).toISOString(), room, ...ev }) + "\n";
    try {
      Deno.writeFileSync(`${this.dir}/${transcriptFile(room)}`, this.enc.encode(line), { append: true, create: true });
    } catch {
      // A transcript that cannot be written never stops a room.
    }
  }
}

/** For tests: keeps the events in memory. */
export class MemoryTranscript implements TranscriptSink {
  events: (TranscriptEvent & { room: string })[] = [];
  write(room: string, ev: TranscriptEvent): void {
    this.events.push({ room, ...ev });
  }
}

/** Reads a transcript file back (a torn last line, while a write is in flight, is skipped). */
export function readTranscript(text: string): TranscriptEvent[] {
  const out: TranscriptEvent[] = [];
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    try {
      out.push(JSON.parse(line));
    } catch { /* torn line */ }
  }
  return out;
}

/** The deterministic summary used with a mock backend: the first sentence, cut to at most 20 words. */
export function firstSentence(text: string, words = 20): string {
  const t = String(text ?? "").replace(/\s+/g, " ").trim();
  if (!t) return "";
  const m = t.match(/^.*?[.!?](?=\s|$)/);
  const s = (m ? m[0] : t).split(" ");
  return s.length > words ? s.slice(0, words).join(" ") + " ..." : s.join(" ");
}
