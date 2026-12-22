import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  GitBranch,
  ListChecks,
  LoaderCircle,
  Maximize2,
  MessageSquare,
  PanelRight,
  PanelRightOpen,
  PlayCircle,
  Presentation,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import {
  extractInteractiveHtmlScenes,
  isArtifactAutoVerified,
  resolveArtifactPreviewUrl,
} from '../../core/store/canvas-engine';
import { artifactTypeLabel, useNormalizedShellState } from '../shared/store-bridge';
import type { ArtifactRevisionBinding, LiveProgressState } from '../shared/v4-types';

export const INLINE_PREVIEW_ARTIFACT_TYPES = new Set([
  'simulation',
  'attack-defense-scene',
  'slide-deck',
  'interactive-lesson',
  'debate',
  'learning-flow',
  'quiz',
]);

export function isInlinePreviewArtifactType(artifactType?: string): boolean {
  return Boolean(artifactType && INLINE_PREVIEW_ARTIFACT_TYPES.has(artifactType));
}

export const GENERATION_STAGES = [
  { id: 'script', label: '梳理演示脚本' },
  { id: 'author', label: '生成交互页面' },
  { id: 'verify', label: '自动校验渲染' },
  { id: 'done', label: '生成完成' },
] as const;

export function resolveGenerationStageIndex(progress: LiveProgressState): number {
  if (typeof progress.stepIndex === 'number' && progress.stepIndex >= 1) {
    return Math.max(0, Math.min(GENERATION_STAGES.length - 1, progress.stepIndex - 1));
  }
  const stage = `${progress.stage || ''} ${progress.label || ''}`.toLowerCase();
  if (progress.percent >= 100 || /完成|done|ready|已生成/.test(stage)) return 3;
  if (progress.percent >= 72 || /校验|verify|review|inspect|验证|检查/.test(stage)) return 2;
  if (progress.percent >= 28 || /生成|author|build|render|页面|代码|html/.test(stage)) return 1;
  return 0;
}

export function formatElapsedSeconds(totalSec: number): string {
  const safe = Math.max(0, Math.floor(totalSec));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export interface InlineGenerationProgressCardProps {
  progress: LiveProgressState;
}

export function InlineGenerationProgressCard({ progress }: InlineGenerationProgressCardProps) {
  const [elapsedSec, setElapsedSec] = useState(() =>
    Math.max(0, Math.floor((Date.now() - progress.startedAt) / 1000)),
  );

  useEffect(() => {
    setElapsedSec(Math.max(0, Math.floor((Date.now() - progress.startedAt) / 1000)));
    const timer = setInterval(() => {
      setElapsedSec(Math.max(0, Math.floor((Date.now() - progress.startedAt) / 1000)));
    }, 1000);
    return () => clearInterval(timer);
  }, [progress.startedAt]);

  const activeStageIdx = resolveGenerationStageIndex(progress);
  const clampedPercent = Math.max(4, Math.min(100, Math.round(progress.percent || 8)));
  const typeTitle =
    progress.title ||
    (progress.artifactType === 'slide-deck' || progress.artifactType === 'interactive-lesson'
      ? '正在生成互动课件…'
      : progress.artifactType === 'quiz'
        ? '正在生成随堂测验…'
        : '正在生成互动演示…');

  return (
    <section
      className="v4-artifact-card is-streaming"
      data-testid="inline-generation-progress-card"
      aria-live="polite"
      aria-label={typeTitle}
    >
      <div className="v4-artifact-card-head">
        <div className="v4-artifact-head-main">
          <span className="v4-artifact-icon-box" aria-hidden="true">
            <LoaderCircle size={17} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />
          </span>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="v4-artifact-title-row">
              <span className="v4-artifact-title">{typeTitle}</span>
              <span className="v4-artifact-pill is-progress" data-testid="inline-progress-percent">
                {clampedPercent}%
              </span>
            </div>
            <div className="v4-artifact-subtitle" data-testid="inline-progress-label">
              {progress.label || '正在处理生成任务…'}
              {progress.detail ? ` · ${progress.detail}` : ''}
            </div>
          </div>
        </div>
        <div className="v4-artifact-timer" data-testid="inline-progress-timer">
          已用时 {formatElapsedSeconds(elapsedSec)}
        </div>
      </div>

      <div className="v4-artifact-progress-body">
        <div
          className="v4-artifact-progress-track"
          role="progressbar"
          aria-valuenow={clampedPercent}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div className="v4-artifact-progress-fill" style={{ width: `${clampedPercent}%` }} />
        </div>

        <div className="v4-artifact-stepper" role="list" aria-label="生成阶段">
          {GENERATION_STAGES.map((stage, idx) => {
            const isDone = idx < activeStageIdx || clampedPercent >= 100;
            const isActive = idx === activeStageIdx && clampedPercent < 100;
            return (
              <div
                key={stage.id}
                role="listitem"
                className={`v4-artifact-step ${isDone ? 'is-done' : isActive ? 'is-active' : ''}`}
              >
                {isDone ? (
                  <CheckCircle2 size={13} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
                ) : isActive ? (
                  <LoaderCircle size={13} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
                ) : (
                  <span className="v4-artifact-step-dot" aria-hidden="true" />
                )}
                <span>{stage.label}</span>
              </div>
            );
          })}
        </div>

        {progress.retrying && (
          <div className="v4-artifact-retry-note" role="status">
            <AlertTriangle size={13} style={{ flexShrink: 0 }} />
            <span>
              上游模型响应较慢，正在自动重试
              {progress.attempt && progress.maxAttempts
                ? `（第 ${progress.attempt}/${progress.maxAttempts} 次）`
                : ''}
              …
            </span>
          </div>
        )}
      </div>
    </section>
  );
}

export interface InlineArtifactProgressCardProps {
  binding: ArtifactRevisionBinding;
  isOpenedInSidebar: boolean;
  onOpenSidebar: () => void;
}

function ArtifactGlyph({ artifactType }: { artifactType?: string }) {
  switch (artifactType) {
    case 'slide-deck':
    case 'interactive-lesson':
      return <Presentation size={17} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    case 'debate':
      return <MessageSquare size={17} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    case 'learning-flow':
      return <GitBranch size={17} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    case 'quiz':
      return <ListChecks size={17} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    case 'simulation':
    case 'attack-defense-scene':
      return <PlayCircle size={17} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    default:
      return <Sparkles size={17} style={{ color: 'var(--cgpt-accent-brand)' }} />;
  }
}

export function InlineArtifactProgressCard({
  binding,
  isOpenedInSidebar,
  onOpenSidebar,
}: InlineArtifactProgressCardProps) {
  const { artifactsById } = useNormalizedShellState();
  const revNum = Math.max(1, Number(binding.revisionNumber || 1));
  const revCacheKey = `${binding.artifactId}@v${revNum}`;
  const cachedArtifact = artifactsById[revCacheKey] || artifactsById[binding.artifactId] || null;

  const [expanded, setExpanded] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [forceSrcDoc, setForceSrcDoc] = useState(false);
  const [iframeError, setIframeError] = useState<string | null>(null);

  const inMemoryScenes = useMemo(() => extractInteractiveHtmlScenes(cachedArtifact), [cachedArtifact]);
  const inMemoryHtml = inMemoryScenes[0]?.html || '';

  const previewUrl = useMemo(() => {
    if (binding.previewUrl) return binding.previewUrl;
    return resolveArtifactPreviewUrl(
      cachedArtifact || { id: binding.artifactId, currentRevision: revNum },
      revNum,
    );
  }, [binding.previewUrl, binding.artifactId, cachedArtifact, revNum]);

  const autoVerified = useMemo(
    () => isArtifactAutoVerified(binding) || isArtifactAutoVerified(cachedArtifact),
    [binding, cachedArtifact],
  );

  const isHtmlDownloadable = ['simulation', 'attack-defense-scene', 'debate', 'learning-flow', 'slide-deck', 'interactive-lesson'].includes(
    binding.artifactType,
  );

  const displayTitle = cachedArtifact?.title || binding.title || '互动演示';
  const typePillLabel = artifactTypeLabel(binding.artifactType);
  const summaryText =
    binding.summary ||
    (typeof cachedArtifact?.revision?.content?.lesson?.description === 'string'
      ? cachedArtifact.revision.content.lesson.description
      : typeof cachedArtifact?.description === 'string'
        ? cachedArtifact.description
        : binding.artifactType === 'slide-deck' || binding.artifactType === 'interactive-lesson'
          ? '可在对话中直接展开翻页预览，或在右侧画布编辑讲稿并发布到课程章节。'
          : binding.artifactType === 'quiz'
            ? '可在对话中直接展开预览测验题目，或在右侧画布编辑答案策略并发布。'
            : '可在对话中原地展开交互演示，或打开侧边栏查看源码、继续微调与发布。');

  const handleDownloadHtml = () => {
    const safeName = `${displayTitle.replace(/[\\/:*?"<>|]+/g, '_')}.html`;
    if (inMemoryHtml) {
      const blob = new Blob([inMemoryHtml], { type: 'text/html;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = safeName;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      return;
    }
    const targetUrl = binding.downloadUrl || cachedArtifact?.downloadUrl || previewUrl;
    if (targetUrl) {
      const a = document.createElement('a');
      a.href = targetUrl;
      a.download = safeName;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.click();
    }
  };

  const useSrcDoc = Boolean(inMemoryHtml && (forceSrcDoc || !previewUrl));
  const iframeSrc = !useSrcDoc && previewUrl
    ? `${previewUrl}${previewUrl.includes('?') ? '&' : '?'}r=${reloadNonce}`
    : undefined;

  return (
    <section
      className="v4-artifact-card"
      data-testid="inline-demo-result-card"
      data-artifact-id={binding.artifactId}
      data-artifact-type={binding.artifactType}
      data-revision={revNum}
      data-expanded={expanded ? 'true' : 'false'}
      aria-label={displayTitle}
    >
      <div className="v4-artifact-card-head">
        <div className="v4-artifact-head-main">
          <span className="v4-artifact-icon-box" aria-hidden="true">
            {binding.isStreamingWrite ? (
              <LoaderCircle size={17} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />
            ) : (
              <ArtifactGlyph artifactType={binding.artifactType} />
            )}
          </span>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="v4-artifact-title-row">
              <span className="v4-artifact-title" title={displayTitle}>
                {displayTitle}
              </span>
              <span className="v4-artifact-pill is-type">{typePillLabel}</span>
              <span className="v4-artifact-pill is-version">v{revNum}</span>
              {autoVerified && (
                <span
                  className="v4-artifact-pill is-verified"
                  data-testid="inline-demo-verified-badge"
                >
                  <ShieldCheck size={11} />
                  <span>已自动校验</span>
                </span>
              )}
            </div>
            <div className="v4-artifact-subtitle">{summaryText}</div>
          </div>
        </div>

        <div className="v4-artifact-head-actions">
          <button
            type="button"
            className="v4-pill-btn"
            data-testid="inline-demo-expand-btn"
            style={{ height: 28, padding: '0 10px', fontSize: 12 }}
            onClick={() => {
              setExpanded((prev) => !prev);
              setIframeError(null);
            }}
          >
            <span>{expanded ? '收起' : '原地展开预览'}</span>
            {expanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
          </button>
          <button
            type="button"
            className={`v4-pill-btn ${isOpenedInSidebar ? 'is-primary' : ''}`}
            data-testid="inline-demo-sidebar-btn"
            style={{ height: 28, padding: '0 10px', fontSize: 12 }}
            onClick={onOpenSidebar}
          >
            {isOpenedInSidebar ? <PanelRight size={13} /> : <PanelRightOpen size={13} />}
            <span>{isOpenedInSidebar ? '已在侧边栏打开' : '在侧边栏打开'}</span>
          </button>
        </div>
      </div>

      {expanded && (
        <div className="v4-artifact-inline-preview" data-testid="inline-demo-preview-container">
          <div className="v4-artifact-preview-bar">
            <span className="v4-artifact-preview-bar-label">
              实时交互预览
            </span>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                className="v4-pill-btn"
                style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                onClick={() => {
                  setIframeError(null);
                  setForceSrcDoc(false);
                  setReloadNonce((n) => n + 1);
                }}
              >
                <RefreshCw size={11} />
                <span>刷新</span>
              </button>
              {isHtmlDownloadable && (
                <button
                  type="button"
                  className="v4-pill-btn"
                  data-testid="inline-demo-download-btn"
                  style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                  onClick={handleDownloadHtml}
                >
                  <Download size={11} />
                  <span>下载 HTML</span>
                </button>
              )}
              {previewUrl && (
                <a
                  className="v4-pill-btn"
                  style={{ height: 24, padding: '0 8px', fontSize: 11.5, textDecoration: 'none' }}
                  href={previewUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  <Maximize2 size={11} />
                  <span>新窗口全屏打开</span>
                </a>
              )}
            </div>
          </div>

          {iframeError ? (
            <div className="v4-demo-error-box" style={{ minHeight: 200 }} role="alert">
              <AlertTriangle size={18} style={{ color: 'var(--cgpt-status-warn)' }} />
              <div style={{ fontSize: 13 }}>{iframeError}</div>
              <button
                type="button"
                className="v4-pill-btn is-primary"
                onClick={() => {
                  setIframeError(null);
                  setReloadNonce((n) => n + 1);
                }}
              >
                <RefreshCw size={12} />
                <span>重试</span>
              </button>
            </div>
          ) : (
            <iframe
              key={`${binding.artifactId}-${revNum}-${reloadNonce}-${useSrcDoc ? 'doc' : 'url'}`}
              className="v4-artifact-inline-iframe"
              data-testid="inline-demo-preview-iframe"
              title={`原地预览：${displayTitle}`}
              src={iframeSrc}
              srcDoc={useSrcDoc ? inMemoryHtml : undefined}
              sandbox="allow-scripts allow-downloads allow-forms allow-modals"
              allow="fullscreen"
              referrerPolicy="no-referrer"
              onError={() => {
                if (inMemoryHtml && !useSrcDoc) {
                  setForceSrcDoc(true);
                } else {
                  setIframeError('预览加载失败，请点击重试或在侧边栏查看。');
                }
              }}
            />
          )}
        </div>
      )}

      {!expanded && (
        <div className="v4-artifact-footer">
          <div className="v4-artifact-footer-left">
            <button
              type="button"
              className="v4-pill-btn is-primary"
              style={{ height: 28, padding: '0 11px', fontSize: 12 }}
              onClick={() => setExpanded(true)}
            >
              <PlayCircle size={13} />
              <span>
                {binding.artifactType === 'slide-deck' || binding.artifactType === 'interactive-lesson'
                  ? '预览课件'
                  : binding.artifactType === 'quiz'
                    ? '预览测验'
                    : '预览演示'}
              </span>
            </button>
            {isHtmlDownloadable && (
              <button
                type="button"
                className="v4-pill-btn"
                style={{ height: 28, padding: '0 10px', fontSize: 12 }}
                onClick={handleDownloadHtml}
              >
                <Download size={12.5} />
                <span>下载 HTML</span>
              </button>
            )}
          </div>
          {previewUrl && (
            <a
              className="v4-grade-manage-link"
              href={previewUrl}
              target="_blank"
              rel="noopener noreferrer"
            >
              <span>新窗口全屏打开</span>
              <ExternalLink size={12} />
            </a>
          )}
        </div>
      )}
    </section>
  );
}
