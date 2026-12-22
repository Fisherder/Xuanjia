import { useEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  BookOpen,
  Check,
  Download,
  ExternalLink,
  FileCode2,
  FileImage,
  FileSpreadsheet,
  FileText,
  LoaderCircle,
  Maximize2,
  Minimize2,
  Paperclip,
  RotateCcw,
  Sparkles,
  X,
} from 'lucide-react';
import { api, id, request } from '../core/api';
import { useWorkbench } from '../core/context';
import type { MaterialPreviewTarget } from '../core/favorites';
import type { Data } from '../core/types';
import { Button, IconButton } from '../components/ui';

type Zoom = 'fit' | '70' | '100' | '125' | '150';

function materialIcon(name = '', mime = '') {
  const lower = `${name} ${mime}`.toLowerCase();
  if (/(png|jpe?g|webp|gif|svg|image\/)/.test(lower)) return FileImage;
  if (/(csv|xlsx?|sheet)/.test(lower)) return FileSpreadsheet;
  if (/(json|html|py|js|ts|ipynb|code|xml|yaml)/.test(lower)) return FileCode2;
  return FileText;
}

function formatBytes(size?: number) {
  if (!size || size <= 0) return '';
  if (size >= 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(size / 1024))} KB`;
}

function fileExtension(name = '') {
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx + 1).toUpperCase() : '文档';
}

export function MaterialPreview({
  target,
  expanded,
  onExpand,
  onClose,
}: {
  target: MaterialPreviewTarget;
  expanded: boolean;
  onExpand: () => void;
  onClose: () => void;
}) {
  const { state, controller: c } = useWorkbench();
  const [detail, setDetail] = useState<Data | null>(null);
  const [textBody, setTextBody] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [zoom, setZoom] = useState<Zoom>('fit');
  const [viewportWidth, setViewportWidth] = useState(520);
  const canvasRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const surface = canvasRef.current;
    if (!surface) return;
    const observer = new ResizeObserver(([entry]) => setViewportWidth(entry.contentRect.width));
    observer.observe(surface);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const abort = new AbortController();
    setLoading(true);
    setError(null);
    setDetail(null);
    setTextBody(null);

    const load = async () => {
      if (target.kind === 'library') {
        const res = await request<Data>(`/material-library/items/${id(target.id)}`, {
          signal: abort.signal,
        });
        if (abort.signal.aborted) return;
        setDetail(res?.item || res || null);
        return;
      }

      const res = await api<Data>(`/materials/${id(target.id)}`, { signal: abort.signal });
      if (abort.signal.aborted) return;
      const mat = res?.material || res;
      setDetail(mat);

      if (mat?.previewMode === 'text' && mat?.previewUrl) {
        const resp = await fetch(mat.previewUrl, {
          credentials: 'same-origin',
          signal: abort.signal,
        });
        if (resp.ok && !abort.signal.aborted) {
          setTextBody(await resp.text());
        }
      }
    };

    void load()
      .catch((err) => {
        if (!abort.signal.aborted) {
          setError(err instanceof Error ? err.message : '暂时无法加载该资料预览。');
        }
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });

    return () => abort.abort();
  }, [target.id, target.kind, retry]);

  const materialList = state.materials || [];
  const attached = state.draft.sources.some((s) => s.id === target.id);
  const Icon = target.kind === 'library'
    ? BookOpen
    : materialIcon(detail?.filename || target.filename, detail?.mimeType || target.mimeType);

  const scale = zoom === 'fit' ? 1 : Number(zoom) / 100;
  const fittingWidth = Math.min(920, Math.max(240, viewportWidth - (viewportWidth < 460 ? 28 : 48)));
  const contentWidth = zoom === 'fit' ? fittingWidth : Math.round(760 * scale);

  const displayName = detail?.title || target.title || detail?.filename || target.filename || '资料预览';
  const filename = detail?.filename || target.filename || displayName;
  const previewMode: string = detail?.previewMode || '';
  const downloadUrl: string | undefined =
    target.kind === 'material'
      ? detail?.downloadUrl || `/pwncollege_api/v1/teaching/materials/${id(target.id)}/download`
      : undefined;
  const previewUrl: string | undefined =
    target.kind === 'material'
      ? detail?.previewUrl || `/pwncollege_api/v1/teaching/materials/${id(target.id)}/preview`
      : undefined;

  const isMarkdown = /\.md$/i.test(filename) || /markdown/i.test(detail?.mimeType || '');
  const chunks: Data[] = Array.isArray(detail?.sources) ? detail.sources : [];
  const analysis: Data = detail?.analysis || detail?.revision?.analysis || {};
  const libraryHtml =
    target.kind === 'library' && typeof detail?.previewPayload?.html === 'string'
      ? detail.previewPayload.html
      : null;

  const toggleAttach = () => {
    if (target.kind !== 'material') return;
    if (attached) {
      c.setDraft({ sources: state.draft.sources.filter((s) => s.id !== target.id) });
      c.notify(`已从本轮引用移除「${displayName}」。`);
    } else {
      c.setDraft({
        sources: [...state.draft.sources, { id: target.id, name: displayName, type: 'material' }],
      });
      c.notify(`已将「${displayName}」加入本轮引用资料。`);
    }
  };

  return (
    <section className="file-preview material-preview" aria-label="资料预览">
      <header className="file-preview-toolbar">
        {target.kind === 'material' && materialList.length > 1 ? (
          <label className="file-preview-picker" title={displayName}>
            <Icon size={18} />
            <select
              aria-label="切换预览资料"
              value={target.id}
              onChange={(event) => {
                const picked = materialList.find((m) => String(m.id) === event.target.value);
                if (picked) {
                  c.openMaterial({
                    kind: 'material',
                    id: String(picked.id),
                    title: picked.title || picked.filename || String(picked.id),
                    filename: picked.filename,
                    mimeType: picked.mimeType,
                    size: picked.size,
                    dojoId: picked.dojoId,
                    raw: picked,
                  });
                }
              }}
            >
              {!materialList.some((m) => String(m.id) === target.id) && (
                <option value={target.id}>{displayName}</option>
              )}
              {materialList.map((m) => (
                <option key={m.id} value={String(m.id)}>
                  {m.title || m.filename || m.id}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <div className="file-preview-picker static" title={displayName}>
            <Icon size={18} />
            <span className="file-preview-name">{displayName}</span>
          </div>
        )}
        <div className="file-preview-tools">
          {target.kind === 'material' && (
            <button
              type="button"
              className={`button preview-attach-btn ${attached ? 'attached' : ''}`}
              onClick={toggleAttach}
              title={attached ? '已加入当前对话引用，点击移除' : '加入当前对话作为参考资料'}
            >
              {attached ? <Check size={14} /> : <Paperclip size={14} />}
              <span>{attached ? '已引用' : '引用'}</span>
            </button>
          )}
          <select
            className="file-preview-zoom"
            aria-label="缩放预览"
            value={zoom}
            disabled={loading || !!error}
            onChange={(event) => setZoom(event.target.value as Zoom)}
          >
            <option value="fit">适应宽度</option>
            {(['70', '100', '125', '150'] as const).map((value) => (
              <option key={value} value={value}>
                {value}%
              </option>
            ))}
          </select>
          {downloadUrl && (
            <a
              className="button icon-button"
              aria-label="下载原文件"
              title="下载原文件"
              href={downloadUrl}
              download={filename}
            >
              <Download size={16} />
            </a>
          )}
          {target.kind === 'library' && (
            <a
              className="button icon-button"
              aria-label="在资料库打开"
              title="在完整素材库页面打开"
              href="/teacher/library"
              target="_blank"
              rel="noopener noreferrer"
            >
              <ExternalLink size={15} />
            </a>
          )}
          <IconButton
            className="desktop-only"
            label={expanded ? '恢复分栏' : '展开资料预览'}
            onClick={onExpand}
          >
            {expanded ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
          </IconButton>
          <IconButton label="关闭资料预览" onClick={onClose}>
            <X size={17} />
          </IconButton>
        </div>
      </header>

      <div className="file-preview-canvas" ref={canvasRef} role="region" aria-label="资料内容" tabIndex={0}>
        {loading ? (
          <div className="file-preview-state" role="status">
            <LoaderCircle className="spin" size={22} />
            <span>正在加载资料预览…</span>
          </div>
        ) : error ? (
          <div className="file-preview-state" role="status">
            <Icon size={28} />
            <p>{error}</p>
            <Button onClick={() => setRetry((n) => n + 1)}>
              <RotateCcw size={14} />
              重试预览
            </Button>
          </div>
        ) : target.kind === 'material' && previewMode === 'pdf' && previewUrl ? (
          <div className="material-pdf-wrap">
            <iframe
              className="material-pdf-frame"
              title={displayName}
              src={previewUrl}
            />
          </div>
        ) : target.kind === 'material' && previewMode === 'image' && previewUrl ? (
          <div className="file-preview-stack">
            <figure className="file-paper material-image-paper" style={{ width: contentWidth }}>
              <img src={previewUrl} alt={displayName} />
            </figure>
          </div>
        ) : target.kind === 'material' && previewMode === 'text' && textBody !== null ? (
          <div className="file-preview-stack">
            <article className="file-reading-sheet" style={{ width: contentWidth, fontSize: `${scale}rem` }}>
              {isMarkdown ? (
                <div className="markdown">
                  <Markdown skipHtml remarkPlugins={[remarkGfm]}>
                    {textBody}
                  </Markdown>
                </div>
              ) : (
                <pre>{textBody}</pre>
              )}
            </article>
          </div>
        ) : target.kind === 'library' ? (
          <div className="file-preview-stack">
            {libraryHtml ? (
              <iframe
                className="file-html-preview"
                title={displayName}
                srcDoc={libraryHtml}
                sandbox="allow-scripts"
                style={{ width: contentWidth }}
              />
            ) : (
              <article className="file-reading-sheet" style={{ width: contentWidth, fontSize: `${scale}rem` }}>
                <div className="material-sheet-head">
                  <span className="material-pill">
                    {detail?.contentType || target.raw?.contentType || '教学素材'}
                  </span>
                  {detail?.snapshot?.version && (
                    <span className="material-pill">V{detail.snapshot.version}</span>
                  )}
                </div>
                <h2>{displayName}</h2>
                {(detail?.description || target.raw?.description) && (
                  <p className="material-summary">{detail?.description || target.raw?.description}</p>
                )}
                {detail?.snapshot?.payload && (() => {
                  const payload = detail.snapshot.payload;
                  const content = payload && typeof payload === 'object' ? (payload.content || payload) : null;
                  const outline: Data[] =
                    Array.isArray(content?.plan?.outline)
                      ? content.plan.outline
                      : Array.isArray(content?.slides)
                        ? content.slides
                        : [];
                  const promptText =
                    typeof content?.prompt === 'string'
                      ? content.prompt
                      : typeof content?.description === 'string'
                        ? content.description
                        : '';
                  return (
                    <>
                      {promptText && <p className="material-summary">{promptText}</p>}
                      {outline.length > 0 && (
                        <div className="material-chapters">
                          <h4>内容结构（共 {outline.length} 页）</h4>
                          <ol className="material-outline-list">
                            {outline.slice(0, 24).map((page: Data, idx: number) => (
                              <li key={idx}>
                                <strong>{page.title || `第 ${page.page || idx + 1} 页`}</strong>
                                {Array.isArray(page.keyPoints) && page.keyPoints.length > 0 && (
                                  <p>{page.keyPoints.slice(0, 3).join(' · ')}</p>
                                )}
                              </li>
                            ))}
                          </ol>
                        </div>
                      )}
                      <details className="material-raw-details" open={!outline.length && !promptText}>
                        <summary>查看结构化源码</summary>
                        <pre className="material-json-block">
                          {typeof payload === 'string'
                            ? payload
                            : JSON.stringify(payload, null, 2).slice(0, 12000)}
                        </pre>
                      </details>
                    </>
                  );
                })()}
              </article>
            )}
          </div>
        ) : (
          <div className="file-preview-stack">
            <article className="file-reading-sheet" style={{ width: contentWidth, fontSize: `${scale}rem` }}>
              <div className="material-sheet-head">
                <span className="material-pill">{fileExtension(filename)}</span>
                {chunks.length > 0 && <span className="material-pill">已提取 {chunks.length} 段正文</span>}
              </div>
              <h2>{displayName}</h2>
              {analysis?.summary && <p className="material-summary">{String(analysis.summary)}</p>}
              {Array.isArray(analysis?.chapters) && analysis.chapters.length > 0 && (
                <div className="material-chapters">
                  <h4>提取目录结构</h4>
                  <ul>
                    {analysis.chapters.slice(0, 16).map((ch: Data, idx: number) => (
                      <li key={idx}>{ch.title || ch.name || String(ch)}</li>
                    ))}
                  </ul>
                </div>
              )}
              {chunks.length > 0 ? (
                <div className="material-chunks">
                  {chunks.map((chunk, idx) => (
                    <section className="material-chunk" key={chunk.ordinal ?? idx}>
                      <header>
                        <span>片段 #{(chunk.ordinal ?? idx) + 1}</span>
                        {chunk.locator && <code>{String(chunk.locator)}</code>}
                      </header>
                      <p>{String(chunk.excerpt || '')}</p>
                    </section>
                  ))}
                </div>
              ) : (
                <p className="quiet">
                  该格式暂未提取文本分片，可点击右上角下载原文件查看完整内容。
                </p>
              )}
            </article>
          </div>
        )}
      </div>

      <footer className="file-preview-footer">
        <span>
          {target.kind === 'library'
            ? `素材库 · ${detail?.contentType || target.raw?.contentType || '版本化素材'}`
            : `${fileExtension(filename)}${formatBytes(detail?.size || target.size) ? ` · ${formatBytes(detail?.size || target.size)}` : ''}`}
          {target.courseName ? ` · ${target.courseName}` : ''}
        </span>
        <button
          type="button"
          className="ro-act primary"
          onClick={() => {
            if (target.kind === 'material') {
              c.startCoCreateWithMaterial(
                { id: target.id, name: displayName, type: 'material' },
                `请基于我引用的资料《${displayName}》，帮我设计配套的互动演示或讲授课件。`,
              );
            } else {
              c.startCoCreateWithPrompt(
                `请结合素材库中的《${displayName}》，帮我改编或扩展为新的课堂互动教学内容。`,
              );
            }
          }}
        >
          <Sparkles size={13} />
          基于此资料共创
        </button>
      </footer>
    </section>
  );
}
