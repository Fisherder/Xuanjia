import type {
  AnyRecord,
  Artifact,
  GradeSheetColumn,
  GradeSheetData,
  GradeSheetFileInfo,
  GradeSheetRow,
  GradeSheetStats,
  UploadCardItem,
} from '../../core/types.ts';

export interface GradeSheetColumnGroup {
  groupKey: string;
  groupTitle: string;
  isGrouped: boolean;
  columns: GradeSheetColumn[];
}

export type GradeSheetFilterKind = 'all' | 'attention' | 'missing';

export const GRADING_UPLOAD_EXT_RE = /\.(zip|tar\.gz|tgz|7z|rar|xls|xlsx|csv)$/i;
export const ARCHIVE_UPLOAD_EXT_RE = /\.(zip|tar\.gz|tgz|7z|rar)$/i;
export const SPREADSHEET_UPLOAD_EXT_RE = /\.(xls|xlsx|csv)$/i;
export const GRADING_FILENAME_HINT_RE = /(作业|实验|提交|qdb|成绩|名单|平时)/i;

export function isGradingUploadCandidate(filename: string): boolean {
  return GRADING_UPLOAD_EXT_RE.test(filename.trim().toLowerCase());
}

export function isArchiveUploadFilename(filename: string): boolean {
  return ARCHIVE_UPLOAD_EXT_RE.test(filename.trim().toLowerCase());
}

export function isSpreadsheetUploadFilename(filename: string): boolean {
  return SPREADSHEET_UPLOAD_EXT_RE.test(filename.trim().toLowerCase());
}

export function hasGradingStagedUploads(uploads: UploadCardItem[]): boolean {
  return uploads.some(
    (u) =>
      u.gradingKind === 'student_submissions_archive' ||
      u.gradingKind === 'gradebook_sheet' ||
      isSpreadsheetUploadFilename(u.name) ||
      /\.(7z|rar)$/i.test(u.name) ||
      (u.isArchive && GRADING_FILENAME_HINT_RE.test(u.name)) ||
      GRADING_FILENAME_HINT_RE.test(u.name),
  );
}

export function resolveStagingUploadBadge(res: AnyRecord, fallbackFilename: string): {
  kind: string;
  summaryLabel: string;
  studentCount?: number;
  unitCount?: number;
} {
  const kind = String(res?.kind || res?.gradingUploadKind || '').trim();
  const unitCount = typeof res?.unitCount === 'number' ? res.unitCount : undefined;
  const studentCount = typeof res?.studentCount === 'number' ? res.studentCount : undefined;
  if (typeof res?.summaryLabel === 'string' && res.summaryLabel.trim()) {
    return {
      kind,
      summaryLabel: res.summaryLabel.trim(),
      studentCount,
      unitCount,
    };
  }
  if (kind === 'student_submissions_archive') {
    const count = unitCount ?? studentCount ?? 0;
    return {
      kind,
      summaryLabel: count > 0 ? `识别 ${count} 份学生提交` : '学生作业压缩包已就绪',
      studentCount,
      unitCount,
    };
  }
  if (kind === 'gradebook_sheet') {
    const count = studentCount ?? unitCount ?? 0;
    return {
      kind,
      summaryLabel: count > 0 ? `识别 ${count} 人名单` : `${fallbackFilename} 已就绪`,
      studentCount,
      unitCount,
    };
  }
  return {
    kind,
    summaryLabel: '已就绪',
    studentCount,
    unitCount,
  };
}

export function extractGradeSheetRaw(artifact: Artifact | AnyRecord | null | undefined): AnyRecord | null {
  if (!artifact || typeof artifact !== 'object') return null;
  const revContent = artifact.revision?.content ?? artifact.content;
  if (revContent && typeof revContent === 'object' && !Array.isArray(revContent)) {
    return revContent as AnyRecord;
  }
  if (Array.isArray(artifact.columns) || Array.isArray(artifact.rows)) {
    return artifact as AnyRecord;
  }
  return null;
}

function normalizeFileInfo(raw: AnyRecord): GradeSheetFileInfo {
  return {
    name: String(raw?.name || raw?.filename || '提交文件'),
    words: typeof raw?.words === 'number' ? raw.words : typeof raw?.wordCount === 'number' ? raw.wordCount : undefined,
    images: typeof raw?.images === 'number' ? raw.images : typeof raw?.imageCount === 'number' ? raw.imageCount : undefined,
    excerpt: typeof raw?.excerpt === 'string' ? raw.excerpt : undefined,
    previewText: typeof raw?.previewText === 'string' ? raw.previewText : typeof raw?.text === 'string' ? raw.text : undefined,
    path: typeof raw?.path === 'string' ? raw.path : undefined,
  };
}

export function normalizeGradeSheetData(
  rawInput: AnyRecord | null | undefined,
  fallback?: { title?: string; revision?: number; dojoId?: number | null },
): GradeSheetData {
  const src = rawInput && typeof rawInput === 'object' ? rawInput : {};
  const rawColumns: AnyRecord[] = Array.isArray(src.columns) ? src.columns : [];
  const columns: GradeSheetColumn[] = rawColumns.map((col, idx) => ({
    key: String(col?.key || col?.columnKey || `col_${idx + 1}`),
    groupKey: col?.groupKey ? String(col.groupKey) : undefined,
    groupTitle: col?.groupTitle ? String(col.groupTitle) : undefined,
    title: String(col?.title || col?.label || col?.key || `成绩 ${idx + 1}`),
    minScore: typeof col?.minScore === 'number' ? col.minScore : 0,
    maxScore: typeof col?.maxScore === 'number' ? col.maxScore : 100,
    linkedChallengeId: col?.linkedChallengeId ?? null,
    qdbColIndex: typeof col?.qdbColIndex === 'number' ? col.qdbColIndex : null,
    publishedToStudents: Boolean(col?.publishedToStudents),
  }));

  const rawRows: AnyRecord[] = Array.isArray(src.rows) ? src.rows : [];
  const rows: GradeSheetRow[] = rawRows.map((row, idx) => {
    const scoresObj: Record<string, number | null> = {};
    const rawScores = row?.scores && typeof row.scores === 'object' ? row.scores : {};
    for (const [k, v] of Object.entries(rawScores)) {
      if (v === null || v === undefined || v === '') {
        scoresObj[k] = null;
      } else {
        const num = Number(v);
        scoresObj[k] = Number.isFinite(num) ? num : null;
      }
    }

    const deltasObj: Record<string, number> = {};
    const rawDeltas = row?.deltas && typeof row.deltas === 'object' ? row.deltas : {};
    for (const [k, v] of Object.entries(rawDeltas)) {
      const num = Number(v);
      if (Number.isFinite(num) && num !== 0) deltasObj[k] = num;
    }

    const statusesObj: Record<string, string> = {};
    const rawStatuses = row?.statuses && typeof row.statuses === 'object' ? row.statuses : {};
    for (const [k, v] of Object.entries(rawStatuses)) {
      if (v != null) statusesObj[k] = String(v);
    }

    const attentionRaw = row?.attention && typeof row.attention === 'object' ? row.attention : null;
    const attention = attentionRaw
      ? {
          flag: attentionRaw.flag ? String(attentionRaw.flag) : '',
          note: attentionRaw.note ? String(attentionRaw.note) : '',
        }
      : undefined;

    const ppRaw = row?.platformProgress && typeof row.platformProgress === 'object' ? row.platformProgress : null;
    const platformProgress = ppRaw
      ? {
          solved: typeof ppRaw.solved === 'number' ? ppRaw.solved : undefined,
          total: typeof ppRaw.total === 'number' ? ppRaw.total : undefined,
          challengeSolved: typeof ppRaw.challengeSolved === 'boolean' ? ppRaw.challengeSolved : undefined,
          attempts: typeof ppRaw.attempts === 'number' ? ppRaw.attempts : undefined,
          label: typeof ppRaw.label === 'string' ? ppRaw.label : undefined,
        }
      : undefined;

    return {
      studentNumber: String(row?.studentNumber || `row_${idx + 1}`),
      studentName: String(row?.studentName || '未命名学生'),
      userId: typeof row?.userId === 'number' ? row.userId : null,
      rosterStatus: row?.rosterStatus ? String(row.rosterStatus) : 'ROSTER',
      platformProgress,
      scores: scoresObj,
      deltas: deltasObj,
      statuses: statusesObj,
      attention,
      comment: typeof row?.comment === 'string' ? row.comment : '',
      files: Array.isArray(row?.files) ? row.files.map(normalizeFileInfo) : [],
    };
  });

  const exportUrlsRaw = src.exportUrls && typeof src.exportUrls === 'object' ? src.exportUrls : {};
  const data: GradeSheetData = {
    schemaVersion: typeof src.schemaVersion === 'string' ? src.schemaVersion : 'grade-sheet.v1',
    title: String(src.title || fallback?.title || '课程批改成绩单'),
    dojoId: typeof src.dojoId === 'number' ? src.dojoId : fallback?.dojoId ?? null,
    dojoRef: src.dojoRef ? String(src.dojoRef) : null,
    dojoName: src.dojoName ? String(src.dojoName) : undefined,
    ruleSummary: src.ruleSummary ? String(src.ruleSummary) : undefined,
    savedToGradebook: Boolean(src.savedToGradebook),
    publishedToStudents: Boolean(src.publishedToStudents),
    gradebookId: src.gradebookId ?? null,
    revision: typeof src.revision === 'number' ? src.revision : fallback?.revision ?? 1,
    deltaSummary: src.deltaSummary ? String(src.deltaSummary) : undefined,
    stats: src.stats && typeof src.stats === 'object' ? (src.stats as GradeSheetStats) : undefined,
    columns,
    rows,
    exportUrls: {
      ...(exportUrlsRaw.xls ? { xls: String(exportUrlsRaw.xls) } : {}),
      ...(exportUrlsRaw.xlsx ? { xlsx: String(exportUrlsRaw.xlsx) } : {}),
      ...(exportUrlsRaw.csv ? { csv: String(exportUrlsRaw.csv) } : {}),
    },
  };

  data.stats = computeGradeSheetStats(data);
  return data;
}

export function groupGradeSheetColumns(columns: GradeSheetColumn[]): {
  groups: GradeSheetColumnGroup[];
  hasMultiLevelHeader: boolean;
} {
  const groups: GradeSheetColumnGroup[] = [];
  for (const col of columns) {
    const gKey = col.groupKey || '';
    const gTitle = col.groupTitle || '';
    const prev = groups[groups.length - 1];
    if (gKey && prev && prev.groupKey === gKey) {
      prev.columns.push(col);
      prev.isGrouped = prev.columns.length > 1 || Boolean(gTitle && gTitle !== col.title);
    } else {
      groups.push({
        groupKey: gKey || col.key,
        groupTitle: gTitle || col.title,
        isGrouped: Boolean(gTitle && gTitle !== col.title),
        columns: [col],
      });
    }
  }
  const hasMultiLevelHeader = groups.some((g) => g.columns.length > 1 || g.isGrouped);
  return { groups, hasMultiLevelHeader };
}

export function isRowAttention(row: GradeSheetRow): boolean {
  return Boolean(
    row.attention?.flag ||
      row.attention?.note ||
      String(row.rosterStatus || '').toUpperCase() === 'ORPHAN' ||
      String(row.rosterStatus || '').toUpperCase() === 'ARCHIVE_ORPHAN',
  );
}

export function isRowMissing(row: GradeSheetRow, columns: GradeSheetColumn[]): boolean {
  if (String(row.rosterStatus || '').toUpperCase() === 'MISSING') return true;
  if (columns.length === 0) return false;
  return columns.some((col) => {
    const status = String(row.statuses?.[col.key] || '').toUpperCase();
    return status === 'MISSING' || row.scores?.[col.key] === null || row.scores?.[col.key] === undefined;
  });
}

export function computeGradeSheetStats(data: GradeSheetData): Required<GradeSheetStats> {
  const rows = data.rows || [];
  const columns = data.columns || [];
  const provided = data.stats || {};

  let computedSubmitted = 0;
  let computedMissing = 0;
  let computedAttention = 0;
  let computedOrphan = 0;

  for (const row of rows) {
    if (isRowAttention(row)) computedAttention += 1;
    const statusUpper = String(row.rosterStatus || '').toUpperCase();
    if (statusUpper === 'ORPHAN' || statusUpper === 'ARCHIVE_ORPHAN') computedOrphan += 1;
    const missing = isRowMissing(row, columns);
    if (missing) {
      computedMissing += 1;
    } else {
      computedSubmitted += 1;
    }
  }

  const columnAverages: Record<string, number> = {};
  for (const col of columns) {
    let sum = 0;
    let count = 0;
    for (const row of rows) {
      const val = row.scores?.[col.key];
      if (typeof val === 'number' && Number.isFinite(val)) {
        sum += val;
        count += 1;
      }
    }
    if (count > 0) {
      columnAverages[col.key] = Math.round((sum / count) * 10) / 10;
    }
  }

  return {
    rosterTotal: typeof provided.rosterTotal === 'number' ? provided.rosterTotal : rows.length,
    submittedCount:
      typeof provided.submittedCount === 'number' && rows.length === 0
        ? provided.submittedCount
        : rows.length > 0
          ? computedSubmitted
          : typeof provided.submittedCount === 'number'
            ? provided.submittedCount
            : 0,
    missingCount: rows.length > 0 ? computedMissing : typeof provided.missingCount === 'number' ? provided.missingCount : 0,
    attentionCount:
      rows.length > 0 ? computedAttention : typeof provided.attentionCount === 'number' ? provided.attentionCount : 0,
    orphanCount: rows.length > 0 ? computedOrphan : typeof provided.orphanCount === 'number' ? provided.orphanCount : 0,
    columnAverages: Object.keys(columnAverages).length > 0 ? columnAverages : provided.columnAverages || {},
  };
}

export function filterGradeSheetRows(
  rows: GradeSheetRow[],
  columns: GradeSheetColumn[],
  query: string,
  filter: GradeSheetFilterKind,
): GradeSheetRow[] {
  const q = query.trim().toLowerCase();
  return rows.filter((row) => {
    if (filter === 'attention' && !isRowAttention(row)) return false;
    if (filter === 'missing' && !isRowMissing(row, columns)) return false;
    if (!q) return true;
    return (
      row.studentNumber.toLowerCase().includes(q) ||
      row.studentName.toLowerCase().includes(q) ||
      (row.comment || '').toLowerCase().includes(q) ||
      (row.attention?.note || '').toLowerCase().includes(q)
    );
  });
}

export function countChangedCells(rows: GradeSheetRow[]): number {
  let count = 0;
  for (const row of rows) {
    if (!row.deltas) continue;
    for (const val of Object.values(row.deltas)) {
      if (typeof val === 'number' && Number.isFinite(val) && val !== 0) count += 1;
    }
  }
  return count;
}

export function formatScoreValue(score: number | null | undefined, status?: string): string {
  if (String(status || '').toUpperCase() === 'MISSING' || score === null || score === undefined) {
    return '未交';
  }
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

export function formatDeltaBadge(delta: number | undefined | null): string | null {
  if (typeof delta !== 'number' || !Number.isFinite(delta) || delta === 0) return null;
  const formatted = Number.isInteger(delta) ? String(delta) : delta.toFixed(1);
  return delta > 0 ? `+${formatted}` : formatted;
}

export function formatPlatformProgressLabel(progress?: GradeSheetRow['platformProgress']): string {
  if (!progress) return '暂无平台记录';
  if (progress.label && progress.label.trim()) return progress.label.trim();
  if (typeof progress.solved === 'number' && typeof progress.total === 'number' && progress.total > 0) {
    return `${progress.solved} / ${progress.total} 题解出`;
  }
  if (progress.challengeSolved === true) return '本题已通关';
  if (progress.challengeSolved === false) {
    return typeof progress.attempts === 'number' && progress.attempts > 0
      ? `未解出（尝试 ${progress.attempts} 次）`
      : '未解出';
  }
  return '暂无平台记录';
}

export function resolveGradeSheetExportUrl(
  data: GradeSheetData,
  artifactId: string,
  format: 'xls' | 'xlsx' | 'csv',
): string {
  const direct = data.exportUrls?.[format];
  if (direct && direct.trim()) return direct.trim();
  const qs = new URLSearchParams({ format, artifactId });
  if (data.dojoRef) qs.set('dojo', data.dojoRef);
  else if (data.dojoId != null) qs.set('dojo', String(data.dojoId));
  return `/pwncollege_api/v1/teaching/gradebook/export?${qs.toString()}`;
}

export function resolveGradebookManageHref(data: GradeSheetData): string {
  if (data.dojoRef) return `/teacher/courses?dojo=${encodeURIComponent(data.dojoRef)}&tab=grades`;
  if (data.dojoId != null) return `/teacher/courses?dojo=${encodeURIComponent(String(data.dojoId))}&tab=grades`;
  return '/teacher/grades';
}
