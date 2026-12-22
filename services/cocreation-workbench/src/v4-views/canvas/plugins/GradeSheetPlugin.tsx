import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  LoaderCircle,
  Save,
  Search,
  X,
} from 'lucide-react';
import { api, key, useNormalizedShellState } from '../../shared/store-bridge';
import {
  computeGradeSheetStats,
  countChangedCells,
  extractGradeSheetRaw,
  filterGradeSheetRows,
  formatDeltaBadge,
  formatPlatformProgressLabel,
  formatScoreValue,
  groupGradeSheetColumns,
  isRowAttention,
  normalizeGradeSheetData,
  resolveGradebookManageHref,
  resolveGradeSheetExportUrl,
  type GradeSheetFilterKind,
} from '../../shared/grade-sheet-utils';
import type { AnyRecord, Artifact, GradeSheetData, GradeSheetRow } from '../../shared/v4-types';

export interface GradeSheetPluginProps {
  artifact: Artifact | AnyRecord;
  revisionNumber: number;
  isReadonly: boolean;
  selectedStudentNumber?: string | null;
  onSelectStudent?: (studentNumber: string | null) => void;
}

export function GradeSheetPlugin({
  artifact,
  revisionNumber,
  isReadonly,
  selectedStudentNumber = null,
  onSelectStudent,
}: GradeSheetPluginProps) {
  const { actions } = useNormalizedShellState();
  const revNum = Math.max(1, Number(revisionNumber || artifact.currentRevision || 1));

  const rawSheet = useMemo(() => extractGradeSheetRaw(artifact), [artifact]);
  const data = useMemo(
    () =>
      normalizeGradeSheetData(rawSheet, {
        title: artifact.title,
        revision: revNum,
        dojoId: artifact.dojoId ?? null,
      }),
    [rawSheet, artifact.title, artifact.dojoId, revNum],
  );

  const stats = useMemo(() => computeGradeSheetStats(data), [data]);
  const { groups, hasMultiLevelHeader } = useMemo(
    () => groupGradeSheetColumns(data.columns),
    [data.columns],
  );
  const changedCount = useMemo(() => countChangedCells(data.rows), [data.rows]);

  const [searchQuery, setSearchQuery] = useState('');
  const [filterKind, setFilterKind] = useState<GradeSheetFilterKind>('all');
  const [localSelectedStudent, setLocalSelectedStudent] = useState<string | null>(selectedStudentNumber);
  const [activeFileIndex, setActiveFileIndex] = useState(0);
  const [editingCell, setEditingCell] = useState<{ studentNumber: string; colKey: string; draft: string } | null>(
    null,
  );
  const [commentDraft, setCommentDraft] = useState('');
  const [savingCell, setSavingCell] = useState(false);
  const [savingToGradebook, setSavingToGradebook] = useState(false);
  const [togglingPublish, setTogglingPublish] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const exportMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (selectedStudentNumber !== undefined) {
      setLocalSelectedStudent(selectedStudentNumber);
    }
  }, [selectedStudentNumber]);

  const selectedRow: GradeSheetRow | null = useMemo(() => {
    if (!localSelectedStudent) return null;
    return data.rows.find((r) => r.studentNumber === localSelectedStudent) || null;
  }, [data.rows, localSelectedStudent]);

  useEffect(() => {
    setActiveFileIndex(0);
    setCommentDraft(selectedRow?.comment || '');
  }, [selectedRow?.studentNumber, selectedRow?.comment]);

  useEffect(() => {
    if (!exportMenuOpen) return;
    const onOutside = (e: Event) => {
      if (exportMenuRef.current && !e.composedPath().includes(exportMenuRef.current)) {
        setExportMenuOpen(false);
      }
    };
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        setExportMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onEsc, true);
    return () => {
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onEsc, true);
    };
  }, [exportMenuOpen]);

  const filteredRows = useMemo(
    () => filterGradeSheetRows(data.rows, data.columns, searchQuery, filterKind),
    [data.rows, data.columns, searchQuery, filterKind],
  );

  const selectStudent = (studentNumber: string | null) => {
    setLocalSelectedStudent(studentNumber);
    onSelectStudent?.(studentNumber);
  };

  const persistUpdatedSheet = async (nextData: GradeSheetData, instruction: string) => {
    if (isReadonly) return;
    setSavingCell(true);
    setStatusError(null);
    try {
      const recalculated: GradeSheetData = {
        ...nextData,
        stats: computeGradeSheetStats(nextData),
      };
      await actions.syncGradeSheetContent?.(String(artifact.id), revNum, recalculated, {
        persist: true,
        instruction,
      });
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : '保存修改失败');
    } finally {
      setSavingCell(false);
    }
  };

  const commitScoreEdit = async () => {
    if (!editingCell) return;
    const { studentNumber, colKey, draft } = editingCell;
    setEditingCell(null);
    const trimmed = draft.trim();
    const targetCol = data.columns.find((c) => c.key === colKey);
    const minScore = targetCol?.minScore ?? 0;
    const maxScore = targetCol?.maxScore ?? 100;

    let nextScore: number | null;
    if (trimmed === '' || trimmed === '未交') {
      nextScore = null;
    } else {
      const parsed = Number(trimmed);
      if (!Number.isFinite(parsed)) return;
      nextScore = Math.max(minScore, Math.min(maxScore, Math.round(parsed * 10) / 10));
    }

    const row = data.rows.find((r) => r.studentNumber === studentNumber);
    if (!row) return;
    const prevScore = row.scores?.[colKey] ?? null;
    if (prevScore === nextScore) return;

    const nextRows = data.rows.map((r) => {
      if (r.studentNumber !== studentNumber) return r;
      const nextScores = { ...r.scores, [colKey]: nextScore };
      const nextStatuses = {
        ...(r.statuses || {}),
        [colKey]: nextScore === null ? 'MISSING' : 'CONFIRMED',
      };
      const nextDeltas = { ...(r.deltas || {}) };
      if (typeof prevScore === 'number' && typeof nextScore === 'number') {
        const diff = Math.round((nextScore - prevScore) * 10) / 10;
        if (diff !== 0) nextDeltas[colKey] = diff;
        else delete nextDeltas[colKey];
      } else {
        delete nextDeltas[colKey];
      }
      return {
        ...r,
        scores: nextScores,
        statuses: nextStatuses,
        deltas: nextDeltas,
      };
    });

    await persistUpdatedSheet(
      { ...data, rows: nextRows },
      `调整 ${row.studentName}（${studentNumber}）${targetCol?.title || colKey} 为 ${nextScore ?? '未交'}`,
    );
  };

  const commitCommentEdit = async () => {
    if (!selectedRow || isReadonly) return;
    const trimmed = commentDraft.trim();
    if (trimmed === (selectedRow.comment || '').trim()) return;
    const nextRows = data.rows.map((r) =>
      r.studentNumber === selectedRow.studentNumber ? { ...r, comment: trimmed } : r,
    );
    await persistUpdatedSheet(
      { ...data, rows: nextRows },
      `更新 ${selectedRow.studentName}（${selectedRow.studentNumber}）评语`,
    );
    actions.notify?.('学生评语已保存并同步。');
  };

  const handleCommitToGradebook = async () => {
    if (savingToGradebook || !artifact.id) return;
    setSavingToGradebook(true);
    setStatusError(null);
    try {
      const payload: AnyRecord = {
        artifactId: String(artifact.id),
        revision: revNum,
      };
      if (data.dojoRef) payload.dojo = data.dojoRef;
      else if (data.dojoId != null) payload.dojo = data.dojoId;

      const res = await api<AnyRecord>('/gradebook/commit-artifact', {
        method: 'POST',
        key: key(),
        body: payload,
      });

      actions.patchCachedGradeSheetMeta?.(
        String(artifact.id),
        {
          savedToGradebook: true,
          ...(res?.publishedToStudents !== undefined
            ? { publishedToStudents: Boolean(res.publishedToStudents) }
            : {}),
          ...(res?.gradebookId !== undefined ? { gradebookId: res.gradebookId } : {}),
          ...(res?.dojoId !== undefined ? { dojoId: Number(res.dojoId) } : {}),
          ...(res?.dojoRef ? { dojoRef: String(res.dojoRef) } : {}),
        },
        revNum,
      );
      actions.notify?.('已保存到课程成绩单（默认未向学生公布）。');
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : '保存到课程成绩单失败');
    } finally {
      setSavingToGradebook(false);
    }
  };

  const handleTogglePublishToStudents = async () => {
    if (togglingPublish || !data.savedToGradebook) return;
    const dojoTarget = data.dojoRef || data.dojoId;
    if (!dojoTarget) {
      setStatusError('未绑定课程，请先保存到指定课程成绩单。');
      return;
    }
    setTogglingPublish(true);
    setStatusError(null);
    const nextPublished = !data.publishedToStudents;
    try {
      const groupKeys = [
        ...new Set(data.columns.map((c) => c.groupKey).filter((k): k is string => Boolean(k))),
      ];
      await api('/gradebook/publish', {
        method: 'POST',
        key: key(),
        body: {
          dojo: dojoTarget,
          ...(groupKeys.length > 0 ? { groupKeys } : { all: true }),
          published: nextPublished,
        },
      });
      actions.patchCachedGradeSheetMeta?.(
        String(artifact.id),
        { publishedToStudents: nextPublished },
        revNum,
      );
      actions.notify?.(
        nextPublished ? '已向学生公布本次成绩与评语。' : '已撤回向学生公布，目前仅教师可见。',
      );
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : '切换公布状态失败');
    } finally {
      setTogglingPublish(false);
    }
  };

  const statusMeta = data.publishedToStudents
    ? { label: '已向学生公布', tone: 'published' as const }
    : data.savedToGradebook
      ? { label: '已保存 · 未公布', tone: 'saved' as const }
      : { label: '草稿 · 未保存', tone: 'draft' as const };

  const manageHref = resolveGradebookManageHref(data);
  const selectedFiles = selectedRow?.files || [];
  const activeFile = selectedFiles[activeFileIndex] || selectedFiles[0] || null;

  return (
    <div className="v4-grade-plugin" data-testid="grade-sheet-sidebar-plugin">
      <div className="v4-grade-plugin-bar">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <span className={`v4-grade-badge is-${statusMeta.tone}`}>{statusMeta.label}</span>
            {data.dojoName && (
              <span className="v4-grade-badge is-version">{data.dojoName}</span>
            )}
            {(data.deltaSummary || changedCount > 0) && (
              <span className="v4-grade-badge is-saved">
                {data.deltaSummary || `调整 ${changedCount} 处`}
              </span>
            )}
            {savingCell && (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11.5, color: 'var(--cgpt-text-secondary)' }}>
                <LoaderCircle size={12} className="v4-spin" />
                <span>同步中…</span>
              </span>
            )}
          </div>
          <div className="v4-grade-stats-line">
            <span>在册 {stats.rosterTotal} 人</span>
            <span aria-hidden="true">·</span>
            <span>已批 {stats.submittedCount} 份</span>
            {stats.missingCount > 0 && (
              <>
                <span aria-hidden="true">·</span>
                <span>有未交 {stats.missingCount} 人</span>
              </>
            )}
            {stats.attentionCount > 0 && (
              <>
                <span aria-hidden="true">·</span>
                <span className="v4-grade-warn-text">需关注 {stats.attentionCount} 人</span>
              </>
            )}
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <button
            type="button"
            className={`v4-pill-btn ${data.savedToGradebook ? '' : 'is-primary'}`}
            data-testid="sidebar-grade-save-btn"
            disabled={savingToGradebook || isReadonly || data.rows.length === 0}
            onClick={() => void handleCommitToGradebook()}
          >
            {savingToGradebook ? (
              <LoaderCircle size={13} className="v4-spin" />
            ) : data.savedToGradebook ? (
              <Check size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />
            ) : (
              <Save size={13} />
            )}
            <span>{data.savedToGradebook ? '更新课程成绩单' : '保存到课程成绩单'}</span>
          </button>

          {data.savedToGradebook && (
            <>
              <button
                type="button"
                className={`v4-pill-btn ${data.publishedToStudents ? '' : 'is-primary'}`}
                data-testid="sidebar-grade-publish-btn"
                disabled={togglingPublish || isReadonly}
                onClick={() => void handleTogglePublishToStudents()}
              >
                {togglingPublish ? (
                  <LoaderCircle size={13} className="v4-spin" />
                ) : data.publishedToStudents ? (
                  <EyeOff size={13} />
                ) : (
                  <Eye size={13} />
                )}
                <span>{data.publishedToStudents ? '撤回公布' : '向学生公布'}</span>
              </button>

              <a
                className="v4-pill-btn"
                href={manageHref}
                style={{ textDecoration: 'none' }}
              >
                <span>去成绩管理页</span>
                <ExternalLink size={12} />
              </a>
            </>
          )}

          <div ref={exportMenuRef} style={{ position: 'relative' }}>
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="sidebar-grade-export-btn"
              aria-haspopup="menu"
              aria-expanded={exportMenuOpen}
              onClick={() => setExportMenuOpen((v) => !v)}
            >
              <Download size={13} />
              <span>下载 Excel</span>
              <ChevronDown size={12} />
            </button>
            {exportMenuOpen && (
              <div
                className="v4-popover-menu"
                role="menu"
                style={{ position: 'absolute', top: 34, right: 0, width: 210 }}
              >
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={resolveGradeSheetExportUrl(data, String(artifact.id), 'xls')}
                  download
                  onClick={() => setExportMenuOpen(false)}
                >
                  <Download size={14} />
                  <span>教务原格式 (.xls)</span>
                </a>
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={resolveGradeSheetExportUrl(data, String(artifact.id), 'xlsx')}
                  download
                  onClick={() => setExportMenuOpen(false)}
                >
                  <Download size={14} />
                  <span>成绩明细 (.xlsx)</span>
                </a>
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={resolveGradeSheetExportUrl(data, String(artifact.id), 'csv')}
                  download
                  onClick={() => setExportMenuOpen(false)}
                >
                  <Download size={14} />
                  <span>纯表格 (.csv)</span>
                </a>
              </div>
            )}
          </div>
        </div>
      </div>

      {statusError && (
        <div className="v4-grade-inline-error" role="alert">
          {statusError}
        </div>
      )}

      <div className="v4-grade-plugin-filters">
        <div className="v4-grade-search-box">
          <Search size={13} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
          <input
            type="text"
            value={searchQuery}
            placeholder="搜索学号、姓名或评语…"
            aria-label="搜索学生成绩"
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          {searchQuery && (
            <button
              type="button"
              className="v4-icon-btn"
              aria-label="清除搜索"
              style={{ minWidth: 20, minHeight: 20, padding: 2 }}
              onClick={() => setSearchQuery('')}
            >
              <X size={12} />
            </button>
          )}
        </div>

        <div className="v4-grade-filter-pills" role="group" aria-label="筛选学生">
          <button
            type="button"
            className={`v4-pill-btn ${filterKind === 'all' ? 'is-primary' : ''}`}
            style={{ height: 26, padding: '0 9px', fontSize: 12 }}
            onClick={() => setFilterKind('all')}
          >
            全部 {data.rows.length}
          </button>
          <button
            type="button"
            className={`v4-pill-btn ${filterKind === 'attention' ? 'is-primary' : ''}`}
            style={{ height: 26, padding: '0 9px', fontSize: 12 }}
            onClick={() => setFilterKind('attention')}
          >
            需关注 {stats.attentionCount}
          </button>
          <button
            type="button"
            className={`v4-pill-btn ${filterKind === 'missing' ? 'is-primary' : ''}`}
            style={{ height: 26, padding: '0 9px', fontSize: 12 }}
            onClick={() => setFilterKind('missing')}
          >
            有未交 {stats.missingCount}
          </button>
        </div>
      </div>

      <div className="v4-grade-plugin-split">
        <div className="v4-grade-plugin-table-pane">
          <table className="v4-grade-table">
            <thead>
              {hasMultiLevelHeader ? (
                <>
                  <tr>
                    <th rowSpan={2}>学号</th>
                    <th rowSpan={2}>姓名</th>
                    <th rowSpan={2}>平台做题进度</th>
                    {groups.map((grp) =>
                      grp.isGrouped || grp.columns.length > 1 ? (
                        <th key={grp.groupKey} colSpan={grp.columns.length} className="is-group-head">
                          {grp.groupTitle}
                        </th>
                      ) : (
                        <th key={grp.columns[0].key} rowSpan={2} className="is-num-col">
                          {grp.columns[0].title}
                        </th>
                      ),
                    )}
                  </tr>
                  <tr>
                    {groups.flatMap((grp) =>
                      grp.isGrouped || grp.columns.length > 1
                        ? grp.columns.map((col) => (
                            <th key={col.key} className="is-num-col is-sub-head">
                              <div>{col.title}</div>
                              {typeof stats.columnAverages[col.key] === 'number' && (
                                <div style={{ fontSize: 10.5, fontWeight: 400, color: 'var(--cgpt-text-tertiary)' }}>
                                  均 {stats.columnAverages[col.key]}
                                </div>
                              )}
                            </th>
                          ))
                        : [],
                    )}
                  </tr>
                </>
              ) : (
                <tr>
                  <th>学号</th>
                  <th>姓名</th>
                  <th>平台做题进度</th>
                  {data.columns.map((col) => (
                    <th key={col.key} className="is-num-col">
                      <div>{col.title}</div>
                      {typeof stats.columnAverages[col.key] === 'number' && (
                        <div style={{ fontSize: 10.5, fontWeight: 400, color: 'var(--cgpt-text-tertiary)' }}>
                          均 {stats.columnAverages[col.key]}
                        </div>
                      )}
                    </th>
                  ))}
                </tr>
              )}
            </thead>
            <tbody>
              {filteredRows.length === 0 ? (
                <tr>
                  <td
                    colSpan={3 + Math.max(1, data.columns.length)}
                    style={{ textAlign: 'center', padding: '28px 16px', color: 'var(--cgpt-text-tertiary)' }}
                  >
                    没有符合当前筛选条件的学生
                  </td>
                </tr>
              ) : (
                filteredRows.map((row) => {
                  const isSelected = selectedRow?.studentNumber === row.studentNumber;
                  const rowAttention = isRowAttention(row);
                  const isOrphan =
                    String(row.rosterStatus || '').toUpperCase() === 'ORPHAN' ||
                    String(row.rosterStatus || '').toUpperCase() === 'ARCHIVE_ORPHAN';
                  return (
                    <tr
                      key={row.studentNumber}
                      className={`v4-grade-row is-clickable ${isSelected ? 'is-selected' : ''}`}
                      onClick={() => selectStudent(row.studentNumber)}
                    >
                      <td className="is-mono-cell">
                        <span>{row.studentNumber}</span>
                        {isOrphan && <span className="v4-grade-orphan-tag">册外</span>}
                      </td>
                      <td>
                        <span className="v4-grade-name-cell">
                          <span>{row.studentName}</span>
                          {rowAttention && (
                            <span
                              className="v4-grade-attention-dot"
                              title={row.attention?.note || '需关注'}
                            >
                              <AlertTriangle size={12} />
                            </span>
                          )}
                        </span>
                      </td>
                      <td style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)', whiteSpace: 'nowrap' }}>
                        {formatPlatformProgressLabel(row.platformProgress)}
                      </td>
                      {data.columns.map((col) => {
                        const score = row.scores?.[col.key];
                        const status = row.statuses?.[col.key];
                        const deltaText = formatDeltaBadge(row.deltas?.[col.key]);
                        const missing =
                          String(status || '').toUpperCase() === 'MISSING' ||
                          score === null ||
                          score === undefined;
                        const isEditing =
                          editingCell?.studentNumber === row.studentNumber &&
                          editingCell?.colKey === col.key;

                        return (
                          <td
                            key={col.key}
                            className="is-num-col"
                            onClick={(e) => {
                              e.stopPropagation();
                              selectStudent(row.studentNumber);
                              if (!isReadonly && !isEditing) {
                                setEditingCell({
                                  studentNumber: row.studentNumber,
                                  colKey: col.key,
                                  draft: score === null || score === undefined ? '' : String(score),
                                });
                              }
                            }}
                          >
                            {isEditing ? (
                              <input
                                type="text"
                                inputMode="decimal"
                                autoFocus
                                className="v4-grade-score-edit-input"
                                aria-label={`编辑 ${row.studentName} ${col.title} 分数`}
                                value={editingCell.draft}
                                onChange={(e) =>
                                  setEditingCell((prev) =>
                                    prev ? { ...prev, draft: e.target.value } : null,
                                  )
                                }
                                onBlur={() => void commitScoreEdit()}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter') {
                                    e.preventDefault();
                                    void commitScoreEdit();
                                  } else if (e.key === 'Escape') {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    setEditingCell(null);
                                  }
                                }}
                              />
                            ) : (
                              <button
                                type="button"
                                className="v4-grade-score-btn"
                                title={isReadonly ? undefined : '点击修改分数'}
                                disabled={isReadonly}
                              >
                                <span className={`v4-grade-score-val ${missing ? 'is-missing' : ''}`}>
                                  {formatScoreValue(score, status)}
                                </span>
                                {deltaText && (
                                  <span
                                    className={
                                      (row.deltas?.[col.key] ?? 0) > 0
                                        ? 'v4-grade-delta-pos'
                                        : 'v4-grade-delta-neg'
                                    }
                                  >
                                    {deltaText}
                                  </span>
                                )}
                              </button>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {selectedRow && (
          <aside className="v4-grade-plugin-detail-pane" aria-label="学生作业与上机详情">
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                padding: '10px 14px',
                borderBottom: '1px solid var(--cgpt-border-subtle)',
                flexShrink: 0,
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 14.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {selectedRow.studentName}
                </div>
                <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)', fontFamily: 'var(--cgpt-font-mono)' }}>
                  {selectedRow.studentNumber}
                </div>
              </div>
              <button
                type="button"
                className="v4-icon-btn"
                aria-label="关闭学生详情"
                onClick={() => selectStudent(null)}
              >
                <X size={15} />
              </button>
            </div>

            <div style={{ flex: 1, overflowY: 'auto', padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 14 }}>
              {isRowAttention(selectedRow) && selectedRow.attention?.note && (
                <div className="v4-grade-attention-banner">
                  <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 1 }} />
                  <span>{selectedRow.attention.note}</span>
                </div>
              )}

              <div>
                <div className="v4-grade-detail-label">平台做题实况</div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    padding: '8px 10px',
                    borderRadius: 10,
                    border: '1px solid var(--cgpt-border-subtle)',
                    background: 'var(--cgpt-bg-elevated)',
                    fontSize: 12.5,
                  }}
                >
                  {selectedRow.platformProgress?.challengeSolved ? (
                    <CheckCircle2 size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
                  ) : (
                    <Clock size={14} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
                  )}
                  <span>{formatPlatformProgressLabel(selectedRow.platformProgress)}</span>
                </div>
              </div>

              <div>
                <div className="v4-grade-detail-label">给分理由与教师评语</div>
                <textarea
                  rows={3}
                  disabled={isReadonly}
                  value={commentDraft}
                  placeholder="输入给分理由或给学生的评语…"
                  onChange={(e) => setCommentDraft(e.target.value)}
                  style={{
                    width: '100%',
                    padding: '8px 10px',
                    borderRadius: 10,
                    border: '1px solid var(--cgpt-border-default)',
                    background: 'var(--cgpt-bg-elevated)',
                    color: 'var(--cgpt-text-primary)',
                    font: '12.5px/1.5 var(--cgpt-font-sans)',
                    resize: 'vertical',
                    boxSizing: 'border-box',
                  }}
                />
                {!isReadonly && commentDraft.trim() !== (selectedRow.comment || '').trim() && (
                  <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 6 }}>
                    <button
                      type="button"
                      className="v4-pill-btn is-primary"
                      style={{ height: 26, fontSize: 12 }}
                      disabled={savingCell}
                      onClick={() => void commitCommentEdit()}
                    >
                      <Save size={12} />
                      <span>保存评语</span>
                    </button>
                  </div>
                )}
              </div>

              <div>
                <div className="v4-grade-detail-label">
                  提交原文件（{selectedFiles.length}）
                </div>
                {selectedFiles.length === 0 ? (
                  <div className="v4-grade-muted-text">该学生暂无可预览的提交文件</div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                      {selectedFiles.map((f, idx) => (
                        <button
                          key={`${f.name}-${idx}`}
                          type="button"
                          className={`v4-pill-btn ${idx === activeFileIndex ? 'is-primary' : ''}`}
                          style={{ height: 26, padding: '0 9px', fontSize: 11.5 }}
                          onClick={() => setActiveFileIndex(idx)}
                        >
                          <FileText size={12} />
                          <span>{f.name}</span>
                        </button>
                      ))}
                    </div>
                    {activeFile && (
                      <>
                        {(typeof activeFile.words === 'number' || typeof activeFile.images === 'number') && (
                          <div className="v4-grade-muted-text">
                            {typeof activeFile.words === 'number' ? `正文约 ${activeFile.words} 字` : ''}
                            {typeof activeFile.words === 'number' && typeof activeFile.images === 'number'
                              ? ' · '
                              : ''}
                            {typeof activeFile.images === 'number' ? `含 ${activeFile.images} 张图片` : ''}
                          </div>
                        )}
                        <pre className="v4-grade-file-preview-box">
                          {activeFile.previewText || activeFile.excerpt || '暂无文本正文摘录'}
                        </pre>
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
