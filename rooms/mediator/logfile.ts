// v6: the worker's own log file (--log-file <path>). Every log event is appended as one JSON line and written at once
// (one write call per line, no buffer), so the file never lags behind the worker. Before a line is written, every run
// of 40 or more characters of [A-Za-z0-9_-] (tokens, keys, long ids) is replaced by "<long>". The console output is
// unchanged.

const LONG = /[A-Za-z0-9_-]{40,}/g;

/** Replace every run of 40+ characters of [A-Za-z0-9_-] by "<long>". */
export function maskLong(s: string): string {
  return s.replace(LONG, "<long>");
}

export class LogFile {
  private enc = new TextEncoder();
  private constructor(private f: Deno.FsFile) {}

  /** Opens (creates) the file for appending; mode 0600 where the platform supports it. */
  static open(path: string): LogFile {
    return new LogFile(Deno.openSync(path, { append: true, create: true, mode: 0o600 }));
  }

  /** One event as one masked JSON line, written in full before this returns. */
  write(event: Record<string, unknown>): void {
    const bytes = this.enc.encode(maskLong(JSON.stringify(event)) + "\n");
    let off = 0;
    while (off < bytes.length) off += this.f.writeSync(bytes.subarray(off));
  }

  close(): void {
    try {
      this.f.close();
    } catch { /* already closed */ }
  }
}
