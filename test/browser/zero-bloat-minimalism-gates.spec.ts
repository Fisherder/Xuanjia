import { test, expect, type Page } from '@playwright/test';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const AUTH_USER =
  process.env.AISECEDU_ADMIN_USER || process.env.AISECEDU_TEACHER_USER || 'develop-maintainer';
const AUTH_PASS = process.env.AISECEDU_ADMIN_PASS || process.env.AISECEDU_TEACHER_PASS || '';
const DOJO_REF = 'ollydbg-practice~003a97d0';
const LAB_ROUTE = `/${encodeURIComponent(DOJO_REF)}/reverse-debugging/ollydbg-auth`;

const EXPLAINER_BLACKLIST_RE =
  /自动排程|不影响原件|查看课程目标|按分区保存|点击任一条记录|点击学生行|尚无补充说明|尚未填写课程简介/;
const JARGON_BLACKLIST_RE =
  /Trust L[1-3]|零打包零截图|自动正则脱敏|BIFF8|O\(K\)|READONLY_OBSERVER|\bL13\b|\bL23\b|\bL24\b|#xj:|Canvas 2\.0|authoring_standards:/;
const OS_EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u;

async function ensureLogin(page: Page, targetPath = '/student') {
  const probe = await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  if (probe && probe.url().includes('/login')) {
    if (!AUTH_PASS) {
      throw new Error('AISECEDU_ADMIN_PASS or AISECEDU_TEACHER_PASS is required to authenticate');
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

async function apiJson(page: Page, urlPath: string) {
  return page.evaluate(async (url) => {
    const res = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    const text = await res.text();
    try {
      return { status: res.status, body: JSON.parse(text) };
    } catch {
      return { status: res.status, body: { raw: text } };
    }
  }, `${BASE_URL}${urlPath}`);
}

async function discoverReadingOrEmptyDojo(page: Page): Promise<string> {
  const dojosRes = await apiJson(page, '/pwncollege_api/v1/dojos');
  const dojos: any[] = dojosRes.body?.dojos || dojosRes.body?.data?.dojos || [];
  const reviewDojo = dojos.find((d) => String(d?.id || d?.reference_id || '').startsWith('review-'));
  if (reviewDojo) return String(reviewDojo.id || reviewDojo.reference_id);
  const readingDojo = dojos.find((d) => {
    const ref = String(d?.id || d?.reference_id || '');
    return ref && ref !== DOJO_REF;
  });
  return String(readingDojo?.id || readingDojo?.reference_id || DOJO_REF);
}

test.describe('AISecEdu Zero-Bloat Minimalism Gates — G-MIN-01 ~ G-MIN-15', () => {
  test.setTimeout(180_000);
  test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

  test('G-MIN-01, G-MIN-02, G-MIN-05, G-MIN-06: Zero explainer/jargon, single titles, cross-region zero duplicate CTA & /student single resume hero', async ({
    page,
  }) => {
    await ensureLogin(page, '/student');
    const readingDojoRef = await discoverReadingOrEmptyDojo(page);

    // G-MIN-06: /student single resume card, no filler copy, no mislabeled chapter reading copy
    await page.goto(`${BASE_URL}/student`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(800);
    const studentAudit = await page.evaluate(() => {
      const isVis = (el: Element | null) => {
        if (!el) return false;
        const st = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
      };
      const oldContinue = document.getElementById('xj-continue-learning-card');
      const nextAction = document.getElementById('learning-next-action');
      const secondary = document.getElementById('learning-secondary');
      const bodyText = document.body.innerText || '';
      const courseCards = Array.from(document.querySelectorAll('#learning-courses .sl-course-card, #learning-courses a, #learning-courses article'));
      const maxReadingMentionsPerCard = courseCards.reduce((max, card) => {
        const matches = (card.textContent || '').match(/阅读课程/g) || [];
        return Math.max(max, matches.length);
      }, 0);
      return {
        oldContinueVisible: isVis(oldContinue),
        nextActionVisible: isVis(nextAction),
        secondaryExists: Boolean(secondary),
        hasWhyRecommend: bodyText.includes('为什么推荐：'),
        hasChapterMislabel: bodyText.includes('本章节以阅读学习为主'),
        hasAutoScheduleDesc: bodyText.includes('自动排程'),
        maxReadingMentionsPerCard,
      };
    });
    expect(studentAudit.oldContinueVisible, 'G-MIN-06: #xj-continue-learning-card must not exist/be visible').toBe(false);
    expect(studentAudit.nextActionVisible, 'G-MIN-06: #learning-next-action must be the single visible hero card').toBe(true);
    expect(studentAudit.secondaryExists, 'G-MIN-05: #learning-secondary duplicate block must be removed').toBe(false);
    expect(studentAudit.hasWhyRecommend, 'G-MIN-06: must not show 为什么推荐： filler').toBe(false);
    expect(studentAudit.hasChapterMislabel, 'G-MIN-06: must not show 本章节以阅读学习为主').toBe(false);
    expect(studentAudit.hasAutoScheduleDesc, 'G-MIN-01: must not show 自动排程 explainer').toBe(false);
    expect(studentAudit.maxReadingMentionsPerCard, 'G-MIN-06: reading label at most once per card').toBeLessThanOrEqual(1);

    // G-MIN-01 & G-MIN-02 across key routes
    const titleRoutes = [
      '/teacher/courses',
      '/teacher/library',
      '/teacher/projects',
      `/dojo/${encodeURIComponent(readingDojoRef)}/learning`,
      '/admin',
      '/admin/users',
      '/admin/dojos',
      '/admin/challenges',
      '/admin/submissions',
      '/admin/desktops',
      '/admin/config',
    ];
    for (const route of titleRoutes) {
      const resp = await page.goto(`${BASE_URL}${route}`, { waitUntil: 'domcontentloaded' });
      if (!resp || resp.status() >= 400) continue;
      await page.waitForTimeout(450);

      const audit = await page.evaluate(
        ({ explainerSrc, jargonSrc }) => {
          const explainerRe = new RegExp(explainerSrc);
          const jargonRe = new RegExp(jargonSrc);
          const isVis = (el: Element | null) => {
            if (!el) return false;
            const st = getComputedStyle(el);
            const r = el.getBoundingClientRect();
            return (
              st.display !== 'none' &&
              st.visibility !== 'hidden' &&
              r.width > 1 &&
              r.height > 1 &&
              !el.classList.contains('sr-only') &&
              !el.classList.contains('xj-sr-only')
            );
          };
          const descHits = Array.from(document.querySelectorAll('.xj-page-desc'))
            .filter(isVis)
            .map((el) => (el.textContent || '').trim())
            .filter((t) => explainerRe.test(t));

          const bodyText = document.body.innerText || '';
          const jargonMatch = bodyText.match(jargonRe);

          const topTitle = (document.querySelector('#xj-sticky-header .xj-context-title-text')?.textContent || '')
            .replace(/\s+/g, ' ')
            .trim();
          const visH1s = Array.from(document.querySelectorAll('#main-content h1')).filter(isVis);
          const dupH1 = visH1s
            .map((h) => (h.textContent || '').replace(/\s+/g, ' ').trim())
            .filter((t) => t && topTitle && (t === topTitle || (topTitle.length >= 4 && t.startsWith(topTitle))));

          return { descHits, jargonHit: jargonMatch ? jargonMatch[0] : null, dupH1, topTitle };
        },
        { explainerSrc: EXPLAINER_BLACKLIST_RE.source, jargonSrc: JARGON_BLACKLIST_RE.source },
      );

      expect(audit.descHits, `G-MIN-01 explainer blacklist on ${route}`).toEqual([]);
      expect(audit.jargonHit, `G-MIN-01 engineering jargon hit on ${route}`).toBeNull();
      expect(audit.dupH1, `G-MIN-02 verbatim H1/topbar title duplication on ${route} (top="${audit.topTitle}")`).toEqual([]);
    }

    // G-MIN-05: Cross-region duplicate CTA check on /admin and /teacher/courses
    await page.goto(`${BASE_URL}/admin`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(300);
    const adminDup = await page.evaluate(() => ({
      overviewAreas: document.querySelectorAll('.admin-overview-areas').length,
      hasUtcClock: /\bUTC\b/.test(document.body.innerText || ''),
    }));
    expect(adminDup.overviewAreas, 'G-MIN-05: /admin must not render duplicate .admin-overview-areas').toBe(0);
    expect(adminDup.hasUtcClock, 'G-MIN-08: /admin must not render static UTC timestamp').toBe(false);

    await page.goto(`${BASE_URL}/teacher/courses`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(500);
    const tcCrossDup = await page.evaluate(() => {
      const isVis = (el: Element) => {
        const st = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
      };
      const headerBtns = Array.from(document.querySelectorAll('#xj-sticky-header a, #xj-sticky-header button'))
        .filter(isVis)
        .map((el) => (el.textContent || '').trim());
      return {
        hasDupCoCreateInHeader: headerBtns.some((t) => t === 'AI 共创' || t === '学生视角'),
      };
    });
    expect(tcCrossDup.hasDupCoCreateInHeader, 'G-MIN-05: /teacher/courses list header must not duplicate AI 共创 / 学生视角').toBe(false);
  });

  test('G-MIN-07, G-MIN-08, G-MIN-09, G-MIN-10: Single-spine 0 nested sub-sidebars, orthogonal filters, low-density hiding & zero native <select>', async ({
    page,
  }) => {
    await ensureLogin(page, '/teacher/courses');

    // G-MIN-08 & G-MIN-09 on /teacher/courses
    await page.goto(`${BASE_URL}/teacher/courses`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(800);
    const tcAudit = await page.evaluate(() => {
      const isVis = (el: Element | null) => {
        if (!el) return false;
        const st = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
      };
      const cards = document.querySelectorAll('#cs-course-grid .course-card, #cs-course-grid [data-course-ref]').length;
      const toolbar = document.querySelector('#cs-course-list-toolbar, .course-list-toolbar');
      const bodyText = document.body.innerText || '';
      const mainWidth = document.getElementById('main-content')?.clientWidth || 0;
      return {
        cards,
        toolbarVisible: isVis(toolbar),
        hasStatsAsOf: /统计截至/.test(bodyText),
        mainWidth,
      };
    });
    expect(tcAudit.hasStatsAsOf, 'G-MIN-08: /teacher/courses must not render 统计截至 timestamp').toBe(false);
    expect(tcAudit.mainWidth, 'G-MIN-07: /teacher/courses main canvas width >= 1140').toBeGreaterThanOrEqual(1140);
    if (tcAudit.cards > 0 && tcAudit.cards <= 3) {
      expect(tcAudit.toolbarVisible, 'G-MIN-09: /teacher/courses must hide heavy toolbar when <= 3 courses').toBe(false);
    }

    // G-MIN-07, G-MIN-08, G-MIN-09, G-MIN-10 on /teacher/library
    await page.goto(`${BASE_URL}/teacher/library`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(800);
    const libAudit = await page.evaluate(() => {
      const isVis = (el: Element | null) => {
        if (!el) return false;
        const st = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
      };
      const subSidebars = Array.from(
        document.querySelectorAll('#main-content aside, #main-content .library-sidebar'),
      ).filter(isVis).length;
      const mainWidth = document.getElementById('main-content')?.clientWidth || 0;
      const typeSelectVisible = isVis(document.getElementById('library-type'));
      const refreshVisible = isVis(document.getElementById('library-refresh'));
      const visibleSelects = Array.from(document.querySelectorAll('select')).filter(isVis).length;
      const cardCount = document.querySelectorAll('#library-grid .library-card, #library-grid article').length;
      const paginationVisible = isVis(document.querySelector('#library-pagination, .library-pagination'));
      const segmentedExcess = Array.from(document.querySelectorAll<HTMLElement>('.xj-segmented'))
        .filter(isVis)
        .map((seg) => {
          const boxW = seg.getBoundingClientRect().width;
          const itemsW = Array.from(seg.children)
            .filter(isVis)
            .reduce((sum, ch) => sum + ch.getBoundingClientRect().width, 0);
          return Math.round(boxW - itemsW);
        });
      const collectionPopoverTrigger = document.getElementById('library-collection-trigger');
      return {
        subSidebars,
        mainWidth,
        typeSelectVisible,
        refreshVisible,
        visibleSelects,
        cardCount,
        paginationVisible,
        segmentedExcess,
        hasCollectionPopoverTrigger: isVis(collectionPopoverTrigger),
      };
    });
    expect(libAudit.subSidebars, 'G-MIN-07: /teacher/library must have 0 nested <aside class="library-sidebar">').toBe(0);
    expect(libAudit.mainWidth, 'G-MIN-07: /teacher/library main canvas width >= 1140px').toBeGreaterThanOrEqual(1140);
    expect(libAudit.typeSelectVisible, 'G-MIN-08: /teacher/library must not show duplicate #library-type dropdown').toBe(false);
    expect(libAudit.refreshVisible, 'G-MIN-08: /teacher/library must not show static #library-refresh').toBe(false);
    expect(libAudit.visibleSelects, 'G-MIN-10: /teacher/library must have 0 visible native <select>').toBe(0);
    expect(libAudit.hasCollectionPopoverTrigger, 'G-MIN-07: /teacher/library must expose collection popover trigger').toBe(true);
    if (libAudit.cardCount <= 24) {
      expect(libAudit.paginationVisible, 'G-MIN-09: /teacher/library must hide pagination when <= 24 items').toBe(false);
    }
    for (const slack of libAudit.segmentedExcess) {
      expect(slack, 'G-MIN-10: .xj-segmented must have <= 24px empty track slack').toBeLessThanOrEqual(24);
    }

    // G-MIN-07 on /admin/config & /teacher/courses/new
    for (const singleSpineRoute of ['/admin/config', '/teacher/courses/new']) {
      const r = await page.goto(`${BASE_URL}${singleSpineRoute}`, { waitUntil: 'domcontentloaded' });
      if (!r || r.status() >= 400) continue;
      await page.waitForTimeout(350);
      const spineAudit = await page.evaluate(() => {
        const isVis = (el: Element) => {
          const st = getComputedStyle(el);
          const r2 = el.getBoundingClientRect();
          return st.display !== 'none' && st.visibility !== 'hidden' && r2.width > 1 && r2.height > 1;
        };
        const bad = Array.from(
          document.querySelectorAll(
            '#main-content aside, #main-content .admin-config-nav, #main-content .manual-summary-card',
          ),
        ).filter(isVis).length;
        const mainEl = document.getElementById('main-content');
        const isFormArchetype =
          mainEl?.classList.contains('xj-stage-form') ||
          document.body.dataset.xjArchetype === 'form' ||
          document.documentElement.dataset.xjArchetype === 'form';
        const shellMain = document.querySelector('.xj-shell-main, .xj-main-column') as HTMLElement | null;
        const spineW = Math.round(document.getElementById('xj-left-spine')?.getBoundingClientRect().width || 0);
        const canvasWidth = isFormArchetype
          ? Math.max(shellMain?.clientWidth || 0, window.innerWidth - spineW)
          : mainEl?.clientWidth || 0;
        return { bad, canvasWidth };
      });
      expect(spineAudit.bad, `G-MIN-07: ${singleSpineRoute} must have 0 nested sub-sidebars`).toBe(0);
      expect(spineAudit.canvasWidth, `G-MIN-07: ${singleSpineRoute} canvas width >= 1140`).toBeGreaterThanOrEqual(1140);
    }

    // G-MIN-08, G-MIN-10, G-MIN-11 on /teacher/courses?dojo=... across tabs
    await page.goto(`${BASE_URL}/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(800);
    const ghostStudioCount = await page.locator('#xj-teacher-studio-mount').count();
    expect(ghostStudioCount, 'G-MIN-11: ghost #xj-teacher-studio-mount SyllabusDragComposer must be removed').toBe(0);

    for (const tabKey of ['courseware', 'questions', 'grades']) {
      const tabBtn = page.locator(`[data-cs-tab="${tabKey}"]`).first();
      if (await tabBtn.isVisible().catch(() => false)) {
        await tabBtn.click();
        await page.waitForTimeout(600);
        const tabCheck = await page.evaluate((tk) => {
          const isVis = (el: Element | null) => {
            if (!el) return false;
            const st = getComputedStyle(el);
            const r2 = el.getBoundingClientRect();
            return st.display !== 'none' && st.visibility !== 'hidden' && r2.width > 1 && r2.height > 1;
          };
          const visibleSelects = Array.from(document.querySelectorAll('select')).filter(isVis).length;
          const dupQuestionStatus = tk === 'questions' ? isVis(document.getElementById('cs-question-status')) : false;
          const hasMockHandRaise = tk === 'grades' ? (document.body.innerText || '').includes('模拟举手接入') : false;
          return { visibleSelects, dupQuestionStatus, hasMockHandRaise };
        }, tabKey);
        expect(tabCheck.visibleSelects, `G-MIN-10: tab=${tabKey} must have 0 visible native <select>`).toBe(0);
        expect(tabCheck.dupQuestionStatus, 'G-MIN-08: questions tab must not show duplicate #cs-question-status').toBe(false);
        expect(tabCheck.hasMockHandRaise, 'G-MIN-11: grades tab must not expose 模拟举手接入').toBe(false);
      }
    }
  });

  test('G-MIN-11, G-MIN-12: Reading/empty /dojo/<ref>/learning honest compact empty state, zero contradictory hints & zero 7x 暂无评估 radar', async ({
    page,
  }) => {
    await ensureLogin(page, '/student');
    const readingDojoRef = await discoverReadingOrEmptyDojo(page);

    await page.goto(`${BASE_URL}/dojo/${encodeURIComponent(readingDojoRef)}/learning`, {
      waitUntil: 'domcontentloaded',
    });
    await page.waitForTimeout(1000);

    const learningAudit = await page.evaluate(() => {
      const isVis = (el: Element | null) => {
        if (!el) return false;
        const st = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
      };
      const headerBtns = Array.from(document.querySelectorAll('#xj-sticky-header a, #xj-sticky-header button'))
        .filter(isVis)
        .map((el) => (el.textContent || '').trim());
      const emptyCard = document.getElementById('learning-dashboard-empty-state');
      const emptyVisible = isVis(emptyCard);
      const emptyHeight = emptyVisible && emptyCard ? Math.round(emptyCard.getBoundingClientRect().height) : 0;
      const kpiCardsVisible = Array.from(
        document.querySelectorAll('#learning-dashboard-kpis .ld-kpi-card, #learning-dashboard-kpis > *'),
      ).filter(isVis).length;
      const scorePolicyVisible = isVis(document.getElementById('learning-dashboard-score-policy'));
      const refreshBtnVisible = isVis(document.getElementById('learning-refresh'));
      const bodyText = document.body.innerText || '';
      const noEvalMatches = (bodyText.match(/暂无评估/g) || []).length;
      const ghostSkillBtnVisible = Array.from(document.querySelectorAll('button, a'))
        .filter(isVis)
        .some((el) => (el.textContent || '').includes('查看各维度与相关记录'));

      return {
        hasSelfLoopAnalyticsBtn: headerBtns.includes('学情分析'),
        emptyVisible,
        emptyHeight,
        kpiCardsVisible,
        scorePolicyVisible,
        refreshBtnVisible,
        hasLastRefreshClock: /最近刷新/.test(bodyText),
        hasContradictoryClickHint: bodyText.includes('点击任一条记录'),
        noEvalMatches,
        ghostSkillBtnVisible,
      };
    });

    expect(learningAudit.hasSelfLoopAnalyticsBtn, 'L-01: /learning topbar must not show self-looping [学情分析] button').toBe(false);
    expect(learningAudit.refreshBtnVisible, 'G-MIN-08: /learning must not show static #learning-refresh').toBe(false);
    expect(learningAudit.hasLastRefreshClock, 'G-MIN-08: /learning must not show 最近刷新 clock').toBe(false);
    expect(learningAudit.hasContradictoryClickHint, 'G-MIN-11: /learning must not show contradictory 点击任一条记录 hint').toBe(false);
    if (learningAudit.emptyVisible) {
      expect(learningAudit.emptyHeight, 'G-MIN-11: compact empty state card height <= 260px').toBeLessThanOrEqual(260);
      expect(learningAudit.kpiCardsVisible, 'G-MIN-11: empty /learning must hide empty KPI cards').toBe(0);
      expect(learningAudit.scorePolicyVisible, 'G-MIN-11: empty /learning must hide score policy shell').toBe(false);
      expect(learningAudit.noEvalMatches, 'G-MIN-12: empty radar must not repeat 暂无评估').toBeLessThanOrEqual(1);
      expect(learningAudit.ghostSkillBtnVisible, 'G-MIN-12: empty radar must hide ghost button').toBe(false);
    }
  });

  test('G-MIN-03, G-MIN-04, G-MIN-13, G-MIN-14, G-MIN-15: Lab player <=132px vertical Chrome, single runtime/Flag/tools, 0 fake telemetry, 0 default softkeys, dock footer & 0 OS Emoji', async ({
    page,
  }) => {
    await ensureLogin(page, '/student');
    await page.goto(`${BASE_URL}${LAB_ROUTE}`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-testid="unified-learning-player"]')).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(800);

    // Ensure runtime deck is visible
    const deckTopbar = page.locator('[data-testid="runtime-deck-topbar"]');
    if (!(await deckTopbar.isVisible().catch(() => false))) {
      const launchBtn = page.locator('[data-testid="player-launch-lab"]').first();
      if (await launchBtn.isVisible().catch(() => false)) {
        await launchBtn.click();
        await page.waitForTimeout(1200);
      }
    }
    await expect(deckTopbar).toBeVisible({ timeout: 15_000 });

    // G-MIN-03, G-MIN-04, G-MIN-13, G-MIN-14, G-MIN-15 on outer player + embedded iframe
    const outerAudit = await page.evaluate(() => {
      const isVis = (el: Element | null) => {
        if (!el) return false;
        const st = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
      };
      const stickyH = Math.round(document.getElementById('xj-sticky-header')?.getBoundingClientRect().height || 0);
      const hostTopbar = document.querySelector('[data-testid="player-host-topbar"]');
      const runtimeTopbar = document.querySelector('[data-testid="runtime-deck-topbar"]');
      const softkeyBar = document.querySelector('[data-testid="runtime-softkey-bar"]');
      const hostH = isVis(hostTopbar) ? Math.round(hostTopbar!.getBoundingClientRect().height) : 0;
      const deckTopH = isVis(runtimeTopbar) ? Math.round(runtimeTopbar!.getBoundingClientRect().height) : 0;
      const softkeyH = isVis(softkeyBar) ? Math.round(softkeyBar!.getBoundingClientRect().height) : 0;
      const runtimeViewport = document.querySelector('[data-xj-isolate="runtime"]') as HTMLElement | null;
      const canvasHeight = runtimeViewport ? Math.round(runtimeViewport.getBoundingClientRect().height) : 0;
      const canvasTop = runtimeViewport ? Math.round(runtimeViewport.getBoundingClientRect().top) : 0;

      const runtimeTextNodes = Array.from(document.querySelectorAll('span, button, div, p')).filter((el) => {
        if (!isVis(el) || el.children.length > 2) return false;
        const t = (el.textContent || '').trim();
        return /^(?:•\s*)?(?:靶机\s*·\s*\d+:\d+|剩余\s*\d+\s*小时|环境运行中|当前实训环境运行中)/.test(t);
      });

      const visibleFlagInputs = Array.from(
        document.querySelectorAll('[data-testid="player-flag-input"], .flag-input, [data-testid="grader-flag-input"]'),
      ).filter(isVis).length;

      const countVisBtns = (label: string) =>
        Array.from(document.querySelectorAll('button, a'))
          .filter(isVis)
          .filter((el) => {
            const t = (el.textContent || '').trim();
            return t === label || t.endsWith(label);
          }).length;

      const topbarText = runtimeTopbar?.textContent || '';
      const hasFakeTelemetry = /\b14ms\b|\b60fps\b/i.test(topbarText);
      const toolsBtnVisible = isVis(document.querySelector('[data-testid="runtime-tools-menu-btn"]'));
      const emojiCount = Array.from(document.querySelectorAll('button, [role="tab"]'))
        .filter(isVis)
        .filter((el) => /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(el.textContent || '')).length;

      return {
        stickyH,
        hostH,
        deckTopH,
        softkeyH,
        canvasHeight,
        canvasTop,
        viewportH: window.innerHeight,
        runtimeStatusCount: runtimeTextNodes.length,
        visibleFlagInputs,
        aiTutorBtns: countVisBtns('AI 助教'),
        pipBtns: countVisBtns('画中画'),
        hasFakeTelemetry,
        toolsBtnVisible,
        emojiCount,
      };
    });

    expect(outerAudit.canvasTop, 'G-MIN-13: Total right-pane vertical Chrome above desktop canvas must be <= 132px').toBeLessThanOrEqual(132);
    expect(
      outerAudit.canvasHeight / outerAudit.viewportH,
      `G-MIN-13: Desktop canvas height ratio (${outerAudit.canvasHeight}/${outerAudit.viewportH}) must be >= 80%`,
    ).toBeGreaterThanOrEqual(0.8);
    expect(outerAudit.softkeyH, 'G-MIN-15: Default softkey bar height must be 0px').toBe(0);
    expect(outerAudit.runtimeStatusCount, 'G-MIN-03: Outer document must have <= 1 visible runtime/countdown badge').toBeLessThanOrEqual(1);
    expect(outerAudit.visibleFlagInputs, 'G-MIN-04: Outer document must have <= 1 visible Flag input').toBeLessThanOrEqual(1);
    expect(outerAudit.aiTutorBtns, 'G-MIN-04: Player must have <= 1 visible AI 助教 button').toBeLessThanOrEqual(1);
    expect(outerAudit.pipBtns, 'G-MIN-04: Player must have <= 1 visible 画中画 button').toBeLessThanOrEqual(1);
    expect(outerAudit.hasFakeTelemetry, 'G-MIN-14: Runtime topbar must never show fake 14ms/60fps telemetry').toBe(false);
    expect(outerAudit.toolsBtnVisible, 'G-MIN-14: Runtime topbar must expose single ⋯ tools menu button').toBe(true);
    expect(outerAudit.emojiCount, 'G-MIN-15: Player chrome must contain 0 OS Emoji').toBe(0);

    // Check embedded /workspace?embed=1 iframe directly for zero actionbar / operation banner / rc-rail
    const wsFrame = page.frameLocator('iframe[src*="/workspace"]').first();
    const frameHandle = await page.locator('iframe[src*="/workspace"]').first().elementHandle();
    const contentFrame = frameHandle ? await frameHandle.contentFrame() : null;
    if (contentFrame) {
      await contentFrame.waitForLoadState('domcontentloaded').catch(() => {});
      await page.waitForTimeout(400);
      const iframeAudit = await contentFrame.evaluate(() => {
        const isVis = (el: Element | null) => {
          if (!el) return false;
          const st = getComputedStyle(el);
          const r = el.getBoundingClientRect();
          return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
        };
        return {
          actionbarVis: Array.from(document.querySelectorAll('.xj-actionbar')).filter(isVis).length,
          operationVis: Array.from(document.querySelectorAll('.workspace-operation')).filter(isVis).length,
          rcRailVis: Array.from(document.querySelectorAll('.rc-rail')).filter(isVis).length,
          flagInputsVis: Array.from(document.querySelectorAll('.flag-input, input[name="flag"]')).filter(isVis).length,
        };
      });
      expect(iframeAudit.actionbarVis, 'G-MIN-13: Embedded workspace iframe must have 0 visible .xj-actionbar').toBe(0);
      expect(iframeAudit.operationVis, 'G-MIN-13/14: Embedded workspace iframe must have 0 visible .workspace-operation').toBe(0);
      expect(iframeAudit.rcRailVis, 'G-MIN-13: Embedded workspace iframe must have 0 visible .rc-rail').toBe(0);
      expect(iframeAudit.flagInputsVis, 'G-MIN-04: Embedded workspace iframe must have 0 visible Flag inputs').toBe(0);
    }
    void wsFrame;

    // G-MIN-15: Verify softkey toggle works on demand
    await page.locator('[data-testid="runtime-tools-menu-btn"]').click();
    await page.locator('[data-testid="runtime-softkeys-toggle-btn"]').click();
    await expect(page.locator('[data-testid="runtime-softkey-bar"]')).toBeVisible({ timeout: 3_000 });
    await page.locator('[data-testid="runtime-softkeys-toggle-btn"]').click();
    await expect(page.locator('[data-testid="runtime-softkey-bar"]')).toBeHidden({ timeout: 3_000 });
    await page.keyboard.press('Escape');

    // G-MIN-15: MaterialKnowledgeDock sticky footer gap <= 1px & 0 OS Emoji + segmented full-width
    await page.goto(`${BASE_URL}/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}&tab=courseware`, {
      waitUntil: 'domcontentloaded',
    });
    const cwTab = page.locator('[data-cs-tab="courseware"]').first();
    if (await cwTab.isVisible().catch(() => false)) await cwTab.click();
    const dockTrigger = page.locator('#cs-material-knowledge-dock-trigger').first();
    await expect(dockTrigger).toBeVisible({ timeout: 15_000 });
    await dockTrigger.click();
    const dock = page.locator('[data-testid="material-chunk-index-dock"]').first();
    await expect(dock).toBeVisible({ timeout: 10_000 });
    await page.waitForTimeout(600);

    const dockAudit = await page.evaluate(() => {
      const dockEl = document.querySelector('[data-testid="material-chunk-index-dock"]') as HTMLElement | null;
      const bodyEl = dockEl?.closest('.xj-s3-body') as HTMLElement | null;
      if (bodyEl) bodyEl.scrollTop = Math.min(200, bodyEl.scrollHeight);
      const footer = dockEl?.querySelector('.xj-material-dock-footer') as HTMLElement | null;
      const gapPx =
        bodyEl && footer
          ? Math.abs(Math.round(bodyEl.getBoundingClientRect().bottom - footer.getBoundingClientRect().bottom))
          : 0;
      const seg = dockEl?.querySelector('.xj-segmented') as HTMLElement | null;
      const segSlack = seg
        ? Math.round(
            seg.getBoundingClientRect().width -
              Array.from(seg.children).reduce((s, c) => s + (c as HTMLElement).getBoundingClientRect().width, 0),
          )
        : 0;
      const emojiCount = Array.from(dockEl?.querySelectorAll('button, h2, h3, label') || []).filter((n) =>
        /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(n.textContent || ''),
      ).length;
      const visibleSelects = Array.from(dockEl?.querySelectorAll('select') || []).filter((s) => {
        const st = getComputedStyle(s);
        const r = s.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
      }).length;
      return { gapPx, segSlack, emojiCount, visibleSelects };
    });
    expect(dockAudit.gapPx, 'G-MIN-15: MaterialKnowledgeDock sticky footer gap must be <= 1px').toBeLessThanOrEqual(1);
    expect(dockAudit.segSlack, 'G-MIN-10: MaterialKnowledgeDock .xj-segmented empty track slack <= 24px').toBeLessThanOrEqual(24);
    expect(dockAudit.emojiCount, 'G-MIN-15: MaterialKnowledgeDock must have 0 OS Emoji').toBe(0);
    expect(dockAudit.visibleSelects, 'G-MIN-10: MaterialKnowledgeDock must have 0 visible native <select>').toBe(0);

    // G-MIN-15: Co-creation workbench 0 OS Emoji
    await page.goto(`${BASE_URL}/teacher`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(800);
    const wbEmoji = await page.evaluate(() => {
      const root = document.getElementById('cocreation-workbench');
      return Array.from(root?.querySelectorAll('button') || []).filter((b) =>
        /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(b.textContent || ''),
      ).length;
    });
    expect(wbEmoji, 'G-MIN-15: Co-creation workbench buttons must have 0 OS Emoji').toBe(0);
    expect(OS_EMOJI_RE.test('')).toBe(false);
  });
});
