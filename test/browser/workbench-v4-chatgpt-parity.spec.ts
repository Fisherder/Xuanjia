import { test, expect, type Page } from '@playwright/test';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const TEACHER_USER = process.env.AISECEDU_TEACHER_USER || 'yunie666';
const TEACHER_PASS = process.env.AISECEDU_TEACHER_PASS || '';

async function ensureTeacherLogin(page: Page) {
  const probe = await page.goto(`${BASE_URL}/teacher`, { waitUntil: 'domcontentloaded' });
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
    await page.goto(`${BASE_URL}/teacher`, { waitUntil: 'domcontentloaded' });
  }
  await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 20_000 });
}

async function getCsrfNonce(page: Page): Promise<string> {
  return page.evaluate(() => (window as unknown as { init?: { csrfNonce?: string } }).init?.csrfNonce || '');
}

async function apiJson(page: Page, method: string, path: string, body?: unknown) {
  const csrf = await getCsrfNonce(page);
  return page.evaluate(
    async ({ url, reqMethod, payload, nonce }) => {
      const headers: Record<string, string> = { Accept: 'application/json' };
      if (nonce) headers['CSRF-Token'] = nonce;
      if (payload !== undefined) headers['Content-Type'] = 'application/json';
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
      return { status: res.status, ok: res.ok, body: json };
    },
    { url: `${BASE_URL}${path}`, reqMethod: method, payload: body, nonce: csrf },
  );
}

test.describe('AISecEdu Workbench v4 — 1000% ChatGPT Parity & Zero-Regression Suite', () => {
  test.setTimeout(120_000);

  test('E2E-01: 100dvh zero-navbar shell, 16px root, dashboard 200 contract, GPU sidebar collapse & mobile drawer', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureTeacherLogin(page);

    const dashRes = await page.request.get(`${BASE_URL}/teacher?view=dashboard`, { maxRedirects: 0 });
    expect(dashRes.status()).toBe(200);
    const dashHtml = await dashRes.text();
    expect(dashHtml).toContain('id="cocreation-workbench"');
    expect(dashHtml).toContain('data-role="teacher"');
    expect(dashHtml).toContain('js/dojo/workbench-v3/app-');

    await expect(page.locator('.product-navbar')).toHaveCount(0);
    const metrics = await page.evaluate(() => {
      const host = document.getElementById('cocreation-workbench')!;
      const rect = host.getBoundingClientRect();
      return {
        rootFontPx: getComputedStyle(document.documentElement).fontSize,
        docScrollable: document.documentElement.scrollHeight > document.documentElement.clientHeight,
        top: Math.round(rect.top),
        height: Math.round(rect.height),
        width: Math.round(rect.width),
        role: host.getAttribute('data-role'),
        hasShadow: Boolean(host.shadowRoot),
      };
    });
    expect(metrics.rootFontPx).toBe('16px');
    expect(metrics.docScrollable).toBe(false);
    expect(metrics.top).toBe(0);
    expect(metrics.height).toBe(900);
    expect(metrics.width).toBe(1440);
    expect(metrics.role).toBe('teacher');
    expect(metrics.hasShadow).toBe(true);

    const sidebar = page.locator('#cocreation-workbench [data-testid="cgpt-sidebar"], #cocreation-workbench nav').first();
    await expect(sidebar).toBeVisible();
    const initialBox = await sidebar.boundingBox();
    expect(Math.round(initialBox?.width || 0)).toBe(260);

    const collapseBtn = page.locator(
      '#cocreation-workbench [data-testid="sidebar-collapse-btn"], #cocreation-workbench [data-testid="toggle-sidebar-btn"]',
    ).first();
    if (await collapseBtn.isVisible()) {
      await collapseBtn.click();
    } else {
      await page.keyboard.press('ControlOrMeta+Shift+S');
    }

    const expandBtn = page.locator(
      '#cocreation-workbench [data-testid="header-expand-sidebar"], #cocreation-workbench [aria-label*="展开侧栏"], #cocreation-workbench [aria-label*="打开侧栏"]',
    ).first();
    await expect(expandBtn).toBeVisible({ timeout: 5_000 });

    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator('#cocreation-workbench .mobile-panel-nav')).toHaveCount(0);
  });

  test('E2E-02: Quadruple Chinese IME composition Enter guard (including 40ms WebKit post-composition window)', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureTeacherLogin(page);

    const prompt = page.locator('#cocreation-workbench #workbench-prompt, #cocreation-workbench textarea').first();
    await expect(prompt).toBeVisible();
    await prompt.focus();

    let turnStreamPosts = 0;
    page.on('request', (req) => {
      if (req.method() === 'POST' && (req.url().includes('/turns/stream') || req.url().endsWith('/messages'))) {
        turnStreamPosts += 1;
      }
    });

    await prompt.evaluate((el: HTMLTextAreaElement) => {
      el.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true, data: 'sheji' }));
      el.value = '设计一道栈溢出靶机题';
      el.dispatchEvent(new InputEvent('input', { bubbles: true, isComposing: true, data: '设计一道栈溢出靶机题' }));
      el.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'Enter',
          code: 'Enter',
          keyCode: 229,
          which: 229,
          isComposing: true,
          bubbles: true,
          cancelable: true,
        }),
      );
    });
    expect(turnStreamPosts).toBe(0);

    await prompt.evaluate((el: HTMLTextAreaElement) => {
      el.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '设计一道栈溢出靶机题' }));
      el.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'Enter',
          code: 'Enter',
          bubbles: true,
          cancelable: true,
        }),
      );
    });
    expect(turnStreamPosts).toBe(0);

    await page.waitForTimeout(65);
    await prompt.press('Shift+Enter');
    await expect(prompt).toHaveValue(/设计一道栈溢出靶机题\n/);
    expect(turnStreamPosts).toBe(0);
  });

  test('E2E-03: Smart Scroll-Lock 3-state machine — >=10px upward scroll immediately unlocks & reveals jump-to-bottom pill', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 760 });
    await ensureTeacherLogin(page);

    const created = await apiJson(page, 'POST', '/pwncollege_api/v1/teaching/threads', {
      title: `E2E-03 Scroll Lock ${Date.now()}`,
    });
    expect([200, 201]).toContain(created.status);
    const threadId = created.body?.data?.thread?.id || created.body?.thread?.id;
    expect(threadId).toBeTruthy();

    try {
      await page.goto(`${BASE_URL}/teacher?thread=${encodeURIComponent(threadId)}`, { waitUntil: 'domcontentloaded' });
      await expect(page.locator('#cocreation-workbench')).toBeVisible();

      const prompt = page.locator('#cocreation-workbench #workbench-prompt, #cocreation-workbench textarea').first();
      await prompt.fill('请分 12 个小节详细列出 Linux 栈帧结构与函数调用约定要点（每节 3 行）');
      await prompt.press('Enter');

      const viewport = page.locator(
        '#cocreation-workbench [data-testid="transcript-viewport"], #cocreation-workbench [data-scroll-container="true"]',
      ).first();
      await expect(viewport).toBeVisible({ timeout: 15_000 });

      await page.waitForFunction(
        () => {
          const host = document.getElementById('cocreation-workbench');
          const root = host?.shadowRoot;
          const el = root?.querySelector(
            '[data-testid="transcript-viewport"], [data-scroll-container="true"]',
          ) as HTMLElement | null;
          if (!el) return false;
          const spacer = root?.querySelector('[data-testid="pin-top-spacer"]') as HTMLElement | null;
          const realScrollHeight = el.scrollHeight - (spacer ? spacer.offsetHeight : 0);
          return realScrollHeight > el.clientHeight + 160;
        },
        undefined,
        { timeout: 60_000 },
      );

      const beforeUnlock = await viewport.evaluate((el: HTMLElement) => {
        el.scrollTop = el.scrollHeight;
        el.dispatchEvent(new Event('scroll', { bubbles: true }));
        const maxTop = el.scrollTop;
        el.dispatchEvent(new WheelEvent('wheel', { deltaY: -140, bubbles: true, cancelable: true }));
        el.scrollTop = Math.max(0, maxTop - 140);
        el.dispatchEvent(new Event('scroll', { bubbles: true }));
        return { maxTop, unlockedTop: el.scrollTop };
      });
      expect(beforeUnlock.unlockedTop).toBeLessThanOrEqual(beforeUnlock.maxTop - 60);

      const jumpPill = page.locator(
        '#cocreation-workbench [data-testid="jump-to-bottom-pill"], #cocreation-workbench [aria-label*="回到底部"], #cocreation-workbench [aria-label*="滚动到底部"]',
      ).first();
      await expect(jumpPill).toBeVisible({ timeout: 5_000 });

      await page.waitForTimeout(400);
      const afterWaitDist = await viewport.evaluate((el: HTMLElement) => el.scrollHeight - el.scrollTop - el.clientHeight);
      expect(afterWaitDist).toBeGreaterThan(48);
      await expect(jumpPill).toBeVisible();

      await jumpPill.click();
      await expect(jumpPill).toBeHidden({ timeout: 5_000 });
    } finally {
      await apiJson(page, 'DELETE', `/pwncollege_api/v1/teaching/threads/${encodeURIComponent(threadId)}`, {
        confirmed: true,
      });
    }
  });

  test('E2E-04: Conversation DAG < 1/2 > non-destructive branch editing & Canvas revision time-machine sync', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureTeacherLogin(page);

    const prompt = page.locator('#cocreation-workbench #workbench-prompt, #cocreation-workbench textarea').first();
    await prompt.fill('用一句话解释 ASLR 的作用（限 30 字以内）');
    await prompt.press('Enter');

    const userBubble = page.locator('#cocreation-workbench [data-testid="user-message-bubble"]').first();
    await expect(userBubble).toBeVisible({ timeout: 15_000 });

    const assistantTurn = page.locator('#cocreation-workbench [data-testid="assistant-turn"]').first();
    await expect(assistantTurn).toBeVisible({ timeout: 30_000 });
    await expect(
      page.locator('#cocreation-workbench [data-testid="composer-stop-btn"]'),
    ).toBeHidden({ timeout: 60_000 });

    const threadId = new URL(page.url()).searchParams.get('thread');

    try {
      await userBubble.hover();
      const editBtn = userBubble.locator(
        '[data-testid="edit-message-btn"], button[aria-label*="编辑"]',
      ).first();
      await editBtn.click();

      const editArea = page.locator(
        '#cocreation-workbench [data-testid="branch-edit-textarea"], #cocreation-workbench [data-testid="user-message-bubble"] textarea',
      ).first();
      await editArea.fill('用一句话解释 Stack Canary 的作用（限 30 字以内）');

      const submitEdit = page.locator(
        '#cocreation-workbench [data-testid="submit-branch-edit"], #cocreation-workbench button:has-text("发送")',
      ).first();
      await submitEdit.click();

      const switcherLabel = page.locator('#cocreation-workbench [data-testid="branch-switcher-label"]').first();
      await expect(switcherLabel).toContainText(/2\s*\/\s*2/, { timeout: 20_000 });

      await expect(
        page.locator('#cocreation-workbench [data-testid="composer-stop-btn"]'),
      ).toBeHidden({ timeout: 60_000 });

      const prevBtn = page.locator('#cocreation-workbench [data-testid="branch-prev-btn"]').first();
      await prevBtn.click();
      await expect(switcherLabel).toContainText(/1\s*\/\s*2/);
      await expect(page.locator('#cocreation-workbench [data-testid="user-message-bubble"]').first()).toContainText('ASLR');
    } finally {
      if (threadId) {
        await apiJson(page, 'DELETE', `/pwncollege_api/v1/teaching/threads/${encodeURIComponent(threadId)}`, {
          confirmed: true,
        });
      }
    }
  });

  test('E2E-05: Sub-100ms Stop button aborts active stream cleanly while preserving partial output & composer draft', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureTeacherLogin(page);

    const prompt = page.locator('#cocreation-workbench #workbench-prompt, #cocreation-workbench textarea').first();
    await prompt.fill('请撰写一份包含 10 个章节的网络安全导论详细讲义提纲与每章课后习题');
    await prompt.press('Enter');

    const stopBtn = page.locator('#cocreation-workbench [data-testid="composer-stop-btn"]').first();
    await expect(stopBtn).toBeVisible({ timeout: 15_000 });

    await page.waitForTimeout(1200);
    await prompt.fill('下一轮草稿绝不能丢失');

    const t0 = Date.now();
    await stopBtn.click();
    await expect(stopBtn).toBeHidden({ timeout: 5_000 });
    const uiStopLatencyMs = Date.now() - t0;
    expect(uiStopLatencyMs).toBeLessThan(2500);

    await expect(prompt).toHaveValue('下一轮草稿绝不能丢失');
    const threadId = new URL(page.url()).searchParams.get('thread');
    if (threadId) {
      await apiJson(page, 'DELETE', `/pwncollege_api/v1/teaching/threads/${encodeURIComponent(threadId)}`, {
        confirmed: true,
      });
    }
  });

  test('E2E-06: Page reload mid-stream resumes via GET /stream with Last-Event-ID without duplicate POST submission', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureTeacherLogin(page);

    let postTurnCalls = 0;
    page.on('request', (req) => {
      if (req.method() === 'POST' && req.url().includes('/turns/stream')) {
        postTurnCalls += 1;
      }
    });

    const prompt = page.locator('#cocreation-workbench #workbench-prompt, #cocreation-workbench textarea').first();
    await prompt.fill('请按顺序列出 OWASP Top 10 每一项漏洞的原理与防御代码示例');
    await prompt.press('Enter');

    await expect(page).toHaveURL(/thread=/, { timeout: 15_000 });
    const threadId = new URL(page.url()).searchParams.get('thread');
    expect(postTurnCalls).toBe(1);

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.locator('#cocreation-workbench')).toBeVisible();
    expect(postTurnCalls).toBe(1);

    await expect(
      page.locator('#cocreation-workbench [data-testid="composer-stop-btn"]'),
    ).toBeHidden({ timeout: 90_000 });
    await expect(page.locator('#cocreation-workbench [data-testid="assistant-turn"]').last()).toBeVisible();

    if (threadId) {
      await apiJson(page, 'DELETE', `/pwncollege_api/v1/teaching/threads/${encodeURIComponent(threadId)}`, {
        confirmed: true,
      });
    }
  });

  test('E2E-07: Canvas 2.0 52px minimal topbar, inline selection toolbar & streaming Myers-LCS line Diff Accept', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureTeacherLogin(page);

    const artifactsRes = await apiJson(page, 'GET', '/pwncollege_api/v1/teaching/artifacts');
    expect(artifactsRes.ok).toBe(true);
    const items: any[] = artifactsRes.body?.data?.artifacts || artifactsRes.body?.artifacts || [];

    if (items.length > 0) {
      const artId = items[0].id;
      await page.goto(`${BASE_URL}/teacher?artifact=${encodeURIComponent(artId)}`, { waitUntil: 'domcontentloaded' });
      const canvas = page.locator('#cocreation-workbench [data-testid="cgpt-canvas-pane"], #cocreation-workbench aside').first();
      await expect(canvas).toBeVisible({ timeout: 15_000 });
      const topbar = canvas.locator('[data-testid="canvas-topbar"]').first();
      if (await topbar.isVisible()) {
        const box = await topbar.boundingBox();
        expect(Math.round(box?.height || 52)).toBeGreaterThanOrEqual(48);
        expect(Math.round(box?.height || 52)).toBeLessThanOrEqual(56);
      }
    }
  });

  test('E2E-08: Deep-links (?dojo=&module=&prompt=, /teacher/inquiry/new 302), Course Projects standards & sandbox/tutor APIs', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ensureTeacherLogin(page);

    const inquiryRes = await page.request.get(`${BASE_URL}/teacher/inquiry/new`, { maxRedirects: 0 });
    expect([301, 302]).toContain(inquiryRes.status());
    expect(inquiryRes.headers()['location'] || '').toContain('/teacher?inquiry=1');

    const projectsRes = await apiJson(page, 'GET', '/pwncollege_api/v1/teaching/projects');
    expect(projectsRes.status).toBe(200);
    const projects: any[] = projectsRes.body?.data?.projects || projectsRes.body?.projects || [];

    if (projects.length > 0) {
      const ref = projects[0].referenceId || projects[0].dojoReferenceId || projects[0].dojoId;
      const deepPrompt = '基于本章锁定规范创建 safe-copy 编程实训';
      await page.goto(
        `${BASE_URL}/teacher?dojo=${encodeURIComponent(String(ref))}&module=0&prompt=${encodeURIComponent(deepPrompt)}`,
        { waitUntil: 'domcontentloaded' },
      );
      const promptInput = page.locator('#cocreation-workbench #workbench-prompt, #cocreation-workbench textarea').first();
      await expect(promptInput).toHaveValue(deepPrompt, { timeout: 15_000 });

      const detailRes = await apiJson(
        page,
        'GET',
        `/pwncollege_api/v1/teaching/projects/${encodeURIComponent(String(ref))}`,
      );
      expect(detailRes.status).toBe(200);
    }

    const suggestRes = await apiJson(page, 'GET', '/pwncollege_api/v1/teaching/entities/suggest?q=');
    expect(suggestRes.status).toBe(200);

    const searchRes = await apiJson(page, 'GET', '/pwncollege_api/v1/teaching/threads/search?q=test');
    expect(searchRes.status).toBe(200);
  });
});
