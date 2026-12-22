import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  Check,
  ChevronDown,
  Download,
  Ellipsis,
  ExternalLink,
  Eye,
  FileText,
  Folder,
  FolderInput,
  PanelLeftOpen,
  ShieldCheck,
  Sparkles,
  SquarePen,
  Trash2,
} from 'lucide-react';
import {
  PREVIEW_ENDPOINT,
  readStoredCoCreateOrigin,
  saveRestoreScroll,
} from '../../../../../packages/xuanjia-ui-kernel/index.ts';
import { api, id, useNormalizedShellState } from '../shared/store-bridge';
import type { CourseProjectItem } from '../shared/v4-types';

export interface StickyHeaderProps {
  className?: string;
}

type EngineTier = 'general-cocreate' | 'strict-lab-engineering';

export function StickyHeader({ className = '' }: StickyHeaderProps) {
  const {
    rawState,
    actions,
    projects,
    activeProject,
    activeThread,
    activeThreadId,
    visiblePath,
    sidebarOpen,
    canvasOpen,
    canvasState,
    activeArtifactId,
    scrollTop,
  } = useNormalizedShellState();

  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const [moveSubmenuOpen, setMoveSubmenuOpen] = useState(false);
  const [engineTier, setEngineTier] = useState<EngineTier>('general-cocreate');
  const [exitingPreview, setExitingPreview] = useState(false);
  const [previewActive, setPreviewActive] = useState<boolean>(() => {
    if (typeof document === 'undefined') return false;
    return (
      document.documentElement.dataset.xjPreview === 'student' ||
      Boolean((window as any).init?.product?.previewActive) ||
      Boolean((window as any).init?.product?.previewScopeMismatch)
    );
  });

  const modelRef = useRef<HTMLDivElement | null>(null);
  const moreRef = useRef<HTMLDivElement | null>(null);

  const isCompactViewport =
    rawState?.viewportTier === 'tablet' || rawState?.viewportTier === 'mobile';
  const showCollapsedControls = !sidebarOpen || isCompactViewport;

  const returnOrigin = useMemo(() => {
    if (rawState?.returnOrigin?.href) {
      return rawState.returnOrigin as { href: string; label: string; scrollTop?: number };
    }
    const stored = readStoredCoCreateOrigin();
    if (stored?.href) {
      return { href: stored.href, label: stored.title || '原课程章节', scrollTop: stored.scrollTop };
    }
    return null;
  }, [rawState?.returnOrigin]);

  useEffect(() => {
    if (rawState?.previewActive !== undefined || rawState?.previewScopeMismatch !== undefined) {
      setPreviewActive(Boolean(rawState.previewActive || rawState.previewScopeMismatch));
    }
  }, [rawState?.previewActive, rawState?.previewScopeMismatch]);

  const reopenableCanvasTarget = useMemo(() => {
    if (canvasOpen) return null;
    if (activeArtifactId || canvasState?.lastBoundArtifactId) {
      return {
        kind: 'artifact' as const,
        artifactId: String(activeArtifactId || canvasState.lastBoundArtifactId),
      };
    }
    if (activeThread?.activeArtifactId) {
      return {
        kind: 'artifact' as const,
        artifactId: String(activeThread.activeArtifactId),
      };
    }
    for (let i = visiblePath.length - 1; i >= 0; i--) {
      const node = visiblePath[i].node;
      if (node.artifactBindings.length > 0) {
        const last = node.artifactBindings[node.artifactBindings.length - 1];
        return {
          kind: 'artifact' as const,
          artifactId: last.artifactId,
          revisionNumber: last.revisionNumber,
        };
      }
      if (node.deliverableFiles && node.deliverableFiles.length > 0) {
        return {
          kind: 'file' as const,
          file: node.deliverableFiles[node.deliverableFiles.length - 1],
        };
      }
    }
    return null;
  }, [canvasOpen, activeArtifactId, canvasState?.lastBoundArtifactId, activeThread?.activeArtifactId, visiblePath]);

  useEffect(() => {
    if (!modelMenuOpen && !moreMenuOpen) return;
    const closeOutside = (event: Event) => {
      const path = event.composedPath();
      if (modelMenuOpen && modelRef.current && !path.includes(modelRef.current)) {
        setModelMenuOpen(false);
      }
      if (moreMenuOpen && moreRef.current && !path.includes(moreRef.current)) {
        setMoreMenuOpen(false);
        setMoveSubmenuOpen(false);
      }
    };
    const closeEsc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setModelMenuOpen(false);
        setMoreMenuOpen(false);
        setMoveSubmenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', closeOutside, true);
    document.addEventListener('keydown', closeEsc, true);
    return () => {
      document.removeEventListener('pointerdown', closeOutside, true);
      document.removeEventListener('keydown', closeEsc, true);
    };
  }, [modelMenuOpen, moreMenuOpen]);

  const handleExpandSidebar = () => {
    if (typeof actions.setSidebarOpen === 'function') {
      actions.setSidebarOpen(true);
    } else if (typeof actions.toggleSidebar === 'function') {
      actions.toggleSidebar();
    }
  };

  const handleNewChat = () => {
    if (typeof actions.startNewChat === 'function') {
      actions.startNewChat();
    } else if (typeof actions.newThread === 'function') {
      actions.newThread();
    }
  };

  const handleReopenCanvas = () => {
    if (!reopenableCanvasTarget) return;
    if (reopenableCanvasTarget.kind === 'artifact' && reopenableCanvasTarget.artifactId) {
      if (typeof actions.openCanvas === 'function') {
        void actions.openCanvas({
          kind: 'artifact',
          artifactId: reopenableCanvasTarget.artifactId,
          revisionNumber: reopenableCanvasTarget.revisionNumber,
        });
      } else if (typeof actions.openArtifact === 'function') {
        void actions.openArtifact(reopenableCanvasTarget.artifactId);
      }
    } else if (reopenableCanvasTarget.kind === 'file' && reopenableCanvasTarget.file) {
      if (typeof actions.openCanvas === 'function') {
        void actions.openCanvas({ kind: 'file', file: reopenableCanvasTarget.file });
      } else if (typeof actions.openFile === 'function') {
        actions.openFile(reopenableCanvasTarget.file);
      }
    }
  };

  const handleExportMarkdown = () => {
    setMoreMenuOpen(false);
    if (!visiblePath.length) return;
    const title = activeThread?.title || '玄甲共创对话';
    const lines = [`# ${title}\n`];
    for (const item of visiblePath) {
      const roleTitle = item.node.role === 'user' ? '教师' : '玄甲 AI';
      lines.push(`## ${roleTitle}\n\n${item.node.content}\n`);
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${title.replace(/[\\/:*?"<>|]+/g, '_')}.md`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleMoveThread = async (project: CourseProjectItem | null) => {
    setMoreMenuOpen(false);
    setMoveSubmenuOpen(false);
    if (!activeThreadId) return;
    const dojoId = project ? project.dojoId : null;
    const projectId = project ? project.id : null;
    if (typeof actions.moveThreadToProject === 'function') {
      await actions.moveThreadToProject(activeThreadId, dojoId, projectId);
    } else {
      await api(`/threads/${id(activeThreadId)}`, {
        method: 'PATCH',
        body: { dojoId, projectId },
      }).catch(() => {});
    }
  };

  const threadProject = useMemo(() => {
    if (activeProject) return activeProject;
    if (activeThread?.dojoId != null) {
      return projects.find((p) => p.dojoId === Number(activeThread.dojoId)) || null;
    }
    return null;
  }, [activeProject, activeThread?.dojoId, projects]);

  const studentPreviewHref = useMemo(() => {
    if (!threadProject?.referenceId) return null;
    const params = new URLSearchParams();
    params.set('preview', 'student');
    if (activeThreadId) params.set('from_thread', String(activeThreadId));
    return `/${encodeURIComponent(threadProject.referenceId)}?${params.toString()}`;
  }, [threadProject?.referenceId, activeThreadId]);

  const handleOpenStudentPreview = () => {
    if (!studentPreviewHref) return;
    try {
      sessionStorage.setItem(
        'xj:mirror-origin',
        JSON.stringify({
          threadId: activeThreadId || null,
          artifactId: activeArtifactId || null,
          originTitle: threadProject ? `${threadProject.name} · AI 共创` : 'AI 共创工作台',
          scrollTop,
          returnHref: window.location.pathname + window.location.search + window.location.hash,
        }),
      );
      sessionStorage.setItem('xj:nav-intent', 'forward');
    } catch {
      void 0;
    }
    window.location.assign(studentPreviewHref);
  };

  const handleExitPreviewIsolation = async () => {
    if (exitingPreview) return;
    setExitingPreview(true);
    try {
      if (typeof actions.exitPreview === 'function') {
        await actions.exitPreview();
      } else {
        const headers: Record<string, string> = {
          Accept: 'application/json',
          'Content-Type': 'application/json',
        };
        const nonce = (window as any).init?.csrfNonce;
        if (nonce) headers['CSRF-Token'] = nonce;
        await fetch(PREVIEW_ENDPOINT, {
          method: 'POST',
          credentials: 'same-origin',
          headers,
          body: JSON.stringify({ active: false }),
        });
      }
      document.documentElement.removeAttribute('data-xj-preview');
      setPreviewActive(false);
    } finally {
      setExitingPreview(false);
    }
  };

  const handleReturnToOrigin = () => {
    if (!returnOrigin?.href) return;
    if (typeof returnOrigin.scrollTop === 'number') {
      saveRestoreScroll(returnOrigin.href, returnOrigin.scrollTop);
    }
    try {
      sessionStorage.setItem('xj:nav-intent', 'back');
    } catch {
      void 0;
    }
    window.location.assign(returnOrigin.href);
  };

  const headerTitleLabel = threadProject
    ? `${threadProject.name} · 玄甲共创`
    : engineTier === 'strict-lab-engineering'
      ? '玄甲实训工程 · DeepSeek'
      : '玄甲共创 · DeepSeek';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flexShrink: 0 }}>
      <header
        className={`v4-sticky-header ${scrollTop > 8 ? 'is-scrolled' : ''} ${className}`.trim()}
        data-testid="sticky-header"
      >
        <div className="v4-header-left">
          {showCollapsedControls && (
            <>
              <button
                type="button"
                className="v4-icon-btn"
                data-testid="header-expand-sidebar"
                aria-label="展开侧栏"
                title="展开侧边栏 ⌘⇧S"
                onClick={handleExpandSidebar}
              >
                <PanelLeftOpen size={18} />
              </button>
              <button
                type="button"
                className="v4-icon-btn"
                data-testid="header-new-chat"
                aria-label="新建对话"
                title="新对话 ⌘⇧O"
                onClick={handleNewChat}
              >
                <SquarePen size={18} />
              </button>
            </>
          )}

          {returnOrigin && (
            <button
              type="button"
              className="v4-return-pill"
              data-testid="workbench-return-origin-pill"
              onClick={handleReturnToOrigin}
              title={`返回 ${returnOrigin.label}`}
            >
              <ArrowLeft size={13} />
              <span>返回{returnOrigin.label}</span>
            </button>
          )}

          <div ref={modelRef} style={{ position: 'relative' }}>
            <button
              type="button"
              className="v4-model-selector-btn"
              data-testid="header-model-selector"
              aria-haspopup="menu"
              aria-expanded={modelMenuOpen}
              onClick={() => setModelMenuOpen((v) => !v)}
            >
              <span style={{ maxWidth: 240, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {headerTitleLabel}
              </span>
              <ChevronDown size={15} style={{ color: 'var(--cgpt-text-tertiary)' }} />
            </button>

            {modelMenuOpen && (
              <div
                className="v4-popover-menu"
                role="menu"
                aria-label="模型与共创引擎选择"
                style={{ position: 'absolute', top: 'calc(100% + 4px)', left: 0, width: 288 }}
              >
                <button
                  type="button"
                  className="v4-menu-item"
                  role="menuitemradio"
                  aria-checked={engineTier === 'general-cocreate'}
                  onClick={() => {
                    setEngineTier('general-cocreate');
                    actions.setModelPreference?.('general-cocreate');
                    setModelMenuOpen(false);
                  }}
                >
                  <Sparkles size={16} style={{ flexShrink: 0, color: 'var(--cgpt-accent-brand)' }} />
                  <div style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600, fontSize: 13.5 }}>通用教学共创模式</div>
                    <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                      DeepSeek 深度思考 · 智能路由课件、教案、测验与资料问答
                    </div>
                  </div>
                  {engineTier === 'general-cocreate' && <Check size={15} />}
                </button>

                <button
                  type="button"
                  className="v4-menu-item"
                  role="menuitemradio"
                  aria-checked={engineTier === 'strict-lab-engineering'}
                  onClick={() => {
                    setEngineTier('strict-lab-engineering');
                    actions.setModelPreference?.('strict-lab-engineering');
                    setModelMenuOpen(false);
                  }}
                >
                  <ShieldCheck size={16} style={{ flexShrink: 0, color: 'var(--cgpt-tool-pill-fg)' }} />
                  <div style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600, fontSize: 13.5 }}>严格实训工程模式</div>
                    <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                      强制五层出题规范门禁 · Docker / Kata 靶机与编码题构建
                    </div>
                  </div>
                  {engineTier === 'strict-lab-engineering' && <Check size={15} />}
                </button>

                {threadProject && (
                  <>
                    <div className="v4-menu-divider" />
                    <a
                      className="v4-menu-item"
                      href={`/teacher/courses?dojo=${encodeURIComponent(threadProject.referenceId)}`}
                      onClick={() => setModelMenuOpen(false)}
                    >
                      <Folder size={14} style={{ color: threadProject.iconColor }} />
                      <span style={{ flex: 1 }}>在课程中心查看〈{threadProject.name}〉</span>
                      <ExternalLink size={12} style={{ color: 'var(--cgpt-text-tertiary)' }} />
                    </a>
                  </>
                )}
              </div>
            )}
          </div>
        </div>

        <div className="v4-header-right">
          {reopenableCanvasTarget ? (
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="header-open-canvas"
              title="打开画布 ⌘⇧\"
              onClick={handleReopenCanvas}
            >
              <FileText size={14} />
              <span>打开画布</span>
            </button>
          ) : studentPreviewHref ? (
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="header-student-preview"
              title="学生视角预览 ⌘⇧P"
              onClick={handleOpenStudentPreview}
            >
              <Eye size={14} />
              <span>学生视角</span>
            </button>
          ) : null}

          {activeThreadId && visiblePath.length > 0 && (
            <div ref={moreRef} style={{ position: 'relative' }}>
              <button
                type="button"
                className="v4-icon-btn"
                data-testid="header-thread-more"
                aria-label="当前对话更多操作"
                aria-haspopup="menu"
                aria-expanded={moreMenuOpen}
                onClick={() => setMoreMenuOpen((v) => !v)}
              >
                <Ellipsis size={18} />
              </button>

              {moreMenuOpen && (
                <div
                  className="v4-popover-menu"
                  role="menu"
                  aria-label="当前对话操作"
                  style={{ position: 'absolute', top: 'calc(100% + 4px)', right: 0, width: 210 }}
                >
                  <button
                    type="button"
                    className="v4-menu-item"
                    role="menuitem"
                    onClick={() => setMoveSubmenuOpen((v) => !v)}
                  >
                    <FolderInput size={14} />
                    <span style={{ flex: 1 }}>移入课程项目</span>
                    <ChevronDown size={13} />
                  </button>
                  {moveSubmenuOpen && (
                    <div style={{ paddingLeft: 10, maxHeight: 150, overflowY: 'auto' }}>
                      {activeThread?.dojoId != null && (
                        <button
                          type="button"
                          className="v4-menu-item"
                          style={{ fontSize: 12.5, minHeight: 30 }}
                          onClick={() => void handleMoveThread(null)}
                        >
                          移出课程项目
                        </button>
                      )}
                      {projects.map((p) => (
                        <button
                          key={p.id}
                          type="button"
                          className="v4-menu-item"
                          style={{ fontSize: 12.5, minHeight: 30 }}
                          onClick={() => void handleMoveThread(p)}
                        >
                          <Folder size={13} style={{ color: p.iconColor }} />
                          <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {p.name}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}

                  <button
                    type="button"
                    className="v4-menu-item"
                    role="menuitem"
                    onClick={handleExportMarkdown}
                  >
                    <Download size={14} />
                    <span>导出对话 Markdown</span>
                  </button>

                  {studentPreviewHref && reopenableCanvasTarget && (
                    <button
                      type="button"
                      className="v4-menu-item"
                      role="menuitem"
                      data-testid="header-student-preview-menu"
                      onClick={() => {
                        setMoreMenuOpen(false);
                        handleOpenStudentPreview();
                      }}
                    >
                      <Eye size={14} />
                      <span>学生视角</span>
                    </button>
                  )}

                  <button
                    type="button"
                    className="v4-menu-item"
                    role="menuitem"
                    onClick={() => {
                      setMoreMenuOpen(false);
                      void actions.archiveThread?.(activeThreadId, activeThread?.title);
                    }}
                  >
                    <Archive size={14} />
                    <span>归档对话</span>
                  </button>

                  <div className="v4-menu-divider" />
                  <button
                    type="button"
                    className="v4-menu-item is-danger"
                    role="menuitem"
                    onClick={() => {
                      setMoreMenuOpen(false);
                      if (typeof actions.requestDeleteThread === 'function') {
                        actions.requestDeleteThread(activeThreadId, activeThread?.title || '对话');
                      } else {
                        actions.openModal?.('delete-thread', {
                          threadId: activeThreadId,
                          title: activeThread?.title || '对话',
                        });
                      }
                    }}
                  >
                    <Trash2 size={14} />
                    <span>删除对话</span>
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </header>

      {previewActive && (
        <div className="v4-preview-ribbon" data-testid="student-preview-ribbon" role="status" aria-live="polite">
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <AlertTriangle size={14} style={{ flexShrink: 0 }} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              学生镜像预览正在生效（AI 共创写操作已隔离保护，退出预览即可继续保存教研内容）
            </span>
          </div>
          <button
            type="button"
            className="v4-pill-btn"
            data-testid="preview-exit-btn"
            disabled={exitingPreview}
            onClick={() => void handleExitPreviewIsolation()}
          >
            {exitingPreview ? '正在退出…' : '退出预览继续教研'}
          </button>
        </div>
      )}
    </div>
  );
}
