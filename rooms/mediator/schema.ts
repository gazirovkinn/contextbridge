// A tiny closed-schema validator. Every model output passes through one of these before use.
// Closed means: unknown keys are an error, enums are exact, strings have hard length limits, arrays have
// hard size limits. Nothing is coerced except trimming and NFKC cleaning of strings.

import { clean } from "./text.ts";

export type Result<T> = { ok: true; value: T } | { ok: false; error: string };
export type Schema<T> = (v: unknown, path: string) => Result<T>;

const fail = <T>(path: string, why: string): Result<T> => ({ ok: false, error: `${path || "$"}: ${why}` });

export function str(min: number, max: number, pattern?: RegExp): Schema<string> {
  return (v, p) => {
    if (typeof v !== "string") return fail(p, "not a string");
    const s = clean(v).trim();
    if (s.length < min) return fail(p, "too short");
    if (s.length > max) return fail(p, `longer than ${max}`);
    if (pattern && !pattern.test(s)) return fail(p, "bad format");
    return { ok: true, value: s };
  };
}

export function enumOf<T extends string>(values: readonly T[]): Schema<T> {
  return (v, p) =>
    typeof v === "string" && (values as readonly string[]).includes(v)
      ? { ok: true, value: v as T }
      : fail(p, "not an allowed value");
}

export function int(min: number, max: number): Schema<number> {
  return (v, p) =>
    typeof v === "number" && Number.isInteger(v) && v >= min && v <= max
      ? { ok: true, value: v }
      : fail(p, `not an integer in ${min}..${max}`);
}

export function bool(): Schema<boolean> {
  return (v, p) => (typeof v === "boolean" ? { ok: true, value: v } : fail(p, "not a boolean"));
}

export function arr<T>(item: Schema<T>, min: number, max: number): Schema<T[]> {
  return (v, p) => {
    if (!Array.isArray(v)) return fail(p, "not an array");
    if (v.length < min) return fail(p, `fewer than ${min} items`);
    if (v.length > max) return fail(p, `more than ${max} items`);
    const out: T[] = [];
    for (let i = 0; i < v.length; i++) {
      const r = item(v[i], `${p}[${i}]`);
      if (!r.ok) return r;
      out.push(r.value);
    }
    return { ok: true, value: out };
  };
}

// deno-lint-ignore no-explicit-any
type Shape = Record<string, Schema<any>>;
type Out<S extends Shape> = { [K in keyof S]: S[K] extends Schema<infer T> ? T : never };

/** Closed object. Keys listed in `optional` may be missing; any key not in the shape is an error. */
export function obj<S extends Shape>(shape: S, optional: (keyof S)[] = []): Schema<Out<S>> {
  return (v, p) => {
    if (typeof v !== "object" || v === null || Array.isArray(v)) return fail(p, "not an object");
    const rec = v as Record<string, unknown>;
    for (const k of Object.keys(rec)) if (!(k in shape)) return fail(p, `unknown key`);
    const out: Record<string, unknown> = {};
    for (const [k, sch] of Object.entries(shape)) {
      if (!(k in rec) || rec[k] === undefined) {
        if (optional.includes(k)) continue;
        return fail(`${p}.${k}`, "missing");
      }
      const r = sch(rec[k], `${p}.${k}`);
      if (!r.ok) return r;
      out[k] = r.value;
    }
    return { ok: true, value: out as Out<S> };
  };
}

export function validate<T>(schema: Schema<T>, v: unknown): Result<T> {
  return schema(v, "$");
}
