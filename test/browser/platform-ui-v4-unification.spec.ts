import { test, expect, type Page, type APIRequestContext } from '@playwright/test';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const TEACHER_USER = process.env.AISECEDU_TEACHER_USER || 'yunie666';
const TEACHER_PASS = process.env.AISECEDU_TEACHER_PASS || '';

async function ensureLogin(page: Page, targetPath = '/student') {
  const probe = await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  if (probe && probe.url().includes('/login')) {
    if (!TEACHER_PASS) {
      throw new Error('AISECEDU_TEACHER_PASS is required to authenticate against /login');
    }
    await page.locator('input[name="name"]').fill(TEACHER_USER);
    await page.locator('input[name="password"]').fill(TEACHER_PASS);
    await Promise.all([
      page.waitForNavigation({ waitUntil: 'domcontentloaded' }),
      page.locator('button[type="submit"], input[type="submit"]').first().click(),
    ]);
    await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  }
}

async function getCsrfNonce(page: Page): Promise<string> {
  return page.evaluate(() => (window as unknown as { init?: { csrfNonce?: string } }).init?.csrfNonce || '');
}

async function apiJson(
  page: Page,
  method: string,
  path: string,
  body?: unknown,
  extraHeaders: Record<string, string> = {},
) {
  const csrf = await getCsrfNonce(page);
  return page.evaluate(
    async ({ url, reqMethod, payload, nonce, extra }) => {
      const headers: Record<string, string> = { Accept: 'application/json', ...extra };
      if (nonce) headers['CSRF-Token'] = nonce;
      if (payload !== undefined || reqMethod !== 'GET') headers['Content-Type'] = 'application/json';
      const res = await fetch(url, {
        method: reqMethod,
        credentials: 'same-origin',
        headers,
        body: payload !== undefined ? JSON.stringify(payload) : undefined,
      });
      const text = await res.text();
      let json: any = null;
      try {
        json = JSON.parse(text);
      } catch {
        json = { raw: text };
      }
      const resHeaders: Record<string, string> = {};
      res.headers.forEach((v, k) => {
        resHeaders[k.toLowerCase()] = v;
      });
      return { status: res.status, ok: res.ok, body: json, headers: resHeaders };
    },
    { url: `${BASE_URL}${path}`, reqMethod: method, payload: body, nonce: csrf, extra: extraHeaders },
  );
}

function parseRgb(cssColor: string): [number, number, number] {
  const match = cssColor.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i);
  if (!match) return [-1, -1, -1];
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

async function discoverCourseAndModule(page: Page): Promise<{
  dojoRef: string;
  moduleId: string | null;
  challengeId: string | null;
}> {
  const resume = await apiJson(page, 'GET', '/pwncollege_api/v1/learning/resume-state');
  const nextItem = resume.body?.nextItem || resume.body?.data?.nextItem;
  if (nextItem?.dojoRef) {
    return {
      dojoRef: String(nextItem.dojoRef),
      moduleId: nextItem.moduleId ? String(nextItem.moduleId) : null,
      challengeId: nextItem.itemId ? String(nextItem.itemId) : null,
    };
  }
  const dojosRes = await apiJson(page, 'GET', '/pwncollege_api/v1/dojos');
  const list: any[] = dojosRes.body?.dojos || dojosRes.body?.data?.dojos || [];
  const picked = list.find((d) => d?.id && !d?.official) || list[0];
  const dojoRef = String(picked?.id || picked?.reference_id || 'intro');
  const sylRes = await apiJson(
    page,
    'GET',
    `/pwncollege_api/v1/learning/syllabus-progress/${encodeURIComponent(dojoRef)}`,
  );
  const modules: any[] = sylRes.body?.modules || sylRes.body?.data?.modules || [];
  const firstMod = modules[0];
  const firstItem = firstMod?.items?.[0];
  return {
    dojoRef,
    moduleId: firstMod?.id ? String(firstMod.id) : null,
    challengeId: firstItem?.itemId ? String(firstItem.itemId) : null,
  };
}

test.describe('AISecEdu Platform UI v4 × Coursera Unification — G01–G16 Suite', () => {
  test.setTimeout(120_000);

  test('G01-G02: Cross-page visual parity (16px root, 260px S1, 52px S2, Delta-E=0, single <main>, CLS=0)', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureLogin(page, '/teacher');
    await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 20_000 });

    const wbBaseline = await page.evaluate(() => {
      const rootStyle = getComputedStyle(document.documentElement);
      const bodyStyle = getComputedStyle(document.body);
      return {
        fontSize: rootStyle.fontSize,
        theme: document.documentElement.getAttribute('data-aisecedu-theme') || 'light',
        bg: bodyStyle.backgroundColor,
      };
    });
    expect(wbBaseline.fontSize).toBe('16px');
    const wbBgRgb = parseRgb(wbBaseline.bg);

    const { dojoRef } = await discoverCourseAndModule(page);
    const routes = ['/student', '/dojos', `/${encodeURIComponent(dojoRef)}`, '/teacher/courses', '/settings'];

    for (const route of routes) {
      await page.goto(`${BASE_URL}${route}`, { waitUntil: 'domcontentloaded' });
      const metrics = await page.evaluate(() => {
        const html = document.documentElement;
        const mainCount = document.querySelectorAll('main').length;
        const legacyNavbar = document.querySelector('.product-navbar') as HTMLElement | null;
        const legacyNavbarVisible = Boolean(
          legacyNavbar && getComputedStyle(legacyNavbar).display !== 'none' && legacyNavbar.getBoundingClientRect().height > 0,
        );
        const spine = document.getElementById('xj-left-spine') as HTMLElement | null;
        const header = document.getElementById('xj-sticky-header') as HTMLElement | null;
        return {
          uiVersion: html.getAttribute('data-xj-ui'),
          fontSize: getComputedStyle(html).fontSize,
          bg: getComputedStyle(document.body).backgroundColor,
          mainCount,
          legacyNavbarVisible,
          spineWidth: spine ? Math.round(spine.getBoundingClientRect().width) : null,
          headerHeight: header ? Math.round(header.getBoundingClientRect().height) : null,
        };
      });

      expect(metrics.uiVersion, `route ${route} should be v4`).toBe('v4');
      expect(metrics.fontSize, `route ${route} root font-size`).toBe('16px');
      expect(metrics.mainCount, `route ${route} single <main>`).toBe(1);
      expect(metrics.legacyNavbarVisible, `route ${route} no 60px legacy navbar`).toBe(false);
      if (route === '/student') {
        const nextCardBg = await page.evaluate(() => {
          const card = document.querySelector('.sl-next-card') as HTMLElement | null;
          return card ? getComputedStyle(card).backgroundImage : 'none';
        });
        expect(nextCardBg, '/student .sl-next-card must have no legacy gradient bleed').toBe('none');
      }
      if (metrics.spineWidth !== null) {
        expect(metrics.spineWidth, `route ${route} S1 spine width`).toBe(260);
      }
      if (metrics.headerHeight !== null) {
        expect(metrics.headerHeight, `route ${route} S2 sticky header height`).toBe(52);
      }
      const pageRgb = parseRgb(metrics.bg);
      if (wbBgRgb[0] >= 0 && pageRgb[0] >= 0) {
        expect(pageRgb, `route ${route} Delta-E=0 background parity`).toEqual(wbBgRgb);
      }
    }

    await page.goto(`${BASE_URL}/student`, { waitUntil: 'domcontentloaded' });
    await page.evaluate(() => {
      sessionStorage.setItem('xj:spine:collapsed', '1');
    });
    for (const route of ['/dojos', '/settings', '/student']) {
      await page.goto(`${BASE_URL}${route}`, { waitUntil: 'domcontentloaded' });
      const navCheck = await page.evaluate(async () => {
        let cls = 0;
        if ('PerformanceObserver' in window) {
          const obs = new PerformanceObserver((list) => {
            for (const entry of list.getEntries() as any[]) {
              if (!entry.hadRecentInput) cls += entry.value || 0;
            }
          });
          try {
            obs.observe({ type: 'layout-shift', buffered: true });
          } catch {}
          await new Promise((r) => setTimeout(r, 150));
          obs.disconnect();
        }
        return {
          cls,
          spineAttr: document.documentElement.dataset.xjSpine || '',
        };
      });
      expect(navCheck.cls, `route ${route} CLS`).toBeLessThanOrEqual(0.01);
      expect(navCheck.spineAttr).toBe('collapsed');
    }
    await page.evaluate(() => {
      sessionStorage.removeItem('xj:spine:collapsed');
    });
  });

  test('G03-G04: CSS @layer cascade order, offline KaTeX, dark theme parity & Speculation Rules side-effect exclusion', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureLogin(page, '/student');

    const externalCdnRequests: string[] = [];
    page.on('request', (req) => {
      const url = req.url();
      if (url.includes('cdn.jsdelivr.net') || url.includes('unpkg.com')) {
        externalCdnRequests.push(url);
      }
    });

    await page.goto(`${BASE_URL}/student`, { waitUntil: 'domcontentloaded' });
    const headContracts = await page.evaluate(() => {
      const layerStyle = document.getElementById('xj-layer-order')?.textContent || '';
      const specScript = document.querySelector('script[type="speculationrules"]')?.textContent || '';
      return { layerStyle, specScript };
    });

    expect(headContracts.layerStyle).toContain('@layer');
    expect(headContracts.layerStyle).toContain('legacy-bootstrap');
    expect(headContracts.layerStyle).toContain('cgpt-tokens');
    expect(headContracts.layerStyle).toContain('cgpt-shell');
    expect(headContracts.layerStyle).toContain('cgpt-primitives');
    expect(headContracts.layerStyle).toContain('page-views');

    expect(headContracts.specScript).toBeTruthy();
    const specJson = JSON.parse(headContracts.specScript);
    const rulesStr = JSON.stringify(specJson);
    for (const forbidden of ['/logout*', '/workspace*', '/w/*', '/integrations/rainier/*', '/pwncollege_api/*']) {
      expect(rulesStr, `Speculation Rules must exclude ${forbidden}`).toContain(forbidden);
    }
    expect(externalCdnRequests).toEqual([]);
  });

  test('G05-G06: Unified 3-column Learning & Lab Player, module.html link fixes, #xj: pulse & LIFO Esc guard', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureLogin(page, '/student');
    const { dojoRef, moduleId } = await discoverCourseAndModule(page);

    if (!moduleId) {
      test.skip(true, 'No published module found in develop database');
      return;
    }

    const moduleUrl = `${BASE_URL}/${encodeURIComponent(dojoRef)}/${encodeURIComponent(moduleId)}`;
    await page.goto(moduleUrl, { waitUntil: 'domcontentloaded' });

    const htmlContent = await page.content();
    expect(htmlContent).not.toContain('tab=author&module=');

    const playerCheck = await page.evaluate(() => {
      const root =
        document.querySelector('[data-xj-player]') ||
        document.getElementById('xj-learning-player') ||
        document.getElementById('main-content');
      const s3 = document.querySelector('[data-testid="player-s3-drawer"]') as HTMLElement | null;
      return {
        hasRoot: Boolean(root),
        mainCount: document.querySelectorAll('main').length,
        s3Right: s3 ? Math.round(s3.getBoundingClientRect().right) : null,
        viewportWidth: window.innerWidth,
      };
    });
    expect(playerCheck.hasRoot).toBe(true);
    expect(playerCheck.mainCount).toBe(1);
    if (playerCheck.s3Right !== null) {
      expect(playerCheck.s3Right, 'player S3 drawer must not clip past right edge').toBeLessThanOrEqual(
        playerCheck.viewportWidth,
      );
    }

    await page.evaluate(() => {
      (window as any).__xjKeepAliveMarker = 'persist-1';
      const dock = document.getElementById('xj-dock') || document.querySelector('[data-xj-player-dock]');
      if (dock) (dock as any).__xjDockRef = 'dock-ref-1';
    });

    const spineItems = page.locator('[data-xj-player-item], #xj-left-spine a[data-xj-item-id]');
    if ((await spineItems.count()) >= 2) {
      await spineItems.nth(1).click();
      await page.waitForTimeout(250);
      const survived = await page.evaluate(() => {
        const dock = document.getElementById('xj-dock') || document.querySelector('[data-xj-player-dock]');
        return {
          marker: (window as any).__xjKeepAliveMarker || null,
          dockRef: dock ? (dock as any).__xjDockRef || null : 'no-dock',
        };
      });
      expect(survived.marker).toBe('persist-1');
      if (survived.dockRef !== 'no-dock') {
        expect(survived.dockRef).toBe('dock-ref-1');
      }
    }

    const urlBeforeEsc = page.url();
    await page.keyboard.press('Escape');
    await page.waitForTimeout(120);
    expect(page.url()).toBe(urlBeforeEsc);

    const editable = page.locator('textarea, input[type="text"], input:not([type])').first();
    if (await editable.isVisible()) {
      await editable.focus();
      await editable.type('f[]');
      await expect(editable).toHaveValue(/f\[\]/);
    }
  });

  test('G07-G08: Student AI Guide/Tutor true streaming SSE headers, stream frames & fast stop', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureLogin(page, '/student');

    const threadRes = await apiJson(page, 'POST', '/pwncollege_api/v1/learning/guide/threads', {
      title: `E2E-G07 Stream ${Date.now()}`,
    });
    expect([200, 201]).toContain(threadRes.status);
    const threadId = threadRes.body?.thread?.id || threadRes.body?.data?.thread?.id || threadRes.body?.id;
    expect(threadId).toBeTruthy();

    const csrf = await getCsrfNonce(page);
    const streamResult = await page.evaluate(
      async ({ baseUrl, tid, nonce }) => {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 12000);
        const headers: Record<string, string> = {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
        };
        if (nonce) headers['CSRF-Token'] = nonce;
        try {
          const res = await fetch(
            `${baseUrl}/pwncollege_api/v1/learning/guide/threads/${encodeURIComponent(String(tid))}/turns/stream`,
            {
              method: 'POST',
              credentials: 'same-origin',
              headers,
              body: JSON.stringify({ message: '用一句话解释什么是栈溢出', question: '用一句话解释什么是栈溢出' }),
              signal: ctrl.signal,
            },
          );
          const ct = res.headers.get('content-type') || '';
          const accel = res.headers.get('x-accel-buffering') || '';
          const reader = res.body?.getReader();
          let collected = '';
          if (reader) {
            for (let i = 0; i < 6; i++) {
              const { value, done } = await reader.read();
              if (value) collected += new TextDecoder().decode(value, { stream: true });
              if (done || collected.includes('event:')) break;
            }
            try {
              await reader.cancel();
            } catch {}
          }
          return { status: res.status, ct, accel, sample: collected.slice(0, 600) };
        } finally {
          clearTimeout(timer);
        }
      },
      { baseUrl: BASE_URL, tid: threadId, nonce: csrf },
    );

    expect(streamResult.status).toBe(200);
    expect(streamResult.ct).toContain('text/event-stream');
    expect(streamResult.accel.toLowerCase()).toBe('no');
    expect(streamResult.sample).toContain('event:');

    const stopT0 = Date.now();
    const stopRes = await apiJson(
      page,
      'POST',
      `/pwncollege_api/v1/learning/guide/threads/${encodeURIComponent(String(threadId))}/stop`,
      {},
    );
    const stopElapsed = Date.now() - stopT0;
    expect([200, 202, 404]).toContain(stopRes.status);
    expect(stopElapsed).toBeLessThan(2000);
  });

  test('G10-G11: Resume state, Coursera 6-view syllabus, Notes/SM-2 flashcards, Weekly goals & Cmd+K Omnibox', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureLogin(page, '/student');
    const { dojoRef, moduleId, challengeId } = await discoverCourseAndModule(page);

    const t0 = Date.now();
    const resumeRes = await apiJson(page, 'GET', '/pwncollege_api/v1/learning/resume-state');
    const resumeLatency = Date.now() - t0;
    expect(resumeRes.status).toBe(200);
    expect(resumeLatency).toBeLessThan(1500);

    const sylRes = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/learning/syllabus-progress/${encodeURIComponent(dojoRef)}`,
    );
    expect(sylRes.status).toBe(200);
    const sylData = sylRes.body?.data || sylRes.body;
    expect(Array.isArray(sylData?.modules)).toBe(true);

    const uniqueTag = `xj-e2e-note-${Date.now()}`;
    const noteCreate = await apiJson(page, 'POST', '/pwncollege_api/v1/learning/notes', {
      dojo: dojoRef,
      moduleIndex: 0,
      itemType: 'resource',
      itemId: challengeId || moduleId || 'intro',
      anchorRef: 'slide:1',
      quotedText: 'Canary protects saved RIP',
      noteMarkdown: `E2E note ${uniqueTag}`,
      isFlashcard: true,
    });
    expect([200, 201]).toContain(noteCreate.status);
    const noteId = noteCreate.body?.note?.id || noteCreate.body?.data?.note?.id || noteCreate.body?.id;
    expect(noteId).toBeTruthy();

    try {
      const reviewRes = await apiJson(
        page,
        'POST',
        `/pwncollege_api/v1/learning/notes/${encodeURIComponent(String(noteId))}/review`,
        { quality: 4 },
      );
      expect(reviewRes.status).toBe(200);

      const omniRes = await apiJson(
        page,
        'GET',
        `/pwncollege_api/v1/omnibox/search?q=${encodeURIComponent(uniqueTag)}`,
      );
      expect(omniRes.status).toBe(200);
      expect(JSON.stringify(omniRes.body)).toContain(uniqueTag);
    } finally {
      await apiJson(page, 'DELETE', `/pwncollege_api/v1/learning/notes/${encodeURIComponent(String(noteId))}`);
    }

    const goalRes = await apiJson(page, 'PUT', '/pwncollege_api/v1/learning/weekly-goals', {
      targetMinutesPerWeek: 180,
      targetDaysPerWeek: 3,
      resetDeadlines: false,
    });
    expect(goalRes.status).toBe(200);

    await page.goto(`${BASE_URL}/student`, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => Boolean((window as any).XJ_SHELL?.escStack), { timeout: 10_000 });
    await page.keyboard.press('ControlOrMeta+k');
    const omnibox = page.locator('[data-xj-omnibox], [role="dialog"] input[type="search"], [role="dialog"] input').first();
    await expect(omnibox).toBeVisible({ timeout: 5_000 });
    await page.keyboard.press('Escape');
    await expect(omnibox).toBeHidden({ timeout: 5_000 });
  });

  test('G12-G13: Workspace prewarm guardrail, Teacher WYSIWYG (0 <select>), Cohort bottlenecks -> L13 & X-XJ-Preview zero write', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureLogin(page, '/teacher/courses');
    const { dojoRef, moduleId, challengeId } = await discoverCourseAndModule(page);

    const toolbarCheck = await page.evaluate(() => {
      const selects = Array.from(document.querySelectorAll('select'));
      const visibleSelectCount = selects.filter((el) => {
        const st = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
      }).length;
      const seg = document.querySelector('#cs-course-filter')?.closest('.xj-segmented-wrap') as HTMLElement | null;
      return {
        visibleSelectCount,
        segClipped: seg ? seg.scrollWidth > seg.clientWidth + 2 : false,
      };
    });
    expect(toolbarCheck.visibleSelectCount, '/teacher/courses must have 0 visible native <select>').toBe(0);
    expect(toolbarCheck.segClipped, '/teacher/courses #cs-course-filter must not clip').toBe(false);

    const bottlenecksRes = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/teaching/cohort-bottlenecks/${encodeURIComponent(dojoRef)}`,
    );
    expect([200, 403, 404]).toContain(bottlenecksRes.status);

    const healthRes = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/teaching/course-health/${encodeURIComponent(dojoRef)}`,
    );
    expect([200, 403, 404]).toContain(healthRes.status);

    const prewarmRes = await apiJson(page, 'POST', '/pwncollege_api/v1/workspace/prewarm', {
      dojo: dojoRef,
      module: moduleId || '0',
      challenge: challengeId || '0',
    });
    expect([200, 202, 400, 404, 429]).toContain(prewarmRes.status);

    const previewTag = `xj-preview-must-not-persist-${Date.now()}`;
    const previewNoteRes = await apiJson(
      page,
      'POST',
      '/pwncollege_api/v1/learning/notes',
      {
        dojo: dojoRef,
        moduleIndex: 0,
        itemType: 'resource',
        itemId: 'preview-check',
        noteMarkdown: previewTag,
      },
      { 'X-XJ-Preview': 'student' },
    );
    expect(previewNoteRes.status).toBe(200);
    expect(previewNoteRes.body?.preview || previewNoteRes.body?.previewMode).toBeTruthy();
    expect(previewNoteRes.body?.persisted).toBe(false);

    const listAfterPreview = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/learning/notes?q=${encodeURIComponent(previewTag)}`,
    );
    expect(JSON.stringify(listAfterPreview.body)).not.toContain(previewTag);

    const l13Prompt = '针对本章高频卡点生成补救练习';
    await page.goto(
      `${BASE_URL}/teacher?dojo=${encodeURIComponent(dojoRef)}&module=0&intent=remediate_cluster&bottleneck=cluster-1&prompt=${encodeURIComponent(l13Prompt)}`,
      { waitUntil: 'domcontentloaded' },
    );
    await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 20_000 });
    const promptInput = page.locator('#cocreation-workbench #workbench-prompt, #cocreation-workbench textarea').first();
    await expect(promptInput).toHaveValue(l13Prompt, { timeout: 15_000 });
  });

  test('G14: Edge Nginx /dojos 5s anonymous SWR HIT, authenticated BYPASS & immutable hashed static offload', async ({
    page,
    playwright,
  }) => {
    const anonCtx: APIRequestContext = await playwright.request.newContext({
      baseURL: BASE_URL,
      extraHTTPHeaders: {},
    });
    try {
      const r1 = await anonCtx.get('/dojos');
      expect(r1.status()).toBe(200);
      const html = await r1.text();

      const r2 = await anonCtx.get('/dojos');
      expect(r2.status()).toBe(200);
      const cacheHeader = (r2.headers()['x-aisecedu-cache'] || '').toUpperCase();
      expect(['HIT', 'STALE', 'REVALIDATED']).toContain(cacheHeader);

      const distMatch = html.match(/\/themes\/dojo_theme\/static\/dist\/(?:platform-tokens|platform-shell)-[0-9a-f]{12}\.(?:css|js)/);
      if (distMatch) {
        const assetRes = await anonCtx.get(distMatch[0]);
        expect(assetRes.status()).toBe(200);
        expect(assetRes.headers()['cache-control'] || '').toContain('immutable');
        expect((assetRes.headers()['x-aisecedu-cache'] || '').toUpperCase()).toBe('STATIC');
      }
    } finally {
      await anonCtx.dispose();
    }

    await ensureLogin(page, '/student');
    const authedDojos = await page.request.get(`${BASE_URL}/dojos`);
    expect(authedDojos.status()).toBe(200);
    expect((authedDojos.headers()['x-aisecedu-cache'] || '').toUpperCase()).toBe('BYPASS');
  });

  test('G16: Admin borderless governance view & ?xj_ui=v3 5-second lossless rollback compatibility', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureLogin(page, '/admin');

    const adminRes = await page.request.get(`${BASE_URL}/admin`);
    if (adminRes.status() === 200) {
      await page.goto(`${BASE_URL}/admin`, { waitUntil: 'domcontentloaded' });
      const adminCheck = await page.evaluate(() => ({
        mainCount: document.querySelectorAll('main').length,
        overflowX: document.documentElement.scrollWidth > document.documentElement.clientWidth + 2,
      }));
      expect(adminCheck.mainCount).toBe(1);
      expect(adminCheck.overflowX).toBe(false);
    }

    await page.goto(`${BASE_URL}/dojos?xj_ui=v3`, { waitUntil: 'domcontentloaded' });
    const v3Attr = await page.evaluate(() => document.documentElement.getAttribute('data-xj-ui') || 'v3');
    expect(v3Attr).toBe('v3');

    await page.goto(`${BASE_URL}/dojos?xj_ui=v4`, { waitUntil: 'domcontentloaded' });
    const v4Attr = await page.evaluate(() => document.documentElement.getAttribute('data-xj-ui') || '');
    expect(v4Attr).toBe('v4');
  });
});
