import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  FileText,
  LoaderCircle,
  PanelRight,
  PanelRightOpen,
  Save,
  Search,
  Table2,
  X,
} from 'lucide-react';
import { api, key, useNormalizedShellState } from '../shared/store-bridge';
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
  isRowMissing,
  normalizeGradeSheetData,
  resolveGradebookManageHref,
  resolveGradeSheetExportUrl,
  type GradeSheetFilterKind,
} from '../shared/grade-sheet-utils';
import type { AnyRecord, ArtifactRevisionBinding, GradeSheetRow } from '../shared/v4-types';

export interface InlineGradeSheetCardProps {
  binding: ArtifactRevisionBinding;
  isOpenedInSidebar: boolean;
  onOpenSidebar: (selectedStudentNumber?: string | null) => void;
}

const COMPACT_PREVIEW_LIMIT = 5;

export function InlineGradeSheetCard({
  binding,
  isOpenedInSidebar,
  onOpenSidebar,
}: InlineGradeSheetCardProps) {
  const { actions, artifactsById } = useNormalizedShellState();
  const revNum = Math.max(1, Number(binding.revisionNumber || 1));
  const revCacheKey = `${binding.artifactId}@v${revNum}`;
  const cachedArtifact = artifactsById[revCacheKey] || artifactsById[binding.artifactId] || null;

  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterKind, setFilterKind] = useState<GradeSheetFilterKind>('all');
  const [selectedStudentNo, setSelectedStudentNo] = useState<string | null>(null);
  const [savingToGradebook, setSavingToGradebook] = useState(false);
  const [saveFeedback, setSaveFeedback] = useState<string | null>(null);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const exportMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (cachedArtifact || !binding.artifactId || binding.isStreamingWrite) return;
    let cancelled = false;
    setLoading(true);
    void actions
      .fetchArtifactRevision?.(binding.artifactId, revNum)
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [cachedArtifact, binding.artifactId, binding.isStreamingWrite, revNum, actions]);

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

  const rawSheet = useMemo(() => extractGradeSheetRaw(cachedArtifact), [cachedArtifact]);
  const data = useMemo(
    () =>
      normalizeGradeSheetData(rawSheet, {
        title: cachedArtifact?.title || binding.title,
        revision: revNum,
        dojoId: cachedArtifact?.dojoId ?? null,
      }),
    [rawSheet, cachedArtifact?.title, cachedArtifact?.dojoId, binding.title, revNum],
  );

  const stats = useMemo(() => computeGradeSheetStats(data), [data]);
  const { groups, hasMultiLevelHeader } = useMemo(
    () => groupGradeSheetColumns(data.columns),
    [data.columns],
  );
  const changedCount = useMemo(() => countChangedCells(data.rows), [data.rows]);

  const filteredRows = useMemo(
    () =>
      expanded
        ? filterGradeSheetRows(data.rows, data.columns, searchQuery, filterKind)
        : data.rows,
    [expanded, data.rows, data.columns, searchQuery, filterKind],
  );

  const visibleRows = expanded ? filteredRows : data.rows.slice(0, COMPACT_PREVIEW_LIMIT);
  const hiddenCount = Math.max(0, data.rows.length - COMPACT_PREVIEW_LIMIT);

  const versionLabel = useMemo(() => {
    if (data.deltaSummary) return `v${revNum} · ${data.deltaSummary}`;
    if (changedCount > 0) return `v${revNum} · 调整 ${changedCount} 处`;
    return `v${revNum}`;
  }, [data.deltaSummary, changedCount, revNum]);

  const statusMeta = data.publishedToStudents
    ? { label: '已向学生公布', tone: 'published' as const }
    : data.savedToGradebook
      ? { label: '已保存 · 未公布', tone: 'saved' as const }
      : { label: '草稿 · 未保存', tone: 'draft' as const };

  const manageHref = resolveGradebookManageHref(data);
  const totalColSpan = 2 + Math.max(1, data.columns.length);

  const handleCommitToGradebook = async () => {
    if (savingToGradebook || !binding.artifactId) return;
    setSavingToGradebook(true);
    setSaveFeedback(null);
    try {
      const payload: AnyRecord = {
        artifactId: binding.artifactId,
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
        binding.artifactId,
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
      setSaveFeedback(err instanceof Error ? err.message : '保存失败，请稍后重试');
    } finally {
      setSavingToGradebook(false);
    }
  };

  const renderRowDetail = (row: GradeSheetRow) => {
    const attention = isRowAttention(row);
    const files = row.files || [];
    return (
      <tr className="v4-grade-detail-row" key={`${row.studentNumber}-detail`}>
        <td colSpan={totalColSpan}>
          <div className="v4-grade-detail-box">
            {attention && row.attention?.note && (
              <div className="v4-grade-attention-banner">
                <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 1 }} />
                <span>{row.attention.note}</span>
              </div>
            )}
            <div className="v4-grade-detail-grid">
              <div>
                <div className="v4-grade-detail-label">给分理由与评语</div>
                <div className="v4-grade-detail-text">
                  {row.comment?.trim() ? row.comment : '暂无评语'}
                </div>
              </div>
              <div>
                <div className="v4-grade-detail-label">平台做题进度</div>
                <div className="v4-grade-detail-text">
                  {formatPlatformProgressLabel(row.platformProgress)}
                </div>
              </div>
            </div>
            <div className="v4-grade-detail-files-row">
              <div className="v4-grade-detail-files-list">
                {files.length > 0 ? (
                  files.map((f, idx) => (
                    <span key={`${f.name}-${idx}`} className="v4-grade-file-chip">
                      <FileText size={12} />
                      <span>{f.name}</span>
                      {(typeof f.words === 'number' || typeof f.images === 'number') && (
                        <span className="v4-grade-file-meta">
                          {typeof f.words === 'number' ? `${f.words}字` : ''}
                          {typeof f.words === 'number' && typeof f.images === 'number' ? ' · ' : ''}
                          {typeof f.images === 'number' ? `${f.images}图` : ''}
                        </span>
                      )}
                    </span>
                  ))
                ) : (
                  <span className="v4-grade-muted-text">未检测到附件文件</span>
                )}
              </div>
              <button
                type="button"
                className="v4-pill-btn"
                style={{ height: 26, fontSize: 12, flexShrink: 0 }}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenSidebar(row.studentNumber);
                }}
              >
                <span>在侧边栏查看原文件</span>
                <ArrowRight size={12} />
              </button>
            </div>
          </div>
        </td>
      </tr>
    );
  };

  return (
    <section
      className="v4-grade-card"
      data-testid="inline-grade-sheet-card"
      data-artifact-id={binding.artifactId}
      data-revision={revNum}
      data-expanded={expanded ? 'true' : 'false'}
      aria-label={data.title || binding.title}
    >
      <div className="v4-grade-card-head">
        <div className="v4-grade-head-main">
          <span className="v4-grade-icon-box" aria-hidden="true">
            {binding.isStreamingWrite ? (
              <LoaderCircle size={17} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />
            ) : (
              <Table2 size={17} style={{ color: 'var(--cgpt-accent-brand)' }} />
            )}
          </span>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="v4-grade-title-row">
              <span className="v4-grade-title" title={data.title || binding.title}>
                {data.title || binding.title}
              </span>
              <span className={`v4-grade-badge is-${statusMeta.tone}`}>
                {statusMeta.label}
              </span>
              <span className="v4-grade-badge is-version">{versionLabel}</span>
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
        </div>

        <div className="v4-grade-head-actions">
          <button
            type="button"
            className="v4-pill-btn"
            data-testid="inline-grade-expand-btn"
            style={{ height: 28, padding: '0 10px', fontSize: 12 }}
            onClick={() => setExpanded((prev) => !prev)}
          >
            <span>{expanded ? '收起' : '展开全部'}</span>
            {expanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
          </button>
          <button
            type="button"
            className={`v4-pill-btn ${isOpenedInSidebar ? 'is-primary' : ''}`}
            data-testid="inline-grade-open-sidebar-btn"
            style={{ height: 28, padding: '0 10px', fontSize: 12 }}
            onClick={() => onOpenSidebar(selectedStudentNo)}
          >
            {isOpenedInSidebar ? <PanelRight size={13} /> : <PanelRightOpen size={13} />}
            <span>{isOpenedInSidebar ? '已在侧边栏打开' : '在侧边栏打开'}</span>
          </button>
        </div>
      </div>

      {expanded && (
        <div className="v4-grade-inline-toolbar">
          <div className="v4-grade-search-box">
            <Search size={13} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
            <input
              type="text"
              value={searchQuery}
              placeholder="搜索学号或姓名…"
              aria-label="搜索学生学号或姓名"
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
      )}

      {loading && data.rows.length === 0 ? (
        <div className="v4-grade-empty-body">
          <LoaderCircle size={16} className="v4-spin" />
          <span>正在加载批改成绩单…</span>
        </div>
      ) : data.rows.length === 0 ? (
        <div className="v4-grade-empty-body">
          <span>暂无学生成绩记录</span>
        </div>
      ) : (
        <div
          className={`v4-grade-table-wrap ${expanded ? 'is-expanded' : ''}`}
          style={expanded ? { maxHeight: 520 } : undefined}
        >
          <table className="v4-grade-table">
            <thead>
              {hasMultiLevelHeader ? (
                <>
                  <tr>
                    <th rowSpan={2} className="is-sticky-col">学号</th>
                    <th rowSpan={2}>姓名</th>
                    {groups.map((grp) =>
                      grp.isGrouped || grp.columns.length > 1 ? (
                        <th
                          key={grp.groupKey}
                          colSpan={grp.columns.length}
                          className="is-group-head"
                        >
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
                              {col.title}
                            </th>
                          ))
                        : [],
                    )}
                  </tr>
                </>
              ) : (
                <tr>
                  <th className="is-sticky-col">学号</th>
                  <th>姓名</th>
                  {data.columns.map((col) => (
                    <th key={col.key} className="is-num-col">
                      {col.title}
                    </th>
                  ))}
                </tr>
              )}
            </thead>
            <tbody>
              {visibleRows.length === 0 ? (
                <tr>
                  <td colSpan={totalColSpan} style={{ textAlign: 'center', padding: '18px 12px', color: 'var(--cgpt-text-tertiary)' }}>
                    没有符合当前筛选条件的学生
                  </td>
                </tr>
              ) : (
                visibleRows.map((row) => {
                  const rowHasAttention = isRowAttention(row);
                  const rowSelected = expanded && selectedStudentNo === row.studentNumber;
                  const isOrphan =
                    String(row.rosterStatus || '').toUpperCase() === 'ORPHAN' ||
                    String(row.rosterStatus || '').toUpperCase() === 'ARCHIVE_ORPHAN';
                  return (
                    <React.Fragment key={row.studentNumber}>
                      <tr
                        className={`v4-grade-row ${expanded ? 'is-clickable' : ''} ${rowSelected ? 'is-selected' : ''}`}
                        onClick={() => {
                          if (!expanded) {
                            setExpanded(true);
                            setSelectedStudentNo(row.studentNumber);
                            return;
                          }
                          setSelectedStudentNo((prev) =>
                            prev === row.studentNumber ? null : row.studentNumber,
                          );
                        }}
                      >
                        <td className="is-mono-cell">
                          <span>{row.studentNumber}</span>
                          {isOrphan && (
                            <span className="v4-grade-orphan-tag" title="册外提交（不在课程名单中）">
                              册外
                            </span>
                          )}
                        </td>
                        <td>
                          <span className="v4-grade-name-cell">
                            <span>{row.studentName}</span>
                            {rowHasAttention && (
                              <span
                                className="v4-grade-attention-dot"
                                title={row.attention?.note || '需关注'}
                                aria-label={row.attention?.note || '需关注'}
                              >
                                <AlertTriangle size={12} />
                              </span>
                            )}
                          </span>
                        </td>
                        {data.columns.map((col) => {
                          const score = row.scores?.[col.key];
                          const status = row.statuses?.[col.key];
                          const deltaText = formatDeltaBadge(row.deltas?.[col.key]);
                          const missing =
                            String(status || '').toUpperCase() === 'MISSING' ||
                            score === null ||
                            score === undefined;
                          return (
                            <td key={col.key} className="is-num-col">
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
                            </td>
                          );
                        })}
                      </tr>
                      {rowSelected && renderRowDetail(row)}
                    </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      )}

      {!expanded && hiddenCount > 0 && (
        <button
          type="button"
          className="v4-grade-fade-bar"
          onClick={() => setExpanded(true)}
        >
          <span>还有 {hiddenCount} 名学生 · 点击展开完整表格</span>
          <ChevronDown size={13} />
        </button>
      )}

      {saveFeedback && (
        <div className="v4-grade-inline-error" role="alert">
          {saveFeedback}
        </div>
      )}

      <div className="v4-grade-footer">
        <div className="v4-grade-footer-left">
          <button
            type="button"
            className={`v4-pill-btn ${data.savedToGradebook ? '' : 'is-primary'}`}
            data-testid="inline-grade-save-btn"
            disabled={savingToGradebook || data.rows.length === 0}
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

          <div ref={exportMenuRef} style={{ position: 'relative' }}>
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="inline-grade-export-btn"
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
                style={{ position: 'absolute', bottom: 34, left: 0, width: 210 }}
              >
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={resolveGradeSheetExportUrl(data, binding.artifactId, 'xls')}
                  download
                  onClick={() => setExportMenuOpen(false)}
                >
                  <Download size={14} />
                  <span>教务原格式 (.xls)</span>
                </a>
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={resolveGradeSheetExportUrl(data, binding.artifactId, 'xlsx')}
                  download
                  onClick={() => setExportMenuOpen(false)}
                >
                  <Download size={14} />
                  <span>成绩明细 (.xlsx)</span>
                </a>
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={resolveGradeSheetExportUrl(data, binding.artifactId, 'csv')}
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

        {data.savedToGradebook && (
          <a
            className="v4-grade-manage-link"
            href={manageHref}
            data-testid="inline-grade-manage-link"
          >
            <span>去成绩管理页</span>
            <ExternalLink size={12} />
          </a>
        )}
      </div>
    </section>
  );
}
