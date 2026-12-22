import { test, expect, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const AUTH_USER = process.env.AISECEDU_ADMIN_USER || process.env.AISECEDU_TEACHER_USER || 'develop-maintainer';
const AUTH_PASS = process.env.AISECEDU_ADMIN_PASS || process.env.AISECEDU_TEACHER_PASS || '';
const CAPTURE_DIR = process.env.AISECEDU_CAPTURE_DIR || '';

async function ensureLogin(page: Page, targetPath = '/student') {
  const probe = await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  if (probe && probe.url().includes('/login')) {
    if (!AUTH_PASS) {
      throw new Error('AISECEDU_ADMIN_PASS or AISECEDU_TEACHER_PASS is required to authenticate against /login');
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

async function discoverLabModule(page: Page): Promise<{
  dojoRef: string;
  moduleId: string;
  challengeId: string | null;
}> {
  const knownCandidates = [
    { dojoRef: 'ollydbg-practice~003a97d0', moduleId: 'reverse-debugging' },
    { dojoRef: 'ollydbg-practice~003a97d0', moduleId: 'secure-coding' },
  ];
  for (const cand of knownCandidates) {
    const sylRes = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/learning/syllabus-progress/${encodeURIComponent(cand.dojoRef)}`,
    );
    if (sylRes.status === 200) {
      const modules: any[] = sylRes.body?.modules || sylRes.body?.data?.modules || [];
      const found = modules.find((m) => String(m?.id || '') === cand.moduleId);
      const items: any[] = Array.isArray(found?.items) ? found.items : [];
      const labItem = items.find((it) => it?.itemType === 'challenge' || it?.type === 'challenge' || it?.challengeId);
      if (found) {
        return {
          dojoRef: cand.dojoRef,
          moduleId: cand.moduleId,
          challengeId: labItem ? String(labItem.itemId || labItem.id || labItem.challengeId || '') : null,
        };
      }
    }
  }

  const dojosRes = await apiJson(page, 'GET', '/pwncollege_api/v1/dojos');
  const dojos: any[] = dojosRes.body?.dojos || dojosRes.body?.data?.dojos || [];
  const candidates = dojos.map((d) => String(d?.id || d?.reference_id || '')).filter(Boolean);

  for (const dojoRef of candidates.slice(0, 10)) {
    const sylRes = await apiJson(
      page,
      'GET',
      `/pwncollege_api/v1/learning/syllabus-progress/${encodeURIComponent(dojoRef)}`,
    );
    const modules: any[] = sylRes.body?.modules || sylRes.body?.data?.modules || [];
    for (const mod of modules) {
      const items: any[] = Array.isArray(mod?.items) ? mod.items : [];
      const labItem = items.find((it) => it?.itemType === 'challenge' || it?.type === 'challenge' || it?.challengeId);
      if (mod?.id && labItem) {
        return {
          dojoRef,
          moduleId: String(mod.id),
          challengeId: String(labItem.itemId || labItem.id || labItem.challengeId || ''),
        };
      }
    }
    if (modules[0]?.id) {
      return {
        dojoRef,
        moduleId: String(modules[0].id),
        challengeId: null,
      };
    }
  }

  const resume = await apiJson(page, 'GET', '/pwncollege_api/v1/learning/resume-state');
  const nextItem = resume.body?.nextItem || resume.body?.data?.nextItem;
  return {
    dojoRef: String(nextItem?.dojoRef || candidates[0] || 'intro'),
    moduleId: String(nextItem?.moduleId || '0'),
    challengeId: nextItem?.itemId ? String(nextItem.itemId) : null,
  };
}

async function maybeCapture(page: Page, filename: string) {
  if (!CAPTURE_DIR) return;
  fs.mkdirSync(CAPTURE_DIR, { recursive: true });
  await page.screenshot({ path: path.join(CAPTURE_DIR, filename), fullPage: false });
}

test.describe('AISecEdu Remote Desktop & Simulation 1000x — G-RD-01 ~ G-RD-20 Gates', () => {
  test.setTimeout(150_000);
  test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

  test('G-RD-01, G-RD-12, G-RD-17, G-RD-18, G-RD-19: Backend API contracts, Trust L3 anti-forgery & static redlines', async ({
    page,
  }) => {
    await ensureLogin(page, '/student');
    const { dojoRef, moduleId, challengeId } = await discoverLabModule(page);

    const checkpointsRes = await apiJson(page, 'GET', '/pwncollege_api/v1/workspace/checkpoints');
    expect([200, 400, 403, 404, 409]).toContain(checkpointsRes.status);
    if (checkpointsRes.status === 200) {
      expect(checkpointsRes.body?.success).toBe(true);
      const cpData = checkpointsRes.body?.data || checkpointsRes.body;
      expect(Array.isArray(cpData?.checkpoints)).toBe(true);
      expect(cpData?.quotaLimit).toBe(3);
    }

    const filebridgeAuth = await apiJson(page, 'GET', '/pwncollege_api/v1/workspace/policy/filebridge-auth');
    expect([200, 403, 409]).toContain(filebridgeAuth.status);

    const forgedPolicyClaim = await apiJson(
      page,
      'GET',
      '/pwncollege_api/v1/workspace/policy/filebridge-auth?policyClaim=forged.invalid.token',
    );
    expect(forgedPolicyClaim.status, 'Forged workspace policy claim must be rejected with 403').toBe(403);

    const prewarmRes = await apiJson(page, 'POST', '/pwncollege_api/v1/workspace/prewarm', {
      dojo: dojoRef,
      module: moduleId,
      challenge: challengeId || '0',
    });
    expect(prewarmRes.status).not.toBe(500);
    expect([200, 202, 400, 404, 429]).toContain(prewarmRes.status);

    const forgedEvidence = await apiJson(page, 'POST', '/pwncollege_api/v1/simulations/runs/999999/evidence', {
      actionId: 'patch_binary',
      evidence: { artifact: 'work/method1.exe' },
    });
    expect(forgedEvidence.status, 'Browser-forged Trust L3 simulation evidence must be rejected with 403').toBe(403);

    const embedRes = await page.goto(`${BASE_URL}/workspace?embed=1`, { waitUntil: 'domcontentloaded' });
    expect(embedRes?.status()).toBeLessThan(500);
    const embedHtml = await page.content();
    expect(embedHtml).not.toContain('127.0.0.1');
    expect(embedHtml).not.toMatch(/postMessage\s*\([^)]*["']\*["']/);
    expect(embedHtml).toContain('data-xj-ui="v4"');
    expect(embedHtml).toContain('data-xj-embed="true"');

    const embedAudit = await page.evaluate(() => {
      const iframe = document.querySelector('#workspace-iframe') as HTMLIFrameElement | null;
      const src = iframe?.getAttribute('src') || '';
      const emojiButtons = Array.from(document.querySelectorAll('button')).filter((btn) =>
        /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(btn.textContent || ''),
      );
      return {
        hasPlaintextPasswordInSrc: /[?&]password=[^&]+/i.test(src),
        emojiButtonCount: emojiButtons.length,
        hasReconnectOverlay: Boolean(document.querySelector('#workspace-reconnect-frost, .xj-reconnect-frost')),
      };
    });
    expect(embedAudit.hasPlaintextPasswordInSrc).toBe(false);
    expect(embedAudit.emojiButtonCount).toBe(0);
    await maybeCapture(page, '03-workspace-embed-clean.png');
  });

  test('G-RD-04, G-RD-08, G-RD-09, G-RD-10, G-RD-15, G-RD-16, G-RD-17, G-RD-18, G-RD-20: UnifiedLearningPlayer 4-state layout, 6-modality deck, softkeys, IME, Executable Prose & CyberCanvasStage', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    page.on('pageerror', (err) => consoleErrors.push(err.message));

    await ensureLogin(page, '/student');
    const { dojoRef, moduleId, challengeId } = await discoverLabModule(page);
    const moduleUrl = challengeId
      ? `${BASE_URL}/${encodeURIComponent(dojoRef)}/${encodeURIComponent(moduleId)}/${encodeURIComponent(challengeId)}`
      : `${BASE_URL}/${encodeURIComponent(dojoRef)}/${encodeURIComponent(moduleId)}`;
    await page.goto(moduleUrl, { waitUntil: 'domcontentloaded' });

    const playerRoot = page.locator('[data-testid="unified-learning-player"]');
    await expect(playerRoot).toBeVisible({ timeout: 20_000 });

    const tokensAndSpine = await page.evaluate(() => {
      const rootStyle = getComputedStyle(document.documentElement);
      return {
        zPip: rootStyle.getPropertyValue('--cgpt-z-pip').trim(),
        zCinema: rootStyle.getPropertyValue('--cgpt-z-cinema').trim(),
        zCinemaHud: rootStyle.getPropertyValue('--cgpt-z-cinema-hud').trim(),
        mainCount: document.querySelectorAll('main').length,
        hasLeftSpine: Boolean(document.getElementById('xj-left-spine')),
        duplicateOutline: document.querySelectorAll('.xj-player-outline').length,
      };
    });
    expect(tokensAndSpine.zPip).toBe('35');
    expect(tokensAndSpine.zCinema).toBe('55');
    expect(tokensAndSpine.zCinemaHud).toBe('65');
    expect(tokensAndSpine.mainCount).toBe(1);
    expect(tokensAndSpine.hasLeftSpine).toBe(true);
    expect(tokensAndSpine.duplicateOutline).toBe(0);

    const labSidebarLinks = page.locator('#xj-left-spine a[data-xj-item-id], #xj-left-spine nav a[href*="/reverse-debugging/"]');
    const itemCount = await labSidebarLinks.count();
    for (let i = 0; i < Math.min(itemCount, 12); i++) {
      const hasProseEntity = (await page.locator('.xj-prose [data-xj-prose-entity]').count()) > 0;
      const launchVisible = await page.locator('[data-testid="player-launch-lab"], [data-testid="runtime-deck-topbar"]').first().isVisible().catch(() => false);
      if (hasProseEntity && launchVisible) break;
      await labSidebarLinks.nth(i).click();
      await page.waitForTimeout(300);
    }

    const proseEntity = page.locator('.xj-prose [data-xj-prose-entity]').first();
    await expect(proseEntity).toBeVisible({ timeout: 5_000 });
    await proseEntity.click();
    const proseToolbar = page.locator('[data-testid="executable-prose-toolbar"]');
    await expect(proseToolbar).toBeVisible({ timeout: 5_000 });
    const proseToolbarAudit = await proseToolbar.evaluate((el) => {
      const buttons = Array.from(el.querySelectorAll('button'));
      return {
        buttonCount: buttons.length,
        hasEmoji: buttons.some((b) => /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(b.textContent || '')),
        hasSvg: buttons.every((b) => Boolean(b.querySelector('svg'))),
      };
    });
    expect(proseToolbarAudit.buttonCount).toBeGreaterThanOrEqual(1);
    expect(proseToolbarAudit.buttonCount).toBeLessThanOrEqual(3);
    expect(proseToolbarAudit.hasEmoji).toBe(false);
    expect(proseToolbarAudit.hasSvg).toBe(true);
    await page.keyboard.press('Escape');
    await expect(proseToolbar).toBeHidden({ timeout: 3_000 });

    const deckTopbar = page.locator('[data-testid="runtime-deck-topbar"]');
    const openWorkspaceBtn = page.locator('[data-testid="player-open-workspace"]');
    if (!(await deckTopbar.isVisible().catch(() => false))) {
      if (await openWorkspaceBtn.isVisible().catch(() => false)) {
        await openWorkspaceBtn.click();
        await page.waitForTimeout(400);
      }
    }
    if (!(await deckTopbar.isVisible().catch(() => false))) {
      const launchBtn = page.locator('[data-testid="player-launch-lab"]');
      if (await launchBtn.isVisible().catch(() => false)) {
        await launchBtn.click();
        await page.waitForTimeout(1200);
      }
    }

    if (await deckTopbar.isVisible().catch(() => false)) {
      await maybeCapture(page, '01-split-focus-executable-prose.png');

      const deckMetrics = await page.evaluate(() => {
        const topbar = document.querySelector('[data-testid="runtime-deck-topbar"]') as HTMLElement | null;
        const deck = topbar?.closest('[data-xj-deck="runtime"], [data-xj-isolate="runtime"]') as HTMLElement | null;
        const iframe = deck?.querySelector('iframe') as HTMLIFrameElement | null;
        const allowAttr = iframe?.getAttribute('allow') || '';
        const visibleSelects = Array.from(document.querySelectorAll('select')).filter((s) => {
          const st = getComputedStyle(s);
          const r = s.getBoundingClientRect();
          return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
        });
        const emojiBtns = Array.from(deck?.querySelectorAll('button') || []).filter((b) =>
          /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(b.textContent || ''),
        );
        return {
          topbarHeight: topbar ? Math.round(topbar.getBoundingClientRect().height) : 0,
          deckHeight: deck ? Math.round(deck.getBoundingClientRect().height) : 0,
          allowAttr,
          hasAllowFullscreen: Boolean(iframe && (iframe.hasAttribute('allowfullscreen') || allowAttr.includes('fullscreen'))),
          visibleSelectCount: visibleSelects.length,
          emojiBtnCount: emojiBtns.length,
        };
      });
      expect(deckMetrics.topbarHeight).toBeGreaterThanOrEqual(30);
      expect(deckMetrics.topbarHeight).toBeLessThanOrEqual(42);
      expect(deckMetrics.allowAttr).toContain('clipboard-read');
      expect(deckMetrics.allowAttr).toContain('clipboard-write');
      expect(deckMetrics.allowAttr).toContain('fullscreen');
      expect(deckMetrics.hasAllowFullscreen).toBe(true);
      expect(deckMetrics.visibleSelectCount).toBe(0);
      expect(deckMetrics.emojiBtnCount).toBe(0);

      const tabClipCheck = await page.evaluate(() => {
        const tablist = document.querySelector('[data-testid="runtime-deck-topbar"] [role="tablist"]') as HTMLElement | null;
        if (!tablist) return { ok: false, clipped: ['missing-tablist'] };
        const listRect = tablist.getBoundingClientRect();
        const clipped: string[] = [];
        for (const tabId of ['desktop', 'terminal', 'editor', 'simulation', 'files', 'grader']) {
          const el = tablist.querySelector(`[data-testid="runtime-tab-${tabId}"]`) as HTMLElement | null;
          if (!el) {
            clipped.push(`${tabId}:missing`);
            continue;
          }
          const r = el.getBoundingClientRect();
          if (r.width < 10 || r.right > listRect.right + 1.5 || r.left < listRect.left - 1.5) {
            clipped.push(`${tabId}:right=${Math.round(r.right)}>listRight=${Math.round(listRect.right)}`);
          }
        }
        return { ok: clipped.length === 0, clipped };
      });
      expect(tabClipCheck.clipped, 'All 6 runtime deck tabs must be 100% visible without clipping at 1440x900').toEqual([]);

      const softkeyBar = page.locator('[data-testid="runtime-softkey-bar"]');
      const toolsMenuBtn = page.locator('[data-testid="runtime-tools-menu-btn"]');
      await expect(toolsMenuBtn).toBeVisible({ timeout: 5_000 });
      expect(
        await softkeyBar.isVisible().catch(() => false),
        'Debug softkey bar must be collapsed (0px) by default',
      ).toBe(false);

      await toolsMenuBtn.click();
      const toolsPopover = page.locator('[data-testid="runtime-tools-popover"]');
      await expect(toolsPopover).toBeVisible({ timeout: 3_000 });
      await page.locator('[data-testid="runtime-softkeys-toggle-btn"]').click();
      await expect(softkeyBar).toBeVisible({ timeout: 3_000 });
      await page.keyboard.press('Escape');
      await expect(toolsPopover).toBeHidden({ timeout: 3_000 });

      const barH = await softkeyBar.evaluate((el) => Math.round(el.getBoundingClientRect().height));
      expect(barH).toBeLessThanOrEqual(38);
      const focusTarget = page.locator('[data-testid="player-flag-input"], [data-testid="runtime-tools-menu-btn"]').first();
      if (await focusTarget.isVisible().catch(() => false)) {
        await focusTarget.focus();
        const firstSoftkey = softkeyBar.locator('button[data-testid^="softkey-"]').first();
        await firstSoftkey.click();
        const keptFocus = await focusTarget.evaluate((el) => document.activeElement === el);
        expect(keptFocus, 'Clicking magnetic debug softkey must not steal activeElement focus').toBe(true);
      }

      // Collapse softkeys back to default clean state before subsequent checks
      await toolsMenuBtn.click();
      await expect(toolsPopover).toBeVisible({ timeout: 3_000 });
      await page.locator('[data-testid="runtime-softkeys-toggle-btn"]').click();
      await expect(softkeyBar).toBeHidden({ timeout: 3_000 });

      await page.locator('[data-testid="runtime-network-capsule"]').click();
      const netPopover = page.locator('[data-testid="runtime-network-popover"]');
      await expect(netPopover).toBeVisible({ timeout: 3_000 });
      const crispOption = netPopover.locator('[data-testid="runtime-display-mode-select"] [data-option="crisp-integer"]');
      await crispOption.click();
      await expect(netPopover.locator('[data-testid="runtime-display-mode-select"]')).toHaveAttribute(
        'data-value',
        'crisp-integer',
      );
      const popoverSelectCount = await netPopover.locator('select:visible').count();
      expect(popoverSelectCount, 'Network/display popover must use zero native <select>').toBe(0);
      const popoverTruncated = await netPopover.evaluate((el) => {
        const btns = Array.from(el.querySelectorAll<HTMLElement>('button[role="radio"]'));
        return btns
          .filter((b) => b.scrollWidth > b.clientWidth + 1)
          .map((b) => `${(b.textContent || '').trim()} (${b.scrollWidth}>${b.clientWidth})`);
      });
      expect(popoverTruncated, 'Display/quality radio labels must have zero ellipsis truncation').toEqual([]);
      await maybeCapture(page, '02-runtime-deck-softkeys-network-checkpoints.png');
      await page.keyboard.press('Escape');
      await expect(netPopover).toBeHidden({ timeout: 3_000 });

      await toolsMenuBtn.click();
      await expect(toolsPopover).toBeVisible({ timeout: 3_000 });
      await page.locator('[data-testid="runtime-ime-btn"]').click();
      const imePod = page.locator('[data-testid="runtime-ime-pod"]');
      await expect(imePod).toBeVisible({ timeout: 3_000 });
      const imeInput = page.locator('[data-testid="runtime-ime-input"]');
      const sampleCjk = '断点：0x00401014！中文测试';
      await imeInput.fill(sampleCjk);
      await expect(imeInput).toHaveValue(sampleCjk);
      await page.keyboard.press('Escape');
      await expect(imePod).toBeHidden({ timeout: 3_000 });

      await toolsMenuBtn.click();
      await expect(toolsPopover).toBeVisible({ timeout: 3_000 });
      await page.locator('[data-testid="runtime-checkpoints-btn"]').click();
      const cpPopover = page.locator('[data-testid="runtime-checkpoints-popover"]');
      await expect(cpPopover).toBeVisible({ timeout: 3_000 });
      await expect(page.locator('[data-testid="checkpoint-create-btn"]')).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(cpPopover).toBeHidden({ timeout: 3_000 });

      const pipBtn = page.locator('[data-testid="runtime-pip-btn"]');
      if (await pipBtn.isVisible().catch(() => false)) {
        await pipBtn.click();
        await page.waitForTimeout(250);
        await expect(page.locator('[data-testid="spatial-lab-layout"]')).toHaveAttribute('data-spatial-mode', 'LivePiP');
        const restoreBtn = page.locator('[data-testid="live-pip-restore-btn"]');
        if (await restoreBtn.isVisible().catch(() => false)) {
          await restoreBtn.click();
          await page.waitForTimeout(250);
        } else {
          const splitSwitch = page.locator('[data-testid="spatial-mode-switcher"] button').first();
          if (await splitSwitch.isVisible().catch(() => false)) {
            await splitSwitch.click();
            await page.waitForTimeout(250);
          }
        }
      }

      const cinemaBtn = page.locator('[data-testid="runtime-cinema-btn"]');
      if (await cinemaBtn.isVisible().catch(() => false)) {
        await cinemaBtn.click();
        await page.waitForTimeout(250);
        await expect(page.locator('[data-testid="spatial-lab-layout"]')).toHaveAttribute(
          'data-spatial-mode',
          'CinemaFocus',
        );
        const cinemaHud = page.locator('[data-testid="cinema-magnetic-hud"]');
        await expect(cinemaHud).toBeVisible({ timeout: 3_000 });
        const hudAudit = await cinemaHud.evaluate((el) => {
          const btns = Array.from(el.querySelectorAll('button'));
          return {
            count: btns.length,
            hasEmoji: btns.some((b) => /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(b.textContent || '')),
          };
        });
        expect(hudAudit.count).toBeLessThanOrEqual(5);
        expect(hudAudit.hasEmoji).toBe(false);
        await page.locator('[data-testid="cinema-hud-exit"]').click();
        await page.waitForTimeout(250);
      }

      const escapeTiming = await page.evaluate(async () => {
        const t0 = performance.now();
        window.postMessage({ channel: 'xuanjia:console-v2', type: 'runtime-escape', source: 'gate-test' }, location.origin);
        await new Promise((r) => setTimeout(r, 40));
        const topbar = document.querySelector('[data-testid="player-host-topbar"]');
        const focusedTopbar = Boolean(
          topbar && (document.activeElement === topbar || topbar.contains(document.activeElement)),
        );
        return { elapsed: performance.now() - t0, focusedTopbar };
      });
      expect(escapeTiming.focusedTopbar, 'Dual-layer Shift+Esc runtime-escape must focus player host topbar').toBe(true);

      await page.locator('[data-testid="runtime-tab-simulation"]').click();
      await page.waitForTimeout(350);
      expect(page.url()).not.toMatch(/\/workspace(?:\?|$)/);
      await expect(page.locator('[data-testid="cyber-canvas-stage"]')).toBeVisible({ timeout: 5_000 });
      await maybeCapture(page, '04-simulation-cyber-canvas.png');

      await page.locator('[data-testid="runtime-tab-desktop"]').click();
    }

    const tutorAttachBtn = page.locator('[data-testid="tutor-attach-lab-btn"]');
    if (await tutorAttachBtn.isVisible().catch(() => false)) {
      await tutorAttachBtn.click();
      await expect(page.locator('[data-testid="tutor-attach-menu"]')).toBeVisible({ timeout: 3_000 });
      const attachEmoji = await page
        .locator('[data-testid="tutor-attach-menu"] button')
        .evaluateAll((btns) => btns.some((b) => /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(b.textContent || '')));
      expect(attachEmoji).toBe(false);
      await page.keyboard.press('Escape');
    }

    expect(consoleErrors, `Uncaught pageerrors on ${moduleUrl}: ${consoleErrors.join('; ')}`).toEqual([]);
  });
});
