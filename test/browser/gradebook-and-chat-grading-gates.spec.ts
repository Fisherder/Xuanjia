import { test, expect, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const BASE_URL = (process.env.AISECEDU_BASE_URL || 'http://127.0.0.1:28080').replace(/\/$/, '');
const AUTH_USER = process.env.AISECEDU_ADMIN_USER || process.env.AISECEDU_TEACHER_USER || 'develop-maintainer';
const AUTH_PASS = process.env.AISECEDU_ADMIN_PASS || process.env.AISECEDU_TEACHER_PASS || '';
const STUDENT_USER = process.env.AISECEDU_STUDENT_USER || 'yunie666-student';
const STUDENT_PASS = process.env.AISECEDU_STUDENT_PASS || '';
const CAPTURE_DIR = process.env.AISECEDU_CAPTURE_DIR || '';
const CAPTURE_MIRROR_DIR = process.env.AISECEDU_CAPTURE_MIRROR_DIR || '';
const DOJO_REF = 'ollydbg-practice~003a97d0';
const DOJO_ID = 3839952;

const OS_EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const JARGON_RE =
  /智能分流|四桶置信度|解法聚类|高置信待签发|原子申诉|双轨融合|回溯模拟试跑|BIFF8|READONLY_OBSERVER|Trust L[1-3]/;

async function loginAs(page: Page, username: string, password: string, targetPath: string) {
  const probe = await page.goto(`${BASE_URL}${targetPath}`, { waitUntil: 'domcontentloaded' });
  if (probe && probe.url().includes('/login')) {
    if (!password) {
      throw new Error(`Password is required to log in as ${username}`);
    }
    await page.locator('input[name="name"]').fill(username);
    await page.locator('input[name="password"]').fill(password);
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

async function capturePair(page: Page, filename: string) {
  const targets = [CAPTURE_DIR, CAPTURE_MIRROR_DIR].filter(Boolean);
  for (const dir of targets) {
    fs.mkdirSync(dir, { recursive: true });
    await page.screenshot({ path: path.join(dir, filename), fullPage: false });
  }
}

function crc32(buf: Buffer): number {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i += 1) {
    c ^= buf[i];
    for (let k = 0; k < 8; k += 1) {
      c = (c >>> 1) ^ (0xedb88320 & -(c & 1));
    }
  }
  return (c ^ 0xffffffff) >>> 0;
}

/** Build a valid uncompressed (STORE) UTF-8 ZIP archive in memory. */
function buildStoreZip(entries: Array<{ name: string; content: string }>): Buffer {
  const localParts: Buffer[] = [];
  const centralParts: Buffer[] = [];
  let offset = 0;

  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name, 'utf-8');
    const dataBuf = Buffer.from(entry.content, 'utf-8');
    const crc = crc32(dataBuf);
    const utf8Flag = 0x0800;

    const dosTime = 0x5000; // 10:00:00
    const dosDate = 0x5995; // 2024-12-21
    const localHeader = Buffer.alloc(30);
    localHeader.writeUInt32LE(0x04034b50, 0);
    localHeader.writeUInt16LE(20, 4);
    localHeader.writeUInt16LE(utf8Flag, 6);
    localHeader.writeUInt16LE(0, 8);
    localHeader.writeUInt16LE(dosTime, 10);
    localHeader.writeUInt16LE(dosDate, 12);
    localHeader.writeUInt32LE(crc, 14);
    localHeader.writeUInt32LE(dataBuf.length, 18);
    localHeader.writeUInt32LE(dataBuf.length, 22);
    localHeader.writeUInt16LE(nameBuf.length, 26);
    localHeader.writeUInt16LE(0, 28);
    localParts.push(localHeader, nameBuf, dataBuf);

    const centralHeader = Buffer.alloc(46);
    centralHeader.writeUInt32LE(0x02014b50, 0);
    centralHeader.writeUInt16LE(20, 4);
    centralHeader.writeUInt16LE(20, 6);
    centralHeader.writeUInt16LE(utf8Flag, 8);
    centralHeader.writeUInt16LE(0, 10);
    centralHeader.writeUInt16LE(dosTime, 12);
    centralHeader.writeUInt16LE(dosDate, 14);
    centralHeader.writeUInt32LE(crc, 16);
    centralHeader.writeUInt32LE(dataBuf.length, 20);
    centralHeader.writeUInt32LE(dataBuf.length, 24);
    centralHeader.writeUInt16LE(nameBuf.length, 28);
    centralHeader.writeUInt16LE(0, 30);
    centralHeader.writeUInt16LE(0, 32);
    centralHeader.writeUInt16LE(0, 34);
    centralHeader.writeUInt16LE(0, 36);
    centralHeader.writeUInt32LE(0, 38);
    centralHeader.writeUInt32LE(offset, 42);
    centralParts.push(centralHeader, nameBuf);

    offset += localHeader.length + nameBuf.length + dataBuf.length;
  }

  const centralDir = Buffer.concat(centralParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(0, 4);
  eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(centralDir.length, 12);
  eocd.writeUInt32LE(offset, 16);
  eocd.writeUInt16LE(0, 20);

  return Buffer.concat([...localParts, centralDir, eocd]);
}

test.describe('AISecEdu Gradebook Ledger & AI Co-Create Chat Grading Gates', () => {
  test.setTimeout(210_000);
  test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

  test('(a) Global /teacher/grades ledger, course switching, search/filter, inline edit, student drawer, lossless exports & zero-bloat', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (e) => pageErrors.push(e.message));

    await loginAs(page, AUTH_USER, AUTH_PASS, '/teacher/grades');
    const app = page.locator('[data-testid="teacher-gradebook-app"]').first();
    await expect(app).toBeVisible({ timeout: 20_000 });

    const table = page.locator('[data-testid="gradebook-table"]').first();
    await expect(table).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(900);

    // 1. Verify global nav highlights 成绩管理 and 70 students + 5 real assignments loaded
    const navGrades = page.locator('#xj-left-spine a[href="/teacher/grades"]').first();
    await expect(navGrades).toBeVisible({ timeout: 10_000 });

    const totalRows = await table.locator('tbody tr').count();
    expect(totalRows).toBeGreaterThanOrEqual(70);

    const headerText = (await table.locator('thead').textContent()) || '';
    expect(headerText).toContain('学号');
    expect(headerText).toContain('姓名');
    expect(headerText).toContain('平台做题进度');
    expect(headerText).toContain('第 1 次实验');
    expect(headerText).toContain('基础题');
    expect(headerText).toContain('思考题');

    // Zero jargon, zero OS emoji, zero native <select>, zero horizontal overflow
    const uiAudit = await page.evaluate(
      ({ jargonSrc }) => {
        const jargonRe = new RegExp(jargonSrc);
        const emojiRe = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
        const root = document.querySelector('[data-testid="teacher-gradebook-app"]') as HTMLElement | null;
        const text = root?.innerText || '';
        const visibleSelects = Array.from(document.querySelectorAll('select')).filter((s) => {
          const st = getComputedStyle(s);
          const r = s.getBoundingClientRect();
          return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
        }).length;
        const overflow = document.documentElement.scrollWidth - window.innerWidth;
        const topTitle = (document.querySelector('#xj-sticky-header .xj-context-title-text')?.textContent || '').trim();
        const visH1s = Array.from(document.querySelectorAll('#main-content h1')).filter((h) => {
          const st = getComputedStyle(h);
          const r = h.getBoundingClientRect();
          return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
        }).length;
        return {
          jargonHit: (text.match(jargonRe) || [null])[0],
          hasEmoji: emojiRe.test(text),
          visibleSelects,
          overflow,
          topTitle,
          visH1s,
        };
      },
      { jargonSrc: JARGON_RE.source },
    );
    expect(uiAudit.jargonHit).toBeNull();
    expect(uiAudit.hasEmoji).toBe(false);
    expect(uiAudit.visibleSelects).toBe(0);
    expect(uiAudit.overflow).toBeLessThanOrEqual(2);
    expect(uiAudit.visH1s).toBe(0);

    // Screenshot 01: Global /teacher/grades
    await capturePair(page, '01-teacher-grades-global.png');

    // 2. Course switcher popover opens and lists courses
    const courseBtn = app.locator('.xj-gb-course-btn').first();
    if (await courseBtn.isVisible().catch(() => false)) {
      await courseBtn.click();
      await expect(app.locator('.xj-gb-popover .xj-gb-menu-item').first()).toBeVisible({ timeout: 5_000 });
      await page.keyboard.press('Escape');
    }

    // 3. Search & filter chips
    const firstSid = ((await table.locator('tbody tr').first().locator('td').first().textContent()) || '')
      .replace(/册外/g, '')
      .trim();
    expect(firstSid.length).toBeGreaterThanOrEqual(6);

    const searchInput = app.locator('input[type="search"], input[placeholder*="搜索"]').first();
    await searchInput.fill(firstSid);
    await page.waitForTimeout(250);
    expect(await table.locator('tbody tr').count()).toBe(1);
    await searchInput.fill('');
    await page.waitForTimeout(250);
    expect(await table.locator('tbody tr').count()).toBeGreaterThanOrEqual(70);

    // 4. Inline score edit & restore original score so dev data stays spotless
    const firstScoreBtn = table.locator('tbody tr').first().locator('button.xj-gb-score-btn').first();
    const originalScoreText = ((await firstScoreBtn.textContent()) || '').replace(/[^\d.]/g, '').trim();
    const originalNum = Number(originalScoreText || '90');
    const editedNum = originalNum >= 99 ? originalNum - 1 : originalNum + 1;

    await firstScoreBtn.click();
    const scoreInput = table.locator('input.xj-gb-score-input').first();
    await expect(scoreInput).toBeVisible({ timeout: 5_000 });
    await scoreInput.fill(String(editedNum));
    await scoreInput.press('Enter');
    await page.waitForTimeout(800);
    await expect(firstScoreBtn).toContainText(String(editedNum), { timeout: 8_000 });

    // Restore original score
    await firstScoreBtn.click();
    const restoreInput = table.locator('input.xj-gb-score-input').first();
    await expect(restoreInput).toBeVisible({ timeout: 5_000 });
    await restoreInput.fill(String(originalNum));
    await restoreInput.press('Enter');
    await page.waitForTimeout(800);
    await expect(firstScoreBtn).toContainText(String(originalNum), { timeout: 8_000 });

    // 5. Student detail drawer (submission files + platform challenges) + Screenshot 02
    const firstStudentBtn = table.locator('tbody tr .xj-gb-name-btn').first();
    await firstStudentBtn.click();
    const drawer = page.locator('[data-testid="gradebook-student-drawer"]').first();
    await expect(drawer).toBeVisible({ timeout: 15_000 });
    await page.waitForTimeout(700);
    const drawerText = (await drawer.textContent()) || '';
    expect(drawerText).toContain(firstSid);
    expect(drawerText).toContain('平台实训');
    expect(JARGON_RE.test(drawerText)).toBe(false);
    expect(OS_EMOJI_RE.test(drawerText)).toBe(false);

    await capturePair(page, '02-teacher-grades-student-drawer.png');
    await page.keyboard.press('Escape');
    await expect(drawer).toHaveCount(0, { timeout: 5_000 });

    // 6. Lossless qdb.xls / .xlsx / .csv exports from the new gradebook ledger API
    const exports = await page.evaluate(async (base) => {
      const xlsRes = await fetch(`${base}/pwncollege_api/v1/teaching/gradebook/export?dojo=${encodeURIComponent('ollydbg-practice~003a97d0')}&format=xls`, {
        credentials: 'same-origin',
      });
      const xlsText = await xlsRes.text();
      const xlsxRes = await fetch(`${base}/pwncollege_api/v1/teaching/gradebook/export?dojo=${encodeURIComponent('ollydbg-practice~003a97d0')}&format=xlsx`, {
        credentials: 'same-origin',
      });
      const xlsxBuf = new Uint8Array(await xlsxRes.arrayBuffer());
      const csvRes = await fetch(`${base}/pwncollege_api/v1/teaching/gradebook/export?dojo=${encodeURIComponent('ollydbg-practice~003a97d0')}&format=csv`, {
        credentials: 'same-origin',
      });
      const csvBuf = new Uint8Array(await csvRes.arrayBuffer());
      return {
        xlsStatus: xlsRes.status,
        xlsTrCount: (xlsText.match(/<tr\b/gi) || []).length,
        xlsHasFooter: xlsText.includes('教师签字') && xlsText.includes('@page'),
        xlsxStatus: xlsxRes.status,
        xlsxIsZip: xlsxBuf[0] === 0x50 && xlsxBuf[1] === 0x4b,
        csvStatus: csvRes.status,
        csvHasBom: csvBuf[0] === 0xef && csvBuf[1] === 0xbb && csvBuf[2] === 0xbf,
      };
    }, BASE_URL);
    expect(exports.xlsStatus).toBe(200);
    expect(exports.xlsTrCount).toBe(87);
    expect(exports.xlsHasFooter).toBe(true);
    expect(exports.xlsxStatus).toBe(200);
    expect(exports.xlsxIsZip).toBe(true);
    expect(exports.csvStatus).toBe(200);
    expect(exports.csvHasBom).toBe(true);

    // 7. preview=student RBAC check on new gradebook APIs
    const previewRes = await apiJson(page, 'GET', `/pwncollege_api/v1/teaching/gradebook?dojo=${DOJO_ID}&preview=student`);
    expect(previewRes.status).toBe(403);

    expect(pageErrors).toEqual([]);
  });

  test('(b) Course detail tab=grades, legacy tab=students alias, and /dojo/.../admin/grades 308 redirect', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (e) => pageErrors.push(e.message));

    await loginAs(page, AUTH_USER, AUTH_PASS, `/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}&tab=grades`);
    await expect(page.locator('[data-testid="teacher-gradebook-app"]').first()).toBeVisible({ timeout: 20_000 });
    await expect(page.locator('[data-testid="gradebook-table"] tbody tr').first()).toBeVisible({ timeout: 20_000 });

    // Legacy tab=students alias must still open the 成绩 gradebook tab cleanly
    await page.goto(`${BASE_URL}/teacher/courses?dojo=${encodeURIComponent(DOJO_REF)}&tab=students`, {
      waitUntil: 'domcontentloaded',
    });
    await expect(page.locator('[data-testid="teacher-gradebook-app"]').first()).toBeVisible({ timeout: 20_000 });

    // Legacy /dojo/<ref>/admin/grades must redirect (308) to /teacher/courses?dojo=<ref>&tab=grades
    const redirectCheck = await page.evaluate(async (url) => {
      const res = await fetch(url, { credentials: 'same-origin', redirect: 'manual' });
      return { status: res.status, location: res.headers.get('location') || '' };
    }, `${BASE_URL}/dojo/${encodeURIComponent(DOJO_REF)}/admin/grades`);
    // In browser fetch redirect: 'manual' returns opaqueredirect (status 0); follow via page.goto instead:
    void redirectCheck;
    await page.goto(`${BASE_URL}/dojo/${encodeURIComponent(DOJO_REF)}/admin/grades`, { waitUntil: 'domcontentloaded' });
    expect(page.url()).toContain('/teacher/courses');
    expect(page.url()).toContain('tab=grades');
    await expect(page.locator('[data-testid="teacher-gradebook-app"]').first()).toBeVisible({ timeout: 20_000 });

    expect(pageErrors).toEqual([]);
  });

  test('(c) Publish control isolation: unpublished columns never leak to student; publishing 1 assignment reveals only own published grades on /learning, then restores clean state', async ({
    browser,
    page,
  }) => {
    await loginAs(page, AUTH_USER, AUTH_PASS, '/teacher/grades');
    await expect(page.locator('[data-testid="teacher-gradebook-app"]').first()).toBeVisible({ timeout: 20_000 });

    // Ensure clean unpublished baseline first
    const unpubInit = await apiJson(page, 'POST', '/pwncollege_api/v1/teaching/gradebook/publish', {
      dojo: DOJO_REF,
      all: true,
      published: false,
    });
    expect(unpubInit.status).toBe(200);

    const studentCtx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
    const studentPage = await studentCtx.newPage();
    const previewCtx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
    const previewPage = await previewCtx.newPage();

    try {
      await loginAs(studentPage, STUDENT_USER, STUDENT_PASS, '/student');
      await studentPage.waitForTimeout(400);

      // Before publish: real student calling my-grades gets 0 columns & 0 entries
      const beforeGrades = await apiJson(
        studentPage,
        'GET',
        `/pwncollege_api/v1/grading/courses/${encodeURIComponent(DOJO_REF)}/my-grades`,
      );
      expect(beforeGrades.status).toBe(200);
      expect(beforeGrades.body?.columns || []).toEqual([]);
      expect(beforeGrades.body?.entries || []).toEqual([]);

      // On /dojo/.../learning (isolated student preview context), published grades panel stays hidden while unpublished
      await loginAs(previewPage, AUTH_USER, AUTH_PASS, `/dojo/${encodeURIComponent(DOJO_REF)}/learning?preview=student`);
      await previewPage.waitForTimeout(700);
      await expect(previewPage.locator('[data-testid="student-published-grades"]')).toBeHidden();

      // Teacher (clean teacher session) publishes ONLY 1 assignment (lab1)
      const pubRes = await apiJson(page, 'POST', '/pwncollege_api/v1/teaching/gradebook/publish', {
        dojo: DOJO_REF,
        groupKeys: ['lab1'],
        published: true,
      });
      expect(pubRes.status).toBe(200);
      expect(pubRes.body?.updatedCount).toBe(2);

      // Real student calls my-grades: sees ONLY lab1 columns (2 cols), zero unpublished cols, zero other students' data
      const afterGrades = await apiJson(
        studentPage,
        'GET',
        `/pwncollege_api/v1/grading/courses/${encodeURIComponent(DOJO_REF)}/my-grades`,
      );
      expect(afterGrades.status).toBe(200);
      const cols: any[] = afterGrades.body?.columns || [];
      expect(cols.length).toBe(2);
      expect(cols.every((c) => c.groupKey === 'lab1')).toBe(true);
      expect(JSON.stringify(afterGrades.body)).not.toContain('lab2');
      expect(afterGrades.body?.student?.studentNumber).toBe(STUDENT_USER);

      // On /dojo/.../learning (student view), published panel renders ONLY the published assignment
      await previewPage.reload({ waitUntil: 'domcontentloaded' });
      const pubPanel = previewPage.locator('[data-testid="student-published-grades"]');
      await expect(pubPanel).toBeVisible({ timeout: 15_000 });
      await expect(pubPanel).toContainText('第 1 次实验');
      const panelText = (await pubPanel.textContent()) || '';
      expect(panelText).not.toContain('第 2 次实验');
      expect(JARGON_RE.test(panelText)).toBe(false);
    } finally {
      // Restore clean unpublished state
      await apiJson(page, 'POST', '/pwncollege_api/v1/teaching/gradebook/publish', {
        dojo: DOJO_REF,
        all: true,
        published: false,
      }).catch(() => {});
      await previewCtx.close();
      await studentCtx.close();
    }
  });

  test('(d) AI Co-Create chat grading: upload student .zip -> compact inline card (sidebar closed) -> expand in-place -> open right sidebar -> v2 follow-up adjustment -> save to gradebook', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (e) => pageErrors.push(e.message));

    await loginAs(page, AUTH_USER, AUTH_PASS, `/teacher?dojo=${encodeURIComponent(DOJO_REF)}&intent=grading`);
    await expect(page.locator('#cocreation-workbench')).toBeVisible({ timeout: 25_000 });
    await expect(page.locator('[data-testid="chatgpt-composer-pod"]')).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(800);

    // Sample first 6 real students from 《软件安全》 roster so platform progress & names are authentic
    const gbRes = await apiJson(page, 'GET', `/pwncollege_api/v1/teaching/gradebook?dojo=${encodeURIComponent(DOJO_REF)}`);
    const realStudents: Array<{ studentNumber: string; studentName: string }> = (gbRes.body?.students || [])
      .filter((s: any) => s?.studentNumber && s?.studentName && !s?.isOrphan)
      .slice(0, 6);

    const sampleDetails = [
      '详细完成了反汇编断点跟踪、跳转指令修改与堆栈验证，给出完整调试记录与漏洞根因分析。',
      '完成基本实验流程，分析验证了关键函数调用栈，附有清晰的修复代码和测试用例。',
      '实验步骤非常完整，对比了两种修补方案并验证边界条件，讨论了安全编码最佳实践。',
      '记录了程序崩溃现场与寄存器状态，完成了基础修复，但边界条件分析略简略。',
      '提交了完整实验报告，包含内存布局图、补丁 diff 与回归验证结果，思路清晰。',
      '仅给出了简短结论，缺少关键调试过程截图与修复后的验证说明。',
    ];
    const fallbackStudents = [
      { studentNumber: '2023210001', studentName: '林浩然' },
      { studentNumber: '2023210002', studentName: '周思涵' },
      { studentNumber: '2023210003', studentName: '吴明远' },
      { studentNumber: '2023210004', studentName: '郑语桐' },
      { studentNumber: '2023210005', studentName: '陈嘉铭' },
      { studentNumber: '2023210006', studentName: '黄子墨' },
    ];
    const pickedStudents = realStudents.length >= 6 ? realStudents : fallbackStudents;

    const zipBuf = buildStoreZip(
      pickedStudents.map((s, idx) => ({
        name: `${s.studentNumber}-${s.studentName}/${s.studentNumber}-${s.studentName}-软件安全随堂复核报告.txt`,
        content: `学号：${s.studentNumber}\n姓名：${s.studentName}\n课程：软件安全\n实验总结：\n${sampleDetails[idx % sampleDetails.length]}\n`,
      })),
    );

    // 1. Upload zip via composer hidden file input
    const fileInput = page.locator('[data-testid="chatgpt-composer-dock"] input[type="file"]').first();
    await fileInput.setInputFiles({
      name: '软件安全-随堂复核抽样作业.zip',
      mimeType: 'application/zip',
      buffer: zipBuf,
    });

    // Verify upload chip displays recognized 6 student submissions
    const uploadChip = page.locator('[data-testid="composer-upload-chip"]').first();
    await expect(uploadChip).toBeVisible({ timeout: 15_000 });
    await expect(uploadChip).toContainText('6', { timeout: 15_000 });

    // 2. Send natural-language grading prompt
    const textarea = page.locator('[data-testid="chatgpt-composer-pod"] textarea').first();
    await textarea.fill('请按百分制单成绩(0-100)批改这份随堂抽样作业，重点看调试步骤完整度和安全分析深度，每位同学给出一句简明评语。');
    await page.locator('[data-testid="composer-send-btn"]').click();

    // 3. Wait for InlineGradeSheetCard below AI reply
    const inlineCard = page.locator('[data-testid="inline-grade-sheet-card"]').first();
    await expect(inlineCard).toBeVisible({ timeout: 90_000 });
    await page.waitForTimeout(1000);

    // Verify right sidebar is NOT force-opened
    await expect(page.locator('[data-testid="grade-sheet-sidebar-plugin"]')).toHaveCount(0);

    // Verify default compact preview renders <= 5 student rows
    const compactRows = await inlineCard.locator('tbody tr').count();
    expect(compactRows).toBeGreaterThanOrEqual(1);
    expect(compactRows).toBeLessThanOrEqual(5);

    // Zero jargon / zero OS emoji in inline card
    const cardText = (await inlineCard.textContent()) || '';
    expect(JARGON_RE.test(cardText)).toBe(false);
    expect(OS_EMOJI_RE.test(cardText)).toBe(false);

    // Screenshot 03: Compact inline card below AI reply, sidebar closed
    await inlineCard.scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await capturePair(page, '03-cocreate-inline-card-compact.png');

    // 4. Click expand in-place -> verify all 6 student rows visible inside chat stream
    const expandBtn = inlineCard.locator('[data-testid="inline-grade-expand-btn"]').first();
    await expect(expandBtn).toBeVisible({ timeout: 5_000 });
    await expandBtn.click();
    await page.waitForTimeout(400);
    expect(await inlineCard.locator('tbody tr').count()).toBeGreaterThanOrEqual(6);

    // Screenshot 04: Inline card expanded in-place inside chat stream
    await inlineCard.scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await capturePair(page, '04-cocreate-inline-card-expanded.png');

    // 5. Click 「在侧边栏打开」 -> verify GradeSheetPlugin opens on right sidebar
    const openSidebarBtn = inlineCard.locator('[data-testid="inline-grade-open-sidebar-btn"]').first();
    await expect(openSidebarBtn).toBeVisible({ timeout: 5_000 });
    await openSidebarBtn.click();
    const sidebarPlugin = page.locator('[data-testid="grade-sheet-sidebar-plugin"]').first();
    await expect(sidebarPlugin).toBeVisible({ timeout: 15_000 });
    await page.waitForTimeout(500);

    // 6. Send follow-up score adjustment prompt -> verify v2 delta highlights sync in both card and sidebar
    await textarea.fill('整体统一加 2 分，上限 100 分');
    await page.locator('[data-testid="composer-send-btn"]').click();

    await expect(sidebarPlugin.locator('.v4-grade-delta-pos').first()).toBeVisible({ timeout: 60_000 });
    await expect(sidebarPlugin).toContainText('+2', { timeout: 15_000 });
    const latestCard = page.locator('[data-testid="inline-grade-sheet-card"]').last();
    await expect(latestCard).toContainText('v2', { timeout: 15_000 });
    await expect(latestCard).toContainText('+2', { timeout: 15_000 });
    await page.waitForTimeout(600);

    // Screenshot 05: Right sidebar grade sheet open alongside chat with v2 delta highlights
    await capturePair(page, '05-cocreate-sidebar-gradesheet.png');

    // 7. Click 「保存到课程成绩单」 in sidebar and verify saved status
    const saveBtn = sidebarPlugin.locator('[data-testid="sidebar-grade-save-btn"]').first();
    await expect(saveBtn).toBeVisible({ timeout: 5_000 });
    await saveBtn.click();
    await expect(sidebarPlugin).toContainText('已保存', { timeout: 15_000 });

    expect(pageErrors).toEqual([]);
  });
});
