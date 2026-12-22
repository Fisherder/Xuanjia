import { test, expect, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const AUTH_USER = process.env.AISECEDU_ADMIN_USER || process.env.AISECEDU_TEACHER_USER || 'develop-maintainer';
const AUTH_PASS = process.env.AISECEDU_ADMIN_PASS || process.env.AISECEDU_TEACHER_PASS || '';
const STUDENT_USER = process.env.AISECEDU_STUDENT_USER || 'yunie666-student';
const STUDENT_PASS = process.env.AISECEDU_STUDENT_PASS || AUTH_PASS;
const CAPTURE_DIR = process.env.AISECEDU_CAPTURE_DIR || '';
const CAPTURE_MIRROR_DIR = process.env.AISECEDU_CAPTURE_MIRROR_DIR || '';

const DOJO_REF = 'ollydbg-practice~003a97d0';
const SIM_ARTIFACT_ID = 'artifact_4cd97b77f0504821b3b3b57d44b99d3b';
const SLIDE_ARTIFACT_ID = 'artifact_06370ba754344c868f03c50435e301bc';

async function loginAs(page: Page, username: string, password: string, targetPath: string) {
  await page.goto(`${BASE_URL}/login`, { waitUntil: 'domcontentloaded', timeout: 25_000 });
  if (!page.url().includes('/login')) {
    await page.goto(`${BASE_URL}/logout`, { waitUntil: 'domcontentloaded', timeout: 15_000 }).catch(() => {});
    await page.goto(`${BASE_URL}/login`, { waitUntil: 'domcontentloaded', timeout: 25_000 });
  }
  if (!password) {
    throw new Error(`Password is required to log in as ${username}`);
  }
  await page.locator('input[name="name"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await Promise.all([
    page.waitForURL((u) => !u.pathname.includes('/login'), { timeout: 20_000 }).catch(() => {}),
    page.locator('button[type="submit"], input[type="submit"]').first().click(),
  ]);
  return page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded', timeout: 25_000 });
}

async function capturePair(page: Page, filename: string) {
  const dirs = [CAPTURE_DIR, CAPTURE_MIRROR_DIR].filter(Boolean);
  for (const dir of dirs) {
    fs.mkdirSync(dir, { recursive: true });
    await page.screenshot({ path: path.join(dir, filename), fullPage: false });
  }
}

async function inspectPageCssHealth(page: Page) {
  return page.evaluate(() => {
    const isVisible = (el: Element | null) => {
      if (!el || (el as HTMLElement).hidden) return false;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    };

    const rawButtons: Array<{ text: string; className: string; id: string; bg: string; border: string; radius: string }> = [];
    for (const btn of document.querySelectorAll('button')) {
      if (!isVisible(btn)) continue;
      const cs = getComputedStyle(btn);
      const isOutset = cs.borderTopStyle === 'outset' || cs.borderLeftStyle === 'outset';
      const isDefaultGrey =
        (cs.backgroundColor === 'rgb(239, 239, 239)' || cs.backgroundColor === 'rgb(240, 240, 240)') &&
        parseFloat(cs.borderTopLeftRadius) <= 2;
      const isZeroRadiusGreyBorder =
        cs.borderTopStyle === 'solid' &&
        (cs.borderTopColor === 'rgb(118, 118, 118)' || cs.borderTopColor === 'rgb(133, 133, 133)') &&
        parseFloat(cs.borderTopLeftRadius) <= 2;
      if (isOutset || isDefaultGrey || isZeroRadiusGreyBorder) {
        rawButtons.push({
          text: (btn.innerText || btn.getAttribute('aria-label') || '').trim().slice(0, 50),
          className: btn.className || '',
          id: btn.id || '',
          bg: cs.backgroundColor,
          border: `${cs.borderTopWidth} ${cs.borderTopStyle} ${cs.borderTopColor}`,
          radius: cs.borderTopLeftRadius,
        });
      }
    }

    const brokenFaIcons: Array<{ className: string; w: number; h: number; fontFamily: string }> = [];
    for (const icon of document.querySelectorAll('i.fa, i.fas, i.far, i.fab')) {
      const parent = icon.parentElement;
      if (parent && !isVisible(parent)) continue;
      const cs = getComputedStyle(icon);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      const r = icon.getBoundingClientRect();
      const ff = cs.fontFamily || '';
      const hasFaFont = /font\s*awesome/i.test(ff);
      if (!hasFaFont || r.width === 0 || r.height === 0) {
        brokenFaIcons.push({
          className: icon.className,
          w: Math.round(r.width),
          h: Math.round(r.height),
          fontFamily: ff.slice(0, 60),
        });
      }
    }

    return { rawButtons, brokenFaIcons };
  });
}

test.describe('AISecEdu Platform 9 Fixes — End-to-End Verification Gates', () => {
  test.setTimeout(300_000);
  test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

  test('Fixes #1 & #4: Adaptive Tutor (no H0-H4 ladder, no capture error) + 完成并继续 immediate & persistent check + 3-segment /learn 200 & resume-state 200', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    const resp = await loginAs(
      page,
      AUTH_USER,
      AUTH_PASS,
      `/learn/${encodeURIComponent(DOJO_REF)}/reverse-debugging`,
    );
    expect(resp?.status(), '3-segment /learn/<dojo>/<module> must return 200').toBe(200);
    await page.waitForSelector('[data-testid="unified-learning-player"]', { timeout: 25_000 });
    await page.waitForTimeout(1000);

    // Verify /pwncollege_api/v1/learning/resume-state returns 200 (not 500)
    const resumeStatus = await page.evaluate(async () => {
      const res = await fetch('/pwncollege_api/v1/learning/resume-state', { credentials: 'same-origin' });
      return res.status;
    });
    expect(resumeStatus, 'GET /pwncollege_api/v1/learning/resume-state must return 200').toBe(200);

    // Ensure lab is stopped or view resource res-0 so lab is not running
    const res0Nav = page.locator('#xj-left-spine [data-xj-item-id="res-0"]').first();
    await expect(res0Nav).toBeVisible({ timeout: 15_000 });
    await res0Nav.click();
    await page.waitForTimeout(600);

    // Fix #4: Click 完成并继续 on 单元说明与学习安排 -> immediate data-state="completed" + check SVG
    const completeNextBtn = page.locator('[data-testid="player-complete-next"]').first();
    if (await completeNextBtn.isVisible().catch(() => false)) {
      await completeNextBtn.click();
      await page.waitForTimeout(1000);
    }

    const immediateRing = await page.evaluate(() => {
      const ring = document.querySelector('#xj-left-spine [data-xj-item-id="res-0"] .xj-status-ring') as HTMLElement | null;
      return {
        state: ring?.dataset.state || null,
        hasSvg: Boolean(ring?.querySelector('svg')),
        hasDoneClass: Boolean(ring?.classList.contains('is-done')),
      };
    });
    expect(immediateRing.state, 'res-0 ring must immediately have data-state="completed"').toBe('completed');
    expect(immediateRing.hasSvg, 'res-0 ring must immediately render check SVG').toBe(true);

    // Full page reload -> check persistence on res-0 AND syllabus-progress API
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForSelector('[data-testid="unified-learning-player"]', { timeout: 25_000 });
    await page.waitForTimeout(900);

    const reloadedRing = await page.evaluate(() => {
      const ring = document.querySelector('#xj-left-spine [data-xj-item-id="res-0"] .xj-status-ring') as HTMLElement | null;
      return {
        state: ring?.dataset.state || null,
        hasSvg: Boolean(ring?.querySelector('svg')),
      };
    });
    expect(reloadedRing.state, 'res-0 data-state="completed" must persist after reload').toBe('completed');
    expect(reloadedRing.hasSvg, 'res-0 check SVG must persist after reload').toBe(true);

    const syllabusCheck = await page.evaluate(async (dojoRef) => {
      const r = await fetch(`/pwncollege_api/v1/learning/syllabus-progress/${encodeURIComponent(dojoRef)}`, {
        credentials: 'same-origin',
      });
      const data = await r.json();
      const items = data?.items || data?.modules?.flatMap((m: any) => m.items || []) || [];
      const res0 = items.find((it: any) => it.itemId === 'res-0' || it.id === 'res-0');
      return { status: r.status, res0Status: res0?.status || null };
    }, DOJO_REF);
    expect(syllabusCheck.status).toBe(200);
    expect(syllabusCheck.res0Status).toBe('COMPLETED');

    // Fix #1 & T3 Code top-right toggle: zero useless ⤢ maximize button, zero sub-header AI 助教 pill
    expect(await page.locator('[data-testid="runtime-cinema-btn"], #xj-player-cinema-btn').count()).toBe(0);
    expect(await page.locator('[data-testid="unified-learning-player"] button:has-text("AI 助教")').count()).toBe(0);

    const tutorToggle = page.locator('#xj-sticky-header [data-testid="topbar-tutor-sidebar-toggle"]').first();
    await expect(tutorToggle).toBeVisible({ timeout: 10_000 });
    await expect(tutorToggle).toHaveAttribute('aria-pressed', 'false');

    // Confirm toggle sits at the very far top-right of #xj-sticky-header
    const togglePos = await page.evaluate(() => {
      const btn = document.querySelector('#xj-sticky-header [data-testid="topbar-tutor-sidebar-toggle"]') as HTMLElement | null;
      const rightSlot = document.querySelector('#xj-sticky-header .xj-context-right') as HTMLElement | null;
      if (!btn || !rightSlot) return null;
      const buttons = Array.from(rightSlot.querySelectorAll('a, button')).filter(
        (el) => (el as HTMLElement).offsetParent !== null,
      );
      const rect = btn.getBoundingClientRect();
      return {
        isLastInRightSlot: buttons[buttons.length - 1] === btn,
        rightEdgeGap: window.innerWidth - rect.right,
      };
    });
    expect(togglePos?.isLastInRightSlot, 'AI tutor toggle must be the rightmost button in topbar').toBe(true);
    expect(togglePos?.rightEdgeGap ?? 999, 'AI tutor toggle must sit near far right edge').toBeLessThan(48);

    // Click top-right icon toggle -> opens AI 助教 drawer & marks aria-pressed="true"
    await tutorToggle.click();
    await page.waitForTimeout(700);
    await expect(tutorToggle).toHaveAttribute('aria-pressed', 'true');

    const drawer = page.locator('[data-testid="player-s3-drawer"]').first();
    await expect(drawer).toBeVisible({ timeout: 10_000 });
    const drawerText = (await drawer.textContent()) || '';
    expect(drawerText).not.toContain('苏格拉底提示阶梯');
    expect(drawerText).not.toContain('未能采集到实验现场数据');
    expect(await drawer.locator('[role="tablist"][aria-label="提示等级"]').count()).toBe(0);
    expect(await drawer.locator('button[role="tab"]:has-text("H0"), button[role="tab"]:has-text("H4")').count()).toBe(0);

    // When no lab is running, attach-lab button must be hidden (avoiding capture failure)
    const labRunning = await page.locator('[data-testid="runtime-deck-topbar"]').isVisible().catch(() => false);
    if (!labRunning) {
      expect(await drawer.locator('[data-testid="tutor-attach-lab-btn"]').count()).toBe(0);
    }

    await capturePair(page, '01-player-adaptive-tutor-no-ladder.png');
    await capturePair(page, '08-player-t3-right-sidebar-toggle.png');

    // Click top-right icon toggle again -> closes drawer & resets aria-pressed="false"
    await tutorToggle.click();
    await page.waitForTimeout(500);
    await expect(drawer).toBeHidden({ timeout: 10_000 });
    await expect(tutorToggle).toHaveAttribute('aria-pressed', 'false');
    expect(pageErrors).toEqual([]);
  });

  test('Fixes #2 & #3: 6th Tab 提交 (Flag-only defaults to 提交 Flag) + Collapse/Expand lab with 0 green notice box', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await loginAs(
      page,
      AUTH_USER,
      AUTH_PASS,
      `/${encodeURIComponent(DOJO_REF)}/reverse-debugging/ollydbg-auth`,
    );
    await page.waitForSelector('[data-testid="unified-learning-player"]', { timeout: 25_000 });
    await page.waitForTimeout(1000);

    // Launch lab if not running yet
    const launchBtn = page.locator('[data-testid="player-launch-lab"]').first();
    if (await launchBtn.isVisible().catch(() => false)) {
      await launchBtn.click();
      await page.waitForSelector('[data-testid="runtime-deck-topbar"]', { timeout: 30_000 });
      await page.waitForTimeout(1200);
    }

    // Fix #3a: Zero green "黑曜石工作台就绪" notice box
    const bodyText = (await page.locator('[data-testid="unified-learning-player"]').textContent()) || '';
    expect(bodyText).not.toContain('实训环境已在右侧黑曜石工作台就绪');
    expect(bodyText).not.toContain('黑曜石工作台就绪');

    // Fix #2: 6th Obsidian tab is 提交 and defaults directly to Flag submit panel
    const graderTab = page.locator('[data-testid="runtime-tab-grader"]').first();
    await expect(graderTab).toBeVisible({ timeout: 15_000 });
    expect((await graderTab.textContent())?.trim()).toBe('提交');
    await graderTab.click();
    await page.waitForTimeout(700);

    const flagPanel = page.locator('[data-testid="grader-flag-fasttrack-panel"]').first();
    await expect(flagPanel).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('[data-testid="grader-flag-input"]').first()).toBeVisible({ timeout: 10_000 });

    const graderPaneText = (await page.locator('[data-testid="runtime-grader-pane"]').textContent()) || '';
    expect(graderPaneText).toContain('提交 Flag');
    expect(graderPaneText).not.toContain('工作区核验');
    expect(graderPaneText).not.toContain('一键采集并核验');

    // Verify EXACTLY ONE 收起环境 button is visible when lab is open (0 duplicate in Obsidian header, 0 redundant SplitFocus icon)
    expect(await page.locator('[data-testid="runtime-collapse-lab-btn"]').count()).toBe(0);
    expect(await page.locator('button[title="沉浸分屏"]').count()).toBe(0);
    const collapseBtns = page.locator('button:has-text("收起环境"):visible');
    expect(await collapseBtns.count(), 'Exactly ONE 收起环境 button must be visible when lab is open').toBe(1);
    const collapseBtn = page.locator('[data-testid="player-collapse-lab"]').first();
    await expect(collapseBtn).toBeVisible({ timeout: 10_000 });

    await capturePair(page, '02-player-plain-submit-and-collapse.png');
    await capturePair(page, '10-player-single-collapse-expand.png');

    // Fix #3b: Click 收起环境 -> right lab deck hides cleanly; EXACTLY ONE 展开实训环境 button visible (0 duplicate grey strip)
    await collapseBtn.click();
    await page.waitForTimeout(500);
    await expect(page.locator('[data-testid="runtime-deck-topbar"]').first()).toBeHidden({ timeout: 10_000 });
    expect(await page.locator('button:has-text("展开实训环境"):visible').count(), 'Exactly ONE 展开实训环境 button must be visible when collapsed').toBe(1);
    expect(await page.locator('[data-testid="player-lab-panel"]').count(), 'Grey launch strip must not duplicate 展开实训环境 when lab is running').toBe(0);
    const expandBtn = page.locator('[data-testid="player-expand-lab"]').first();
    await expect(expandBtn).toBeVisible({ timeout: 10_000 });

    await expandBtn.click();
    await page.waitForTimeout(500);
    await expect(page.locator('[data-testid="runtime-deck-topbar"]').first()).toBeVisible({ timeout: 10_000 });
    expect(await page.locator('button:has-text("收起环境"):visible').count()).toBe(1);
    expect(pageErrors).toEqual([]);
  });

  test('Fixes #5 & #6: Real live 3D simulation & slide-deck previews + Canvas has ONLY 编辑 & 预览 (0 验题 tab)', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await loginAs(
      page,
      AUTH_USER,
      AUTH_PASS,
      `/teacher?artifact=${encodeURIComponent(SIM_ARTIFACT_ID)}`,
    );

    const canvasPane = page.locator('[data-testid="cgpt-canvas-pane"]').first();
    await expect(canvasPane).toBeVisible({ timeout: 25_000 });

    // Fix #6: Canvas header has ONLY 编辑 and 预览 (zero 验题 tab, zero 一键沙箱验题, zero fake 自动验题已通过 (0.0s))
    await expect(page.locator('[data-testid="canvas-mode-edit"]').first()).toBeVisible({ timeout: 10_000 });
    await expect(page.locator('[data-testid="canvas-mode-preview"]').first()).toBeVisible({ timeout: 10_000 });
    expect(await page.locator('[data-testid="canvas-mode-verify"]').count()).toBe(0);
    expect(await page.locator('[data-testid="run-sandbox-verify-btn"]').count()).toBe(0);
    const canvasText = (await canvasPane.textContent()) || '';
    expect(canvasText).not.toContain('Linux Docker/Kata 隔离靶机');
    expect(canvasText).not.toContain('一键沙箱验题');
    expect(canvasText).not.toContain('自动验题已通过 (0.0s)');
    expect(canvasText).not.toContain('自动验题已通过（0.0s）');

    // Fix #5a: InteractiveDemoPlugin renders real live <iframe> pointing to /preview
    await expect(page.locator('[data-testid="interactive-demo-plugin"]').first()).toBeVisible({ timeout: 15_000 });
    const iframe = page.locator('[data-testid="interactive-demo-iframe"]').first();
    await expect(iframe).toBeVisible({ timeout: 15_000 });
    const iframeSrc = (await iframe.getAttribute('src')) || '';
    expect(iframeSrc).toContain(`/pwncollege_api/v1/teaching/artifacts/${SIM_ARTIFACT_ID}/preview`);
    expect((await iframe.getAttribute('sandbox')) || '').not.toContain('allow-same-origin');

    // Wait for iframe HTML/canvas content to finish loading
    await page.waitForTimeout(2200);
    const frame = await iframe.elementHandle().then((h) => h?.contentFrame());
    expect(frame, '3D simulation iframe contentFrame must be accessible').toBeTruthy();
    const frameStats = await frame!.evaluate(() => ({
      htmlLen: document.body ? document.body.innerHTML.length : 0,
      canvasCount: document.querySelectorAll('canvas').length,
      title: document.title || '',
      hasRealUi: (document.body?.innerText || '').trim().length > 10 || document.querySelectorAll('canvas, svg, button').length > 0,
    }));
    expect(frameStats.htmlLen).toBeGreaterThan(500);
    expect(frameStats.hasRealUi).toBe(true);

    await capturePair(page, '03-cocreate-real-3d-preview-no-verify-tab.png');

    // Fix #5b: Also verify a slide-deck artifact preview renders real HTML (and 0 验题 tab)
    const slidePreviewResp = await page.evaluate(async (id) => {
      const r = await fetch(`/pwncollege_api/v1/teaching/artifacts/${encodeURIComponent(id)}/preview`, {
        credentials: 'same-origin',
      });
      const html = await r.text();
      return { status: r.status, contentType: r.headers.get('content-type') || '', len: html.length, hasHtml: /<html|<!doctype/i.test(html) };
    }, SLIDE_ARTIFACT_ID);
    expect(slidePreviewResp.status).toBe(200);
    expect(slidePreviewResp.contentType).toContain('text/html');
    expect(slidePreviewResp.len).toBeGreaterThan(500);
    expect(slidePreviewResp.hasHtml).toBe(true);

    await page.goto(`${BASE_URL}/teacher?artifact=${encodeURIComponent(SLIDE_ARTIFACT_ID)}`, {
      waitUntil: 'domcontentloaded',
      timeout: 25_000,
    });
    await expect(page.locator('[data-testid="cgpt-canvas-pane"]').first()).toBeVisible({ timeout: 25_000 });
    expect(await page.locator('[data-testid="canvas-mode-verify"]').count()).toBe(0);
    const slideCanvasText = (await page.locator('[data-testid="cgpt-canvas-pane"]').first().textContent()) || '';
    expect(slideCanvasText).not.toContain('Linux Docker/Kata 隔离靶机');
    expect(pageErrors).toEqual([]);
  });

  test('Fix #7: 互动演示 / 3D 仿真 starter chip, plan confirmation routing, live DeepSeek demo generation, inline card expand & sidebar open', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await loginAs(page, AUTH_USER, AUTH_PASS, '/teacher');
    await page.waitForSelector('[data-testid="chatgpt-composer-dock"]', { timeout: 25_000 });
    await page.waitForTimeout(800);

    // Ensure new chat empty state with 互动演示 / 3D 仿真 starter chip
    const newChatBtn = page.locator('[data-testid="sidebar-new-chat-btn"], button:has-text("新建对话")').first();
    if (!(await page.locator('[data-testid="starter-chips-row"]').isVisible().catch(() => false))) {
      if (await newChatBtn.isVisible().catch(() => false)) {
        await newChatBtn.click();
        await page.waitForTimeout(600);
      }
    }
    const demoChip = page.locator('[data-testid="starter-chips-row"] button:has-text("互动演示 / 3D 仿真")').first();
    await expect(demoChip).toBeVisible({ timeout: 15_000 });

    const composerInput = page.locator('[data-testid="chatgpt-composer-pod"] textarea').first();
    const sendBtn = page.locator('[data-testid="composer-send-btn"]').first();

    // Turn 1: Request a brief plan first (exercises is_demo_plan_only)
    await composerInput.fill('请先给一个关于《栈帧与缓冲区溢出》可交互二维演示的简短生成方案（3点即可），先只给方案不要生成代码。');
    await sendBtn.click();

    // Wait for Turn 1 assistant reply to finish streaming (send button re-appears / stop disappears)
    await page.waitForTimeout(1500);
    await expect(page.locator('[data-testid="composer-stop-btn"]')).toHaveCount(0, { timeout: 60_000 });
    await page.waitForTimeout(1000);

    // Turn 2: Send plan confirmation "就按这个执行。" -> MUST route to interactive-demo, NOT stuck text DSH!
    let sawLiveProgress = false;
    await composerInput.fill('就按这个执行。');
    await sendBtn.click();

    // Poll briefly to observe live progress card while DeepSeek generates
    for (let i = 0; i < 20; i++) {
      if (await page.locator('[data-testid="inline-generation-progress-card"]').isVisible().catch(() => false)) {
        sawLiveProgress = true;
        break;
      }
      if (await page.locator('[data-testid="inline-demo-result-card"]').isVisible().catch(() => false)) {
        break;
      }
      await page.waitForTimeout(500);
    }

    // Wait for embedded InlineArtifactProgressCard right below the reply
    const inlineCard = page.locator('[data-testid="inline-demo-result-card"]').first();
    await expect(inlineCard).toBeVisible({ timeout: 210_000 });
    await page.waitForTimeout(800);

    // Click 原地展开预览 -> verify live interactive <iframe> renders inside chat
    const expandBtn = inlineCard.locator('[data-testid="inline-demo-expand-btn"]').first();
    await expect(expandBtn).toBeVisible({ timeout: 10_000 });
    await expandBtn.click();

    const inlineIframe = inlineCard.locator('[data-testid="inline-demo-preview-iframe"]').first();
    await expect(inlineIframe).toBeVisible({ timeout: 15_000 });
    await expect(inlineCard.locator('[data-testid="inline-demo-download-btn"]').first()).toBeVisible({ timeout: 5_000 });
    expect(await inlineCard.locator('button:has-text("收起")').count()).toBe(1);
    await page.waitForTimeout(1800);
    const inlineFrame = await inlineIframe.elementHandle().then((h) => h?.contentFrame());
    expect(inlineFrame, 'Inline expanded demo iframe must load').toBeTruthy();
    const inlineLen = await inlineFrame!.evaluate(() => (document.body?.innerHTML || '').length);
    expect(inlineLen).toBeGreaterThan(200);

    // Scroll card nicely into view and capture screenshot 04
    await inlineCard.scrollIntoViewIfNeeded();
    await page.waitForTimeout(400);
    await capturePair(page, '04-cocreate-demo-inline-card-expanded.png');

    // Click 在侧边栏打开 -> verify InteractiveDemoPlugin opens in Canvas sidebar
    const sidebarBtn = inlineCard.locator('[data-testid="inline-demo-sidebar-btn"]').first();
    await sidebarBtn.click();
    await expect(page.locator('[data-testid="interactive-demo-plugin"]').first()).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('[data-testid="interactive-demo-iframe"]').first()).toBeVisible({ timeout: 15_000 });
    expect(pageErrors).toEqual([]);
    console.log(`[Fix #7] sawLiveProgress=${sawLiveProgress}, inlineHtmlLen=${inlineLen}`);
  });

  test('Fix #8: Teacher Chapter Management CRUD & Reorder + /admin/users/new clean v4 Chinese form', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await loginAs(page, AUTH_USER, AUTH_PASS, `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}`);
    await page.waitForSelector('#cs-new-module', { timeout: 20_000 });
    await page.waitForTimeout(800);

    // Verify 编排大纲 toggles chapter management mode in-place (stays on overview, does NOT jump to tab=questions)
    const outlineToggle = page.locator('#cs-overview-studio');
    await expect(outlineToggle).toBeVisible({ timeout: 10_000 });
    await outlineToggle.click();
    await page.waitForTimeout(400);
    expect(await outlineToggle.getAttribute('aria-pressed')).toBe('true');
    expect(page.url()).not.toContain('tab=questions');

    const tempName = `E2E临时章节-${Date.now().toString().slice(-4)}`;
    const renamedName = `${tempName}-已改名`;

    // 1. Create temp chapter via + 新建章节
    await page.locator('#cs-new-module').click();
    const dialog = page.locator('#cs-module-dialog');
    await expect(dialog).toBeVisible({ timeout: 10_000 });
    await page.locator('#cs-module-name-input').fill(tempName);
    await page.locator('#cs-module-desc-input').fill('用于端到端验证章节新建、改名、排序与删除。');
    await page.locator('#cs-module-submit').click();
    await expect(dialog).toBeHidden({ timeout: 15_000 });
    await expect(page.locator('#cs-module-list')).toContainText(tempName, { timeout: 15_000 });

    // 2. Rename temp chapter
    const tempRow = page.locator('#cs-module-list .cs-module-row', { hasText: tempName }).first();
    await tempRow.locator('[data-module-edit]').click();
    await expect(dialog).toBeVisible({ timeout: 10_000 });
    await page.locator('#cs-module-name-input').fill(renamedName);
    await page.locator('#cs-module-submit').click();
    await expect(dialog).toBeHidden({ timeout: 15_000 });
    await expect(page.locator('#cs-module-list')).toContainText(renamedName, { timeout: 15_000 });

    // 3. Reorder temp chapter up then back down
    const renamedRow = page.locator('#cs-module-list .cs-module-row', { hasText: renamedName }).first();
    const initialOrder = await page
      .locator('#cs-module-list .cs-module-row strong')
      .allTextContents();
    const idxBefore = initialOrder.findIndex((t) => t.includes(renamedName));
    expect(idxBefore).toBeGreaterThan(0);

    await renamedRow.locator('[data-module-move="up"]').click();
    await expect
      .poll(
        async () => {
          const titles = await page.locator('#cs-module-list .cs-module-row strong').allTextContents();
          return titles.findIndex((t) => t.includes(renamedName));
        },
        { timeout: 15_000 },
      )
      .toBe(idxBefore - 1);

    // Move back down so original order stays pristine
    const movedRow = page.locator('#cs-module-list .cs-module-row', { hasText: renamedName }).first();
    await movedRow.locator('[data-module-move="down"]').click();
    await expect
      .poll(
        async () => {
          const titles = await page.locator('#cs-module-list .cs-module-row strong').allTextContents();
          return titles.findIndex((t) => t.includes(renamedName));
        },
        { timeout: 15_000 },
      )
      .toBe(idxBefore);

    // 4. Delete temp chapter cleanly (handles custom v4 confirm modal)
    const finalTempRow = page.locator('#cs-module-list .cs-module-row', { hasText: renamedName }).first();
    await finalTempRow.locator('[data-manage-action="delete"][data-manage-kind="module"]').click();
    const confirmDeleteBtn = page.locator('button:has-text("确认删除")').first();
    await expect(confirmDeleteBtn).toBeVisible({ timeout: 10_000 });
    await confirmDeleteBtn.click();
    await expect(page.locator('#cs-module-list')).not.toContainText(renamedName, { timeout: 15_000 });
    await page.waitForTimeout(600);

    // Capture crisp screenshot of clean course chapter management with + 新建章节 and chapters 01-03 fully visible
    await page.locator('#cs-module-panel').scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await expect(page.locator('#cs-new-module')).toBeVisible({ timeout: 5_000 });
    await capturePair(page, '05-teacher-chapter-mgmt-working.png');

    // 5. Verify /admin/users/new renders clean v4 Chinese form with 0 uncaught JS errors
    const userNewResp = await page.goto(`${BASE_URL}/admin/users/new`, { waitUntil: 'domcontentloaded', timeout: 25_000 });
    expect(userNewResp?.status()).toBe(200);
    await page.waitForTimeout(700);
    await expect(page.locator('#admin-user-create-form')).toBeVisible({ timeout: 10_000 });
    const userNewText = (await page.locator('body').textContent()) || '';
    expect(userNewText).toContain('用户名');
    expect(userNewText).toContain('邮箱');
    expect(userNewText).toContain('初始密码');
    expect(userNewText).toContain('创建用户');
    expect(userNewText).not.toContain('A new CTFd version is available');
    expect(pageErrors).toEqual([]);
  });

  test('Fix #9: Site-Wide v4 CSS & FontAwesome Crawl across all 9 routes (0 raw buttons, 0 broken FA icons, 0 pageerrors/500s)', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    const server500s: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(`${page.url()}: ${err.message}`));
    page.on('response', (res) => {
      if (res.status() >= 500) {
        server500s.push(`${res.status()} ${res.url()}`);
      }
    });

    await loginAs(page, AUTH_USER, AUTH_PASS, '/guide');

    const routes = [
      '/guide',
      `/teacher/artifacts/${SIM_ARTIFACT_ID}`,
      `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}`,
      `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}&tab=courseware`,
      `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}&tab=questions`,
      '/hacker/',
      '/student',
      '/admin',
      '/admin/design-system',
      '/workspace',
      `/dojo/${encodeURIComponent(DOJO_REF)}/learning`,
    ];

    for (const route of routes) {
      const resp = await page.goto(`${BASE_URL}${route}`, { waitUntil: 'domcontentloaded', timeout: 25_000 });
      expect(resp?.status(), `${route} must return < 400`).toBeLessThan(400);
      await page.waitForTimeout(1200);

      const health = await inspectPageCssHealth(page);
      expect(
        health.rawButtons,
        `${route} must have 0 raw unstyled <button>s (found: ${JSON.stringify(health.rawButtons)})`,
      ).toEqual([]);
      expect(
        health.brokenFaIcons,
        `${route} must have 0 broken FontAwesome icons (found: ${JSON.stringify(health.brokenFaIcons)})`,
      ).toEqual([]);

      if (route === '/guide') {
        const newThreadBtn = page.locator('#teaching-new-thread').first();
        if (await newThreadBtn.isVisible().catch(() => false)) {
          await newThreadBtn.click();
          await page.waitForTimeout(600);
        }
        await expect(page.locator('.student-agent-overview').first()).toBeVisible({ timeout: 10_000 });
        await expect(page.locator('.teaching-empty-capabilities').first()).toBeVisible({ timeout: 10_000 });
        await capturePair(page, '06-student-guide-styled.png');
      }
      if (route === `/teacher/artifacts/${SIM_ARTIFACT_ID}`) {
        const previewFrame = page.locator('iframe[src*="/preview"], iframe[srcdoc]').first();
        await expect(previewFrame).toBeVisible({ timeout: 15_000 });
      }
    }

    expect(server500s, `Unexpected 500 responses: ${server500s.join(', ')}`).toEqual([]);
    expect(pageErrors, `Unexpected uncaught page errors: ${pageErrors.join(', ')}`).toEqual([]);

    // Verify clean /ollydbg-practice~003a97d0 topbar & bottom-left account popup (0 redundant 学生视角 buttons)
    const courseResp = await page.goto(`${BASE_URL}/${encodeURIComponent(DOJO_REF)}`, {
      waitUntil: 'domcontentloaded',
      timeout: 25_000,
    });
    expect(courseResp?.status()).toBe(200);
    await page.waitForTimeout(800);
    expect(await page.locator('header a:has-text("学生视角"), header button:has-text("学生视角")').count()).toBe(0);
    const accountToggle = page.locator('#product-account-toggle').first();
    await expect(accountToggle).toBeVisible({ timeout: 10_000 });
    await accountToggle.click();
    const accountMenu = page.locator('#xj-account-popover-slot [role="menu"]').first();
    await expect(accountMenu).toBeVisible({ timeout: 10_000 });
    const menuText = (await accountMenu.textContent()) || '';
    expect(menuText).toContain('空间切换');
    expect(menuText).not.toContain('学生视角');
    const clippedSegments = await accountMenu.evaluate((menuEl) => {
      const menuRect = menuEl.getBoundingClientRect();
      return Array.from(menuEl.querySelectorAll('.xj-segmented-item'))
        .filter((el) => {
          const r = el.getBoundingClientRect();
          return el.scrollWidth > el.clientWidth + 1 || r.right > menuRect.right + 1;
        })
        .map((el) => (el.textContent || '').trim());
    });
    expect(clippedSegments, 'All space switcher tabs must fit with 0 horizontal clipping').toEqual([]);
    await capturePair(page, '07-course-home-clean-space-switcher.png');
  });

  test('Co-create sidebar thread context menu (⋯) escapes sidebar overflow without clipping', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await loginAs(page, AUTH_USER, AUTH_PASS, '/teacher?view=conversation');
    await page.waitForSelector('[data-testid="cgpt-app-shell"][data-ready="true"]', { timeout: 25_000 });
    await page.waitForTimeout(1000);

    const threadRow = page.locator('[data-testid="sidebar-thread-row"]').first();
    await expect(threadRow).toBeVisible({ timeout: 15_000 });
    await threadRow.hover();
    const moreBtn = threadRow.locator('.v4-row-more-btn').first();
    await expect(moreBtn).toBeVisible({ timeout: 10_000 });
    await moreBtn.click();
    await page.waitForTimeout(400);

    const menu = page.locator('[data-testid="sidebar-thread-context-menu"]').first();
    await expect(menu).toBeVisible({ timeout: 10_000 });

    const menuText = (await menu.textContent()) || '';
    expect(menuText).toContain('重命名');
    expect(menuText).toContain('移入项目');
    expect(menuText).toContain('归档');
    expect(menuText).toContain('删除');
    expect(menuText.includes('置顶对话') || menuText.includes('取消置顶')).toBe(true);

    const geometry = await page.evaluate(() => {
      const host = document.getElementById('cocreation-workbench');
      const root = host?.shadowRoot || document;
      const sidebar = root.querySelector('.cgpt-sidebar-slot') as HTMLElement | null;
      const menuEl = root.querySelector('[data-testid="sidebar-thread-context-menu"]') as HTMLElement | null;
      if (!sidebar || !menuEl) return null;
      const sRect = sidebar.getBoundingClientRect();
      const mRect = menuEl.getBoundingClientRect();
      const items = Array.from(menuEl.querySelectorAll<HTMLElement>('.v4-menu-item')).map((el) => {
        const r = el.getBoundingClientRect();
        return {
          text: (el.textContent || '').trim(),
          width: r.width,
          height: r.height,
          clippedX: el.scrollWidth > el.clientWidth + 1 || r.right > mRect.right + 1,
          clippedViewport: r.right > window.innerWidth + 1 || r.bottom > window.innerHeight + 1,
        };
      });
      return {
        sidebarRight: sRect.right,
        menuLeft: mRect.left,
        menuRight: mRect.right,
        menuBottom: mRect.bottom,
        menuWidth: mRect.width,
        viewportWidth: window.innerWidth,
        viewportHeight: window.innerHeight,
        insideSidebarDom: sidebar.contains(menuEl),
        items,
      };
    });

    expect(geometry, 'Sidebar context menu geometry must resolve').not.toBeNull();
    expect(geometry!.insideSidebarDom, 'Context menu must be portaled outside .cgpt-sidebar-slot').toBe(false);
    expect(geometry!.menuWidth, 'Context menu must have full width >= 196px').toBeGreaterThanOrEqual(196);
    expect(geometry!.menuRight, 'Context menu must extend past sidebar right edge unclipped').toBeGreaterThan(
      geometry!.sidebarRight + 40,
    );
    expect(geometry!.menuRight).toBeLessThanOrEqual(geometry!.viewportWidth);
    expect(geometry!.menuBottom).toBeLessThanOrEqual(geometry!.viewportHeight);
    expect(geometry!.items.length).toBeGreaterThanOrEqual(5);
    for (const item of geometry!.items) {
      expect(item.clippedX, `Menu item "${item.text}" must not clip horizontally`).toBe(false);
      expect(item.clippedViewport, `Menu item "${item.text}" must stay inside viewport`).toBe(false);
    }

    await capturePair(page, '09-cocreate-sidebar-menu-unclipped.png');

    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden({ timeout: 5_000 });
    expect(pageErrors).toEqual([]);
  });

  test('LivePill bottom-left popover renders unclipped and 停止 -> 确认停止 really stops running lab container (HTTP 200)', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    // 1. Start a real lab container (hw03-safe-sprintf in secure-coding)
    await loginAs(
      page,
      AUTH_USER,
      AUTH_PASS,
      `/${encodeURIComponent(DOJO_REF)}/secure-coding/hw03-safe-sprintf`,
    );
    await page.waitForSelector('[data-testid="unified-learning-player"]', { timeout: 25_000 });
    await page.waitForTimeout(700);

    const startResult = await page.evaluate(async (dojoRef) => {
      const statusRes = await fetch('/pwncollege_api/v1/docker', { credentials: 'same-origin' });
      const statusJson = await statusRes.json().catch(() => null);
      if (statusJson?.success && statusJson?.challenge) {
        return { ok: true, alreadyRunning: true, challenge: statusJson.challenge };
      }
      const csrf = (window as any).init?.csrfNonce || '';
      const res = await fetch('/pwncollege_api/v1/docker', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'application/json',
          'CSRF-Token': csrf,
        },
        body: JSON.stringify({
          dojo: dojoRef,
          module: 'secure-coding',
          challenge: 'hw03-safe-sprintf',
          practice: false,
        }),
      });
      return { ok: res.ok, status: res.status, body: await res.json().catch(() => null) };
    }, DOJO_REF);
    expect(startResult.ok, `Starting hw03-safe-sprintf container must succeed: ${JSON.stringify(startResult)}`).toBe(true);

    // 2. Navigate to course home /ollydbg-practice~003a97d0 where bottom-left LivePill shows 靶机运行中
    const courseResp = await page.goto(`${BASE_URL}/${encodeURIComponent(DOJO_REF)}`, {
      waitUntil: 'domcontentloaded',
      timeout: 25_000,
    });
    expect(courseResp?.status()).toBe(200);
    await page.waitForTimeout(900);

    const livePill = page.locator('[data-testid="live-activity-pill"]').first();
    await expect(livePill).toBeVisible({ timeout: 15_000 });
    await livePill.click();
    await page.waitForTimeout(350);

    const popover = page.locator('[data-testid="live-activity-popover"]').first();
    await expect(popover).toBeVisible({ timeout: 10_000 });

    const stopBtn = page.locator('[data-testid="live-pill-stop-btn"]').first();
    await expect(stopBtn).toBeVisible({ timeout: 5_000 });
    expect((await stopBtn.textContent())?.trim()).toContain('停止');

    // First click switches button to 确认停止
    await stopBtn.click();
    await page.waitForTimeout(250);
    expect((await stopBtn.textContent())?.trim()).toContain('确认停止');

    // Verify zero horizontal clipping on countdown & 确认停止 & popover portaled outside #xj-left-spine
    const pillGeo = await page.evaluate(() => {
      const spine = document.getElementById('xj-left-spine');
      const pop = document.querySelector('[data-testid="live-activity-popover"]') as HTMLElement | null;
      const stop = document.querySelector('[data-testid="live-pill-stop-btn"]') as HTMLElement | null;
      const countdown = document.querySelector('[data-testid="live-pill-countdown"]') as HTMLElement | null;
      if (!pop || !stop) return null;
      const pRect = pop.getBoundingClientRect();
      const sRect = stop.getBoundingClientRect();
      const cRect = countdown ? countdown.getBoundingClientRect() : null;
      return {
        insideSpine: Boolean(spine && spine.contains(pop)),
        popRight: pRect.right,
        popLeft: pRect.left,
        viewportWidth: window.innerWidth,
        stopRight: sRect.right,
        stopClipped: stop.scrollWidth > stop.clientWidth + 1 || sRect.right > pRect.right + 1,
        countdownClipped: countdown
          ? countdown.scrollWidth > countdown.clientWidth + 1 || (cRect ? cRect.right > pRect.right + 1 : false)
          : false,
      };
    });
    expect(pillGeo, 'LivePill popover geometry must resolve').not.toBeNull();
    expect(pillGeo!.insideSpine, 'LivePill popover must be portaled outside #xj-left-spine').toBe(false);
    expect(pillGeo!.popLeft).toBeGreaterThanOrEqual(4);
    expect(pillGeo!.popRight).toBeLessThanOrEqual(pillGeo!.viewportWidth);
    expect(pillGeo!.stopClipped, '确认停止 button must not clip').toBe(false);
    expect(pillGeo!.countdownClipped, 'Countdown must not clip').toBe(false);

    // Capture crisp unclipped LivePill screenshot with countdown & 确认停止 visible
    await capturePair(page, '11-live-pill-unclipped-and-stop.png');

    // Second click on 确认停止 -> assert DELETE /pwncollege_api/v1/docker returns HTTP 200 and pill disappears!
    const [stopResp] = await Promise.all([
      page.waitForResponse(
        (res) => res.url().includes('/pwncollege_api/v1/docker') && res.request().method() === 'DELETE',
        { timeout: 30_000 },
      ),
      stopBtn.click(),
    ]);
    expect(stopResp.status(), 'DELETE /pwncollege_api/v1/docker must return HTTP 200').toBe(200);
    const stopBody = await stopResp.json().catch(() => ({}));
    expect(stopBody.success, `Docker stop response must succeed: ${JSON.stringify(stopBody)}`).toBe(true);

    await expect(popover).toBeHidden({ timeout: 10_000 });
    await expect(livePill).toBeHidden({ timeout: 15_000 });

    // Confirm backend really reports no running container
    const statusAfter = await page.evaluate(async () => {
      const r = await fetch('/pwncollege_api/v1/docker', { credentials: 'same-origin' });
      return { status: r.status, body: await r.json().catch(() => null) };
    });
    expect(statusAfter.body?.challenge || null, 'No challenge container should remain running after LivePill stop').toBeNull();
    console.log(`[LivePill Stop] DELETE /pwncollege_api/v1/docker -> HTTP ${stopResp.status()} success=${stopBody.success}`);
    expect(pageErrors).toEqual([]);
  });

  test('Scheme A: Flex-push AI Tutor (0 overlap), auto-collapse left syllabus, and 收起题面 / 查看题面 at 1440×900', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAs(
      page,
      AUTH_USER,
      AUTH_PASS,
      `/${encodeURIComponent(DOJO_REF)}/reverse-debugging/ollydbg-auth`,
    );
    await page.waitForSelector('[data-testid="unified-learning-player"]', { timeout: 25_000 });
    await page.waitForTimeout(900);

    // Ensure lab is open in SplitFocus
    const launchBtn = page.locator('[data-testid="player-launch-lab"]').first();
    if (await launchBtn.isVisible().catch(() => false)) {
      await launchBtn.click();
      await page.waitForSelector('[data-testid="runtime-deck-topbar"]', { timeout: 35_000 });
      await page.waitForTimeout(900);
    }
    const expandLabBtn = page.locator('[data-testid="player-expand-lab"]').first();
    if (await expandLabBtn.isVisible().catch(() => false)) {
      await expandLabBtn.click();
      await page.waitForTimeout(500);
    }

    await expect(page.locator('[data-testid="runtime-deck-topbar"]').first()).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('[data-testid="player-collapse-prose"]').first()).toBeVisible({ timeout: 10_000 });
    expect(await page.locator('[data-testid="player-collapse-prose"]:visible').count()).toBe(1);
    expect(await page.locator('[data-testid="player-collapse-lab"]:visible').count()).toBe(1);

    // Verify left syllabus starts expanded
    const initialSpineW = await page.evaluate(
      () => document.getElementById('xj-left-spine')?.getBoundingClientRect().width ?? 0,
    );
    expect(initialSpineW, 'Left syllabus should start expanded before AI tutor opens').toBeGreaterThanOrEqual(200);

    // 1. Open AI 助教 via top-right T3 Code toggle -> auto-collapses #xj-left-spine & flex-pushes with ZERO overlap
    const tutorToggle = page.locator('#xj-sticky-header [data-testid="topbar-tutor-sidebar-toggle"]').first();
    await tutorToggle.click();
    await page.waitForTimeout(600);

    await expect(page.locator('[data-testid="player-s3-drawer"]').first()).toBeVisible({ timeout: 10_000 });

    const threeColGeo = await page.evaluate(() => {
      const spine = document.getElementById('xj-left-spine');
      const reading = document.querySelector('[data-testid="spatial-reading-pane"]') as HTMLElement | null;
      const lab = document.querySelector('[data-testid="spatial-lab-cabin"]') as HTMLElement | null;
      const tutor = document.querySelector('[data-testid="player-s3-drawer"]') as HTMLElement | null;
      const topbar = document.querySelector('[data-testid="runtime-deck-topbar"]') as HTMLElement | null;
      if (!reading || !lab || !tutor || !topbar) return null;
      const sRect = spine ? spine.getBoundingClientRect() : { width: 0 };
      const rRect = reading.getBoundingClientRect();
      const lRect = lab.getBoundingClientRect();
      const tRect = tutor.getBoundingClientRect();
      const topbarRect = topbar.getBoundingClientRect();
      const tabs = Array.from(topbar.querySelectorAll<HTMLElement>('[role="tab"]')).map((el) => {
        const b = el.getBoundingClientRect();
        return {
          text: (el.textContent || '').trim(),
          clipped: el.scrollWidth > el.clientWidth + 1 || b.right > topbarRect.right + 1 || b.width < 20,
        };
      });
      return {
        spineWidth: sRect.width,
        readingRight: rRect.right,
        readingWidth: rRect.width,
        labLeft: lRect.left,
        labRight: lRect.right,
        labWidth: lRect.width,
        tutorLeft: tRect.left,
        tutorRight: tRect.right,
        tutorWidth: tRect.width,
        tutorPosition: getComputedStyle(tutor).position,
        overflowX: document.documentElement.scrollWidth > window.innerWidth + 1,
        tabs,
      };
    });

    expect(threeColGeo, '3-column geometry must resolve').not.toBeNull();
    expect(threeColGeo!.spineWidth, 'Left syllabus must auto-collapse when lab + tutor both open').toBeLessThanOrEqual(1);
    expect(threeColGeo!.tutorPosition, 'TutorDrawer must flex-push, NOT position: fixed').not.toBe('fixed');
    expect(threeColGeo!.readingRight, 'Reading pane must not overlap lab').toBeLessThanOrEqual(threeColGeo!.labLeft + 2);
    expect(threeColGeo!.labRight, 'Lab must not overlap AI Tutor drawer').toBeLessThanOrEqual(threeColGeo!.tutorLeft + 2);
    expect(threeColGeo!.labWidth, 'Middle Obsidian lab width must be >= 680px').toBeGreaterThanOrEqual(680);
    expect(threeColGeo!.overflowX, 'Zero horizontal overflow in 3-col mode').toBe(false);
    expect(threeColGeo!.tabs.length, 'All 6 Obsidian tabs must render').toBe(6);
    for (const tab of threeColGeo!.tabs) {
      expect(tab.clipped, `Obsidian tab "${tab.text}" must be unclipped`).toBe(false);
    }

    await capturePair(page, '12-player-3col-push-no-overlap.png');

    // 2. Click 收起题面 -> reading hides, lab widens >= 1020px, zero overlap with tutor, 查看题面 visible
    await page.locator('[data-testid="player-collapse-prose"]').first().click();
    await page.waitForTimeout(450);

    await expect(page.locator('[data-testid="spatial-reading-pane"]').first()).toBeHidden({ timeout: 5_000 });
    await expect(page.locator('[data-testid="player-expand-prose"]').first()).toBeVisible({ timeout: 5_000 });
    expect(await page.locator('[data-testid="player-expand-prose"]:visible').count()).toBe(1);

    const maxLabGeo = await page.evaluate(() => {
      const lab = document.querySelector('[data-testid="spatial-lab-cabin"]') as HTMLElement | null;
      const tutor = document.querySelector('[data-testid="player-s3-drawer"]') as HTMLElement | null;
      if (!lab || !tutor) return null;
      const lRect = lab.getBoundingClientRect();
      const tRect = tutor.getBoundingClientRect();
      return {
        labWidth: lRect.width,
        labRight: lRect.right,
        tutorLeft: tRect.left,
        overflowX: document.documentElement.scrollWidth > window.innerWidth + 1,
      };
    });
    expect(maxLabGeo).not.toBeNull();
    expect(maxLabGeo!.labWidth, 'Maximized lab with AI Tutor open must be >= 1020px').toBeGreaterThanOrEqual(1020);
    expect(maxLabGeo!.labRight, 'Maximized lab must not overlap AI Tutor').toBeLessThanOrEqual(maxLabGeo!.tutorLeft + 2);
    expect(maxLabGeo!.overflowX, 'Zero horizontal overflow in max-lab + tutor mode').toBe(false);

    await capturePair(page, '13-player-max-lab-plus-tutor.png');

    // Restore prose and close AI 助教 -> left syllabus auto-restores cleanly (>= 200px)
    await page.locator('[data-testid="player-expand-prose"]').first().click();
    await page.waitForTimeout(300);
    await expect(page.locator('[data-testid="spatial-reading-pane"]').first()).toBeVisible({ timeout: 5_000 });

    await tutorToggle.click();
    await page.waitForTimeout(600);
    await expect(page.locator('[data-testid="player-s3-drawer"]').first()).toBeHidden({ timeout: 5_000 });
    const restoredSpineW = await page.evaluate(
      () => document.getElementById('xj-left-spine')?.getBoundingClientRect().width ?? 0,
    );
    expect(restoredSpineW, 'Left syllabus must auto-restore when AI tutor closes').toBeGreaterThanOrEqual(200);
    console.log(
      `[Scheme A] 3col(spine=${Math.round(threeColGeo!.spineWidth)}, read=${Math.round(threeColGeo!.readingWidth)}, lab=${Math.round(threeColGeo!.labWidth)}, tutor=${Math.round(threeColGeo!.tutorWidth)}) -> maxLab=${Math.round(maxLabGeo!.labWidth)} -> restoredSpine=${Math.round(restoredSpineW)}`,
    );
    expect(pageErrors).toEqual([]);
  });
});
