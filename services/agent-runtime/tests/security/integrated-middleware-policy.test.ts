import { existsSync } from 'node:fs';
import { NextRequest } from 'next/server';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { classroomPortraitUrl } from '@/lib/constants/classroom-portraits';
import { AISECEDU_SCOPE_COOKIE, signScopeCookie } from '@/lib/server/scope-cookie';
import {
  integratedSessionApiAllowed,
  integratedSessionPageAllowed,
  isModelBilledIntegratedApi,
  middleware,
} from '../../middleware';

const TEST_SECRET = '0123456789abcdef0123456789abcdef';

describe('玄甲 integrated browser API policy', () => {
  test.each([
    ['/api/integration/aisecedu/self-workspace', 'GET'],
    ['/api/integration/aisecedu/self-workspace/generate', 'POST'],
    ['/api/lessons/artifact_123', 'GET'],
    ['/api/lessons/artifact_123/studio', 'GET'],
    ['/api/lessons/artifact_123/studio', 'PUT'],
    ['/api/lessons/artifact_123/studio/agent', 'POST'],
    ['/api/lessons/artifact_123/studio/agent/run_1', 'DELETE'],
    ['/api/debates/artifact_123', 'GET'],
    ['/api/debates/artifact_123', 'POST'],
  ])('allows scoped runtime request %s %s', (path, method) => {
    expect(integratedSessionApiAllowed(path, method)).toBe(true);
  });

  test.each([
    ['/api/lessons', 'POST'],
    ['/api/lessons/artifact_123', 'PATCH'],
    ['/api/classroom', 'GET'],
    ['/api/classroom', 'POST'],
    ['/api/chat', 'POST'],
    ['/api/chat/pi', 'POST'],
    ['/api/pbl/chat', 'POST'],
    ['/api/pbl/v2/instructor', 'POST'],
    ['/api/quiz-grade', 'POST'],
    ['/api/generate/tts', 'POST'],
    ['/api/generate/image', 'POST'],
    ['/api/generate-classroom', 'POST'],
    ['/api/agent/edit', 'POST'],
    ['/api/storage/upload', 'POST'],
    ['/api/provider/probe-models', 'POST'],
    ['/api/usage', 'GET'],
    ['/api/debates/artifact_123', 'DELETE'],
  ])('blocks gateway bypass or retired endpoint %s %s', (path, method) => {
    expect(integratedSessionApiAllowed(path, method)).toBe(false);
  });

  test.each(['/api/debates/artifact_123'])('marks model-billed API %s', (path) => {
    expect(isModelBilledIntegratedApi(path)).toBe(true);
  });

  test.each(['/api/classroom', '/api/lessons/artifact_123', '/api/integration/aisecedu/self-workspace'])(
    'does not treat %s as model-billed legacy route',
    (path) => expect(isModelBilledIntegratedApi(path)).toBe(false),
  );

  test.each([
    ['/prep/artifact_123', 'teacher'],
    ['/internal/library-preview', 'teacher'],
    ['/security-learn', 'student'],
    ['/prep/artifact_123', 'student'],
  ] as const)('allows scoped integrated page %s for %s', (path, role) => {
    expect(integratedSessionPageAllowed(path, role)).toBe(true);
  });

  test.each([
    ['/classroom/session_123', 'teacher'],
    ['/classroom/session_123', 'student'],
    ['/prep', 'teacher'],
    ['/generation-preview', 'teacher'],
    ['/security-learn', 'teacher'],
    ['/prep', 'student'],
    ['/settings', 'student'],
    ['/eval/whiteboard', 'student'],
  ] as const)('blocks standalone or retired page %s for %s', (path, role) => {
    expect(integratedSessionPageAllowed(path, role)).toBe(false);
  });
});

describe('signed companion scope cookie', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  test('verifies valid scope cookie locally without calling /runtime/introspect', async () => {
    vi.stubEnv('AISECEDU_INTEGRATED', 'true');
    vi.stubEnv('AISECEDU_SERVICE_SECRET', TEST_SECRET);
    vi.stubEnv('AISECEDU_INTERNAL_URL', 'http://ctfd.test');
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/agent-runtime');
    const fetchSpy = vi.fn(() => {
      throw new Error('introspect should not be called');
    });
    vi.stubGlobal('fetch', fetchSpy);

    const sessionToken = 'session-token-alpha';
    const scopeCookie = await signScopeCookie(
      sessionToken,
      { role: 'teacher', capabilities: ['artifact:write'] },
      300,
      TEST_SECRET,
    );
    const request = new NextRequest('http://runtime.test/agent-runtime/prep/art_1', {
      headers: {
        cookie: `aisecedu_agent_runtime=${sessionToken}; ${AISECEDU_SCOPE_COOKIE}=${scopeCookie}`,
      },
    });
    const response = await middleware(request);
    expect(response.headers.get('x-middleware-next')).toBe('1');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  test.each([
    ['tampered', async () => 'tampered.signature'],
    [
      'bound to different session token',
      async () => signScopeCookie('other-session-token', { role: 'teacher', capabilities: [] }, 300, TEST_SECRET),
    ],
    [
      'wrong secret',
      async () => signScopeCookie('session-token-alpha', { role: 'teacher', capabilities: [] }, 300, 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'),
    ],
  ])('rejects %s scope cookie with 401 without calling /runtime/introspect', async (_label, buildCookie) => {
    vi.stubEnv('AISECEDU_INTEGRATED', 'true');
    vi.stubEnv('AISECEDU_SERVICE_SECRET', TEST_SECRET);
    vi.stubEnv('AISECEDU_INTERNAL_URL', 'http://ctfd.test');
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/agent-runtime');
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);

    const cookieVal = await buildCookie();
    const request = new NextRequest('http://runtime.test/agent-runtime/api/lessons/art_1', {
      headers: {
        cookie: `aisecedu_agent_runtime=session-token-alpha; ${AISECEDU_SCOPE_COOKIE}=${cookieVal}`,
      },
    });
    const response = await middleware(request);
    expect(response.status).toBe(401);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe('bundled classroom portraits', () => {
  const portraits = ['teacher.png', 'assist.png', 'clown.png', 'user.png'];

  afterEach(() => vi.unstubAllEnvs());

  test.each([
    ['true', '/agent-runtime'],
    ['false', ''],
  ])('serves the bundled portraits with integration=%s and base=%s', async (integrated, basePath) => {
    vi.stubEnv('AISECEDU_INTEGRATED', integrated);
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', basePath);
    for (const portrait of portraits) {
      const path = '/avatars/' + portrait;
      expect(existsSync('public' + path)).toBe(true);
      const url = classroomPortraitUrl(path);
      expect(url).toBe(basePath + path);
      for (const method of ['GET', 'HEAD']) {
        const response = await middleware(new NextRequest('http://runtime.test' + url, { method }));
        expect(response.headers.get('x-middleware-next')).toBe('1');
      }
    }
    expect(classroomPortraitUrl('/agent-runtime/avatars/user.png')).toBe('/agent-runtime/avatars/user.png');
    expect(classroomPortraitUrl('/uploads/user.png')).toBe('/uploads/user.png');
    expect(classroomPortraitUrl('https://example.test/avatars/user.png')).toBe('https://example.test/avatars/user.png');
    expect(classroomPortraitUrl('data:image/png;base64,AAAA')).toBe('data:image/png;base64,AAAA');
  });

  test.each([
    ['/avatars/teacher.png', 'POST'],
    ['/avatars/unknown.png', 'GET'],
    ['/avatars/teacher.png/other', 'GET'],
    ['/avatars/extra/teacher.png', 'HEAD'],
    ['/api/private', 'GET'],
  ])('keeps %s %s subject to integrated authorization', async (path, method) => {
    vi.stubEnv('AISECEDU_INTEGRATED', 'true');
    vi.stubEnv('AISECEDU_PUBLIC_ORIGIN', '');
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/agent-runtime');
    const response = await middleware(
      new NextRequest('http://runtime.test/agent-runtime' + path, { method }),
    );
    expect(response.status).toBe(401);
    expect(response.headers.has('x-middleware-next')).toBe(false);
  });
});
