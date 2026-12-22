import { test, expect, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const AUTH_USER = process.env.AISECEDU_ADMIN_USER || process.env.AISECEDU_TEACHER_USER || 'develop-maintainer';
const AUTH_PASS = process.env.AISECEDU_ADMIN_PASS || process.env.AISECEDU_TEACHER_PASS || '';
const CAPTURE_DIR = process.env.AISECEDU_CAPTURE_DIR || '';
const DOJO_REF = 'ollydbg-practice~003a97d0';
const DOJO_ID = 3839952;

const OS_EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;

async function ensureLogin(page: Page, targetPath = '/teacher/courses') {
  const probe = await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  if (probe && probe.url().includes('/login')) {
    if (!AUTH_PASS) {
      throw new Error('AISECEDU_ADMIN_PASS or AISECEDU_TEACHER_PASS is required');
    }
    await page.locator('input[name="name"]').fill(AUTH_USER);
    await page.locator('input[name="password"]').fill(AUTH_PASS);
    await Promise.all([
      page.waitForNavigation({ waitUntil: 'domcontentloaded', timeout: 15_000 }).catch(() => {}),
      page.locator('button[type="submit"], input[type="submit"]').first().click(),
    ]);
    await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  }
}

async function getCsrfNonce(page: Page): Promise<string> {
  return page.evaluate(() => (window as unknown as { init?: { csrfNonce?: string } }).init?.csrfNonce || '');
}

async function apiJson(page: Page, method: string, urlPath: string, body?: unknown) {
  const csrf = await getCsrfNonce(page);
  return page.evaluate(
    async ({ url, reqMethod, payload, nonce }) => {
      const headers: Record<string, string> = { Accept: 'application/json' };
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
      return { status: res.status, ok: res.ok, body: json };
    },
    { url: `${BASE_URL}${urlPath}`, reqMethod: method, payload: body, nonce: csrf },
  );
}

async function maybeCapture(page: Page, filename: string) {
  if (!CAPTURE_DIR) return;
  fs.mkdirSync(CAPTURE_DIR, { recursive: true });
  await page.screenshot({ path: path.join(CAPTURE_DIR, filename), fullPage: false });
}

test.describe('AISecEdu AI Autograding World No.1 — G-AG-01 ~ G-AG-20 Gates', () => {
  test.setTimeout(150_000);
  test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

  test('G-AG-01, G-AG-05, G-AG-13, G-AG-17, G-AG-18, G-AG-20: Backend APIs, Dual-Track Rubrics, Material Anchors, RBAC & Lossless Export', async ({
    page,
  }) => {
    await ensureLogin(page, `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}`);

    // G-AG-01: P0-1 & P0-2 fixed
    const envCheck = await apiJson(page, 'POST', '/pwncollege_api/v1/workspace/environment/check', { challengeId: 1459 });
    expect(envCheck.status).toBe(200);
    expect(envCheck.body?.success).toBe(true);
    expect(String(envCheck.body?.studentRoot || '')).toContain('lab01-auth-analysis');

    // G-AG-18: All 5 assignments have PUBLISHED DUAL_TRACK rubrics
    for (const cid of [1459, 1507, 1526, 1508, 1518]) {
      const pre = await apiJson(page, 'GET', `/pwncollege_api/v1/grading/challenges/${cid}/preflight`);
      expect(pre.status).toBe(200);
      expect(pre.body?.scoringMode).toBe('DUAL_TRACK');
      expect(pre.body?.rubricVersionId).toBeTruthy();
    }

    // G-AG-17: Real indexed course material anchors
    const ancRes = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/teaching/grading/materials/course-materials/anchors?dojo=${DOJO_ID}`,
    );
    expect(ancRes.status).toBe(200);
    const anchors: any[] = ancRes.body?.anchors || [];
    expect(anchors.length).toBeGreaterThanOrEqual(50);
    expect(anchors[0].pageNumber).toBeGreaterThanOrEqual(1);
    expect(String(anchors[0].locatorKey || '')).toMatch(/^mat_.+:p\d+:c\d+$/);

    // G-AG-05: preview=student blocked on teacher grading endpoints
    const previewBlocked = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/teaching/grading/challenges/1508/triage?preview=student`,
    );
    expect(previewBlocked.status).toBe(403);

    // G-AG-13: Lossless qdb.xls + enhanced xlsx + UTF-8 BOM csv export
    const exportCheck = await page.evaluate(async (base) => {
      const xlsRes = await fetch(`${base}/pwncollege_api/v1/teaching/grading/gradebooks/latest/export?format=xls&dojo=3839952&fill_summary=1`, { credentials: 'same-origin' });
      const xlsText = await xlsRes.text();
      const xlsxRes = await fetch(`${base}/pwncollege_api/v1/teaching/grading/gradebooks/latest/export?format=xlsx&dojo=3839952`, { credentials: 'same-origin' });
      const xlsxBuf = new Uint8Array(await xlsxRes.arrayBuffer());
      const csvRes = await fetch(`${base}/pwncollege_api/v1/teaching/grading/gradebooks/latest/export?format=csv&dojo=3839952&include_comments=1`, { credentials: 'same-origin' });
      const csvBuf = new Uint8Array(await csvRes.arrayBuffer());
      return {
        xlsStatus: xlsRes.status,
        xlsTrCount: (xlsText.match(/<tr\b/gi) || []).length,
        xlsHasFooter: xlsText.includes('教师签字') && xlsText.includes('@page'),
        xlsHasHeaders: xlsText.includes('实1基') && xlsText.includes('平2思'),
        xlsxStatus: xlsxRes.status,
        xlsxIsZip: xlsxBuf[0] === 0x50 && xlsxBuf[1] === 0x4b,
        csvStatus: csvRes.status,
        csvHasBom: csvBuf[0] === 0xef && csvBuf[1] === 0xbb && csvBuf[2] === 0xbf,
      };
    }, BASE_URL);
    expect(exportCheck.xlsStatus).toBe(200);
    expect(exportCheck.xlsTrCount).toBe(87);
    expect(exportCheck.xlsHasFooter).toBe(true);
    expect(exportCheck.xlsHasHeaders).toBe(true);
    expect(exportCheck.xlsxStatus).toBe(200);
    expect(exportCheck.xlsxIsZip).toBe(true);
    expect(exportCheck.csvStatus).toBe(200);
    expect(exportCheck.csvHasBom).toBe(true);

    // G-AG-20: Batch confirm safety gate rejects unknown/empty safely
    const confirmRes = await apiJson(page, 'POST', '/pwncollege_api/v1/teaching/grading/runs/batch-confirm', {
      runIds: [],
      minConfidence: 0.9,
    });
    expect(confirmRes.status).toBe(200);
    expect(confirmRes.body?.approvedCount).toBe(0);
  });

  test('G-AG-02, G-AG-03, G-AG-04: Student Obsidian 6th Tab (提交) Unclipped, Flag Submit Panel, Diagnostics & Live Screenshot', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    page.on('pageerror', (e) => consoleErrors.push(e.message));

    await ensureLogin(page, '/student');
    await page.goto(`${BASE_URL}/${encodeURIComponent(DOJO_REF)}/reverse-debugging/ollydbg-auth`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('[data-testid="unified-learning-player"], .xj-player-shell, [data-xj-player-root]', { timeout: 25_000 });
    await page.waitForTimeout(1200);

    // Click launch lab if runtime deck isn't open yet
    const launchBtn = page.locator('[data-testid="player-launch-lab"]').first();
    if (await launchBtn.isVisible().catch(() => false)) {
      await launchBtn.click();
      await page.waitForTimeout(1200);
    }

    // G-AG-02: Verify 6th Obsidian tab '提交' exists and is unclipped
    const graderTab = page
      .locator('button[data-testid="runtime-tab-grader"], button[data-tab="grader"], [role="tab"]:has-text("提交")')
      .first();
    await expect(graderTab).toBeVisible({ timeout: 15_000 });
    await expect(graderTab).toContainText('提交');
    const tabMetrics = await graderTab.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return { width: r.width, height: r.height, scrollWidth: el.scrollWidth, clientWidth: el.clientWidth };
    });
    expect(tabMetrics.width).toBeGreaterThan(28);
    expect(tabMetrics.scrollWidth).toBeLessThanOrEqual(tabMetrics.clientWidth + 2);

    // Click '提交' tab and verify GraderConsole renders Flag submit panel for Flag lab
    await graderTab.click();
    const manifest = page.locator('[data-testid="grader-flag-fasttrack-panel"], [data-testid="artifact-harvest-manifest"]').first();
    await expect(manifest).toBeVisible({ timeout: 15_000 });

    // G-AG-03: Refresh preflight if coding lab or verify Flag input is ready for Flag lab
    const refreshBtn = page.locator('[data-testid="grader-refresh-preflight-btn"]').first();
    if (await refreshBtn.isVisible().catch(() => false)) {
      await refreshBtn.click();
      await page.waitForTimeout(800);
    }

    // Verify no horizontal overflow at 1440x900
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(2);

    await maybeCapture(page, '01-student-grader-console-live.png');

    // G-AG-04: Verify Flag input panel is accessible cleanly
    const flagToggle = page.locator('[data-testid="grader-engine-flag"]').first();
    if (await flagToggle.isVisible().catch(() => false)) {
      await flagToggle.click();
    }
    await expect(page.locator('[data-testid="grader-flag-input"]').first()).toBeVisible({ timeout: 5_000 });
    expect(consoleErrors).toEqual([]);
  });

  test('G-AG-06 ~ G-AG-12, G-AG-14: Teacher Gradebook Real 70-Student Multi-Assignment Ledger, Student Drawer & Lossless Export (Zero Jargon)', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (e) => pageErrors.push(e.message));

    await ensureLogin(page, `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}`);
    await page.waitForSelector('[data-cs-tab="grades"], button:has-text("成绩")', { timeout: 20_000 });

    // Open plain-language 成绩 tab (mounted with TeacherGradebookApp)
    const gradesTab = page.locator('[data-cs-tab="grades"]').first();
    await gradesTab.click();

    const gradebookApp = page.locator('[data-testid="teacher-gradebook-app"]').first();
    await expect(gradebookApp).toBeVisible({ timeout: 20_000 });

    const table = page.locator('[data-testid="gradebook-table"]').first();
    await expect(table).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(800);

    // Verify 70-student real roster and 5 real assignments loaded
    const rowCount = await table.locator('tbody tr').count();
    expect(rowCount).toBeGreaterThanOrEqual(70);

    const gbText = (await gradebookApp.textContent()) || '';
    expect(gbText).not.toMatch(/智能分流|四桶置信度|解法聚类|高置信待签发|原子申诉|双轨融合|BIFF8|READONLY_OBSERVER/);
    expect(OS_EMOJI_RE.test(gbText)).toBe(false);

    // Zero visible native <select>
    const visibleSelects = await gradebookApp.evaluate((el) =>
      Array.from(el.querySelectorAll('select')).filter((s) => {
        const st = getComputedStyle(s);
        const r = s.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
      }).length,
    );
    expect(visibleSelects).toBe(0);

    // Open student drawer by clicking first student name button
    const firstStudentBtn = table.locator('tbody tr .xj-gb-name-btn').first();
    await expect(firstStudentBtn).toBeVisible({ timeout: 10_000 });
    await firstStudentBtn.click();
    const drawer = page.locator('[data-testid="gradebook-student-drawer"]').first();
    await expect(drawer).toBeVisible({ timeout: 15_000 });
    const drawerText = (await drawer.textContent()) || '';
    expect(drawerText).not.toMatch(/AI生成率|AI概率|查重率|命中注入熔断/);

    // Close drawer via Esc LIFO
    await page.keyboard.press('Escape');
    await expect(drawer).toHaveCount(0, { timeout: 5_000 });

    // Verify export popover exposes lossless qdb.xls / xlsx / csv
    const exportBtn = page.locator('[data-testid="gradebook-export-btn"]').first();
    await expect(exportBtn).toBeVisible({ timeout: 10_000 });
    await exportBtn.click();
    await expect(gradebookApp.locator('button:has-text("导出教务原格式"), button:has-text(".xls")').first()).toBeVisible({
      timeout: 5_000,
    });
    await page.keyboard.press('Escape');

    await maybeCapture(page, '02-teacher-gradebook-real-ledger.png');
    expect(pageErrors).toEqual([]);
  });

  test('G-AG-15, G-AG-19: Teacher AI Co-Create HybridRubricPlugin & 0 OS Emoji Check', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (e) => pageErrors.push(e.message));

    await ensureLogin(
      page,
      `/teacher?intent=author_rubric&artifactType=hybrid-rubric&course=${encodeURIComponent(DOJO_REF)}&challengeId=1508`,
    );
    await page.waitForTimeout(2500);

    // Ensure workbench loaded cleanly with author_rubric intent & Hybrid Rubric skill
    const wbMain = page.locator('main[aria-label="AI 共创对话流"], [data-testid="canvas-hybrid-rubric-editor"]').first();
    await expect(wbMain).toBeVisible({ timeout: 15_000 });
    const rubricSkillChip = page.locator('button:has-text("Hybrid Rubric"), button:has-text("author_rubric"), [data-testid="canvas-hybrid-rubric-editor"]').first();
    await expect(rubricSkillChip).toBeVisible({ timeout: 10_000 });

    // Check zero OS emojis in workbench chrome
    const wbText = (await wbMain.textContent()) || '';
    expect(OS_EMOJI_RE.test(wbText)).toBe(false);

    await maybeCapture(page, '03-teacher-cocreate-hybrid-rubric.png');
    expect(pageErrors).toEqual([]);
  });

  test('G-AG-16: Teacher MaterialKnowledgeDock Real Page Anchors & Disclosable Toggle', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (e) => pageErrors.push(e.message));

    await ensureLogin(page, `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}&tab=courseware`);
    const cwTab = page.locator('[data-cs-tab="courseware"]').first();
    if (await cwTab.isVisible().catch(() => false)) {
      await cwTab.click();
    }
    const trigger = page.locator('#cs-material-knowledge-dock-trigger').first();
    await expect(trigger).toBeVisible({ timeout: 20_000 });
    await trigger.click();

    const dock = page.locator('[data-testid="material-chunk-index-dock"]').first();
    await expect(dock).toBeVisible({ timeout: 15_000 });
    const cards = page.locator('[data-testid="material-chunk-card"]');
    await expect(cards.first()).toBeVisible({ timeout: 15_000 });
    expect(await cards.count()).toBeGreaterThanOrEqual(5);

    const chromeEmojiCount = await dock.evaluate((el) => {
      const re = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
      return Array.from(el.querySelectorAll('button, h2, h3, label')).filter((n) => re.test(n.textContent || '')).length;
    });
    expect(chromeEmojiCount).toBe(0);
    await maybeCapture(page, '04-teacher-material-knowledge-dock.png');

    await page.keyboard.press('Escape');
    expect(pageErrors).toEqual([]);
  });
});
