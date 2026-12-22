import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Code2,
  Download,
  ExternalLink,
  Eye,
  LoaderCircle,
  PlayCircle,
  RefreshCw,
  Save,
} from 'lucide-react';
import {
  extractInteractiveHtmlScenes,
  resolveArtifactPreviewUrl,
  type StreamingPatchSession,
} from '../../../core/store/canvas-engine';
import type {
  AnyRecord,
  CanvasSelectionAnchor,
  CanvasViewMode,
  EditableVirtualFile,
} from '../../shared/v4-types';

export interface InteractiveDemoPluginProps {
  artifact: AnyRecord;
  revisionNumber: number;
  viewMode: CanvasViewMode;
  previewUrl: string | null;
  virtualFiles: EditableVirtualFile[];
  activeFilePath: string;
  isReadonly: boolean;
  isDirty: boolean;
  isSaving: boolean;
  streamingPatch: StreamingPatchSession | null;
  onSelectFile: (path: string) => void;
  onChangeFileContent: (path: string, nextContent: string) => void;
  onSelectionDetected: (anchor: CanvasSelectionAnchor) => void;
  onSaveAndPreview: () => Promise<void> | void;
}

export function InteractiveDemoPlugin({
  artifact,
  revisionNumber,
  viewMode,
  previewUrl,
  virtualFiles,
  activeFilePath,
  isReadonly,
  isDirty,
  isSaving,
  streamingPatch,
  onSelectFile,
  onChangeFileContent,
  onSelectionDetected,
  onSaveAndPreview,
}: InteractiveDemoPluginProps) {
  const [sceneIndex, setSceneIndex] = useState(0);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [forceSrcDoc, setForceSrcDoc] = useState(false);
  const [iframeLoading, setIframeLoading] = useState(true);
  const [iframeError, setIframeError] = useState<string | null>(null);

  const scenes = useMemo(() => extractInteractiveHtmlScenes(artifact), [artifact]);
  const activeFile =
    virtualFiles.find((f) => f.path === activeFilePath) ||
    virtualFiles.find((f) => f.language === 'html' || f.path.endsWith('.html')) ||
    virtualFiles[0] || {
      path: 'index.html',
      label: '交互演示页面 (index.html)',
      language: 'html',
      content: '',
    };

  const editedHtmlFile = useMemo(() => {
    const targetPath = sceneIndex === 0 ? 'index.html' : `scene-${sceneIndex + 1}.html`;
    return (
      virtualFiles.find((f) => f.path === targetPath) ||
      virtualFiles.find((f) => f.language === 'html' || f.path.endsWith('.html')) ||
      null
    );
  }, [virtualFiles, sceneIndex]);

  const inMemoryHtml = useMemo(() => {
    if (isDirty && editedHtmlFile?.content?.trim()) {
      return editedHtmlFile.content;
    }
    if (scenes[sceneIndex]?.html) {
      return scenes[sceneIndex].html;
    }
    if (editedHtmlFile?.content?.trim()) {
      return editedHtmlFile.content;
    }
    return '';
  }, [isDirty, editedHtmlFile, scenes, sceneIndex]);

  const effectivePreviewUrl = useMemo(
    () => previewUrl || resolveArtifactPreviewUrl(artifact, revisionNumber),
    [previewUrl, artifact, revisionNumber],
  );

  const useSrcDoc = Boolean(
    inMemoryHtml && (isDirty || sceneIndex > 0 || forceSrcDoc || !effectivePreviewUrl),
  );

  useEffect(() => {
    setSceneIndex(0);
    setForceSrcDoc(false);
    setIframeError(null);
    setIframeLoading(true);
  }, [artifact?.id, revisionNumber]);

  useEffect(() => {
    if (!iframeLoading) return;
    const timer = setTimeout(() => setIframeLoading(false), 1800);
    return () => clearTimeout(timer);
  }, [iframeLoading, reloadNonce, useSrcDoc]);

  const handleRefreshPreview = () => {
    setIframeError(null);
    setForceSrcDoc(false);
    setIframeLoading(true);
    setReloadNonce((n) => n + 1);
  };

  const handleDownloadHtml = () => {
    const filenameBase = String(artifact?.title || 'interactive-demo').replace(/[\\/:*?"<>|]+/g, '_');
    if (inMemoryHtml) {
      const blob = new Blob([inMemoryHtml], { type: 'text/html;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${filenameBase}.html`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      return;
    }
    const targetUrl = artifact?.downloadUrl || effectivePreviewUrl;
    if (targetUrl) {
      const a = document.createElement('a');
      a.href = targetUrl;
      a.download = `${filenameBase}.html`;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.click();
    }
  };

  const handleOpenNewWindow = () => {
    if (effectivePreviewUrl && !isDirty && sceneIndex === 0) {
      window.open(effectivePreviewUrl, '_blank', 'noopener,noreferrer');
      return;
    }
    if (inMemoryHtml) {
      const blob = new Blob([inMemoryHtml], { type: 'text/html;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      window.open(url, '_blank', 'noopener,noreferrer');
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    }
  };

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
    const iframeSrc = !useSrcDoc && effectivePreviewUrl
      ? `${effectivePreviewUrl}${effectivePreviewUrl.includes('?') ? '&' : '?'}r=${reloadNonce}`
      : undefined;

    return (
      <div
        className="v4-demo-plugin"
        data-testid="interactive-demo-plugin"
        style={{ position: 'relative', flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
      >
        <div className="v4-demo-toolbar">
          <div className="v4-demo-toolbar-left">
            <PlayCircle size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
            {scenes.length > 1 ? (
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
                {scenes.map((sc, idx) => (
                  <button
                    key={`${sc.title}-${idx}`}
                    type="button"
                    className={`v4-pill-btn ${idx === sceneIndex ? 'is-primary' : ''}`}
                    style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                    onClick={() => {
                      setSceneIndex(idx);
                      setIframeError(null);
                    }}
                  >
                    场景 {idx + 1}
                  </button>
                ))}
              </div>
            ) : (
              <span className="v4-demo-toolbar-label">
                {isDirty ? '实时编辑预览（未保存）' : '互动演示实时预览'}
              </span>
            )}
          </div>

          <div className="v4-demo-toolbar-actions">
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="interactive-demo-refresh-btn"
              style={{ height: 26, padding: '0 9px', fontSize: 12 }}
              onClick={handleRefreshPreview}
            >
              <RefreshCw size={12} />
              <span>刷新预览</span>
            </button>
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="interactive-demo-newtab-btn"
              style={{ height: 26, padding: '0 9px', fontSize: 12 }}
              disabled={!effectivePreviewUrl && !inMemoryHtml}
              onClick={handleOpenNewWindow}
            >
              <ExternalLink size={12} />
              <span>新窗口打开</span>
            </button>
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="interactive-demo-download-btn"
              style={{ height: 26, padding: '0 9px', fontSize: 12 }}
              disabled={!inMemoryHtml && !effectivePreviewUrl && !artifact?.downloadUrl}
              onClick={handleDownloadHtml}
            >
              <Download size={12} />
              <span>下载 HTML</span>
            </button>
          </div>
        </div>

        <div style={{ position: 'relative', flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
          {iframeError ? (
            <div className="v4-demo-error-box" role="alert" data-testid="interactive-demo-error">
              <AlertTriangle size={20} style={{ color: 'var(--cgpt-status-warn)' }} />
              <div style={{ fontSize: 14, fontWeight: 600 }}>预览暂时无法加载</div>
              <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)', maxWidth: 380 }}>
                {iframeError}
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}>
                <button type="button" className="v4-pill-btn is-primary" onClick={handleRefreshPreview}>
                  <RefreshCw size={13} />
                  <span>重试加载</span>
                </button>
                {inMemoryHtml && !forceSrcDoc && (
                  <button
                    type="button"
                    className="v4-pill-btn"
                    onClick={() => {
                      setIframeError(null);
                      setForceSrcDoc(true);
                    }}
                  >
                    <Eye size={13} />
                    <span>使用本地源码预览</span>
                  </button>
                )}
              </div>
            </div>
          ) : !useSrcDoc && !iframeSrc ? (
            <div className="v4-demo-error-box">
              <PlayCircle size={20} style={{ color: 'var(--cgpt-text-tertiary)' }} />
              <div style={{ fontSize: 13.5, color: 'var(--cgpt-text-secondary)' }}>
                当前产物尚无可直接运行的 HTML 演示页面
              </div>
            </div>
          ) : (
            <>
              {iframeLoading && !useSrcDoc && (
                <div className="v4-demo-loading-overlay" aria-live="polite">
                  <LoaderCircle size={18} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span>正在加载交互演示…</span>
                </div>
              )}
              <iframe
                key={`${reloadNonce}-${sceneIndex}-${useSrcDoc ? 'doc' : 'url'}`}
                className="cgpt-preview-frame"
                data-testid="interactive-demo-iframe"
                title={`互动演示预览：${artifact?.title || '互动演示'}`}
                src={iframeSrc}
                srcDoc={useSrcDoc ? inMemoryHtml : undefined}
                sandbox="allow-scripts allow-downloads allow-forms allow-modals"
                allow="fullscreen"
                referrerPolicy="no-referrer"
                onLoad={() => {
                  setIframeLoading(false);
                  setIframeError(null);
                }}
                onError={() => {
                  setIframeLoading(false);
                  if (inMemoryHtml && !useSrcDoc) {
                    setForceSrcDoc(true);
                  } else {
                    setIframeError('交互演示页面加载失败，请重试或下载 HTML 本地打开。');
                  }
                }}
                style={{ width: '100%', height: '100%', flex: 1, border: 'none', background: '#ffffff' }}
              />
            </>
          )}
        </div>
      </div>
    );
  }

  return (
    <div
      className="v4-demo-plugin"
      data-testid="interactive-demo-editor-wrap"
      style={{ position: 'relative', flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
    >
      <div className="v4-demo-toolbar">
        <div className="v4-demo-toolbar-left">
          <Code2 size={14} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
          {virtualFiles.length > 1 ? (
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
              {virtualFiles.map((vf) => (
                <button
                  key={vf.path}
                  type="button"
                  className={`v4-pill-btn ${vf.path === activeFile.path ? 'is-primary' : ''}`}
                  style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                  onClick={() => onSelectFile(vf.path)}
                >
                  {vf.path}
                </button>
              ))}
            </div>
          ) : (
            <span className="v4-demo-toolbar-label">{activeFile.label || activeFile.path}</span>
          )}
        </div>

        <div className="v4-demo-toolbar-actions">
          {!isReadonly && (
            <button
              type="button"
              className="v4-pill-btn is-primary"
              data-testid="interactive-demo-save-preview-btn"
              style={{ height: 26, padding: '0 10px', fontSize: 12 }}
              disabled={isSaving}
              onClick={() => void onSaveAndPreview()}
            >
              {isSaving ? <LoaderCircle size={12} className="v4-spin" /> : <Save size={12} />}
              <span>{isDirty ? '保存并预览' : '预览演示'}</span>
            </button>
          )}
        </div>
      </div>

      {streamingPatch && streamingPatch.filePath === activeFile.path ? (
        <div className="v4-code-surface" style={{ padding: '14px 20px' }}>
          {!streamingPatch.isComplete && <div className="v4-emerald-sweep-band" />}
          {streamingPatch.headLines.map((line, idx) => (
            <div key={`h_${idx}`} style={{ whiteSpace: 'pre-wrap', lineHeight: 1.55 }}>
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
                style={{ padding: '1px 6px', whiteSpace: 'pre-wrap', lineHeight: 1.55 }}
              >
                {line || '\u00A0'}
              </div>
            )),
          )}
          {streamingPatch.tailLines.map((line, idx) => (
            <div key={`t_${idx}`} style={{ whiteSpace: 'pre-wrap', lineHeight: 1.55 }}>
              {line || '\u00A0'}
            </div>
          ))}
        </div>
      ) : (
        <textarea
          data-testid="interactive-demo-code-editor"
          readOnly={isReadonly}
          spellCheck={false}
          aria-label={`编辑 ${activeFile.label || activeFile.path}`}
          value={activeFile.content}
          onChange={(e) => onChangeFileContent(activeFile.path, e.target.value)}
          onSelect={handleTextareaSelect}
          onPointerUp={handleTextareaSelect}
          style={{
            flex: 1,
            width: '100%',
            padding: '16px 20px 72px',
            border: 'none',
            background: 'var(--cgpt-code-bg)',
            color: 'var(--cgpt-text-primary)',
            font: '13px/1.6 var(--cgpt-font-mono)',
            resize: 'none',
            outline: 'none',
            boxSizing: 'border-box',
            tabSize: 2,
          }}
        />
      )}
    </div>
  );
}
