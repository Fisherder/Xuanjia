/**
 * Server-side principal types and standalone compatibility stub.
 * Integrated 玄甲 sessions authenticate via signed runtime cookies in middleware.ts.
 */
import type { NextRequest } from 'next/server';

const SESSION_COOKIE = 'aisecedu_agent_session';

export interface Principal {
  userId: string;
  username: string;
  role: 'teacher' | 'student' | 'admin';
  learnerKey: string; // 'acct:<userId>'
  displayName?: string;
}

/** Standalone session auth is retired; always returns null. */
export async function resolvePrincipal(_req: NextRequest): Promise<Principal | null> {
  return null;
}

export { SESSION_COOKIE };
