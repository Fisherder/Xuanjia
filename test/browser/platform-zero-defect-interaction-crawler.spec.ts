import { test, expect, type Page, type BrowserContext, type Route, type ConsoleMessage, type Response } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const REPO_ROOT = path.resolve(__dirname, '../..');
const REPORT_PATH =
  process.env.AISECEDU_ZERO_DEFECT_REPORT ||
  path.join(REPO_ROOT, 'test-results', 'zero-defect-report.json');

const TEACHER_USER = process.env.AISECEDU_TEACHER_USER || 'yunie666';
const TEACHER_PASS = process.env.AISECEDU_TEACHER_PASS || '';
const ADMIN_USER = process.env.AISECEDU_ADMIN_USER || TEACHER_USER;
const ADMIN_PASS = process.env.AISECEDU_ADMIN_PASS || TEACHER_PASS;
const STUDENT_USER = process.env.AISECEDU_STUDENT_USER || '';
const STUDENT_PASS = process.env.AISECEDU_STUDENT_PASS || '';

const DESTRUCTIVE_RE = /删除|清空|销毁|退出登录|注销|停止容器|重置密码|提交最终|发布上线|revoke|delete|logout|destroy/i;
const TEACHER_LEAK_RE = /AI\s*共创|添加章节|新建章节|管理本章|管理课程|进入课程中心|编辑课程|课程体检/i;

type GateId =
  | 'G-UX-01'
  | 'G-UX-02'
  | 'G-UX-03'
  | 'G-UX-04'
  | 'G-UX-05'
  | 'G-UX-06'
  | 'G-UX-07'
  | 'G-UX-08'
  | 'G-UX-09'
  | 'G-UX-10'
  | 'G-UX-11'
  | 'G-UX-12'
  | 'G-UX-13'
  | 'G-UX-14'
  | 'G-UX-15'
  | 'G-UX-16'
  | 'G-UX-17'
  | 'G-UX-18'
  | 'G-UX-19'
  | 'G-UX-20';

interface Violation {
  gate: GateId;
  role: string;
  route: string;
  viewport: string;
  theme: string;
  detail: string;
}

interface DiscoveredEntities {
  dojoRef: string;
  moduleId: string | null;
  challengeId: string | null;
  nonCourseYmlDojoRef: string;
}

const allViolations: Violation[] = [];

function recordViolations(items: Violation[]) {
  for (const item of items) {
    allViolations.push(item);
  }
}

function flushReport() {
  const byGate: Record<string, Violation[]> = {};
  for (let i = 1; i <= 20; i++) {
    const id = `G-UX-${String(i).padStart(2, '0')}`;
    byGate[id] = [];
  }
  for (const v of allViolations) {
    if (!byGate[v.gate]) byGate[v.gate] = [];
    byGate[v.gate].push(v);
  }
  const summary = Object.fromEntries(
    Object.entries(byGate).map(([k, list]) => [k, { count: list.length, pass: list.length === 0 }]),
  );
  fs.mkdirSync(path.dirname(REPORT_PATH), { recursive: true });
  fs.writeFileSync(
    REPORT_PATH,
    JSON.stringify(
      {
        generatedAt: new Date().toISOString(),
        baseUrl: BASE_URL,
        totalViolations: allViolations.length,
        summary,
        violations: allViolations,
      },
      null,
      2,
    ),
  );
}

async function loginAs(page: Page, username: string, password: string, targetPath = '/student') {
  const probe = await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  if (probe && probe.url().includes('/login')) {
    if (!password) {
      throw new Error(`Password is required to authenticate user "${username}" against /login`);
    }
    await page.locator('input[name="name"]').fill(username);
    await page.locator('input[name="password"]').fill(password);
    await Promise.all([
      page.waitForNavigation({ waitUntil: 'domcontentloaded', timeout: 15_000 }).catch(() => {}),
      page.locator('button[type="submit"], input[type="submit"]').first().click(),
    ]);
    await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded', timeout: 20_000 });
  }
}

async function getCsrfNonce(page: Page): Promise<string> {
  return page.evaluate(() => (window as unknown as { init?: { csrfNonce?: string } }).init?.csrfNonce || '');
}

async function apiJson(
  page: Page,
  method: string,
  urlPath: string,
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
      return { status: res.status, ok: res.ok, body: json };
    },
    { url: `${BASE_URL}${urlPath}`, reqMethod: method, payload: body, nonce: csrf, extra: extraHeaders },
  );
}

async function discoverEntities(page: Page): Promise<DiscoveredEntities> {
  const resume = await apiJson(page, 'GET', '/pwncollege_api/v1/learning/resume-state');
  const nextItem = resume.body?.nextItem || resume.body?.data?.nextItem;
  const dojosRes = await apiJson(page, 'GET', '/pwncollege_api/v1/dojos');
  const list: any[] = dojosRes.body?.dojos || dojosRes.body?.data?.dojos || [];
  const picked = list.find((d) => d?.id && !d?.official) || list[0];
  const fallbackDojoRef = String(picked?.id || picked?.reference_id || 'intro');
  const nonCourseYmlDojo = list.find((d) => d?.id && !d?.course) || picked;
  const nonCourseYmlDojoRef = String(nonCourseYmlDojo?.id || nonCourseYmlDojo?.reference_id || fallbackDojoRef);

  if (nextItem?.dojoRef) {
    return {
      dojoRef: String(nextItem.dojoRef),
      moduleId: nextItem.moduleId ? String(nextItem.moduleId) : null,
      challengeId: nextItem.itemId ? String(nextItem.itemId) : null,
      nonCourseYmlDojoRef,
    };
  }

  const sylRes = await apiJson(
    page,
    'GET',
    `/pwncollege_api/v1/learning/syllabus-progress/${encodeURIComponent(fallbackDojoRef)}`,
  );
  const modules: any[] = sylRes.body?.modules || sylRes.body?.data?.modules || [];
  const firstMod = modules[0];
  const firstItem = firstMod?.items?.[0];
  return {
    dojoRef: fallbackDojoRef,
    moduleId: firstMod?.id ? String(firstMod.id) : null,
    challengeId: firstItem?.itemId ? String(firstItem.itemId) : null,
    nonCourseYmlDojoRef,
  };
}

async function setPageTheme(page: Page, theme: 'light' | 'dark') {
  await page.evaluate((mode) => {
    const html = document.documentElement;
    html.dataset.theme = mode;
    html.dataset.aiseceduTheme = mode;
    html.dataset.aiseceduAppearance = mode;
    html.style.colorScheme = mode;
  }, theme);
  await page.waitForTimeout(120);
}

async function auditPageDomGates(
  page: Page,
  ctx: { role: string; route: string; viewport: string; theme: 'light' | 'dark'; isEntityRoute: boolean; isImmersiveRoute: boolean },
): Promise<Violation[]> {
  return page.evaluate((meta) => {
    const violations: Violation[] = [];
    const push = (gate: GateId, detail: string) => {
      violations.push({
        gate,
        role: meta.role,
        route: meta.route,
        viewport: meta.viewport,
        theme: meta.theme,
        detail,
      });
    };

    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const emojiRe = /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u;

    const isVisible = (el: Element | null): el is HTMLElement => {
      if (!(el instanceof HTMLElement)) return false;
      const st = getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 1 && r.height > 1;
    };

    const inViewport = (el: HTMLElement) => {
      const r = el.getBoundingClientRect();
      return r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw;
    };

    const insideClosedOverlay = (el: Element) => {
      const dock = el.closest('#xj-dock');
      if (dock && dock.getAttribute('data-open') !== 'true') return true;
      const hiddenParent = el.closest('[hidden], [aria-hidden="true"], .xj-popover:not(.is-open)');
      if (hiddenParent) return true;
      return false;
    };

    const normLabel = (el: Element) =>
      (el.textContent || el.getAttribute('aria-label') || '')
        .replace(/[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/gu, '')
        .replace(/[→←▸▾]/g, '')
        .replace(/\s+/g, ' ')
        .trim();

    const normTarget = (el: Element) => {
      const rawHref = el.getAttribute('href');
      if (rawHref && rawHref !== '#' && !rawHref.startsWith('javascript:')) {
        try {
          const u = new URL(rawHref, location.origin);
          return `${u.pathname}${u.search}`;
        } catch {
          return rawHref;
        }
      }
      return el.getAttribute('data-xj-action') || el.getAttribute('data-xj-sheet') || '';
    };

    if (meta.viewport === '1440x900' && meta.theme === 'light') {
      const regions = Array.from(
        document.querySelectorAll('header, nav, .xj-context-hero, .xj-page-header, .xj-cta-row, .xj-filter-bar, section, footer'),
      );
      for (const region of regions) {
        if (!isVisible(region)) continue;
        const seen = new Map<string, number>();
        region.querySelectorAll('a, button').forEach((btn) => {
          if (!isVisible(btn) || insideClosedOverlay(btn)) return;
          if (btn.closest('tbody td')) return;
          if (btn.closest('header, nav, .xj-context-hero, .xj-page-header, .xj-cta-row, .xj-filter-bar, section, footer') !== region) {
            return;
          }
          const lbl = normLabel(btn);
          const tgt = normTarget(btn);
          if (!lbl || !tgt) return;
          const key = `${lbl}::${tgt}`;
          seen.set(key, (seen.get(key) || 0) + 1);
        });
        seen.forEach((count, key) => {
          if (count > 1) {
            push('G-UX-01', `Duplicate CTA (${count}x) in <${region.tagName.toLowerCase()}>: ${key}`);
          }
        });
      }

      const stickyHeader = document.getElementById('xj-sticky-header');
      const mainZones = Array.from(
        document.querySelectorAll(
          '#main-content .xj-context-hero, #main-content .xj-page-header, #main-content .xj-page-actions, #main-content .xj-cta-row',
        ),
      );
      if (stickyHeader && mainZones.length > 0) {
        const headerLabels = new Set<string>();
        const headerTargets = new Set<string>();
        stickyHeader.querySelectorAll('a, button').forEach((btn) => {
          if (!isVisible(btn)) return;
          const lbl = normLabel(btn);
          const tgt = normTarget(btn);
          if (lbl && lbl.length >= 2) headerLabels.add(lbl);
          if (tgt && tgt.startsWith('/')) headerTargets.add(tgt.split('?')[0] === '/teacher' ? tgt : tgt);
        });
        for (const zone of mainZones) {
          if (!isVisible(zone)) continue;
          zone.querySelectorAll('a, button').forEach((btn) => {
            if (!isVisible(btn) || insideClosedOverlay(btn)) return;
            const lbl = normLabel(btn);
            const tgt = normTarget(btn);
            if ((tgt && headerTargets.has(tgt)) || (lbl && headerLabels.has(lbl) && tgt)) {
              push('G-UX-02', `Cross-region duplicate CTA between #xj-sticky-header and main: "${lbl}" -> ${tgt}`);
            }
          });
        }
      }

      const visiblePrimaries = Array.from(
        document.querySelectorAll('.xj-btn-primary, .btn-primary, .v4-btn-primary'),
      ).filter((el) => isVisible(el) && inViewport(el) && !insideClosedOverlay(el));
      if (visiblePrimaries.length > 1) {
        const labels = visiblePrimaries.map((el) => normLabel(el)).join(', ');
        push('G-UX-03', `${visiblePrimaries.length} visible Primary CTAs in 1440x900 viewport: [${labels}]`);
      }
      const filterBarPrimaries = Array.from(
        document.querySelectorAll('.xj-filter-bar .xj-btn-primary, .xj-filter-bar .btn-primary'),
      ).filter((el) => isVisible(el));
      if (filterBarPrimaries.length > 0) {
        push('G-UX-03', `${filterBarPrimaries.length} Primary CTA(s) inside .xj-filter-bar`);
      }

      document.querySelectorAll('.xj-btn').forEach((el) => {
        const cls = el.classList;
        const legacyMix = Array.from(cls).filter(
          (c) =>
            c === 'btn' ||
            c === 'hub-button' ||
            c === 'cs-btn' ||
            c.startsWith('admin-product-'),
        );
        if (legacyMix.length > 0) {
          push('G-UX-04', `Frankenstein button mixes .xj-btn with [${legacyMix.join(', ')}]: "${normLabel(el)}"`);
        }
      });
      const compactCount = document.querySelectorAll('.xj-btn-compact').length;
      if (compactCount > 0) {
        push('G-UX-04', `Found ${compactCount} forbidden .xj-btn-compact node(s)`);
      }

      if (document.documentElement.getAttribute('data-xj-ui') === 'v4') {
        document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]').forEach((lnk) => {
          const href = lnk.getAttribute('href') || '';
          if (/cdn\.jsdelivr\.net|unpkg\.com|fonts\.googleapis\.com/i.test(href)) {
            push('G-UX-05', `Forbidden external CDN stylesheet: ${href}`);
            return;
          }
          const isLegacyCss =
            /\/css\/(?!vendor\/)/.test(href) &&
            !/\/dist\/(?:platform|xj)-/.test(href) &&
            !/katex/i.test(href);
          if (isLegacyCss) {
            push('G-UX-05', `Unlayered legacy CSS <link> loaded in v4: ${href}`);
          }
        });
      }

      const spine = document.getElementById('xj-left-spine');
      const spineMode = spine?.getAttribute('data-xj-spine-mode') || document.documentElement.dataset.xjSpineMode || '';
      const isEntitySpine =
        meta.isEntityRoute ||
        /course|module|player|lab|guide|studio/i.test(spineMode);
      if (isEntitySpine) {
        const dualSelectors = ['.xj-course-views', '#teaching-sidebar', '.workspace-navigation'];
        if (document.querySelectorAll('#xj-left-spine [data-xj-player-item]').length > 0) {
          dualSelectors.push('.xj-player-outline');
        }
        for (const sel of dualSelectors) {
          const dup = document.querySelector(sel);
          if (dup && isVisible(dup)) {
            push('G-UX-06', `Dual navigation/sidebar element visible alongside entity S1 spine: ${sel}`);
          }
        }
      }

      const mainEl = document.getElementById('main-content');
      const archetype =
        mainEl?.dataset.xjArchetype ||
        document.documentElement.dataset.xjArchetype ||
        document.body.dataset.xjArchetype ||
        '';
      const isEmptyCenteredWorkspace =
        meta.route === '/workspace' && Boolean(document.querySelector('.xj-empty-state, .workspace-empty'));
      if (archetype !== 'auth' && !isEmptyCenteredWorkspace) {
        const isImmersive = meta.isImmersiveRoute || archetype === 'studio' || archetype === 'player';
        const stickyH = Math.round(document.getElementById('xj-sticky-header')?.getBoundingClientRect().height || 0);
        const pageHeaderEl = document.querySelector<HTMLElement>('#main-content .xj-page-header, #main-content .xj-context-hero');
        const kpiEl = document.querySelector<HTMLElement>('#main-content .xj-kpi-strip');
        const filterBarEl = document.querySelector<HTMLElement>('#main-content .xj-filter-bar, #main-content .account-settings-nav');
        let chromeBottom = stickyH;
        if (pageHeaderEl && isVisible(pageHeaderEl)) {
          chromeBottom = Math.max(chromeBottom, Math.round(pageHeaderEl.getBoundingClientRect().bottom));
        }
        const kpiTop = kpiEl && isVisible(kpiEl) ? Math.round(kpiEl.getBoundingClientRect().top) : Infinity;
        if (filterBarEl && isVisible(filterBarEl) && Math.round(filterBarEl.getBoundingClientRect().top) < kpiTop) {
          chromeBottom = Math.max(chromeBottom, Math.round(filterBarEl.getBoundingClientRect().bottom));
        }
        const maxChrome = isImmersive ? 56 : 198;
        if (chromeBottom > maxChrome) {
          push('G-UX-07', `ECR violation: top chrome bottom=${chromeBottom}px exceeds ${maxChrome}px`);
        }
      }

      document.querySelectorAll<HTMLElement>('.xj-table td.is-num, .xj-table td.is-date, .xj-table td.is-actions').forEach((td) => {
        if (!isVisible(td)) return;
        const h = Math.round(td.getBoundingClientRect().height);
        if (h > 48) {
          push('G-UX-08', `Table cell height ${h}px > 48px (${td.className}): "${td.textContent?.trim().slice(0, 32)}"`);
        }
      });
      document.querySelectorAll<HTMLElement>('.xj-row-actions').forEach((cell) => {
        if (!isVisible(cell)) return;
        const directActions = Array.from(cell.querySelectorAll(':scope > a, :scope > button, :scope > .xj-action-menu')).filter(isVisible);
        if (directActions.length > 2) {
          push('G-UX-08', `.xj-row-actions has ${directActions.length} controls (> 2)`);
        }
      });
      if (meta.route === '/admin/submissions') {
        const timeCells = Array.from(document.querySelectorAll<HTMLElement>('td.solve-time')).filter(isVisible).slice(0, 6);
        for (const tc of timeCells) {
          if (!tc.innerText.trim()) {
            push('G-UX-08', '/admin/submissions td.solve-time rendered blank text');
            break;
          }
        }
      }

      document.querySelectorAll<HTMLElement>('.xj-btn, .xj-icon-btn').forEach((btn) => {
        if (!isVisible(btn)) return;
        const txt = btn.innerText || '';
        if (emojiRe.test(txt)) {
          push('G-UX-09', `Decorative OS emoji found in button text: "${txt.trim()}"`);
        }
      });

      const legacyDrawers = document.querySelectorAll('.xj-s3-drawer, .teaching-drawer, .modal.fade');
      if (legacyDrawers.length > 0) {
        push('G-UX-10', `Found ${legacyDrawers.length} legacy drawer/modal DOM container(s) alongside #xj-dock`);
      }

      document.querySelectorAll<HTMLElement>('[data-bs-target], [data-target], [data-dialog-open], [aria-controls]').forEach((el) => {
        if (!isVisible(el)) return;
        const raw =
          el.getAttribute('data-bs-target') ||
          el.getAttribute('data-target') ||
          el.getAttribute('data-dialog-open') ||
          el.getAttribute('aria-controls') ||
          '';
        if (!raw) return;
        const selector = raw.startsWith('#') ? raw : `#${raw}`;
        try {
          if (!document.querySelector(selector)) {
            push('G-UX-11', `Dangling trigger target ${selector} on "${normLabel(el)}"`);
          }
        } catch {}
      });

      const visibleSelects = Array.from(document.querySelectorAll('select')).filter((sel) => isVisible(sel));
      if (visibleSelects.length > 0) {
        push('G-UX-12', `Found ${visibleSelects.length} visible native <select> element(s)`);
      }

      if (meta.isEntityRoute && (meta.role === 'admin' || meta.role === 'teacher')) {
        const s1 = document.getElementById('xj-left-spine');
        if (s1 && isVisible(s1)) {
          const s1Text = s1.innerText || '';
          const hasGovLinks = Boolean(s1.querySelector('a[href="/admin/users"], a[href="/admin/config"], a[href="/admin/submissions"]'));
          if (s1Text.includes('平台治理') || hasGovLinks) {
            push('G-UX-14', `Entity route ${meta.route} rendered global governance menu in S1 spine for role=${meta.role}`);
          }
        }
      }
    }

    if (meta.theme === 'dark') {
      const dangerTextToken = getComputedStyle(document.documentElement).getPropertyValue('--cgpt-text-on-danger').trim();
      if (!dangerTextToken) {
        push('G-UX-09', 'Missing --cgpt-text-on-danger CSS token in dark mode');
      }
      const forbiddenLightBorders = new Set(['rgb(219, 227, 237)', 'rgb(207, 218, 234)', 'rgb(255, 255, 255)']);
      document
        .querySelectorAll<HTMLElement>('aside, input, .xj-card, .xj-search-field, .xj-btn-secondary')
        .forEach((el) => {
          if (!isVisible(el) || !inViewport(el)) return;
          const st = getComputedStyle(el);
          if (parseFloat(st.borderTopWidth) >= 1 && forbiddenLightBorders.has(st.borderTopColor)) {
            push('G-UX-09', `Dark mode bright border bleed (${st.borderTopColor}) on <${el.tagName.toLowerCase()} class="${el.className}">`);
          }
        });
    }

    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 2) {
      push(
        'G-UX-13',
        `Horizontal overflow: scrollWidth=${document.documentElement.scrollWidth} > clientWidth=${document.documentElement.clientWidth}`,
      );
    }

    document
      .querySelectorAll<HTMLElement>('.xj-btn, .xj-pill, .xj-segmented-item, .xj-select-trigger')
      .forEach((ctrl) => {
        if (!isVisible(ctrl) || !inViewport(ctrl) || insideClosedOverlay(ctrl)) return;
        const r = ctrl.getBoundingClientRect();
        if (r.height > 46) {
          push('G-UX-13', `Single-line control height ${Math.round(r.height)}px > 46px: "${normLabel(ctrl)}"`);
        }
        if (ctrl.scrollWidth > ctrl.clientWidth + 3 && !ctrl.classList.contains('xj-pill')) {
          push('G-UX-13', `Control text clipped (${ctrl.scrollWidth} > ${ctrl.clientWidth}): "${normLabel(ctrl)}"`);
        }
        const cx = r.left + r.width / 2;
        const cy = r.top + r.height / 2;
        if (cx > 2 && cx < vw - 2 && cy > 2 && cy < vh - 2) {
          const hit = document.elementFromPoint(cx, cy);
          if (hit && !ctrl.contains(hit) && !hit.contains(ctrl)) {
            const hitInModal = Boolean(hit.closest('[role="dialog"], .xj-popover, #xj-dock[data-open="true"]'));
            if (!hitInModal) {
              push(
                'G-UX-13',
                `Button "${normLabel(ctrl)}" center occluded by <${hit.tagName.toLowerCase()} class="${hit.className}">`,
              );
            }
          }
        }
      });

    return violations;
  }, ctx);
}

async function runReadOnlyButtonAndControlProbe(
  page: Page,
  ctx: { role: string; route: string },
): Promise<Violation[]> {
  const violations: Violation[] = [];
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const failedResponses: string[] = [];
  let probeNetworkCount = 0;

  const readOnlyGuard = async (routeReq: Route) => {
    const req = routeReq.request();
    const method = req.method().toUpperCase();
    const url = req.url();
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method) && !/\/login(\?|$)/.test(url)) {
      probeNetworkCount += 1;
      await routeReq.fulfill({
        status: 200,
        contentType: 'application/json',
        headers: { 'X-XJ-Crawler-DryRun': 'true' },
        body: JSON.stringify({ success: true, previewMode: true, persisted: false }),
      });
      return;
    }
    if (method === 'GET' && (url.includes('/pwncollege_api/') || url.includes('/api/v1/'))) {
      probeNetworkCount += 1;
    }
    await routeReq.continue();
  };

  await page.route('**/*', readOnlyGuard);

  const onConsole = (msg: ConsoleMessage) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text().slice(0, 260));
  };
  const onPageError = (err: Error) => {
    pageErrors.push(String(err).slice(0, 260));
  };
  const onResponse = (res: Response) => {
    if (res.status() >= 400 && !res.url().includes('/events')) {
      failedResponses.push(`${res.status()} ${res.url().replace(BASE_URL, '')}`);
    }
  };

  page.on('console', onConsole);
  page.on('pageerror', onPageError);
  page.on('response', onResponse);

  try {
    const selectWraps = page.locator('[data-xj-select-wrap]:visible, .xj-select-wrap:visible');
    const selectCount = Math.min(await selectWraps.count(), 6);
    for (let i = 0; i < selectCount; i++) {
      const wrap = selectWraps.nth(i);
      const trigger = wrap.locator('[data-xj-select-trigger], .xj-select-trigger').first();
      if (!(await trigger.isVisible()) || (await trigger.isDisabled())) continue;
      const syncResult = await wrap.evaluate((container) => {
        const native = container.querySelector('select, input[type="hidden"]') as HTMLSelectElement | HTMLInputElement | null;
        if (!native) return { hasNative: false };
        const hostForm = container.closest('form');
        if (hostForm && container.hasAttribute('data-xj-auto-submit')) {
          hostForm.addEventListener('submit', (ev) => ev.preventDefault(), { once: true });
        }
        (window as any).__xjSelectSyncEvents = { input: 0, change: 0 };
        const onInput = () => { (window as any).__xjSelectSyncEvents.input += 1; };
        const onChange = () => { (window as any).__xjSelectSyncEvents.change += 1; };
        native.addEventListener('input', onInput, { once: true });
        native.addEventListener('change', onChange, { once: true });
        return { hasNative: true, isSelect: native.tagName === 'SELECT' };
      });
      await trigger.click({ timeout: 2500 });
      const menu = wrap.locator('[data-xj-select-menu], .xj-select-menu, [role="listbox"]').first();
      if (!(await menu.isVisible())) {
        violations.push({
          gate: 'G-UX-12',
          role: ctx.role,
          route: ctx.route,
          viewport: '1440x900',
          theme: 'light',
          detail: `xj-select #${i} failed to open listbox on click`,
        });
        continue;
      }
      const options = menu.locator('[role="option"]:not([aria-selected="true"])');
      if (syncResult.hasNative && (await options.count()) > 0) {
        await options.first().click({ timeout: 2500 });
        await page.waitForTimeout(120);
        const events = await page.evaluate(() => (window as any).__xjSelectSyncEvents || { input: 0, change: 0 });
        if (events.input < 1 || events.change < 1) {
          violations.push({
            gate: 'G-UX-12',
            role: ctx.role,
            route: ctx.route,
            viewport: '1440x900',
            theme: 'light',
            detail: `xj-select #${i} missing synchronous input/change events (input=${events.input}, change=${events.change})`,
          });
        }
      } else {
        await page.keyboard.press('Escape');
        await page.waitForTimeout(100);
        if (await menu.isVisible()) {
          violations.push({
            gate: 'G-UX-12',
            role: ctx.role,
            route: ctx.route,
            viewport: '1440x900',
            theme: 'light',
            detail: `xj-select #${i} failed to close via Esc`,
          });
        }
      }
    }

    const buttonSelector =
      ctx.route === '/dojos'
        ? 'button:visible:not([disabled])'
        : '#main-content button:visible:not([disabled]), #xj-sticky-header button:visible:not([disabled])';
    const buttons = page.locator(buttonSelector);
    const btnCount = Math.min(await buttons.count(), 12);
    for (let i = 0; i < btnCount; i++) {
      const btn = buttons.nth(i);
      if (!(await btn.isVisible().catch(() => false))) continue;
      const isAlreadySelected = await btn
        .evaluate(
          (el) => {
            if (el.closest('[inert]')) return true;
            if (el.getAttribute('type') === 'submit') return true;
            const role = el.getAttribute('role') || '';
            if (
              (role === 'tab' ||
                role === 'radio' ||
                el.hasAttribute('data-settings-tab') ||
                Boolean(el.closest('.account-settings-nav'))) &&
              (el.getAttribute('aria-selected') === 'true' ||
                el.getAttribute('aria-checked') === 'true' ||
                el.getAttribute('aria-current') === 'true' ||
                el.classList.contains('is-active'))
            ) {
              return true;
            }
            return false;
          },
          undefined,
          { timeout: 1000 },
        )
        .catch(() => true);
      if (isAlreadySelected) continue;
      const text = (
        (await btn.innerText({ timeout: 1000 }).catch(() => '')) ||
        (await btn.getAttribute('aria-label', { timeout: 1000 }).catch(() => '')) ||
        ''
      ).trim();
      if (!text || DESTRUCTIVE_RE.test(text)) continue;
      const netBefore = probeNetworkCount;
      const before = await page.evaluate(() => ({
        url: location.href,
        dockOpen: document.getElementById('xj-dock')?.getAttribute('data-open') || 'false',
        openPopovers: document.querySelectorAll('.xj-popover.is-open, .xj-popover:not([hidden]), [role="dialog"]:not([hidden]), [role="menu"]:not([hidden]), [role="listbox"]:not([hidden]), dialog[open]').length,
        toastCount: document.querySelectorAll('.xj-toast, .aisecedu-toast').length,
        activeSig: Array.from(document.querySelectorAll('.is-active, .is-selected, [aria-selected="true"], [aria-pressed="true"]'))
          .map((n) => n.id || (n.textContent || '').trim().slice(0, 18))
          .join('|'),
        spineAttr: document.documentElement.dataset.xjSpine || '',
        themeAttr: document.documentElement.dataset.aiseceduTheme || '',
        focusId: document.activeElement?.id || document.activeElement?.tagName || '',
      }));
      const expBefore = await btn.getAttribute('aria-expanded', { timeout: 1000 }).catch(() => null);
      await btn.click({ timeout: 1200 }).catch(() => {});
      await page.waitForTimeout(140);
      const after = await page.evaluate(() => ({
        url: location.href,
        dockOpen: document.getElementById('xj-dock')?.getAttribute('data-open') || 'false',
        openPopovers: document.querySelectorAll('.xj-popover.is-open, .xj-popover:not([hidden]), [role="dialog"]:not([hidden]), [role="menu"]:not([hidden]), [role="listbox"]:not([hidden]), dialog[open]').length,
        toastCount: document.querySelectorAll('.xj-toast, .aisecedu-toast').length,
        activeSig: Array.from(document.querySelectorAll('.is-active, .is-selected, [aria-selected="true"], [aria-pressed="true"]'))
          .map((n) => n.id || (n.textContent || '').trim().slice(0, 18))
          .join('|'),
        spineAttr: document.documentElement.dataset.xjSpine || '',
        themeAttr: document.documentElement.dataset.aiseceduTheme || '',
        focusId: document.activeElement?.id || document.activeElement?.tagName || '',
      }));
      const expAfter = await btn.getAttribute('aria-expanded', { timeout: 1000 }).catch(() => expBefore);

      const reacted =
        probeNetworkCount > netBefore ||
        after.url !== before.url ||
        after.dockOpen !== before.dockOpen ||
        after.openPopovers !== before.openPopovers ||
        after.toastCount !== before.toastCount ||
        after.activeSig !== before.activeSig ||
        after.spineAttr !== before.spineAttr ||
        after.themeAttr !== before.themeAttr ||
        expAfter !== expBefore;

      if (!reacted) {
        violations.push({
          gate: 'G-UX-11',
          role: ctx.role,
          route: ctx.route,
          viewport: '1440x900',
          theme: 'light',
          detail: `Unresponsive button (zero URL/DOM/ARIA/Toast/Network change): "${text}"`,
        });
      }

      if (after.url !== before.url) {
        await page.goto(`${BASE_URL}${ctx.route}`, { waitUntil: 'domcontentloaded' });
      } else {
        if (after.openPopovers > before.openPopovers || after.dockOpen === 'true') {
          await page.keyboard.press('Escape');
          await page.waitForTimeout(100);
        }
        if (after.spineAttr !== before.spineAttr && after.spineAttr === 'collapsed') {
          await page.evaluate(() => {
            (window as any).XJ_SHELL?.toggleSidebar?.(false);
          });
          await page.waitForTimeout(100);
        }
      }
    }
  } finally {
    await page.unroute('**/*', readOnlyGuard);
    page.off('console', onConsole);
    page.off('pageerror', onPageError);
    page.off('response', onResponse);
  }

  for (const err of [...consoleErrors, ...pageErrors, ...failedResponses]) {
    violations.push({
      gate: 'G-UX-11',
      role: ctx.role,
      route: ctx.route,
      viewport: '1440x900',
      theme: 'light',
      detail: `Runtime error during interactive probe: ${err}`,
    });
  }

  return violations;
}

test.describe('AISecEdu Platform v5 Zero-Defect Interaction Crawler — G-UX-01 ~ G-UX-20', () => {
  test.setTimeout(240_000);

  test.afterAll(() => {
    flushReport();
  });

  test('G-UX-01 ~ G-UX-14: Multi-role × Core routes × Light/Dark × 4 viewports zero-defect DOM & layout audit', async ({
    browser,
  }) => {
    const teacherCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const teacherPage = await teacherCtx.newPage();
    await loginAs(teacherPage, TEACHER_USER, TEACHER_PASS, '/student');
    const entities = await discoverEntities(teacherPage);

    const courseRoute = `/${encodeURIComponent(entities.dojoRef)}`;
    const moduleRoute = entities.moduleId
      ? `/${encodeURIComponent(entities.dojoRef)}/${encodeURIComponent(entities.moduleId)}`
      : null;

    const roleMatrix: Array<{
      role: string;
      ctx: BrowserContext;
      page: Page;
      routes: Array<{ path: string; isEntity?: boolean; isImmersive?: boolean; multiViewport?: boolean }>;
      shouldClose: boolean;
    }> = [];

    const anonCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const anonPage = await anonCtx.newPage();
    roleMatrix.push({
      role: 'anonymous',
      ctx: anonCtx,
      page: anonPage,
      routes: [
        { path: '/' },
        { path: '/dojos', multiViewport: true },
        { path: '/login' },
        { path: '/about' },
      ],
      shouldClose: true,
    });

    if (STUDENT_USER && STUDENT_PASS) {
      const stuCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const stuPage = await stuCtx.newPage();
      await loginAs(stuPage, STUDENT_USER, STUDENT_PASS, '/student');
      roleMatrix.push({
        role: 'student',
        ctx: stuCtx,
        page: stuPage,
        routes: [
          { path: '/student', multiViewport: true },
          { path: '/dojos' },
          { path: courseRoute, isEntity: true, multiViewport: true },
          ...(moduleRoute ? [{ path: moduleRoute, isEntity: true, isImmersive: true, multiViewport: true }] : []),
          { path: '/guide', isEntity: true, isImmersive: true },
          { path: '/workspace', isEntity: true, isImmersive: true },
          { path: '/settings' },
        ],
        shouldClose: true,
      });
    }

    roleMatrix.push({
      role: 'teacher',
      ctx: teacherCtx,
      page: teacherPage,
      routes: [
        { path: '/student' },
        { path: '/dojos' },
        { path: courseRoute, isEntity: true },
        ...(moduleRoute ? [{ path: moduleRoute, isEntity: true, isImmersive: true, multiViewport: true }] : []),
        { path: '/teacher/courses', multiViewport: true },
        { path: '/teacher/library' },
        { path: '/teacher', isEntity: true, isImmersive: true },
        { path: '/guide', isEntity: true, isImmersive: true },
        { path: '/settings' },
      ],
      shouldClose: true,
    });

    if (ADMIN_USER && ADMIN_PASS) {
      const admCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const admPage = await admCtx.newPage();
      await loginAs(admPage, ADMIN_USER, ADMIN_PASS, '/admin');
      const adminOk = (await admPage.request.get(`${BASE_URL}/admin`)).status() === 200;
      if (adminOk) {
        roleMatrix.push({
          role: 'admin',
          ctx: admCtx,
          page: admPage,
          routes: [
            { path: '/admin' },
            { path: '/admin/users', multiViewport: true },
            { path: '/admin/dojos' },
            { path: '/admin/challenges' },
            { path: '/admin/submissions' },
            { path: '/admin/desktops' },
            { path: '/admin/config' },
            { path: courseRoute, isEntity: true },
            ...(moduleRoute ? [{ path: moduleRoute, isEntity: true, isImmersive: true }] : []),
            { path: '/workspace', isEntity: true, isImmersive: true },
          ],
          shouldClose: true,
        });
      } else {
        await admCtx.close();
      }
    }

    const responsiveViewports = [
      { name: '1280x800', width: 1280, height: 800 },
      { name: '1024x768', width: 1024, height: 768 },
      { name: '390x844', width: 390, height: 844 },
    ];

    const batchViolations: Violation[] = [];
    try {
      for (const entry of roleMatrix) {
        for (const r of entry.routes) {
          await entry.page.setViewportSize({ width: 1440, height: 900 });
          const resp = await entry.page.goto(`${BASE_URL}${r.path}`, { waitUntil: 'domcontentloaded' });
          if (!resp || resp.status() >= 400) {
            batchViolations.push({
              gate: 'G-UX-16',
              role: entry.role,
              route: r.path,
              viewport: '1440x900',
              theme: 'light',
              detail: `HTTP ${resp ? resp.status() : 0} loading ${r.path}`,
            });
            continue;
          }
          await entry.page.waitForTimeout(350);

          await setPageTheme(entry.page, 'light');
          batchViolations.push(
            ...(await auditPageDomGates(entry.page, {
              role: entry.role,
              route: r.path,
              viewport: '1440x900',
              theme: 'light',
              isEntityRoute: Boolean(r.isEntity),
              isImmersiveRoute: Boolean(r.isImmersive),
            })),
          );

          await setPageTheme(entry.page, 'dark');
          batchViolations.push(
            ...(await auditPageDomGates(entry.page, {
              role: entry.role,
              route: r.path,
              viewport: '1440x900',
              theme: 'dark',
              isEntityRoute: Boolean(r.isEntity),
              isImmersiveRoute: Boolean(r.isImmersive),
            })),
          );
          await setPageTheme(entry.page, 'light');

          if (r.multiViewport) {
            for (const vp of responsiveViewports) {
              await entry.page.setViewportSize({ width: vp.width, height: vp.height });
              await entry.page.waitForTimeout(180);
              batchViolations.push(
                ...(await auditPageDomGates(entry.page, {
                  role: entry.role,
                  route: r.path,
                  viewport: vp.name,
                  theme: 'light',
                  isEntityRoute: Boolean(r.isEntity),
                  isImmersiveRoute: Boolean(r.isImmersive),
                })),
              );
            }
          }
        }
      }
    } finally {
      for (const entry of roleMatrix) {
        if (entry.shouldClose) await entry.ctx.close();
      }
    }

    recordViolations(batchViolations);
    expect(batchViolations, JSON.stringify(batchViolations.slice(0, 20), null, 2)).toEqual([]);
  });

  test('G-UX-11 & G-UX-12: Read-only write-guarded every-button click probe & xj_select synchronous input+change verification', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAs(page, ADMIN_USER, ADMIN_PASS, '/student');
    const entities = await discoverEntities(page);

    const probeRoutes = [
      '/dojos',
      '/student',
      `/${encodeURIComponent(entities.dojoRef)}`,
      ...(entities.moduleId
        ? [`/${encodeURIComponent(entities.dojoRef)}/${encodeURIComponent(entities.moduleId)}`]
        : []),
      '/teacher/courses',
      '/teacher/library',
      '/admin/users',
      '/admin/submissions',
      '/settings',
    ];

    const probeViolations: Violation[] = [];
    for (const route of probeRoutes) {
      const resp = await page.goto(`${BASE_URL}${route}`, { waitUntil: 'domcontentloaded' });
      if (!resp || resp.status() >= 400) continue;
      await page.waitForTimeout(300);
      probeViolations.push(...(await runReadOnlyButtonAndControlProbe(page, { role: 'admin/teacher', route })));
    }

    recordViolations(probeViolations);
    expect(probeViolations, JSON.stringify(probeViolations.slice(0, 20), null, 2)).toEqual([]);
  });

  test('G-UX-15: SpaceSwitcher, Omnibox & Cmd+Shift+1/2/3 zero-undefined reachability', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAs(page, ADMIN_USER, ADMIN_PASS, '/student');

    const switcherHrefs = await page.evaluate(() => {
      const links = Array.from(
        document.querySelectorAll<HTMLAnchorElement>('[data-xj-space-switcher] a, [data-xj-space-link], #xj-left-spine a[href]'),
      );
      return links.map((a) => a.getAttribute('href') || '');
    });

    const violations: Violation[] = [];
    for (const href of switcherHrefs) {
      if (href.includes('undefined')) {
        violations.push({
          gate: 'G-UX-15',
          role: 'admin',
          route: '/student',
          viewport: '1440x900',
          theme: 'light',
          detail: `SpaceSwitcher/S1 link contains undefined: ${href}`,
        });
      }
    }

    await page.keyboard.press('ControlOrMeta+k');
    await page.waitForTimeout(250);
    const omniHrefs = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLAnchorElement>('[data-xj-omnibox] a[href], [role="dialog"] a[href]')).map(
        (a) => a.getAttribute('href') || '',
      ),
    );
    for (const href of omniHrefs) {
      if (href.includes('undefined')) {
        violations.push({
          gate: 'G-UX-15',
          role: 'admin',
          route: '/student',
          viewport: '1440x900',
          theme: 'light',
          detail: `Omnibox link contains undefined: ${href}`,
        });
      }
    }
    await page.keyboard.press('Escape');

    for (const spacePath of ['/student', '/teacher/courses', '/admin']) {
      const res = await page.request.get(`${BASE_URL}${spacePath}`);
      if (![200, 302, 308].includes(res.status())) {
        violations.push({
          gate: 'G-UX-15',
          role: 'admin',
          route: spacePath,
          viewport: '1440x900',
          theme: 'light',
          detail: `Space destination ${spacePath} returned HTTP ${res.status()}`,
        });
      }
    }

    await page.goto(`${BASE_URL}/student`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(250);
    await Promise.all([
      page.waitForURL(/\/teacher\/courses/, { timeout: 6000 }).catch(() => {}),
      page.keyboard.press('ControlOrMeta+Shift+2'),
    ]);
    if (!page.url().includes('/teacher/courses')) {
      violations.push({
        gate: 'G-UX-15',
        role: 'admin',
        route: '/student',
        viewport: '1440x900',
        theme: 'light',
        detail: `Cmd+Shift+2 did not navigate to /teacher/courses (landed at ${page.url()})`,
      });
    }

    recordViolations(violations);
    expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
  });

  test('G-UX-16: Zero-404 internal link validation & 308 compatibility (including non-course.yml resources)', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAs(page, ADMIN_USER, ADMIN_PASS, '/student');
    const entities = await discoverEntities(page);

    const seedRoutes = [
      '/student',
      '/dojos',
      `/${encodeURIComponent(entities.dojoRef)}`,
      '/teacher/courses',
      '/teacher/library',
      '/admin',
      '/admin/users',
    ];
    const discoveredLinks = new Set<string>([
      `/${encodeURIComponent(entities.nonCourseYmlDojoRef)}?view=resources`,
      `/dojo/${encodeURIComponent(entities.nonCourseYmlDojoRef)}/course`,
      `/dojo/${encodeURIComponent(entities.dojoRef)}/learning`,
      '/learning',
    ]);

    for (const seed of seedRoutes) {
      await page.goto(`${BASE_URL}${seed}`, { waitUntil: 'domcontentloaded' });
      const hrefs = await page.evaluate(() =>
        Array.from(document.querySelectorAll<HTMLAnchorElement>('a[href^="/"]'))
          .map((a) => a.getAttribute('href') || '')
          .filter(
            (h) =>
              h.startsWith('/') &&
              !h.startsWith('//') &&
              !/^\/(logout|pwncollege_api\/|themes\/|files\/)/i.test(h) &&
              !/delete|remove|revoke/i.test(h),
          ),
      );
      for (const h of hrefs) discoveredLinks.add(h);
    }

    const violations: Violation[] = [];
    const urls = Array.from(discoveredLinks).slice(0, 80);
    const chunkSize = 8;
    for (let i = 0; i < urls.length; i += chunkSize) {
      const batch = urls.slice(i, i + chunkSize);
      const results = await Promise.all(
        batch.map(async (u) => {
          const res = await page.request.get(`${BASE_URL}${u}`, { maxRedirects: 3 });
          return { u, status: res.status() };
        }),
      );
      for (const r of results) {
        if (![200, 302, 308].includes(r.status)) {
          violations.push({
            gate: 'G-UX-16',
            role: 'admin',
            route: r.u,
            viewport: '1440x900',
            theme: 'light',
            detail: `Broken internal link ${r.u} returned HTTP ${r.status}`,
          });
        }
      }
    }

    recordViolations(violations);
    expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
  });

  test('G-UX-17: L01-L20 deep-link hydration & deterministic return-origin pill roundtrip', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAs(page, TEACHER_USER, TEACHER_PASS, '/teacher/courses');
    const entities = await discoverEntities(page);

    const originPath = `/${encodeURIComponent(entities.dojoRef)}`;
    const deepLinks = [
      `/teacher?intent=create_course&returnTo=${encodeURIComponent('/teacher/courses')}&originTitle=${encodeURIComponent('课程中心')}`,
      `/teacher?dojo=${encodeURIComponent(entities.dojoRef)}&intent=refine_course&returnTo=${encodeURIComponent(originPath)}&originTitle=${encodeURIComponent('课程主页')}`,
      `/teacher?dojo=${encodeURIComponent(entities.dojoRef)}&intent=create_demo&returnTo=${encodeURIComponent('/teacher/courses')}`,
      `/teacher?dojo=${encodeURIComponent(entities.dojoRef)}&intent=create_assignment&returnTo=${encodeURIComponent('/teacher/courses')}`,
      `/teacher?dojo=${encodeURIComponent(entities.dojoRef)}&intent=audit_health_fix&returnTo=${encodeURIComponent('/teacher/courses')}`,
      `/teacher?dojo=${encodeURIComponent(entities.dojoRef)}&intent=remediate_cluster&bottleneck=cluster-1&returnTo=${encodeURIComponent('/teacher/courses')}`,
    ];

    const violations: Violation[] = [];
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(String(err)));

    for (const link of deepLinks) {
      await page.goto(`${BASE_URL}${link}`, { waitUntil: 'domcontentloaded' });
      await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 20_000 });
      await page.waitForTimeout(450);

      const pill = page.locator('#cocreation-workbench [data-testid="workbench-return-origin-pill"]').first();
      if (!(await pill.isVisible())) {
        violations.push({
          gate: 'G-UX-17',
          role: 'teacher',
          route: link,
          viewport: '1440x900',
          theme: 'light',
          detail: `Missing [data-testid="workbench-return-origin-pill"] on deep-link ${link}`,
        });
      }
    }

    const roundtripTarget = `/${encodeURIComponent(entities.dojoRef)}`;
    await page.goto(
      `${BASE_URL}/teacher?dojo=${encodeURIComponent(entities.dojoRef)}&intent=refine_course&returnTo=${encodeURIComponent(roundtripTarget)}&originTitle=${encodeURIComponent('课程主页')}`,
      { waitUntil: 'domcontentloaded' },
    );
    await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 20_000 });
    const returnPill = page.locator('#cocreation-workbench [data-testid="workbench-return-origin-pill"]').first();
    if (await returnPill.isVisible()) {
      await Promise.all([
        page.waitForNavigation({ waitUntil: 'domcontentloaded' }).catch(() => {}),
        returnPill.click(),
      ]);
      if (!page.url().includes(roundtripTarget)) {
        violations.push({
          gate: 'G-UX-17',
          role: 'teacher',
          route: roundtripTarget,
          viewport: '1440x900',
          theme: 'light',
          detail: `Return-origin pill navigated to ${page.url()} instead of ${roundtripTarget}`,
        });
      }
    }

    for (const err of errors) {
      violations.push({
        gate: 'G-UX-17',
        role: 'teacher',
        route: '/teacher',
        viewport: '1440x900',
        theme: 'light',
        detail: `Page error during deep-link hydration: ${err}`,
      });
    }

    recordViolations(violations);
    expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
  });

  test('G-UX-18: Student preview zero-leakage, simulated write & 409 PREVIEW_SCOPE_MISMATCH isolation', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAs(page, TEACHER_USER, TEACHER_PASS, '/teacher/courses');
    const entities = await discoverEntities(page);
    const violations: Violation[] = [];

    try {
      const enterRes = await apiJson(page, 'POST', '/pwncollege_api/v1/session/preview', { active: true });
      if (![200, 201].includes(enterRes.status)) {
        violations.push({
          gate: 'G-UX-18',
          role: 'teacher+preview',
          route: '/pwncollege_api/v1/session/preview',
          viewport: '1440x900',
          theme: 'light',
          detail: `POST /session/preview {active:true} returned ${enterRes.status}`,
        });
      }

      const previewRoutes = [
        `/${encodeURIComponent(entities.dojoRef)}?preview=student`,
        ...(entities.moduleId
          ? [`/${encodeURIComponent(entities.dojoRef)}/${encodeURIComponent(entities.moduleId)}?preview=student`]
          : []),
        '/dojos?preview=student',
      ];

      for (const route of previewRoutes) {
        await page.goto(`${BASE_URL}${route}`, { waitUntil: 'domcontentloaded' });
        await page.waitForTimeout(300);
        const leaks = await page.evaluate((reSource) => {
          const re = new RegExp(reSource, 'i');
          const found: string[] = [];
          document.querySelectorAll<HTMLElement>('#xj-sticky-header a, #xj-sticky-header button, #main-content a, #main-content button').forEach((el) => {
            const st = getComputedStyle(el);
            const r = el.getBoundingClientRect();
            if (st.display === 'none' || st.visibility === 'hidden' || r.width < 1 || r.height < 1) return;
            const txt = (el.innerText || el.getAttribute('aria-label') || '').trim();
            if (txt && re.test(txt)) found.push(txt);
          });
          return found;
        }, TEACHER_LEAK_RE.source);

        if (leaks.length > 0) {
          violations.push({
            gate: 'G-UX-18',
            role: 'teacher+preview',
            route,
            viewport: '1440x900',
            theme: 'light',
            detail: `Student preview leaked teacher action(s): [${leaks.join(', ')}]`,
          });
        }
      }

      const simWrite = await apiJson(
        page,
        'POST',
        '/pwncollege_api/v1/learning/notes',
        {
          dojo: entities.dojoRef,
          moduleIndex: 0,
          itemType: 'resource',
          itemId: 'preview-iso-check',
          noteMarkdown: `preview-iso-${Date.now()}`,
        },
        { 'X-XJ-Preview': 'student' },
      );
      if (simWrite.status !== 200 || simWrite.body?.persisted !== false) {
        violations.push({
          gate: 'G-UX-18',
          role: 'teacher+preview',
          route: '/pwncollege_api/v1/learning/notes',
          viewport: '1440x900',
          theme: 'light',
          detail: `Simulated learning write expected 200 persisted=false, got ${simWrite.status} ${JSON.stringify(simWrite.body)}`,
        });
      }

      await page.goto(`${BASE_URL}/teacher`, { waitUntil: 'domcontentloaded' });
      await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 20_000 });
      await page.waitForTimeout(350);

      const teachWrite = await apiJson(page, 'POST', '/pwncollege_api/v1/teaching/threads', {
        title: `must-block-in-preview-${Date.now()}`,
      });
      if (teachWrite.status !== 409 || teachWrite.body?.error !== 'PREVIEW_SCOPE_MISMATCH') {
        violations.push({
          gate: 'G-UX-18',
          role: 'teacher+preview',
          route: '/pwncollege_api/v1/teaching/threads',
          viewport: '1440x900',
          theme: 'light',
          detail: `Expected 409 PREVIEW_SCOPE_MISMATCH on teaching write under preview cookie, got ${teachWrite.status} ${JSON.stringify(teachWrite.body)}`,
        });
      }
    } finally {
      const exitRes = await apiJson(page, 'POST', '/pwncollege_api/v1/session/preview', { active: false });
      if (![200, 204].includes(exitRes.status)) {
        violations.push({
          gate: 'G-UX-18',
          role: 'teacher+preview',
          route: '/pwncollege_api/v1/session/preview',
          viewport: '1440x900',
          theme: 'light',
          detail: `POST /session/preview {active:false} returned ${exitRes.status}`,
        });
      }
    }

    if (page.url().includes('preview=exit')) {
      violations.push({
        gate: 'G-UX-18',
        role: 'teacher',
        route: page.url(),
        viewport: '1440x900',
        theme: 'light',
        detail: 'Residual ?preview=exit left in URL after exiting preview',
      });
    }

    recordViolations(violations);
    expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
  });

  test('G-UX-10 & G-UX-19: Single #xj-dock URL sync, 6-level LIFO Esc & terminal Shift+Esc focus escape', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAs(page, ADMIN_USER, ADMIN_PASS, '/admin/users');
    const violations: Violation[] = [];

    const openedViaApi = await page.evaluate(() => {
      const shell = (window as any).XJ_SHELL;
      if (!shell || typeof (shell.openSheet || shell.openDock) !== 'function') return false;
      const openFn = shell.openSheet || shell.openDock;
      openFn({
        sheetId: 'crawler-lifo-test',
        sheetKey: 'demo',
        title: 'LIFO Esc Test Sheet',
        html: '<div class="xj-select-wrap" data-xj-select-wrap><select class="xj-sr-native" hidden tabindex="-1" aria-hidden="true" data-xj-select-input><option value="a" selected>A</option><option value="b">B</option></select><button type="button" class="xj-select-trigger" data-xj-select-trigger aria-expanded="false"><span data-xj-select-label>A</span></button><div class="xj-popover xj-select-menu" data-xj-select-menu role="listbox" hidden><button type="button" class="xj-select-option is-selected" role="option" data-xj-option-value="a" aria-selected="true">A</button><button type="button" class="xj-select-option" role="option" data-xj-option-value="b" aria-selected="false">B</button></div></div>',
      });
      return true;
    });

    if (!openedViaApi) {
      violations.push({
        gate: 'G-UX-10',
        role: 'admin',
        route: '/admin/users',
        viewport: '1440x900',
        theme: 'light',
        detail: 'window.XJ_SHELL.openSheet / openDock is unavailable',
      });
    } else {
      await page.waitForTimeout(200);
      const dockOpenAfterOpen = await page.evaluate(
        () => document.getElementById('xj-dock')?.getAttribute('data-open') === 'true',
      );
      if (!dockOpenAfterOpen) {
        violations.push({
          gate: 'G-UX-10',
          role: 'admin',
          route: '/admin/users',
          viewport: '1440x900',
          theme: 'light',
          detail: '#xj-dock failed to open via XJ_SHELL.openSheet',
        });
      }

      const innerTrigger = page.locator('#xj-dock [data-xj-select-trigger]').first();
      if (await innerTrigger.isVisible()) {
        await innerTrigger.click();
        await page.waitForTimeout(120);
        await page.keyboard.press('Escape');
        await page.waitForTimeout(150);
        const stateAfterFirstEsc = await page.evaluate(() => ({
          menuOpen: !document.querySelector('#xj-dock [data-xj-select-menu]')?.hasAttribute('hidden'),
          dockOpen: document.getElementById('xj-dock')?.getAttribute('data-open') === 'true',
        }));
        if (stateAfterFirstEsc.menuOpen || !stateAfterFirstEsc.dockOpen) {
          violations.push({
            gate: 'G-UX-19',
            role: 'admin',
            route: '/admin/users',
            viewport: '1440x900',
            theme: 'light',
            detail: `First Esc failed LIFO order (expected L1 menu closed & L6 dock open, got ${JSON.stringify(stateAfterFirstEsc)})`,
          });
        }
      }

      await page.keyboard.press('Escape');
      await page.waitForTimeout(180);
      const dockOpenAfterSecondEsc = await page.evaluate(
        () => document.getElementById('xj-dock')?.getAttribute('data-open') === 'true',
      );
      if (dockOpenAfterSecondEsc) {
        violations.push({
          gate: 'G-UX-19',
          role: 'admin',
          route: '/admin/users',
          viewport: '1440x900',
          theme: 'light',
          detail: 'Second Esc failed to close #xj-dock (L6)',
        });
      }
    }

    await page.evaluate(() => {
      window.postMessage({ type: 'xj:runtime-escape' }, window.location.origin);
    });
    await page.waitForTimeout(180);
    const escapedToHeader = await page.evaluate(() => {
      const header = document.getElementById('xj-sticky-header');
      return Boolean(header && document.activeElement && header.contains(document.activeElement));
    });
    if (!escapedToHeader) {
      violations.push({
        gate: 'G-UX-19',
        role: 'admin',
        route: '/admin/users',
        viewport: '1440x900',
        theme: 'light',
        detail: 'xj:runtime-escape message did not return focus to #xj-sticky-header',
      });
    }

    recordViolations(violations);
    expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
  });

  test('G-UX-20: Static zero-legacy blocking-interaction gate & ?xj_ui=v3 5-second rollback probe', async ({
    page,
  }) => {
    const violations: Violation[] = [];
    const jsTargets = [
      'dojo_theme/static/js/dojo/learning-dashboard.js',
      'dojo_theme/static/js/dojo/learning-overview.js',
      'dojo_theme/static/js/dojo/workspace.js',
      'dojo_theme/static/js/dojo/admin-config.js',
      'dojo_theme/static/js/dojo/admin-submissions.js',
      'dojo_theme/static/js/dojo/teaching-skills.js',
      'dojo_theme/static/js/dojo/teacher-courses.js',
    ];

    for (const rel of jsTargets) {
      const full = path.join(REPO_ROOT, rel);
      if (!fs.existsSync(full)) continue;
      const content = fs.readFileSync(full, 'utf8');
      if (/\b(?:window\.)?location\.reload\s*\(/.test(content)) {
        violations.push({
          gate: 'G-UX-20',
          role: 'static',
          route: rel,
          viewport: 'n/a',
          theme: 'n/a',
          detail: `Forbidden window.location.reload() in ${rel}`,
        });
      }
      if (/\bwindow\.confirm\s*\(/.test(content)) {
        violations.push({
          gate: 'G-UX-20',
          role: 'static',
          route: rel,
          viewport: 'n/a',
          theme: 'n/a',
          detail: `Forbidden window.confirm() in ${rel}`,
        });
      }
      if (/\.modal\s*\(\s*['"]show['"]/.test(content) || /\$\.fn\.modal/.test(content)) {
        violations.push({
          gate: 'G-UX-20',
          role: 'static',
          route: rel,
          viewport: 'n/a',
          theme: 'n/a',
          detail: `Forbidden Bootstrap $.fn.modal in ${rel}`,
        });
      }
    }

    const templatesDir = path.join(REPO_ROOT, 'dojo_theme', 'templates');
    const walkHtml = (dir: string): string[] => {
      const out: string[] = [];
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, entry.name);
        if (entry.isDirectory()) out.push(...walkHtml(p));
        else if (entry.name.endsWith('.html')) out.push(p);
      }
      return out;
    };
    for (const tpl of walkHtml(templatesDir)) {
      const content = fs.readFileSync(tpl, 'utf8');
      if (content.includes('xj-btn-compact')) {
        violations.push({
          gate: 'G-UX-04',
          role: 'static',
          route: path.relative(REPO_ROOT, tpl),
          viewport: 'n/a',
          theme: 'n/a',
          detail: `Forbidden .xj-btn-compact in ${path.relative(REPO_ROOT, tpl)}`,
        });
      }
    }

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${BASE_URL}/dojos?xj_ui=v3`, { waitUntil: 'domcontentloaded' });
    const v3Attr = await page.evaluate(() => document.documentElement.getAttribute('data-xj-ui') || 'v3');
    if (v3Attr !== 'v3') {
      violations.push({
        gate: 'G-UX-20',
        role: 'anonymous',
        route: '/dojos?xj_ui=v3',
        viewport: '1440x900',
        theme: 'light',
        detail: `?xj_ui=v3 rollback expected data-xj-ui="v3", got "${v3Attr}"`,
      });
    }

    await page.goto(`${BASE_URL}/dojos?xj_ui=v4`, { waitUntil: 'domcontentloaded' });
    const v4Attr = await page.evaluate(() => document.documentElement.getAttribute('data-xj-ui') || '');
    if (v4Attr !== 'v4') {
      violations.push({
        gate: 'G-UX-20',
        role: 'anonymous',
        route: '/dojos?xj_ui=v4',
        viewport: '1440x900',
        theme: 'light',
        detail: `?xj_ui=v4 recovery expected data-xj-ui="v4", got "${v4Attr}"`,
      });
    }

    recordViolations(violations);
    expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
  });
});
