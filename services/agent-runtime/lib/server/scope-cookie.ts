/**
 * Stateless signed companion cookie carrying verified玄甲 launch scope.
 * Uses Web Crypto so Next.js Edge Middleware can verify without per-request introspect RPCs.
 */

export const AISECEDU_SCOPE_COOKIE = 'aisecedu_agent_runtime_scope';

export type VerifiedScopeCookie = {
  role: 'teacher' | 'student';
  capabilities: string[];
};

type ScopeCookiePayload = {
  v: 1;
  sh: string;
  role: 'teacher' | 'student';
  capabilities: string[];
  exp: number;
};

const encoder = new TextEncoder();
const decoder = new TextDecoder();

function toBuffer(bytes: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy.buffer;
}

function toBase64Url(bytes: Uint8Array): string {
  let binary = '';
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]!);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function fromBase64Url(value: string): Uint8Array | null {
  if (!value || !/^[A-Za-z0-9_-]+$/.test(value)) return null;
  const padded =
    value.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (value.length % 4)) % 4);
  try {
    const binary = atob(padded);
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
    return out;
  } catch {
    return null;
  }
}

function constantTimeEqual(left: string, right: string): boolean {
  if (left.length !== right.length) return false;
  let diff = 0;
  for (let i = 0; i < left.length; i++) {
    diff |= left.charCodeAt(i) ^ right.charCodeAt(i);
  }
  return diff === 0;
}

async function sessionTokenHash(sessionToken: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', toBuffer(encoder.encode(sessionToken)));
  return toBase64Url(new Uint8Array(digest));
}

async function importHmacKey(secret: string, usages: KeyUsage[]): Promise<CryptoKey> {
  return crypto.subtle.importKey(
    'raw',
    toBuffer(encoder.encode(secret)),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    usages,
  );
}

export async function signScopeCookie(
  sessionToken: string,
  scope: VerifiedScopeCookie,
  ttlSeconds: number,
  secret: string,
): Promise<string> {
  if (!sessionToken || secret.length < 24 || !Number.isFinite(ttlSeconds) || ttlSeconds <= 0) {
    throw new Error('Cannot sign runtime scope cookie without valid session, TTL, and secret');
  }
  const payload: ScopeCookiePayload = {
    v: 1,
    sh: await sessionTokenHash(sessionToken),
    role: scope.role,
    capabilities: scope.capabilities.filter((item) => typeof item === 'string'),
    exp: Math.floor(Date.now() / 1000) + Math.floor(ttlSeconds),
  };
  const encodedPayload = toBase64Url(encoder.encode(JSON.stringify(payload)));
  const key = await importHmacKey(secret, ['sign']);
  const sig = await crypto.subtle.sign('HMAC', key, toBuffer(encoder.encode(encodedPayload)));
  return `${encodedPayload}.${toBase64Url(new Uint8Array(sig))}`;
}

export async function verifyScopeCookie(
  cookieValue: string,
  sessionToken: string,
  secret: string,
): Promise<VerifiedScopeCookie | null> {
  if (!cookieValue || !sessionToken || secret.length < 24) return null;
  const parts = cookieValue.split('.');
  if (parts.length !== 2 || !parts[0] || !parts[1]) return null;
  const [encodedPayload, encodedSig] = parts;
  const sigBytes = fromBase64Url(encodedSig);
  const payloadBytes = fromBase64Url(encodedPayload);
  if (!sigBytes || !payloadBytes) return null;

  try {
    const key = await importHmacKey(secret, ['verify']);
    const validSig = await crypto.subtle.verify(
      'HMAC',
      key,
      toBuffer(sigBytes),
      toBuffer(encoder.encode(encodedPayload)),
    );
    if (!validSig) return null;

    const parsed = JSON.parse(decoder.decode(payloadBytes)) as Partial<ScopeCookiePayload>;
    if (
      parsed.v !== 1 ||
      (parsed.role !== 'teacher' && parsed.role !== 'student') ||
      !Array.isArray(parsed.capabilities) ||
      typeof parsed.exp !== 'number' ||
      parsed.exp <= Math.floor(Date.now() / 1000) ||
      typeof parsed.sh !== 'string'
    ) {
      return null;
    }
    const expectedHash = await sessionTokenHash(sessionToken);
    if (!constantTimeEqual(parsed.sh, expectedHash)) return null;
    return {
      role: parsed.role,
      capabilities: parsed.capabilities.filter((item): item is string => typeof item === 'string'),
    };
  } catch {
    return null;
  }
}
