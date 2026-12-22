import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  AlertTriangle,
  Check,
  Copy,
  Eye,
  EyeOff,
  FileText,
  Loader2,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Tag,
} from 'lucide-react';
import { apiJson } from '../shared/runtime.ts';
import type { MaterialChunkAnchor } from './grading-types-local.ts';

export interface MaterialKnowledgeDockProps {
  materialId: string;
  materialTitle?: string;
  dojoRef?: string;
  initialAnchors?: MaterialChunkAnchor[];
  onClose?: () => void;
}

type SliceFilterKind = 'all' | 'concept' | 'code_probe';

function buildL21RubricHref(params: {
  dojoRef?: string;
  materialId: string;
  materialTitle?: string;
  anchorKeys: string[];
}): string {
  const qs = new URLSearchParams();
  if (params.dojoRef) qs.set('dojo', params.dojoRef);
  qs.set('intent', 'author_rubric');
  qs.set('target_id', params.materialId);
  qs.set('artifactType', 'hybrid-rubric');
  if (params.anchorKeys.length > 0) {
    qs.set('anchor', params.anchorKeys.slice(0, 6).join(','));
  }
  const returnTo =
    typeof window !== 'undefined'
      ? `${window.location.pathname}${window.location.search}`
      : '/teacher/courses';
  qs.set('returnTo', returnTo);
  qs.set('originTitle', params.materialTitle || '课程资料切片');
  qs.set(
    'prompt',
    `基于课程资料「${params.materialTitle || params.materialId}」的 ${params.anchorKeys.length || '全部'} 个页码切片，生成支持 DUAL_TRACK（基础题 70–100 + 思考题 0–100）的 Hybrid Rubric DSL v1 双轨评分方案。`,
  );
  return `/teacher?${qs.toString()}`;
}

function normalizeAnchor(raw: Record<string, any>, fallbackMaterialId: string, fallbackTitle: string): MaterialChunkAnchor {
  const pageNumber = Number(raw.pageNumber ?? raw.page_number ?? raw.page ?? 1);
  const anchorId = String(raw.anchorId || raw.anchor_id || raw.id || `anc_${fallbackMaterialId}_${pageNumber}`);
  const locatorKey = String(
    raw.locatorKey || raw.locator_key || `mat_${fallbackMaterialId}:p${pageNumber}:c${raw.ordinal ?? 1}`,
  );
  return {
    anchorId,
    locatorKey,
    materialId: String(raw.materialId || raw.material_id || fallbackMaterialId),
    materialTitle: String(raw.materialTitle || raw.material_title || fallbackTitle),
    pageNumber: Number.isFinite(pageNumber) ? pageNumber : 1,
    sectionHeading: String(raw.sectionHeading || raw.section_heading || raw.heading || `第 ${pageNumber} 页切片`),
    blockType: String(raw.blockType || raw.block_type || 'concept'),
    studentDisclosable: Boolean(raw.studentDisclosable ?? raw.student_disclosable ?? true),
    excerptMarkdown: String(raw.excerptMarkdown || raw.excerpt_markdown || raw.excerpt || ''),
    previewImageUrl: raw.previewImageUrl || raw.preview_image_url,
    playerAnchorRef: raw.playerAnchorRef || raw.player_anchor_ref,
    conceptTags: Array.isArray(raw.conceptTags || raw.concept_tags)
      ? (raw.conceptTags || raw.concept_tags).map(String)
      : [],
    misconceptionTags: Array.isArray(raw.misconceptionTags || raw.misconception_tags)
      ? (raw.misconceptionTags || raw.misconception_tags).map(String)
      : [],
    referencedByChallengesCount: Number(
      raw.referencedByChallengesCount ?? raw.referenced_by_challenges_count ?? 0,
    ),
  };
}

export function MaterialKnowledgeDock({
  materialId,
  materialTitle = '课程资料',
  dojoRef,
  initialAnchors,
}: MaterialKnowledgeDockProps) {
  const [anchors, setAnchors] = useState<MaterialChunkAnchor[]>(initialAnchors || []);
  const [loading, setLoading] = useState(!initialAnchors);
  const [reindexing, setReindexing] = useState(false);
  const [filterKind, setFilterKind] = useState<SliceFilterKind>('all');
  const [query, setQuery] = useState('');
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadAnchors = useCallback(
    async (signal?: AbortSignal) => {
      if (!materialId) {
        setLoading(false);
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const res = await apiJson<any>(
          `/pwncollege_api/v1/teaching/grading/materials/${encodeURIComponent(materialId)}/anchors`,
          { signal },
        );
        if (signal?.aborted) return;
        const list = res.data?.anchors || res.data?.data?.anchors || [];
        if (res.ok && Array.isArray(list)) {
          setAnchors(list.map((item: any) => normalizeAnchor(item, materialId, materialTitle)));
        } else if (res.status === 403) {
          setError('无权限访问课程资料知识切片（仅教师/课程管理员可见）。');
        } else if (!initialAnchors) {
          setAnchors([]);
        }
      } catch {
        if (!signal?.aborted) setError('加载知识切片失败，请稍后重试。');
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [initialAnchors, materialId, materialTitle],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadAnchors(controller.signal);
    return () => controller.abort();
  }, [loadAnchors]);

  const handleToggleDisclosable = useCallback(
    async (anchor: MaterialChunkAnchor) => {
      const nextVal = !anchor.studentDisclosable;
      setAnchors((prev) =>
        prev.map((a) => (a.anchorId === anchor.anchorId ? { ...a, studentDisclosable: nextVal } : a)),
      );
      try {
        const res = await apiJson<any>(
          `/pwncollege_api/v1/teaching/grading/materials/${encodeURIComponent(materialId)}/anchors/${encodeURIComponent(anchor.anchorId)}`,
          {
            method: 'PATCH',
            body: { student_disclosable: nextVal, studentDisclosable: nextVal },
          },
        );
        if (!res.ok && res.status !== 404) {
          setAnchors((prev) =>
            prev.map((a) =>
              a.anchorId === anchor.anchorId ? { ...a, studentDisclosable: !nextVal } : a,
            ),
          );
          (window as any).XJ_SHELL?.toast?.('更新防泄密状态失败，已回滚', { variant: 'error' });
          return;
        }
        setNotice(
          nextVal
            ? `切片 #${anchor.locatorKey} 已开放学生端讲义溯源披露`
            : `切片 #${anchor.locatorKey} 已锁定为教师私密（防泄密隔离）`,
        );
      } catch {
        setNotice(
          nextVal
            ? `已在本地切换 #${anchor.locatorKey} 为可披露状态`
            : `已在本地锁定 #${anchor.locatorKey} 为教师私密状态`,
        );
      }
    },
    [materialId],
  );

  const handleTriggerReindex = useCallback(async () => {
    if (!materialId || reindexing) return;
    setReindexing(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiJson<any>(
        `/pwncollege_api/v1/teaching/grading/materials/${encodeURIComponent(materialId)}/parse-graph`,
        { method: 'POST', body: { forceReindex: true } },
      );
      if (res.ok) {
        const jobId = res.data?.jobId || res.data?.data?.jobId || 'queued';
        setNotice(`已触发页码级多模态图谱重索引（任务 ${jobId}），完成后将自动刷新切片。`);
        (window as any).XJ_SHELL?.toast?.('资料知识切片重索引任务已入队', { variant: 'success' });
        void loadAnchors();
      } else {
        setError(res.data?.message || `触发重索引失败 (${res.status})`);
      }
    } catch {
      setError('重索引请求失败，请检查网络连接。');
    } finally {
      setReindexing(false);
    }
  }, [loadAnchors, materialId, reindexing]);

  const handleCopyMention = useCallback((anchor: MaterialChunkAnchor) => {
    const token = `@讲义#P${anchor.pageNumber} (#${anchor.locatorKey})`;
    void navigator.clipboard?.writeText(token).catch(() => {});
    setCopiedId(anchor.anchorId);
    setTimeout(() => setCopiedId((prev) => (prev === anchor.anchorId ? null : prev)), 1600);
  }, []);

  const filteredAnchors = useMemo(() => {
    const q = query.trim().toLowerCase();
    return anchors.filter((anc) => {
      if (filterKind === 'concept') {
        const bt = anc.blockType.toLowerCase();
        if (bt.includes('code') || bt.includes('probe') || bt.includes('patch')) return false;
      } else if (filterKind === 'code_probe') {
        const bt = anc.blockType.toLowerCase();
        if (!bt.includes('code') && !bt.includes('probe') && !bt.includes('patch') && !bt.includes('script')) {
          return false;
        }
      }
      if (!q) return true;
      const haystack = [
        anc.locatorKey,
        `p${anc.pageNumber}`,
        `p.${anc.pageNumber}`,
        anc.sectionHeading,
        anc.excerptMarkdown,
        ...(anc.conceptTags || []),
        ...(anc.misconceptionTags || []),
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [anchors, filterKind, query]);

  const disclosableCount = useMemo(
    () => anchors.filter((a) => a.studentDisclosable).length,
    [anchors],
  );

  const l21Href = useMemo(
    () =>
      buildL21RubricHref({
        dojoRef,
        materialId,
        materialTitle,
        anchorKeys: anchors.filter((a) => a.studentDisclosable).map((a) => a.locatorKey),
      }),
    [anchors, dojoRef, materialId, materialTitle],
  );

  return (
    <div
      data-testid="material-chunk-index-dock"
      data-xj-autograding-root="true"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 12,
        color: 'var(--cgpt-text-primary)',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
          <span>
            {anchors.length} 切片 · {disclosableCount} 可披露
            {anchors.length - disclosableCount > 0
              ? ` · ${anchors.length - disclosableCount} 私密`
              : ''}
          </span>
        </div>
        <button
          type="button"
          className="xj-btn xj-btn-secondary xj-btn-sm"
          data-testid="material-reindex-btn"
          disabled={reindexing}
          onClick={() => void handleTriggerReindex()}
        >
          {reindexing ? (
            <Loader2 size={13} strokeWidth={1.75} className="v4-spin" />
          ) : (
            <RefreshCw size={13} strokeWidth={1.75} />
          )}
          <span>{reindexing ? '重索引中…' : '重索引'}</span>
        </button>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <div
          className="xj-segmented"
          role="tablist"
          aria-label="按切片类别筛选"
          style={{ width: '100%' }}
        >
          {(
            [
              ['all', '全部'],
              ['concept', '原理概念'],
              ['code_probe', '代码与探针'],
            ] as Array<[SliceFilterKind, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={filterKind === id}
              className={`xj-segmented-item ${filterKind === id ? 'is-active' : ''}`}
              style={{ flex: 1, justifyContent: 'center' }}
              onClick={() => setFilterKind(id)}
            >
              {label}
            </button>
          ))}
        </div>

        <label className="xj-search-field" style={{ width: '100%' }}>
          <Search size={14} strokeWidth={1.75} />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索页码、概念或错因标签（如 P.24 / ZF）"
            aria-label="搜索课程资料切片"
          />
        </label>
      </div>

      {notice && (
        <div
          role="status"
          style={{
            padding: '8px 10px',
            borderRadius: 10,
            background: 'var(--cgpt-status-success-soft)',
            border: '1px solid var(--cgpt-border-subtle)',
            fontSize: 12,
            display: 'flex',
            alignItems: 'center',
            gap: 6,
          }}
        >
          <ShieldCheck size={13} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
          <span>{notice}</span>
        </div>
      )}

      {error && (
        <div
          role="alert"
          style={{
            padding: '8px 10px',
            borderRadius: 10,
            background: 'var(--cgpt-status-danger-soft)',
            color: 'var(--cgpt-status-danger)',
            fontSize: 12,
            display: 'flex',
            alignItems: 'center',
            gap: 6,
          }}
        >
          <AlertTriangle size={13} strokeWidth={1.75} style={{ flexShrink: 0 }} />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            padding: '20px 8px',
            fontSize: 13,
            color: 'var(--cgpt-text-secondary)',
          }}
        >
          <Loader2 size={15} strokeWidth={1.75} className="v4-spin" />
          <span>正在加载页码/幻灯片级知识切片…</span>
        </div>
      ) : filteredAnchors.length === 0 ? (
        <div className="xj-card" style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
          当前筛选下暂无知识切片。可点击右上角「一键触发重索引」从 PPTX/PDF/实验书提取页码锚点与概念错因图谱。
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {filteredAnchors.map((anchor) => {
            const expanded = Boolean(expandedIds[anchor.anchorId]);
            return (
              <article
                key={anchor.anchorId}
                data-testid="material-chunk-card"
                data-locator-key={anchor.locatorKey}
                className="xj-card"
                style={{
                  padding: '10px 12px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    justifyContent: 'space-between',
                    gap: 8,
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <span
                        className="xj-pill"
                        title={`#${anchor.locatorKey}`}
                        style={{
                          fontFamily: 'var(--cgpt-font-mono)',
                          fontSize: 11.5,
                          background: 'var(--cgpt-tool-pill-bg)',
                          color: 'var(--cgpt-tool-pill-fg)',
                        }}
                      >
                        P.{anchor.pageNumber}
                      </span>
                    </div>
                    <div style={{ marginTop: 4, fontSize: 13.5, fontWeight: 600 }}>
                      {anchor.sectionHeading}
                    </div>
                  </div>

                  <button
                    type="button"
                    role="switch"
                    aria-checked={anchor.studentDisclosable}
                    data-testid={`disclosable-toggle-${anchor.anchorId}`}
                    onClick={() => void handleToggleDisclosable(anchor)}
                    title={
                      anchor.studentDisclosable
                        ? '学生可披露（点击切换为教师私密防泄密）'
                        : '仅教师私密（点击允许向学生溯源披露）'
                    }
                    className={`xj-btn xj-btn-sm ${
                      anchor.studentDisclosable ? 'xj-btn-secondary' : 'xj-btn-ghost'
                    }`}
                    style={{
                      flexShrink: 0,
                      color: anchor.studentDisclosable
                        ? 'var(--cgpt-accent-brand)'
                        : 'var(--cgpt-status-warn)',
                    }}
                  >
                    {anchor.studentDisclosable ? (
                      <Eye size={13} strokeWidth={1.75} />
                    ) : (
                      <EyeOff size={13} strokeWidth={1.75} />
                    )}
                    <span>{anchor.studentDisclosable ? '可披露' : '防泄密私密'}</span>
                  </button>
                </div>

                <p
                  style={{
                    margin: 0,
                    fontSize: 12.5,
                    lineHeight: 1.5,
                    color: 'var(--cgpt-text-secondary)',
                    display: expanded ? 'block' : '-webkit-box',
                    WebkitLineClamp: expanded ? undefined : 2,
                    WebkitBoxOrient: 'vertical',
                    overflow: 'hidden',
                  }}
                >
                  {anchor.excerptMarkdown || '（该切片为结构化图表/幻灯片节点，点击重索引可刷新摘要）'}
                </p>

                {((anchor.conceptTags && anchor.conceptTags.length > 0) ||
                  (anchor.misconceptionTags && anchor.misconceptionTags.length > 0)) && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                    {(anchor.conceptTags || []).map((tag) => (
                      <span
                        key={`c_${tag}`}
                        className="xj-pill"
                        style={{ fontSize: 11, display: 'inline-flex', alignItems: 'center', gap: 3 }}
                      >
                        <Tag size={10} strokeWidth={1.75} />
                        {tag}
                      </span>
                    ))}
                    {(anchor.misconceptionTags || []).map((tag) => (
                      <span
                        key={`m_${tag}`}
                        className="xj-pill xj-pill-warning"
                        style={{ fontSize: 11 }}
                      >
                        错因：{tag}
                      </span>
                    ))}
                  </div>
                )}

                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 6,
                    paddingTop: 4,
                    borderTop: '1px solid var(--cgpt-border-subtle)',
                  }}
                >
                  <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <button
                      type="button"
                      className="xj-btn xj-btn-ghost xj-btn-sm"
                      onClick={() => handleCopyMention(anchor)}
                    >
                      {copiedId === anchor.anchorId ? (
                        <Check size={12} strokeWidth={1.75} />
                      ) : (
                        <Copy size={12} strokeWidth={1.75} />
                      )}
                      <span>{copiedId === anchor.anchorId ? '已复制 @锚点' : '复制 @锚点'}</span>
                    </button>
                    <button
                      type="button"
                      className="xj-btn xj-btn-ghost xj-btn-sm"
                      aria-expanded={expanded}
                      onClick={() =>
                        setExpandedIds((prev) => ({
                          ...prev,
                          [anchor.anchorId]: !prev[anchor.anchorId],
                        }))
                      }
                    >
                      <FileText size={12} strokeWidth={1.75} />
                      <span>{expanded ? '收起原文' : '预览原文'}</span>
                    </button>
                  </div>
                  {typeof anchor.referencedByChallengesCount === 'number' &&
                    anchor.referencedByChallengesCount > 0 && (
                      <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>
                        已绑定 {anchor.referencedByChallengesCount} 题
                      </span>
                    )}
                </div>
              </article>
            );
          })}
        </div>
      )}

      <div
        style={{
          position: 'sticky',
          bottom: -16,
          margin: '0 -16px -16px',
          padding: '10px 16px 14px',
          zIndex: 5,
          borderTop: '1px solid var(--cgpt-border-subtle)',
          background: 'var(--cgpt-bg-primary)',
          boxShadow: '0 -4px 12px rgba(0, 0, 0, 0.06)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'flex-end',
          gap: 8,
        }}
      >
        <a
          className="xj-btn xj-btn-primary xj-btn-sm"
          data-testid="l21-author-rubric-btn"
          href={l21Href}
        >
          <Sparkles size={13} strokeWidth={1.75} />
          <span>作为评分依据去 AI 共创</span>
        </a>
      </div>
    </div>
  );
}

export function openMaterialKnowledgeDock(
  materialId: string,
  options: {
    materialTitle?: string;
    dojoRef?: string;
    triggerEl?: HTMLElement | null;
    initialAnchors?: MaterialChunkAnchor[];
  } = {},
): void {
  const shell = (window as any).XJ_SHELL;
  const openFn = shell?.openSheet || shell?.openDock;
  if (!openFn) return;

  openFn({
    sheetId: 'material-knowledge-index',
    sheetKey: materialId,
    mode: 'companion',
    title: '课程资料知识切片',
    subtitle: options.materialTitle || `资料 #${materialId}`,
    triggerEl: options.triggerEl ?? null,
    render: (mount: HTMLElement, signal: AbortSignal) => {
      const root = createRoot(mount);
      root.render(
        <MaterialKnowledgeDock
          materialId={materialId}
          materialTitle={options.materialTitle}
          dojoRef={options.dojoRef}
          initialAnchors={options.initialAnchors}
        />,
      );
      signal.addEventListener(
        'abort',
        () => {
          root.unmount();
        },
        { once: true },
      );
    },
  });
}
