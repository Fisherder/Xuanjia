import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BookOpen,
  Check,
  Download,
  Eye,
  FileCode2,
  FileImage,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  LayoutGrid,
  List,
  LoaderCircle,
  Paperclip,
  RefreshCw,
  Search,
  Sparkles,
  Upload,
} from 'lucide-react';
import { api, request } from '../core/api';
import { useWorkbench } from '../core/context';
import { conversationFiles, fileFormatLabel, fileSize } from '../core/conversation-files';
import { dateLabel, type Data } from '../core/types';
import { Button, Empty } from './ui';

type LibraryTab = 'materials' | 'library' | 'conversation';
type FormatFilter = 'all' | 'pdf' | 'doc' | 'text' | 'media';

function formatCategory(filename = '', mime = ''): FormatFilter {
  const s = `${filename} ${mime}`.toLowerCase();
  if (/\.pdf\b|application\/pdf/.test(s)) return 'pdf';
  if (/\.(docx?|pptx?|xlsx?)\b|wordprocessingml|presentationml|spreadsheetml/.test(s)) return 'doc';
  if (/\.(png|jpe?g|webp|gif|svg)\b|image\//.test(s)) return 'media';
  return 'text';
}

function formatGlyph(filename = '', mime = '') {
  const s = `${filename} ${mime}`.toLowerCase();
  if (/\.(png|jpe?g|webp|gif|svg)\b|image\//.test(s)) return <FileImage size={17} />;
  if (/\.(csv|xlsx?)\b|sheet/.test(s)) return <FileSpreadsheet size={17} />;
  if (/\.(json|html|py|js|ts|ipynb|md)\b/.test(s)) return <FileCode2 size={17} />;
  return <FileText size={17} />;
}

function sizeLabel(size?: number): string {
  if (!size || size <= 0) return '';
  if (size >= 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(size / 1024))} KB`;
}

function extBadge(filename = ''): string {
  const idx = filename.lastIndexOf('.');
  return idx >= 0 ? filename.slice(idx + 1).toUpperCase() : 'FILE';
}

export function LibraryView() {
  const { state, controller: c } = useWorkbench();
  const [tab, setTab] = useState<LibraryTab>('materials');
  const [materials, setMaterials] = useState<Data[]>(state.materials || []);
  const [libraryItems, setLibraryItems] = useState<Data[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [courseFilter, setCourseFilter] = useState<string>('all');
  const [formatFilter, setFormatFilter] = useState<FormatFilter>('all');
  const [viewMode, setViewMode] = useState<'grid' | 'list'>('grid');
  const [uploadDojoId, setUploadDojoId] = useState<string>('');
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const courses: Data[] = state.context.teacherDojos || [];
  const courseNameById = useMemo(() => {
    const map = new Map<number, string>();
    for (const course of courses) map.set(Number(course.id), String(course.name || course.id));
    return map;
  }, [courses]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [matRes, libRes] = await Promise.all([
        api<Data>('/materials').catch(() => ({ materials: [] })),
        request<Data>('/material-library/items?limit=100').catch(() => ({ items: [] })),
      ]);
      const mats: Data[] = matRes?.materials || [];
      const libs: Data[] = libRes?.items || [];
      setMaterials(mats);
      setLibraryItems(libs);
      c.patch({ materials: mats });
      if (mats.length === 0 && libs.length > 0) {
        setTab((prev) => (prev === 'materials' ? 'library' : prev));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载资料库失败');
    } finally {
      setLoading(false);
    }
  }, [c]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleUploadFiles = async (fileList: File[]) => {
    if (!fileList.length) return;
    setUploading(true);
    setError(null);
    try {
      for (const file of fileList) {
        const body = new FormData();
        body.append('file', file);
        body.append('title', file.name.replace(/\.[^.]+$/, '') || file.name);
        if (uploadDojoId) body.append('dojoId', uploadDojoId);
        await api('/materials', { method: 'POST', body });
      }
      c.notify(`已上传 ${fileList.length} 份教学资料。`);
      setTab('materials');
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : '上传资料失败');
    } finally {
      setUploading(false);
    }
  };

  const convFiles = useMemo(() => conversationFiles(state.thread?.messages), [state.thread?.messages]);
  const attachedSet = useMemo(() => new Set(state.draft.sources.map((s) => s.id)), [state.draft.sources]);

  const filteredMaterials = useMemo(() => {
    const q = query.trim().toLowerCase();
    return materials.filter((item) => {
      if (courseFilter !== 'all') {
        const key = item.dojoId === null || item.dojoId === undefined ? 'personal' : String(item.dojoId);
        if (key !== courseFilter) return false;
      }
      if (formatFilter !== 'all' && formatCategory(item.filename, item.mimeType) !== formatFilter) {
        return false;
      }
      if (q) {
        const cName = item.dojoId ? courseNameById.get(Number(item.dojoId)) || '' : '个人资料';
        const hay = `${item.title || ''} ${item.filename || ''} ${cName}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [materials, courseFilter, formatFilter, query, courseNameById]);

  const filteredLibrary = useMemo(() => {
    const q = query.trim().toLowerCase();
    return libraryItems.filter((item) => {
      if (!q) return true;
      const hay = `${item.title || ''} ${item.description || ''} ${item.contentType || ''}`.toLowerCase();
      return hay.includes(q);
    });
  }, [libraryItems, query]);

  const toggleAttachMaterial = (item: Data) => {
    const mid = String(item.id);
    const title = item.title || item.filename || mid;
    if (attachedSet.has(mid)) {
      c.setDraft({ sources: state.draft.sources.filter((s) => s.id !== mid) });
      c.notify(`已移除引用「${title}」`);
    } else {
      c.setDraft({ sources: [...state.draft.sources, { id: mid, name: title, type: 'material' }] });
      c.notify(`已将「${title}」加入当前对话引用`);
    }
  };

  const openMaterialPreview = (item: Data) => {
    const courseName = item.dojoId ? courseNameById.get(Number(item.dojoId)) : '个人资料库';
    c.openMaterial({
      kind: 'material',
      id: String(item.id),
      title: item.title || item.filename || String(item.id),
      filename: item.filename,
      mimeType: item.mimeType,
      size: item.size,
      dojoId: item.dojoId,
      courseName,
      raw: item,
    });
  };

  const openLibraryPreview = (item: Data) => {
    c.openMaterial({
      kind: 'library',
      id: String(item.id),
      title: item.title || String(item.id),
      courseName: '跨课程素材库',
      raw: item,
    });
  };

  return (
    <section
      className={`resource-overview library-view ${dragging ? 'dragging' : ''}`}
      aria-label="教学资料库"
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        setDragging(false);
        if (event.dataTransfer.files.length) void handleUploadFiles([...event.dataTransfer.files]);
      }}
    >
      <input
        ref={fileInputRef}
        type="file"
        multiple
        hidden
        onChange={(event) => {
          const files = event.target.files ? [...event.target.files] : [];
          event.target.value = '';
          if (files.length) void handleUploadFiles(files);
        }}
      />

      <header className="ro-header">
        <div className="lib-tabs-row">
          <div className="lib-tabs" role="tablist" aria-label="资料库分类">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'materials'}
              className={`lib-tab ${tab === 'materials' ? 'active' : ''}`}
              onClick={() => setTab('materials')}
            >
              <FileText size={14} />
              课程参考文档
              <span>{materials.length}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'library'}
              className={`lib-tab ${tab === 'library' ? 'active' : ''}`}
              onClick={() => setTab('library')}
            >
              <BookOpen size={14} />
              跨课程素材库
              <span>{libraryItems.length}</span>
            </button>
            {convFiles.length > 0 && (
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'conversation'}
                className={`lib-tab ${tab === 'conversation' ? 'active' : ''}`}
                onClick={() => setTab('conversation')}
              >
                <Paperclip size={14} />
                当前会话文件
                <span>{convFiles.length}</span>
              </button>
            )}
          </div>
          <div className="ro-header-actions">
            <select
              className="lib-upload-course"
              aria-label="上传归属课程"
              value={uploadDojoId}
              onChange={(event) => setUploadDojoId(event.target.value)}
            >
              <option value="">归属：个人资料库</option>
              {courses.map((course) => (
                <option key={course.id} value={String(course.id)}>
                  归属：{course.name}
                </option>
              ))}
            </select>
            <Button
              className="primary"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
            >
              {uploading ? <LoaderCircle size={14} className="spin" /> : <Upload size={14} />}
              {uploading ? '正在上传…' : '上传资料'}
            </Button>
            <button
              type="button"
              className="ro-icon-refresh"
              onClick={() => void loadAll()}
              disabled={loading}
              title="刷新资料库"
              aria-label="刷新资料库"
            >
              <RefreshCw size={13} className={loading ? 'spin' : ''} />
            </button>
          </div>
        </div>

        {tab === 'materials' && courses.length > 0 && (
          <div className="ro-course-pills" aria-label="按课程筛选资料">
            <button
              type="button"
              className={`ro-pill ${courseFilter === 'all' ? 'active' : ''}`}
              onClick={() => setCourseFilter('all')}
            >
              全部资料 <span>{materials.length}</span>
            </button>
            <button
              type="button"
              className={`ro-pill ${courseFilter === 'personal' ? 'active' : ''}`}
              onClick={() => setCourseFilter('personal')}
            >
              未归属课程{' '}
              <span>{materials.filter((m) => m.dojoId === null || m.dojoId === undefined).length}</span>
            </button>
            {courses.map((course) => {
              const cnt = materials.filter((m) => Number(m.dojoId) === Number(course.id)).length;
              if (!cnt) return null;
              return (
                <button
                  key={course.id}
                  type="button"
                  className={`ro-pill ${courseFilter === String(course.id) ? 'active' : ''}`}
                  onClick={() => setCourseFilter(String(course.id))}
                >
                  {course.name} <span>{cnt}</span>
                </button>
              );
            })}
          </div>
        )}

        <div className="ro-toolbar">
          <label className="search-field ro-search">
            <Search size={14} />
            <input
              aria-label="搜索资料名称、课程或摘要"
              placeholder="搜索文档名、素材标题或课程…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          <div className="ro-controls">
            {tab === 'materials' && (
              <div className="segmented" role="group" aria-label="按文件格式筛选">
                {(
                  [
                    ['all', '全部'],
                    ['pdf', 'PDF'],
                    ['doc', 'Office'],
                    ['text', '文本/代码'],
                    ['media', '图片'],
                  ] as const
                ).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    aria-pressed={formatFilter === val}
                    onClick={() => setFormatFilter(val)}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            )}
            <div className="segmented" role="group" aria-label="切换视图">
              <button
                type="button"
                aria-pressed={viewMode === 'grid'}
                onClick={() => setViewMode('grid')}
                title="卡片网格视图"
              >
                <LayoutGrid size={13} />
              </button>
              <button
                type="button"
                aria-pressed={viewMode === 'list'}
                onClick={() => setViewMode('list')}
                title="紧凑列表视图"
              >
                <List size={13} />
              </button>
            </div>
          </div>
        </div>
      </header>

      {error && (
        <div className="notice error" role="alert">
          <span>{error}</span>
          <Button onClick={() => void loadAll()}>重试</Button>
        </div>
      )}

      {loading ? (
        <div className="ro-loading">
          <RefreshCw size={22} className="spin" />
          <p>正在读取课程参考资料与素材库…</p>
        </div>
      ) : tab === 'materials' ? (
        !filteredMaterials.length ? (
          <Empty icon={<Upload size={24} />} title="还没有课程参考文档">
            <p>可将 PDF、Word、PPT、Markdown 或代码文件直接拖入此区域，或点击上传资料，上传后可直接在右侧分栏阅读并引用到 AI 共创。</p>
            <Button className="primary" onClick={() => fileInputRef.current?.click()}>
              <Upload size={14} />
              立即上传第一份资料
            </Button>
          </Empty>
        ) : (
          <div className={viewMode === 'list' ? 'ro-list' : 'ro-grid'}>
            {filteredMaterials.map((item) => {
              const mid = String(item.id);
              const active = state.panel === 'material' && state.selectedMaterial?.id === mid && state.panelOpen;
              const attached = attachedSet.has(mid);
              const title = item.title || item.filename || mid;
              const cName = item.dojoId ? courseNameById.get(Number(item.dojoId)) || `课程 ${item.dojoId}` : '个人资料库';
              return (
                <article
                  key={mid}
                  className={`ro-card lib-card ${viewMode === 'list' ? 'list-mode' : ''} ${active ? 'selected' : ''}`}
                >
                  <div className="ro-card-top">
                    <span className="ro-type-badge cat-courseware">
                      {formatGlyph(item.filename, item.mimeType)}
                      {extBadge(item.filename)}
                    </span>
                    {item.status && item.status !== 'READY' && item.status !== 'INDEXED' && (
                      <span className="ro-status-dot">{item.status}</span>
                    )}
                  </div>
                  <button
                    type="button"
                    className="ro-card-body-btn"
                    onClick={() => openMaterialPreview(item)}
                  >
                    <h3 className="ro-card-title" title={title}>{title}</h3>
                    <p className="ro-card-meta">
                      <span>{cName}</span>
                      {sizeLabel(item.size) && (
                        <>
                          <i>·</i>
                          <span>{sizeLabel(item.size)}</span>
                        </>
                      )}
                    </p>
                  </button>
                  <div className="ro-card-foot">
                    <time className="ro-time">
                      {item.created ? dateLabel(item.created).split(' ')[0] : ''}
                    </time>
                    <div className="ro-card-actions">
                      <button
                        type="button"
                        className={`ro-act ${active ? 'active-preview' : ''}`}
                        onClick={() => openMaterialPreview(item)}
                      >
                        <Eye size={13} />
                        {active ? '预览中' : '预览'}
                      </button>
                      <button
                        type="button"
                        className={`ro-act ${attached ? 'attached' : ''}`}
                        onClick={() => toggleAttachMaterial(item)}
                      >
                        {attached ? <Check size={13} /> : <Paperclip size={13} />}
                        {attached ? '已引用' : '引用'}
                      </button>
                      <button
                        type="button"
                        className="ro-act"
                        onClick={() =>
                          c.startCoCreateWithMaterial(
                            { id: mid, name: title, type: 'material' },
                            `请依据课程资料《${title}》，帮我设计互动教学演示或精讲课件。`,
                          )
                        }
                      >
                        <Sparkles size={13} />
                        共创
                      </button>
                      <a
                        className="ro-act icon-only"
                        href={`/pwncollege_api/v1/teaching/materials/${encodeURIComponent(mid)}/download`}
                        download={item.filename || title}
                        title="下载原文件"
                        aria-label={`下载 ${title}`}
                      >
                        <Download size={13} />
                      </a>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )
      ) : tab === 'library' ? (
        !filteredLibrary.length ? (
          <Empty icon={<FolderOpen size={24} />} title="暂无匹配的跨课程素材">
            <p>可切换搜索关键词，或在完整素材库中保存并共享可复用教学素材。</p>
          </Empty>
        ) : (
          <div className={viewMode === 'list' ? 'ro-list' : 'ro-grid'}>
            {filteredLibrary.map((item) => {
              const lid = String(item.id);
              const active = state.panel === 'material' && state.selectedMaterial?.id === lid && state.panelOpen;
              const title = item.title || lid;
              return (
                <article
                  key={lid}
                  className={`ro-card lib-card ${viewMode === 'list' ? 'list-mode' : ''} ${active ? 'selected' : ''}`}
                >
                  <div className="ro-card-top">
                    <span className="ro-type-badge cat-demos">
                      <BookOpen size={14} />
                      {item.contentType || '教学素材'}
                    </span>
                    <span className="ro-status-dot status-published">
                      V{item.latestVersion || item.version || 1}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="ro-card-body-btn"
                    onClick={() => openLibraryPreview(item)}
                  >
                    <h3 className="ro-card-title" title={title}>{title}</h3>
                    <p className="ro-card-meta">
                      <span>{item.description || '跨课程版本化教学素材'}</span>
                    </p>
                  </button>
                  <div className="ro-card-foot">
                    <time className="ro-time">
                      {item.updated ? dateLabel(item.updated).split(' ')[0] : ''}
                    </time>
                    <div className="ro-card-actions">
                      <button
                        type="button"
                        className={`ro-act ${active ? 'active-preview' : ''}`}
                        onClick={() => openLibraryPreview(item)}
                      >
                        <Eye size={13} />
                        {active ? '预览中' : '预览'}
                      </button>
                      <button
                        type="button"
                        className="ro-act"
                        onClick={() =>
                          c.startCoCreateWithPrompt(
                            `请基于跨课程素材库中的《${title}》，帮我改编并生成适用于本课程的教学演示或课件。`,
                          )
                        }
                      >
                        <Sparkles size={13} />
                        共创
                      </button>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )
      ) : (
        <div className={viewMode === 'list' ? 'ro-list' : 'ro-grid'}>
          {convFiles.map((file) => {
            const active = state.panel === 'files' && state.selectedFile?.id === file.id && state.panelOpen;
            return (
              <article
                key={file.id}
                className={`ro-card lib-card ${viewMode === 'list' ? 'list-mode' : ''} ${active ? 'selected' : ''}`}
              >
                <div className="ro-card-top">
                  <span className="ro-type-badge cat-courseware">
                    {formatGlyph(file.filename, file.format)}
                    {fileFormatLabel(file.format)}
                  </span>
                </div>
                <button
                  type="button"
                  className="ro-card-body-btn"
                  onClick={() => c.openFile(file)}
                >
                  <h3 className="ro-card-title" title={file.filename}>{file.filename}</h3>
                  <p className="ro-card-meta">
                    <span>{file.size > 0 ? fileSize(file.size) : '在线文档'}</span>
                  </p>
                </button>
                <div className="ro-card-foot">
                  <span className="ro-time">会话产物</span>
                  <div className="ro-card-actions">
                    <button
                      type="button"
                      className={`ro-act ${active ? 'active-preview' : ''}`}
                      onClick={() => c.openFile(file)}
                    >
                      <Eye size={13} />
                      {active ? '预览中' : '预览'}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
