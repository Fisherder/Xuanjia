import React, { useMemo, useState } from 'react';
import {
  AlertTriangle,
  ExternalLink,
  Eye,
  GraduationCap,
  Layers,
  LoaderCircle,
  Lock,
  Play,
  RefreshCw,
} from 'lucide-react';
import {
  extractNormalizedSlides,
  resolveArtifactPreviewUrl,
  type StreamingPatchSession,
} from '../../../core/store/canvas-engine';
import { MarkdownProse } from '../../stream/MarkdownProse';
import type {
  AnyRecord,
  CanvasSelectionAnchor,
  CanvasViewMode,
  EditableVirtualFile,
  PreviewLensMode,
} from '../../shared/v4-types';

export interface CoursewarePluginProps {
  artifact: AnyRecord;
  revisionNumber?: number;
  viewMode: CanvasViewMode;
  previewLens: PreviewLensMode;
  previewUrl: string | null;
  launchingPreview?: boolean;
  virtualFiles: EditableVirtualFile[];
  activeFilePath: string;
  isReadonly: boolean;
  streamingPatch: StreamingPatchSession | null;
  onSelectFile: (path: string) => void;
  onChangeFileContent: (path: string, nextContent: string) => void;
  onSelectionDetected: (anchor: CanvasSelectionAnchor) => void;
  onLaunchPreview: () => void;
}

export function CoursewarePlugin({
  artifact,
  revisionNumber,
  viewMode,
  previewLens,
  previewUrl,
  launchingPreview = false,
  virtualFiles,
  activeFilePath,
  isReadonly,
  streamingPatch,
  onSelectFile,
  onChangeFileContent,
  onSelectionDetected,
  onLaunchPreview,
}: CoursewarePluginProps) {
  const [slideIndex, setSlideIndex] = useState(0);
  const [preferCardView, setPreferCardView] = useState(false);
  const [iframeFailed, setIframeFailed] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);

  const activeFile =
    virtualFiles.find((f) => f.path === activeFilePath) || virtualFiles[0] || {
      path: 'courseware.md',
      label: '讲义正文',
      language: 'markdown',
      content: '',
    };

  const slides = useMemo(() => extractNormalizedSlides(artifact), [artifact]);
  const isSlideArtifact =
    artifact?.type === 'slide-deck' || artifact?.type === 'interactive-lesson';
  const embedPreviewUrl = useMemo(() => {
    if (previewUrl) return previewUrl;
    if (isSlideArtifact) return resolveArtifactPreviewUrl(artifact, revisionNumber);
    return null;
  }, [previewUrl, isSlideArtifact, artifact, revisionNumber]);

  const handleTextareaSelect = (event: React.SyntheticEvent<HTMLTextAreaElement>) => {
    const el = event.currentTarget;
    if (el.selectionEnd <= el.selectionStart) return;
    const text = activeFile.content;
    const startLine = text.slice(0, el.selectionStart).split('\n').length;
    const endLine = text.slice(0, el.selectionEnd).split('\n').length;
    const allLines = text.split('\n');
    const selectedText = text.slice(el.selectionStart, el.selectionEnd);
    const rect = el.getBoundingClientRect();
    onSelectionDetected({
      filePath: activeFile.path,
      startLine,
      endLine,
      selectedText,
      prefixContext: allLines.slice(Math.max(0, startLine - 4), startLine - 1),
      suffixContext: allLines.slice(endLine, endLine + 3),
      rect: {
        top: rect.top + 48,
        left: rect.left + 40,
        bottom: rect.top + 92,
        width: Math.min(320, rect.width - 60),
      },
    });
  };

  if (viewMode === 'preview') {
    const shouldRenderIframe = Boolean(embedPreviewUrl && !iframeFailed && (!preferCardView || slides.length === 0));
    if (shouldRenderIframe && embedPreviewUrl) {
      const iframeSrc = `${embedPreviewUrl}${embedPreviewUrl.includes('?') ? '&' : '?'}r=${reloadNonce}`;
      return (
        <div style={{ position: 'relative', flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
          <div className="v4-demo-toolbar">
            <div className="v4-demo-toolbar-left">
              <Layers size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
              <span className="v4-demo-toolbar-label">
                {slides.length > 0 ? `互动课件预览（共 ${slides.length} 页）` : '互动课件实时预览'}
              </span>
            </div>
            <div className="v4-demo-toolbar-actions">
              {slides.length > 0 && (
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ height: 26, padding: '0 9px', fontSize: 12 }}
                  onClick={() => setPreferCardView(true)}
                >
                  <Eye size={12} />
                  <span>结构化卡片视图</span>
                </button>
              )}
              <button
                type="button"
                className="v4-pill-btn"
                style={{ height: 26, padding: '0 9px', fontSize: 12 }}
                onClick={() => {
                  setIframeFailed(false);
                  setReloadNonce((n) => n + 1);
                }}
              >
                <RefreshCw size={12} />
                <span>刷新</span>
              </button>
              <a
                className="v4-pill-btn"
                style={{ height: 26, padding: '0 9px', fontSize: 12, textDecoration: 'none' }}
                href={embedPreviewUrl}
                target="_blank"
                rel="noopener noreferrer"
              >
                <ExternalLink size={12} />
                <span>新窗口打开</span>
              </a>
            </div>
          </div>

          <iframe
            key={`${artifact?.id}-${reloadNonce}`}
            className="cgpt-preview-frame"
            data-testid="courseware-preview-iframe"
            title={`互动课件预览：${artifact.title}`}
            src={iframeSrc}
            sandbox="allow-scripts allow-downloads allow-forms allow-modals"
            allow="fullscreen"
            referrerPolicy="no-referrer"
            onError={() => setIframeFailed(true)}
            style={{ width: '100%', flex: 1, border: 'none', background: '#fff' }}
          />
          {previewLens === 'teacher' && slides[slideIndex]?.speakerNotes && (
            <div
              style={{
                padding: '10px 16px',
                borderTop: '1px solid var(--cgpt-border-subtle)',
                background: 'var(--cgpt-bg-sidebar)',
                fontSize: 13,
                color: 'var(--cgpt-text-secondary)',
              }}
            >
              <strong style={{ color: 'var(--cgpt-text-primary)' }}>教师讲稿提词器：</strong>
              {String(slides[slideIndex].speakerNotes)}
            </div>
          )}
        </div>
      );
    }

    if (slides.length > 0) {
      const safeIndex = Math.min(slideIndex, slides.length - 1);
      const currentSlide = slides[safeIndex];
      return (
        <div style={{ flex: 1, overflowY: 'auto', padding: '24px 28px 72px' }}>
          <div
            style={{
              maxWidth: 740,
              margin: '0 auto',
              borderRadius: 16,
              border: '1px solid var(--cgpt-border-default)',
              background: 'var(--cgpt-bg-elevated)',
              padding: '28px 32px',
              boxShadow: 'var(--cgpt-shadow-composer)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16, flexWrap: 'wrap', gap: 8 }}>
              <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                第 {safeIndex + 1} / {slides.length} 页
              </span>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ height: 26, fontSize: 12 }}
                  disabled={safeIndex <= 0}
                  onClick={() => setSlideIndex((i) => Math.max(0, i - 1))}
                >
                  上一页
                </button>
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ height: 26, fontSize: 12 }}
                  disabled={safeIndex >= slides.length - 1}
                  onClick={() => setSlideIndex((i) => Math.min(slides.length - 1, i + 1))}
                >
                  下一页
                </button>
                {embedPreviewUrl && (
                  <button
                    type="button"
                    className="v4-pill-btn"
                    style={{ height: 26, fontSize: 12 }}
                    onClick={() => {
                      setIframeFailed(false);
                      setPreferCardView(false);
                      setReloadNonce((n) => n + 1);
                    }}
                  >
                    <Play size={12} />
                    <span>交互幻灯片预览</span>
                  </button>
                )}
              </div>
            </div>

            {iframeFailed && (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  padding: '8px 12px',
                  marginBottom: 14,
                  borderRadius: 10,
                  background: 'rgba(181, 71, 8, 0.08)',
                  color: 'var(--cgpt-status-warn)',
                  fontSize: 12.5,
                }}
              >
                <AlertTriangle size={14} style={{ flexShrink: 0 }} />
                <span>HTML 幻灯片视图暂时不可用，已自动切换为结构化卡片预览。</span>
              </div>
            )}

            <h2 style={{ margin: '0 0 6px', fontSize: 22, fontWeight: 600 }}>
              {currentSlide.title || `第 ${safeIndex + 1} 页`}
            </h2>
            {currentSlide.subtitle && (
              <div style={{ marginBottom: 14, fontSize: 14, color: 'var(--cgpt-text-secondary)' }}>
                {currentSlide.subtitle}
              </div>
            )}
            {currentSlide.html ? (
              <iframe
                title={currentSlide.title}
                srcDoc={currentSlide.html}
                sandbox="allow-scripts allow-downloads allow-forms allow-modals"
                referrerPolicy="no-referrer"
                style={{
                  width: '100%',
                  height: 420,
                  border: '1px solid var(--cgpt-border-subtle)',
                  borderRadius: 12,
                  background: '#ffffff',
                }}
              />
            ) : (
              <MarkdownProse content={currentSlide.content || ''} />
            )}

            {previewLens === 'teacher' && currentSlide.speakerNotes && (
              <div
                style={{
                  marginTop: 20,
                  padding: '12px 14px',
                  borderRadius: 12,
                  background: 'var(--cgpt-bg-sidebar)',
                  border: '1px solid var(--cgpt-border-subtle)',
                  fontSize: 13,
                  color: 'var(--cgpt-text-secondary)',
                }}
              >
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontWeight: 600, color: 'var(--cgpt-text-primary)', marginBottom: 4 }}>
                  <GraduationCap size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span>教师讲稿备注（学生端不可见）</span>
                </div>
                <div>{String(currentSlide.speakerNotes)}</div>
              </div>
            )}
          </div>
        </div>
      );
    }

    return (
      <div style={{ flex: 1, overflowY: 'auto', padding: '24px 32px 72px' }}>
        <div style={{ maxWidth: 720, margin: '0 auto' }}>
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
            <button
              type="button"
              className="v4-pill-btn"
              disabled={launchingPreview}
              onClick={onLaunchPreview}
            >
              {launchingPreview ? <LoaderCircle size={13} className="v4-spin" /> : <Eye size={13} />}
              <span>加载交互预览</span>
            </button>
          </div>
          <MarkdownProse content={activeFile.content} />
        </div>
      </div>
    );
  }

  return (
    <div style={{ position: 'relative', flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      {virtualFiles.length > 1 && (
        <div style={{ padding: '8px 20px 0', display: 'flex', gap: 6 }}>
          {virtualFiles.map((vf) => (
            <button
              key={vf.path}
              type="button"
              className={`v4-pill-btn ${vf.path === activeFile.path ? 'is-primary' : ''}`}
              style={{ height: 26, fontSize: 12 }}
              onClick={() => onSelectFile(vf.path)}
            >
              {vf.isPrivate && <Lock size={11} style={{ flexShrink: 0 }} />}
              <span>{vf.label}</span>
            </button>
          ))}
        </div>
      )}

      {streamingPatch && streamingPatch.filePath === activeFile.path ? (
        <div className="v4-code-surface" style={{ padding: '16px 24px', fontFamily: 'var(--cgpt-font-sans)' }}>
          {!streamingPatch.isComplete && <div className="v4-emerald-sweep-band" />}
          {streamingPatch.headLines.map((line, idx) => (
            <div key={`h_${idx}`} style={{ whiteSpace: 'pre-wrap', lineHeight: 1.65 }}>
              {line || '\u00A0'}
            </div>
          ))}
          {streamingPatch.diffHunks.map((hunk) =>
            hunk.lines.map((line, lIdx) => (
              <div
                key={`${hunk.id}_${lIdx}`}
                className={
                  hunk.type === 'add'
                    ? 'cgpt-diff-line-add'
                    : hunk.type === 'del'
                      ? 'cgpt-diff-line-del'
                      : undefined
                }
                style={{ padding: '1px 6px', whiteSpace: 'pre-wrap', lineHeight: 1.65 }}
              >
                {line || '\u00A0'}
              </div>
            )),
          )}
          {streamingPatch.tailLines.map((line, idx) => (
            <div key={`t_${idx}`} style={{ whiteSpace: 'pre-wrap', lineHeight: 1.65 }}>
              {line || '\u00A0'}
            </div>
          ))}
        </div>
      ) : (
        <textarea
          data-testid="canvas-markdown-editor"
          readOnly={isReadonly}
          aria-label={`编辑 ${activeFile.label}`}
          value={activeFile.content}
          onChange={(e) => onChangeFileContent(activeFile.path, e.target.value)}
          onSelect={handleTextareaSelect}
          onPointerUp={handleTextareaSelect}
          style={{
            flex: 1,
            width: '100%',
            padding: '20px 28px 80px',
            border: 'none',
            background: 'transparent',
            color: 'var(--cgpt-text-primary)',
            font: '15px/1.7 var(--cgpt-font-sans)',
            resize: 'none',
            outline: 'none',
            boxSizing: 'border-box',
          }}
        />
      )}
    </div>
  );
}
