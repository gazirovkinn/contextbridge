// Decrypt side of the answer envelope (DESIGN 6). WebCrypto only.
// The private key is generated non-extractable and lives only in KeyVault (one in-memory map).

export type Envelope = { v: 1; alg: "RSA-OAEP-256+A256GCM"; wk: string; iv: string; ct: string };
export type AnswerPlain = {
  answer: string;
  evidence?: string[];
  confidence_label?: string;
  unknown?: boolean;
  contact?: string;
  /** Owner-consent form of an affirmative answer to an owner-only question (CONTRACT_DIFFS, LEAD-R2 14.12). */
  owner_confirmation?: { source?: string; words?: string };
};

export function b64urlEncode(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function b64urlDecode(s: string): Uint8Array<ArrayBuffer> {
  const pad = s.length % 4 === 0 ? "" : "=".repeat(4 - (s.length % 4));
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/") + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function aad(code: string, seatId: string, questionId: string): Uint8Array<ArrayBuffer> {
  return new TextEncoder().encode(`cbr1|${code}|${seatId}|${questionId}`);
}

const RSA = { name: "RSA-OAEP", modulusLength: 4096, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" };

export async function generateRoomKey(): Promise<{ privateKey: CryptoKey; publicJwk: JsonWebKey }> {
  const kp = await crypto.subtle.generateKey(RSA, false, ["encrypt", "decrypt"]) as CryptoKeyPair;
  const publicJwk = await crypto.subtle.exportKey("jwk", kp.publicKey);
  return { privateKey: kp.privateKey, publicJwk };
}

export async function decryptEnvelope(
  privateKey: CryptoKey,
  env: Envelope,
  ctx: { code: string; seatId: string; questionId: string },
): Promise<AnswerPlain> {
  if (!env || env.v !== 1 || env.alg !== "RSA-OAEP-256+A256GCM") throw new Error("unsupported envelope");
  const raw = new Uint8Array(await crypto.subtle.decrypt({ name: "RSA-OAEP" }, privateKey, b64urlDecode(env.wk)));
  try {
    const aes = await crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["decrypt"]);
    const pt = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: b64urlDecode(env.iv), additionalData: aad(ctx.code, ctx.seatId, ctx.questionId) },
      aes,
      b64urlDecode(env.ct),
    );
    const obj = JSON.parse(new TextDecoder().decode(pt));
    if (!obj || typeof obj !== "object" || typeof obj.answer !== "string") throw new Error("bad plaintext");
    return obj as AnswerPlain;
  } finally {
    raw.fill(0); // best effort; JavaScript cannot guarantee memory is wiped
  }
}

/** Encrypt side, as the server does it. Used by tests and by nothing in the mediator's own path. */
export async function encryptEnvelope(
  publicJwk: JsonWebKey,
  plain: AnswerPlain,
  ctx: { code: string; seatId: string; questionId: string },
): Promise<Envelope> {
  const pub = await crypto.subtle.importKey("jwk", publicJwk, { name: "RSA-OAEP", hash: "SHA-256" }, false, ["encrypt"]);
  const raw = crypto.getRandomValues(new Uint8Array(32));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const aes = await crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt"]);
  const ct = new Uint8Array(await crypto.subtle.encrypt(
    { name: "AES-GCM", iv, additionalData: aad(ctx.code, ctx.seatId, ctx.questionId) },
    aes,
    new TextEncoder().encode(JSON.stringify(plain)),
  ));
  const wk = new Uint8Array(await crypto.subtle.encrypt({ name: "RSA-OAEP" }, pub, raw));
  return { v: 1, alg: "RSA-OAEP-256+A256GCM", wk: b64urlEncode(wk), iv: b64urlEncode(iv), ct: b64urlEncode(ct) };
}

export async function jwkFingerprint(jwk: JsonWebKey): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`${jwk.e}.${jwk.n}`));
  return [...new Uint8Array(d)].slice(0, 8).map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** The one in-memory map of private keys. Nothing else holds a reference to a room's key. */
export class KeyVault {
  private keys = new Map<string, CryptoKey>();
  set(code: string, k: CryptoKey) {
    this.keys.set(code, k);
  }
  get(code: string): CryptoKey | undefined {
    return this.keys.get(code);
  }
  has(code: string): boolean {
    return this.keys.has(code);
  }
  destroy(code: string) {
    this.keys.delete(code);
  }
  size(): number {
    return this.keys.size;
  }
}
