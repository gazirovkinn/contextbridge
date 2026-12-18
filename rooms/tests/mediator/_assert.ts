// Tiny local assertions (no package download: the tests run offline, 127.0.0.1 only).
export class AssertionError extends Error {
  override name = "AssertionError";
}
export function assert(cond: unknown, msg = "assertion failed"): asserts cond {
  if (!cond) throw new AssertionError(msg);
}
function eq(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a as object).filter((k) => (a as Record<string, unknown>)[k] !== undefined);
  const kb = Object.keys(b as object).filter((k) => (b as Record<string, unknown>)[k] !== undefined);
  return ka.length === kb.length && ka.every((k) => eq((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k]));
}
export function assertEquals(actual: unknown, expected: unknown, msg = ""): void {
  if (!eq(actual, expected)) throw new AssertionError(`${msg ? msg + ": " : ""}values are not equal\nactual:   ${JSON.stringify(actual)}\nexpected: ${JSON.stringify(expected)}`);
}
export function assertStringIncludes(actual: string, expected: string, msg = ""): void {
  if (typeof actual !== "string" || !actual.includes(expected)) throw new AssertionError(`${msg ? msg + ": " : ""}expected ${JSON.stringify(actual)} to include ${JSON.stringify(expected)}`);
}
// deno-lint-ignore no-explicit-any
type ErrClass = new (...args: any[]) => Error;
function check(e: unknown, cls?: ErrClass, includes?: string) {
  if (cls && !(e instanceof cls)) throw new AssertionError(`expected ${cls.name}, got ${e instanceof Error ? e.name : String(e)}`);
  if (includes && !(e instanceof Error && e.message.includes(includes))) throw new AssertionError(`expected the message to include ${JSON.stringify(includes)}, got ${(e as Error)?.message}`);
}
export async function assertRejects(fn: () => Promise<unknown>, cls?: ErrClass, includes?: string): Promise<void> {
  try {
    await fn();
  } catch (e) {
    check(e, cls, includes);
    return;
  }
  throw new AssertionError("expected the promise to reject");
}
export function assertThrows(fn: () => unknown, cls?: ErrClass, includes?: string): void {
  try {
    fn();
  } catch (e) {
    check(e, cls, includes);
    return;
  }
  throw new AssertionError("expected the function to throw");
}
