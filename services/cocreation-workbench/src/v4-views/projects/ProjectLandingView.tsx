import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Archive,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Ellipsis,
  ExternalLink,
  Eye,
  FileCode2,
  FileText,
  Folder,
  FolderMinus,
  LoaderCircle,
  Lock,
  Paperclip,
  Pencil,
  Pin,
  RotateCcw,
  ShieldCheck,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { useFocusTrap } from '../shared/focus-trap';
import {
  api,
  formatRelativeTime,
  id,
  useNormalizedShellState,
} from '../shared/store-bridge';
import type { AnyRecord, AuthoringStandardLayer, CourseProjectItem } from '../shared/v4-types';

const PROJECT_COLORS = [
  '#10a37f',
  '#0969da',
  '#7c3aed',
  '#d97706',
  '#e11d48',
  '#0891b2',
  '#4f46e5',
  '#5d5d5d',
];

export interface ProjectLandingViewProps {
  composerSlot?: React.ReactNode;
  className?: string;
}

export function ProjectLandingView({ composerSlot, className = '' }: ProjectLandingViewProps) {
  const {
    actions,
    activeProject,
    threads,
    materials,
    activeModal,
  } = useNormalizedShellState();

  const [projectDetail, setProjectDetail] = useState<AnyRecord | null>(null);
  const [standardsLayers, setStandardsLayers] = useState<AuthoringStandardLayer[]>([]);
  const [standardsDigest, setStandardsDigest] = useState<string>('');
  const [expandedLayerIds, setExpandedLayerIds] = useState<Record<string, boolean>>({});
  const [customInstructions, setCustomInstructions] = useState('');
  const [savingInstructions, setSavingInstructions] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);

  const [localDrawer, setLocalDrawer] = useState<'instructions' | 'files' | null>(null);
  const [colorPickerOpen, setColorPickerOpen] = useState(false);
  const [headerMenuOpen, setHeaderMenuOpen] = useState(false);
  const [copiedInvite, setCopiedInvite] = useState(false);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [draggingFiles, setDraggingFiles] = useState(false);

  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState('');
  const [rowMenu, setRowMenu] = useState<{ thread: AnyRecord; top: number; left: number } | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const headerMenuRef = useRef<HTMLDivElement | null>(null);
  const colorPickerRef = useRef<HTMLDivElement | null>(null);
  const rowMenuRef = useRef<HTMLDivElement | null>(null);
  const renameInputRef = useRef<HTMLInputElement | null>(null);
  const renameCancelledRef = useRef(false);

  const drawerMode =
    activeModal === 'project-instructions'
      ? 'instructions'
      : activeModal === 'project-files'
        ? 'files'
        : localDrawer;

  const closeDrawer = useCallback(() => {
    setLocalDrawer(null);
    if (activeModal === 'project-instructions' || activeModal === 'project-files') {
      actions.closeModal?.();
    }
  }, [activeModal, actions]);

  const drawerTrapRef = useFocusTrap(drawerMode !== null, closeDrawer);

  useEffect(() => {
    if (!activeProject) return;
    setCustomInstructions(activeProject.customInstructions || '');
    const ac = new AbortController();

    const loadDetail = async () => {
      try {
        const res = await api<AnyRecord>(
          `/projects/${id(activeProject.referenceId || String(activeProject.dojoId))}`,
          { signal: ac.signal },
        );
        if (ac.signal.aborted) return;
        const proj = res?.project || res;
        setProjectDetail(proj);
        if (typeof proj?.customInstructions === 'string') {
          setCustomInstructions(proj.customInstructions);
        }
        const layers: AuthoringStandardLayer[] = Array.isArray(proj?.lockedStandards)
          ? proj.lockedStandards
          : Array.isArray(res?.lockedStandards)
            ? res.lockedStandards
            : activeProject.lockedStandards || [];
        if (layers.length > 0) {
          setStandardsLayers(layers);
        }
        if (proj?.standardsDigest || res?.standardsDigest || res?.provenance?.digest) {
          setStandardsDigest(String(proj?.standardsDigest || res?.standardsDigest || res?.provenance?.digest));
        }
      } catch {
        setStandardsLayers(activeProject.lockedStandards || []);
      }

      try {
        const stdRes = await api<AnyRecord>(
          `/authoring-standards?dojo=${id(activeProject.referenceId || String(activeProject.dojoId))}&type=coding`,
          { signal: ac.signal },
        );
        if (ac.signal.aborted) return;
        const resolvedLayers: AnyRecord[] = Array.isArray(stdRes?.layers)
          ? stdRes.layers
          : Array.isArray(stdRes?.standards)
            ? stdRes.standards
            : [];
        if (resolvedLayers.length > 0) {
          setStandardsLayers(
            resolvedLayers.map((layer: AnyRecord, idx: number) => ({
              id: String(layer.id || `layer_${idx}`),
              level: layer.level || 'global',
              version: String(layer.version || '1.0.0'),
              title: String(layer.title || layer.id || '出题规范'),
              sha256: layer.sha256 || layer.digest,
              lockedClauses: Array.isArray(layer.lockedClauses)
                ? layer.lockedClauses
                : Array.isArray(layer.locked)
                  ? layer.locked
                  : [],
              markdownBody: typeof layer.markdown === 'string' ? layer.markdown : layer.body,
            })),
          );
        }
        if (stdRes?.provenance?.digest || stdRes?.digest) {
          setStandardsDigest(String(stdRes.provenance?.digest || stdRes.digest));
        }
      } catch {
        setStandardsLayers((prev) => prev);
      }
    };

    void loadDetail();
    return () => ac.abort();
  }, [activeProject]);

  useEffect(() => {
    if (renamingId && renameInputRef.current) {
      renameInputRef.current.focus({ preventScroll: true });
      renameInputRef.current.select();
    }
  }, [renamingId]);

  useEffect(() => {
    if (!headerMenuOpen && !colorPickerOpen && !rowMenu) return;
    const closeOutside = (event: Event) => {
      const path = event.composedPath();
      if (headerMenuOpen && headerMenuRef.current && !path.includes(headerMenuRef.current)) {
        setHeaderMenuOpen(false);
      }
      if (colorPickerOpen && colorPickerRef.current && !path.includes(colorPickerRef.current)) {
        setColorPickerOpen(false);
      }
      if (rowMenu && rowMenuRef.current && !path.includes(rowMenuRef.current)) {
        setRowMenu(null);
      }
    };
    const closeEsc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setHeaderMenuOpen(false);
        setColorPickerOpen(false);
        setRowMenu(null);
      }
    };
    document.addEventListener('pointerdown', closeOutside, true);
    document.addEventListener('keydown', closeEsc, true);
    return () => {
      document.removeEventListener('pointerdown', closeOutside, true);
      document.removeEventListener('keydown', closeEsc, true);
    };
  }, [headerMenuOpen, colorPickerOpen, rowMenu]);

  const projectThreads = useMemo(() => {
    if (!activeProject) return [];
    const fromDetail: AnyRecord[] = Array.isArray(projectDetail?.threads) ? projectDetail.threads : [];
    const fromStore = threads.filter(
      (t) =>
        !t.archivedAt &&
        t.status !== 'ARCHIVED' &&
        t.status !== 'SUPERSEDED' &&
        (Number(t.dojoId) === activeProject.dojoId || t.projectId === activeProject.id),
    );
    const merged = new Map<string, AnyRecord>();
    for (const item of [...fromDetail, ...fromStore]) {
      merged.set(String(item.id), item);
    }
    return [...merged.values()].sort((a, b) => {
      const ta = Date.parse(String(b.updated || b.created || '')) || 0;
      const tb = Date.parse(String(a.updated || a.created || '')) || 0;
      return ta - tb;
    });
  }, [activeProject, projectDetail?.threads, threads]);

  const projectFiles = useMemo(() => {
    if (!activeProject) return [];
    const fromDetail: AnyRecord[] = Array.isArray(projectDetail?.materials) ? projectDetail.materials : [];
    const fromStore = materials.filter((m) => Number(m.dojoId) === activeProject.dojoId);
    const merged = new Map<string, AnyRecord>();
    for (const m of [...fromDetail, ...fromStore]) {
      merged.set(String(m.id), m);
    }
    return [...merged.values()];
  }, [activeProject, projectDetail?.materials, materials]);

  if (!activeProject) return null;

  const effectiveColor = projectDetail?.iconColor || activeProject.iconColor || '#10a37f';
  const effectiveLayers = standardsLayers.length > 0 ? standardsLayers : activeProject.lockedStandards;
  const effectiveDigest = standardsDigest || activeProject.standardsDigest || '';

  const handleSaveInstructions = async () => {
    if (savingInstructions) return;
    setSavingInstructions(true);
    try {
      if (typeof actions.updateProjectInstructions === 'function') {
        await actions.updateProjectInstructions(activeProject.referenceId || activeProject.id, customInstructions);
      } else {
        await api(`/projects/${id(activeProject.referenceId || String(activeProject.dojoId))}`, {
          method: 'PATCH',
          body: { customInstructions },
        });
      }
      setSavedNotice(true);
      setTimeout(() => setSavedNotice(false), 1800);
    } finally {
      setSavingInstructions(false);
    }
  };

  const handleChangeColor = async (hex: string) => {
    setColorPickerOpen(false);
    setProjectDetail((prev) => ({ ...(prev || {}), iconColor: hex }));
    if (typeof actions.updateProject === 'function') {
      await actions.updateProject(activeProject.referenceId || activeProject.id, { iconColor: hex });
    } else {
      await api(`/projects/${id(activeProject.referenceId || String(activeProject.dojoId))}`, {
        method: 'PATCH',
        body: { iconColor: hex },
      }).catch(() => {});
    }
  };

  const handleUploadProjectFiles = async (fileList: File[]) => {
    if (!fileList.length || uploadingFiles) return;
    setUploadingFiles(true);
    try {
      for (const file of fileList) {
        if (typeof actions.uploadProjectMaterial === 'function') {
          await actions.uploadProjectMaterial(activeProject.dojoId, file);
        } else {
          const form = new FormData();
          form.append('file', file);
          form.append('title', file.name.replace(/\.[^.]+$/, '') || file.name);
          form.append('dojoId', String(activeProject.dojoId));
          form.append('stageOnly', '1');
          const uploaded = await api<AnyRecord>('/materials', { method: 'POST', body: form });
          const createdMat = uploaded?.material || uploaded;
          if (createdMat?.id) {
            setProjectDetail((prev) => ({
              ...(prev || {}),
              materials: [createdMat, ...((prev?.materials as AnyRecord[]) || [])],
            }));
          }
        }
      }
    } finally {
      setUploadingFiles(false);
    }
  };

  const handleRetryMaterialIndex = async (materialId: string) => {
    await api(`/materials/${id(materialId)}/retry`, { method: 'POST', body: {} }).catch(() => {});
  };

  const handleRemoveMaterial = async (materialId: string) => {
    await api(`/materials/${id(materialId)}`, { method: 'DELETE' }).catch(() => {});
    setProjectDetail((prev) => ({
      ...(prev || {}),
      materials: ((prev?.materials as AnyRecord[]) || []).filter((m) => String(m.id) !== materialId),
    }));
  };

  const handleCopyInviteCode = () => {
    const code =
      projectDetail?.inviteCode ||
      activeProject.inviteCode ||
      `${window.location.origin}/${activeProject.referenceId}`;
    void navigator.clipboard?.writeText(String(code)).then(() => {
      setCopiedInvite(true);
      setTimeout(() => setCopiedInvite(false), 1800);
    });
    setHeaderMenuOpen(false);
  };

  const commitThreadRename = async (thread: AnyRecord) => {
    if (renameCancelledRef.current) {
      renameCancelledRef.current = false;
      return;
    }
    const tid = String(thread.id);
    const trimmed = renameText.trim();
    setRenamingId(null);
    if (!trimmed || trimmed === String(thread.title || '').trim()) return;
    if (typeof actions.renameThread === 'function') {
      await actions.renameThread(tid, trimmed);
    } else {
      await api(`/threads/${id(tid)}`, { method: 'PATCH', body: { title: trimmed } }).catch(() => {});
    }
  };

  return (
    <div
      className={`v4-project-landing ${className}`.trim()}
      data-testid="project-landing-view"
      data-project-ref={activeProject.referenceId}
    >
      <div className="v4-project-col">
        <div className="v4-project-head">
          <div className="v4-project-title-group">
            <div ref={colorPickerRef} style={{ position: 'relative' }}>
              <button
                type="button"
                className="v4-project-folder-btn"
                aria-label="更换课程项目色标"
                title="更换课程色标"
                onClick={() => setColorPickerOpen((v) => !v)}
              >
                <Folder size={22} style={{ color: effectiveColor }} />
              </button>
              {colorPickerOpen && (
                <div
                  className="v4-popover-menu"
                  style={{
                    position: 'absolute',
                    top: 46,
                    left: 0,
                    display: 'grid',
                    gridTemplateColumns: 'repeat(4, 24px)',
                    gap: 8,
                    padding: 10,
                    minWidth: 'auto',
                  }}
                >
                  {PROJECT_COLORS.map((hex) => (
                    <button
                      key={hex}
                      type="button"
                      aria-label={`选择颜色 ${hex}`}
                      onClick={() => void handleChangeColor(hex)}
                      style={{
                        width: 24,
                        height: 24,
                        borderRadius: 9999,
                        border: effectiveColor === hex ? '2px solid var(--cgpt-text-primary)' : 'none',
                        background: hex,
                        cursor: 'pointer',
                      }}
                    />
                  ))}
                </div>
              )}
            </div>
            <h1 className="v4-project-h1">{activeProject.name}</h1>
          </div>

          <div ref={headerMenuRef} style={{ position: 'relative' }}>
            <button
              type="button"
              className="v4-icon-btn"
              data-testid="project-header-more"
              aria-label="课程项目更多操作"
              aria-haspopup="menu"
              aria-expanded={headerMenuOpen}
              onClick={() => setHeaderMenuOpen((v) => !v)}
            >
              <Ellipsis size={18} />
            </button>
            {headerMenuOpen && (
              <div
                className="v4-popover-menu"
                role="menu"
                style={{ position: 'absolute', top: 38, right: 0, width: 236 }}
              >
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={`/teacher/courses?dojo=${encodeURIComponent(activeProject.referenceId)}`}
                >
                  <ExternalLink size={14} />
                  <span>课程中心管理章节与学情</span>
                </a>
                <a
                  className="v4-menu-item"
                  role="menuitem"
                  href={`/${encodeURIComponent(activeProject.referenceId)}`}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  <Eye size={14} />
                  <span>查看学生端课程主页</span>
                </a>
                <button
                  type="button"
                  className="v4-menu-item"
                  role="menuitem"
                  onClick={handleCopyInviteCode}
                >
                  {copiedInvite ? <Check size={14} /> : <Copy size={14} />}
                  <span>{copiedInvite ? '已复制课程链接/选课码' : '复制选课邀请码'}</span>
                </button>
              </div>
            )}
          </div>
        </div>

        {composerSlot && <div data-testid="project-composer-slot">{composerSlot}</div>}

        <div className="v4-project-cards-grid">
          <button
            type="button"
            className="v4-project-drawer-card v4-card-btn"
            data-testid="project-instructions-card"
            onClick={() => setLocalDrawer('instructions')}
          >
            <div style={{ minWidth: 0, flex: 1 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 14 }}>
                <ShieldCheck size={16} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
                <span>课程规范与教学指令</span>
              </div>
              <div
                style={{
                  marginTop: 4,
                  fontSize: 12.5,
                  color: 'var(--cgpt-text-secondary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                已锁定 {Math.max(1, effectiveLayers.length)} 层出题规范
                {customInstructions.trim() ? ' · 含自定义教学偏好' : ''}
              </div>
            </div>
            <ChevronRight size={16} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
          </button>

          <button
            type="button"
            className="v4-project-drawer-card v4-card-btn"
            data-testid="project-files-card"
            onClick={() => setLocalDrawer('files')}
          >
            <div style={{ minWidth: 0, flex: 1 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 14 }}>
                <BookOpen size={16} style={{ color: 'var(--cgpt-tool-pill-fg)', flexShrink: 0 }} />
                <span>课程知识库文件</span>
              </div>
              <div
                style={{
                  marginTop: 4,
                  fontSize: 12.5,
                  color: 'var(--cgpt-text-secondary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {projectFiles.length > 0
                  ? `${projectFiles.length} 份参考教材与源码`
                  : '上传教材、讲义或旧代码包作为本课知识库'}
              </div>
            </div>
            <ChevronRight size={16} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
          </button>
        </div>

        <section className="v4-project-stream" aria-label="项目内对话">
          <h2 className="v4-project-stream-title">项目内对话（{projectThreads.length}）</h2>
          {projectThreads.length === 0 ? (
            <div
              style={{
                padding: '28px 16px',
                borderRadius: 14,
                border: '1px dashed var(--cgpt-border-default)',
                textAlign: 'center',
                fontSize: 13.5,
                color: 'var(--cgpt-text-tertiary)',
              }}
            >
              在上方输入框直接开始共创，新建的对话会自动归入「{activeProject.name}」并继承锁定出题规范。
            </div>
          ) : (
            <div>
              {projectThreads.map((thread) => {
                const tid = String(thread.id);
                const isRenaming = renamingId === tid;
                const boundArtifactId = thread.activeArtifactId || thread.latestArtifact?.id;
                const boundArtifactTitle = thread.latestArtifact?.title || '画布产物';
                const boundArtifactRev = thread.activeArtifactRevision || thread.latestArtifact?.revision || 1;

                return (
                  <div
                    key={tid}
                    role="button"
                    tabIndex={0}
                    data-testid="project-thread-row"
                    className="v4-project-thread-row"
                    onClick={() => {
                      if (!isRenaming) void actions.selectThread?.(tid);
                    }}
                    onKeyDown={(e) => {
                      if (!isRenaming && (e.key === 'Enter' || e.key === ' ')) {
                        e.preventDefault();
                        void actions.selectThread?.(tid);
                      }
                    }}
                  >
                    <div style={{ flex: 1, minWidth: 0 }}>
                      {isRenaming ? (
                        <input
                          ref={renameInputRef}
                          type="text"
                          className="v4-inline-rename-input"
                          value={renameText}
                          onClick={(e) => e.stopPropagation()}
                          onChange={(e) => setRenameText(e.target.value)}
                          onBlur={() => void commitThreadRename(thread)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                              e.preventDefault();
                              e.stopPropagation();
                              void commitThreadRename(thread);
                            } else if (e.key === 'Escape') {
                              e.preventDefault();
                              e.stopPropagation();
                              renameCancelledRef.current = true;
                              setRenamingId(null);
                            }
                          }}
                        />
                      ) : (
                        <>
                          <div
                            style={{
                              fontSize: 14.5,
                              fontWeight: 500,
                              color: 'var(--cgpt-text-primary)',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              whiteSpace: 'nowrap',
                            }}
                          >
                            {thread.title || '新对话'}
                          </div>
                          {thread.latestMessage && (
                            <div
                              style={{
                                marginTop: 2,
                                fontSize: 12.5,
                                color: 'var(--cgpt-text-secondary)',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                              }}
                            >
                              {thread.latestMessage}
                            </div>
                          )}
                        </>
                      )}
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                      {boundArtifactId && (
                        <button
                          type="button"
                          className="v4-pill-btn"
                          style={{ height: 26, padding: '0 9px', fontSize: 12 }}
                          onClick={(e) => {
                            e.stopPropagation();
                            void actions.selectThread?.(tid);
                            void actions.openCanvas?.({
                              kind: 'artifact',
                              artifactId: String(boundArtifactId),
                              revisionNumber: Number(boundArtifactRev),
                            });
                          }}
                        >
                          <FileText size={12} />
                          <span>
                            {boundArtifactTitle} · v{boundArtifactRev}
                          </span>
                        </button>
                      )}
                      <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                        {formatRelativeTime(thread.updated || thread.created)}
                      </span>
                      <button
                        type="button"
                        className="v4-icon-btn"
                        aria-label="项目对话操作"
                        onClick={(e) => {
                          e.stopPropagation();
                          const rect = e.currentTarget.getBoundingClientRect();
                          setRowMenu({
                            thread,
                            top: Math.min(window.innerHeight - 190, rect.bottom + 4),
                            left: Math.min(window.innerWidth - 200, rect.right - 180),
                          });
                        }}
                      >
                        <Ellipsis size={15} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>

      {rowMenu && (
        <div
          ref={rowMenuRef}
          className="v4-popover-menu"
          role="menu"
          style={{ top: rowMenu.top, left: rowMenu.left, width: 188 }}
        >
          <button
            type="button"
            className="v4-menu-item"
            onClick={() => {
              renameCancelledRef.current = false;
              setRenamingId(String(rowMenu.thread.id));
              setRenameText(String(rowMenu.thread.title || ''));
              setRowMenu(null);
            }}
          >
            <Pencil size={14} />
            <span>重命名</span>
          </button>
          <button
            type="button"
            className="v4-menu-item"
            onClick={() => {
              const t = rowMenu.thread;
              setRowMenu(null);
              void actions.togglePinThread?.(String(t.id), !t.pinned);
            }}
          >
            <Pin size={14} />
            <span>{rowMenu.thread.pinned ? '取消置顶' : '置顶'}</span>
          </button>
          <button
            type="button"
            className="v4-menu-item"
            onClick={() => {
              const tid = String(rowMenu.thread.id);
              setRowMenu(null);
              void actions.moveThreadToProject?.(tid, null, null);
            }}
          >
            <FolderMinus size={14} />
            <span>移出项目</span>
          </button>
          <button
            type="button"
            className="v4-menu-item"
            onClick={() => {
              const t = rowMenu.thread;
              setRowMenu(null);
              void actions.archiveThread?.(String(t.id), t.title);
            }}
          >
            <Archive size={14} />
            <span>归档</span>
          </button>
          <div className="v4-menu-divider" />
          <button
            type="button"
            className="v4-menu-item is-danger"
            onClick={() => {
              const t = rowMenu.thread;
              setRowMenu(null);
              actions.requestDeleteThread?.(String(t.id), t.title || '对话');
            }}
          >
            <Trash2 size={14} />
            <span>删除</span>
          </button>
        </div>
      )}

      {drawerMode === 'instructions' && (
        <div
          className="v4-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="课程规范与教学指令"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeDrawer();
          }}
        >
          <div
            ref={drawerTrapRef}
            className="v4-modal-card"
            data-testid="project-instructions-drawer"
            style={{ maxWidth: 600 }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '16px 20px',
                borderBottom: '1px solid var(--cgpt-border-subtle)',
              }}
            >
              <div>
                <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>课程规范与教学指令</h2>
                <div style={{ marginTop: 2, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                  {activeProject.name} · 自动注入本课程全部新对话
                </div>
              </div>
              <button type="button" className="v4-icon-btn" aria-label="关闭" onClick={closeDrawer}>
                <X size={18} />
              </button>
            </div>

            <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px', display: 'flex', flexDirection: 'column', gap: 18 }}>
              <section
                aria-label="平台锁定出题规范"
                style={{
                  padding: 14,
                  borderRadius: 12,
                  background: 'var(--cgpt-bg-sidebar)',
                  border: '1px solid var(--cgpt-border-subtle)',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <div
                    style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13.5, fontWeight: 600 }}
                    title={effectiveDigest ? `规范指纹 SHA-256: ${effectiveDigest}` : undefined}
                  >
                    <Lock size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
                    <span>平台锁定出题规范（只读）</span>
                  </div>
                </div>
                <p style={{ margin: '6px 0 10px', fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                  五层分层规范（global → type → course → course-type → assignment）受平台发布门禁保护，不可被自定义指令削弱。
                </p>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {effectiveLayers.length > 0 ? (
                    effectiveLayers.map((layer) => {
                      const open = Boolean(expandedLayerIds[layer.id]);
                      return (
                        <div
                          key={layer.id}
                          style={{
                            borderRadius: 10,
                            background: 'var(--cgpt-bg-elevated)',
                            border: '1px solid var(--cgpt-border-subtle)',
                            overflow: 'hidden',
                          }}
                        >
                          <button
                            type="button"
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              width: '100%',
                              padding: '8px 12px',
                              border: 'none',
                              background: 'transparent',
                              color: 'var(--cgpt-text-primary)',
                              fontSize: 13,
                              cursor: 'pointer',
                              textAlign: 'left',
                            }}
                            onClick={() =>
                              setExpandedLayerIds((prev) => ({ ...prev, [layer.id]: !prev[layer.id] }))
                            }
                          >
                            <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 500 }}>
                              <Lock size={12} style={{ color: 'var(--cgpt-text-tertiary)' }} />
                              <span>{layer.title}</span>
                              <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>
                                v{layer.version}
                              </span>
                            </span>
                            {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                          </button>
                          {open && (
                            <div
                              style={{
                                padding: '0 12px 10px',
                                fontSize: 12.5,
                                color: 'var(--cgpt-text-secondary)',
                                borderTop: '1px solid var(--cgpt-border-subtle)',
                              }}
                            >
                              {layer.lockedClauses.length > 0 && (
                                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
                                  {layer.lockedClauses.map((clause) => (
                                    <span
                                      key={clause}
                                      style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: 4,
                                        padding: '2px 8px',
                                        borderRadius: 9999,
                                        background: 'var(--cgpt-bg-composer)',
                                        fontSize: 11.5,
                                      }}
                                    >
                                      <Lock size={11} />
                                      <span>{clause}</span>
                                    </span>
                                  ))}
                                </div>
                              )}
                              {layer.markdownBody && (
                                <pre
                                  style={{
                                    marginTop: 8,
                                    whiteSpace: 'pre-wrap',
                                    fontFamily: 'var(--cgpt-font-sans)',
                                    fontSize: 12,
                                  }}
                                >
                                  {layer.markdownBody}
                                </pre>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })
                  ) : (
                    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                      <Lock size={12} />
                      <span>global.core · 保留学生工作区 · 师生答案分离 · 统一验证契约</span>
                    </div>
                  )}
                </div>
              </section>

              <section aria-label="教师自定义课程指令">
                <label
                  htmlFor="v4-project-custom-instructions"
                  style={{ display: 'block', marginBottom: 6, fontSize: 13.5, fontWeight: 600 }}
                >
                  教师自定义课程指令（Custom Instructions）
                </label>
                <textarea
                  id="v4-project-custom-instructions"
                  data-autofocus="true"
                  data-testid="project-custom-instructions-input"
                  rows={6}
                  placeholder="例如：本班为大二本科生，熟悉 C 指针但尚未系统学习汇编；讲义多配栈帧内存图解，靶机默认开启三级苏格拉底引导提示…"
                  value={customInstructions}
                  onChange={(e) => setCustomInstructions(e.target.value)}
                  onKeyDown={(e) => {
                    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
                      e.preventDefault();
                      void handleSaveInstructions();
                    }
                  }}
                  style={{
                    width: '100%',
                    padding: 12,
                    borderRadius: 12,
                    border: '1px solid var(--cgpt-border-default)',
                    background: 'var(--cgpt-bg-primary)',
                    color: 'var(--cgpt-text-primary)',
                    font: '14px/1.6 var(--cgpt-font-sans)',
                    resize: 'vertical',
                    boxSizing: 'border-box',
                  }}
                />
              </section>
            </div>

            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '12px 20px',
                borderTop: '1px solid var(--cgpt-border-subtle)',
              }}
            >
              <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                {savedNotice ? '✓ 已保存并同步到本课程' : '⌘S / Ctrl+S 快速保存'}
              </span>
              <div style={{ display: 'flex', gap: 8 }}>
                <button type="button" className="v4-pill-btn" onClick={closeDrawer}>
                  取消
                </button>
                <button
                  type="button"
                  className="v4-pill-btn is-primary"
                  data-testid="save-project-instructions-btn"
                  disabled={savingInstructions}
                  onClick={() => void handleSaveInstructions()}
                >
                  {savingInstructions ? '保存中…' : '保存指令'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {drawerMode === 'files' && (
        <div
          className="v4-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="课程知识库文件"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeDrawer();
          }}
        >
          <div
            ref={drawerTrapRef}
            className="v4-modal-card"
            data-testid="project-files-drawer"
            style={{ maxWidth: 640 }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '16px 20px',
                borderBottom: '1px solid var(--cgpt-border-subtle)',
              }}
            >
              <div>
                <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>课程知识库文件</h2>
                <div style={{ marginTop: 2, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                  {activeProject.name} · 支持 PDF / PPT / Word / MD / 图片 / C·Python 源码 / ZIP
                </div>
              </div>
              <button type="button" className="v4-icon-btn" aria-label="关闭" onClick={closeDrawer}>
                <X size={18} />
              </button>
            </div>

            <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px', display: 'flex', flexDirection: 'column', gap: 14 }}>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                hidden
                onChange={(e) => {
                  const files = e.target.files ? [...e.target.files] : [];
                  e.target.value = '';
                  if (files.length) void handleUploadProjectFiles(files);
                }}
              />
              <div
                role="button"
                tabIndex={0}
                onClick={() => fileInputRef.current?.click()}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    fileInputRef.current?.click();
                  }
                }}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDraggingFiles(true);
                }}
                onDragLeave={() => setDraggingFiles(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDraggingFiles(false);
                  if (e.dataTransfer.files.length) {
                    void handleUploadProjectFiles([...e.dataTransfer.files]);
                  }
                }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 10,
                  padding: '20px 16px',
                  borderRadius: 12,
                  border: `1.5px dashed ${draggingFiles ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-border-default)'}`,
                  background: draggingFiles ? 'rgba(16, 163, 127, 0.08)' : 'var(--cgpt-bg-sidebar)',
                  cursor: 'pointer',
                  fontSize: 13.5,
                  color: 'var(--cgpt-text-secondary)',
                }}
              >
                {uploadingFiles ? <LoaderCircle size={18} className="v4-spin" /> : <Upload size={18} />}
                <span>{uploadingFiles ? '正在上传并加入后台索引队列…' : '拖拽教材、讲义或代码文件到此处，或点击上传'}</span>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {projectFiles.map((mat) => {
                  const mid = String(mat.id);
                  const title = String(mat.title || mat.filename || mid);
                  const statusStr = String(mat.status || mat.indexStatus || 'READY').toUpperCase();
                  const isIndexing = ['UPLOADED', 'PENDING', 'INDEXING', 'QUEUED', 'RUNNING'].includes(statusStr);
                  const isFailed = statusStr === 'FAILED';
                  const isCode = /\.(c|h|cpp|py|rs|go|js|ts|sh|sql|yaml|json)$/i.test(String(mat.filename || ''));

                  return (
                    <div
                      key={mid}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 10,
                        padding: '10px 12px',
                        borderRadius: 12,
                        border: '1px solid var(--cgpt-border-subtle)',
                        background: 'var(--cgpt-bg-primary)',
                      }}
                    >
                      {isCode ? (
                        <FileCode2 size={18} style={{ color: 'var(--cgpt-tool-pill-fg)', flexShrink: 0 }} />
                      ) : (
                        <FileText size={18} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                      )}
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div
                          style={{
                            fontSize: 13.5,
                            fontWeight: 500,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {title}
                        </div>
                        <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)', marginTop: 2 }}>
                          {isIndexing
                            ? '后台 OCR / 分块提取中（可立即发问）'
                            : isFailed
                              ? '索引解析失败'
                              : `已就绪${mat.charCount ? ` · ${Number(mat.charCount).toLocaleString()} 字` : ''}`}
                        </div>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                        {isFailed && (
                          <button
                            type="button"
                            className="v4-icon-btn"
                            title="重试索引"
                            aria-label="重试索引"
                            onClick={() => void handleRetryMaterialIndex(mid)}
                          >
                            <RotateCcw size={14} />
                          </button>
                        )}
                        <button
                          type="button"
                          className="v4-icon-btn"
                          title="引用到当前对话 @"
                          aria-label={`引用 ${title}`}
                          onClick={() => {
                            actions.addContextPill?.({
                              kind: 'material',
                              id: mid,
                              label: title,
                              dojoId: activeProject.dojoId,
                              raw: mat,
                            });
                            closeDrawer();
                          }}
                        >
                          <Paperclip size={14} />
                        </button>
                        <button
                          type="button"
                          className="v4-icon-btn"
                          title="在右侧画布阅读原文"
                          aria-label={`预览 ${title}`}
                          onClick={() => {
                            closeDrawer();
                            actions.openCanvas?.({
                              kind: 'material',
                              material: {
                                kind: 'material',
                                id: mid,
                                title,
                                filename: mat.filename,
                                mimeType: mat.mimeType,
                                size: mat.size,
                                dojoId: activeProject.dojoId,
                                courseName: activeProject.name,
                                raw: mat,
                              },
                            });
                          }}
                        >
                          <Eye size={14} />
                        </button>
                        <button
                          type="button"
                          className="v4-icon-btn"
                          title="移除文件"
                          aria-label={`移除 ${title}`}
                          onClick={() => void handleRemoveMaterial(mid)}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </div>
                  );
                })}
                {projectFiles.length === 0 && (
                  <div style={{ padding: '20px 0', textAlign: 'center', fontSize: 13, color: 'var(--cgpt-text-tertiary)' }}>
                    暂无课程参考文件
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
