import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  resolveCanvasPluginId,
  serializeArtifactToVirtualFiles,
} from '../src/core/store/canvas-engine.ts';
import { resolveImplicitExecutionMode } from '../src/core/store/composer-machine.ts';
import { resolveDeepLinkPlan } from '../src/core/store/deeplink-hydrator.ts';
import {
  computeGradeSheetStats,
  countChangedCells,
  filterGradeSheetRows,
  formatDeltaBadge,
  formatPlatformProgressLabel,
  formatScoreValue,
  groupGradeSheetColumns,
  hasGradingStagedUploads,
  isGradingUploadCandidate,
  normalizeGradeSheetData,
  resolveGradebookManageHref,
  resolveGradeSheetExportUrl,
  resolveStagingUploadBadge,
} from '../src/v4-views/shared/grade-sheet-utils.ts';

test('resolveCanvasPluginId and virtual file serialization support grade-sheet artifacts', () => {
  assert.equal(resolveCanvasPluginId('grade-sheet'), 'grade-sheet');
  assert.equal(resolveCanvasPluginId('grade_sheet'), 'grade-sheet');

  const files = serializeArtifactToVirtualFiles({
    id: 'art_grade_1',
    title: '软件安全第 1 次实验成绩单',
    type: 'grade-sheet',
    status: 'DRAFT',
    currentRevision: 1,
    revision: {
      revision: 1,
      content: {
        title: '软件安全第 1 次实验成绩单',
        columns: [{ key: 'lab1:base', title: '基础题' }],
        rows: [],
      },
    },
  });
  assert.equal(files.length, 1);
  assert.equal(files[0].path, 'grade-sheet.json');
  assert.equal(files[0].language, 'json');
});

test('resolveDeepLinkPlan handles ?intent=grading cleanly with course binding and no jargon pills', () => {
  const plan = resolveDeepLinkPlan('?dojo=softsec&intent=grading&returnTo=%2Fteacher%2Fgrades', {
    teacherDojos: [
      { id: 42, referenceId: 'softsec', name: '软件安全', modules: [] },
    ],
  });

  assert.equal(plan.intent, 'grading');
  assert.equal(plan.mode, 'project_landing');
  assert.equal(plan.targetDojoId, 42);
  assert.equal(plan.targetDojoRef, 'softsec');
  assert.equal(plan.contextPills.length, 0);
  assert.equal(plan.activeSkill, null);
  assert.equal(plan.returnLabel, '成绩管理');
  assert.equal(plan.focusComposer, true);
});

test('grading upload candidate detection, staging badge formatting, smart chips, and implicit mode', () => {
  for (const name of ['hw1.zip', 'lab.tar.gz', 'lab.tgz', 'sub.7z', 'sub.rar', 'qdb.xls', 'grades.xlsx', 'roster.csv']) {
    assert.equal(isGradingUploadCandidate(name), true, `expected ${name} to be grading candidate`);
  }
  for (const name of ['slides.pdf', 'report.docx', 'main.c', 'shot.png']) {
    assert.equal(isGradingUploadCandidate(name), false, `expected ${name} not to be grading candidate`);
  }

  const archiveBadge = resolveStagingUploadBadge(
    { kind: 'student_submissions_archive', unitCount: 68 },
    '第一次实验作业.zip',
  );
  assert.equal(archiveBadge.summaryLabel, '识别 68 份学生提交');

  const sheetBadge = resolveStagingUploadBadge(
    { kind: 'gradebook_sheet', studentCount: 70 },
    'qdb.xls',
  );
  assert.equal(sheetBadge.summaryLabel, '识别 70 人名单');

  assert.equal(
    hasGradingStagedUploads([
      { id: 'u1', name: 'pkg.zip', state: 'ready', gradingKind: 'student_submissions_archive' },
    ]),
    true,
  );
  assert.equal(
    hasGradingStagedUploads([
      { id: 'u2', name: '第一次实验作业.zip', state: 'ready', isArchive: true },
    ]),
    true,
  );
  assert.equal(
    hasGradingStagedUploads([
      { id: 'u3', name: 'buffer-overflow-ctf.zip', state: 'ready', isArchive: true, gradingKind: 'ctf_package' },
    ]),
    false,
  );

  const mode = resolveImplicitExecutionMode({
    text: '这份压缩包里有哪些同学没交？',
    contextPills: [],
    uploads: [
      { id: 'u1', materialId: 'mat_1', name: 'hw1.zip', state: 'ready', gradingKind: 'student_submissions_archive' },
    ],
    activeSkill: null,
  });
  assert.deepEqual(mode, { executionMode: 'auto', materialQuestion: false });
});

test('grade-sheet normalization, grouped columns, stats, filtering, deltas, and export URLs', () => {
  const data = normalizeGradeSheetData({
    title: '《软件安全》第一次实验成绩单',
    dojoId: 42,
    dojoRef: 'softsec',
    savedToGradebook: false,
    publishedToStudents: false,
    revision: 2,
    columns: [
      { key: 'lab1:base', groupKey: 'lab1', groupTitle: '第一次实验', title: '基础题', minScore: 70, maxScore: 100 },
      { key: 'lab1:thinking', groupKey: 'lab1', groupTitle: '第一次实验', title: '思考题', minScore: 0, maxScore: 100 },
      { key: 'midterm', title: '期中报告', minScore: 0, maxScore: 100 },
    ],
    rows: [
      {
        studentNumber: '20230001',
        studentName: '张三',
        rosterStatus: 'ROSTER',
        platformProgress: { solved: 9, total: 10, challengeSolved: true, attempts: 2 },
        scores: { 'lab1:base': 94, 'lab1:thinking': 100, midterm: 95 },
        deltas: { 'lab1:base': 3 },
        statuses: { 'lab1:base': 'DRAFT', 'lab1:thinking': 'DRAFT', midterm: 'DRAFT' },
        comment: '实验步骤完整，思考题已通关。',
        files: [{ name: '实验报告.docx', words: 2400, images: 8, excerpt: '步骤 1...' }],
      },
      {
        studentNumber: '20230002',
        studentName: '李四',
        rosterStatus: 'ROSTER',
        platformProgress: { solved: 3, total: 10, challengeSolved: false, attempts: 2 },
        scores: { 'lab1:base': 86, 'lab1:thinking': 55, midterm: null },
        deltas: { 'lab1:thinking': -5 },
        statuses: { 'lab1:base': 'DRAFT', 'lab1:thinking': 'DRAFT', midterm: 'MISSING' },
        attention: { flag: 'PLATFORM_MISMATCH', note: '报告提及已完成实验，但平台暂无本题通关记录' },
        comment: '请核对平台上机记录。',
        files: [],
      },
    ],
  });

  const { groups, hasMultiLevelHeader } = groupGradeSheetColumns(data.columns);
  assert.equal(hasMultiLevelHeader, true);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].groupTitle, '第一次实验');
  assert.equal(groups[0].columns.length, 2);
  assert.equal(groups[1].columns.length, 1);

  const stats = computeGradeSheetStats(data);
  assert.equal(stats.rosterTotal, 2);
  assert.equal(stats.submittedCount, 1);
  assert.equal(stats.missingCount, 1);
  assert.equal(stats.attentionCount, 1);
  assert.equal(stats.columnAverages['lab1:base'], 90);
  assert.equal(stats.columnAverages['lab1:thinking'], 77.5);

  assert.equal(countChangedCells(data.rows), 2);
  assert.equal(formatDeltaBadge(3), '+3');
  assert.equal(formatDeltaBadge(-5), '-5');
  assert.equal(formatDeltaBadge(0), null);
  assert.equal(formatScoreValue(null, 'MISSING'), '未交');
  assert.equal(formatScoreValue(94, 'DRAFT'), '94');
  assert.equal(formatPlatformProgressLabel(data.rows[0].platformProgress), '9 / 10 题解出');

  assert.equal(filterGradeSheetRows(data.rows, data.columns, '', 'attention').length, 1);
  assert.equal(filterGradeSheetRows(data.rows, data.columns, '', 'missing').length, 1);
  assert.equal(filterGradeSheetRows(data.rows, data.columns, '张三', 'all').length, 1);

  assert.equal(
    resolveGradeSheetExportUrl(data, 'art_1', 'xlsx'),
    '/pwncollege_api/v1/teaching/gradebook/export?format=xlsx&artifactId=art_1&dojo=softsec',
  );
  assert.equal(resolveGradebookManageHref(data), '/teacher/courses?dojo=softsec&tab=grades');
});

test('UnifiedStreamController forwards grade-sheet artifactType on canvas.open and canvas.revision_created', async () => {
  const { UnifiedStreamController } = await import('../src/core/store/stream-controller.ts');
  const openEvents: Array<{ artifactId: string; artifactType: string; title: string }> = [];
  const revEvents: Array<{ artifactId: string; revisionNumber: number; artifactType?: string; title?: string }> = [];
  const ctrl = new UnifiedStreamController({
    onSessionMeta: () => {},
    onReasoningStart: () => {},
    onReasoningDone: () => {},
    onToolStep: () => {},
    onBatchedFrame: () => {},
    onMessageDone: () => {},
    onCanvasOpen: (p) => openEvents.push({ artifactId: p.artifactId, artifactType: p.artifactType, title: p.title }),
    onCanvasRevisionCreated: (p) =>
      revEvents.push({
        artifactId: p.artifactId,
        revisionNumber: p.revisionNumber,
        artifactType: p.artifactType,
        title: p.title,
      }),
    onVerifyLint: () => {},
    onVerifySandboxResult: () => {},
    onStreamAborted: () => {},
    onStreamError: () => {},
    onConnectionHealth: () => {},
  });

  ctrl.dispatchParsedFrame(
    'canvas.open',
    JSON.stringify({
      artifactId: 'art_gs_1',
      artifactType: 'grade-sheet',
      title: '实验成绩单',
      targetRevision: 1,
    }),
  );
  ctrl.dispatchParsedFrame(
    'canvas.revision_created',
    JSON.stringify({
      artifactId: 'art_gs_1',
      revisionId: 'rev_2',
      revisionNumber: 2,
      artifactType: 'grade-sheet',
      title: '实验成绩单',
    }),
  );

  assert.equal(openEvents.length, 1);
  assert.equal(openEvents[0].artifactType, 'grade-sheet');
  assert.equal(revEvents.length, 1);
  assert.equal(revEvents[0].artifactType, 'grade-sheet');
  assert.equal(revEvents[0].revisionNumber, 2);
});
