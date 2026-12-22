import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Archive,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Ellipsis,
  Folder,
  FolderInput,
  GraduationCap,
  LogOut,
  PanelLeftClose,
  Pencil,
  Pin,
  Plus,
  Search,
  Settings,
  Shield,
  SquarePen,
  Trash2,
  User,
} from 'lucide-react';
import {
  api,
  groupThreadsSixTiers,
  id,
  useNormalizedShellState,
} from '../shared/store-bridge';
import type { AnyRecord, CourseProjectItem } from '../shared/v4-types';

interface RowMenuPosition {
  thread: AnyRecord;
  top: number;
  left: number;
  triggerEl?: HTMLElement | null;
}

export interface ChatGPTSidebarProps {
  className?: string;
}

function resolveUserWorkspaceProfile(rawState: AnyRecord, activeProject: CourseProjectItem | null) {
  const winInit = (typeof window !== 'undefined' ? (window as AnyRecord).init : undefined) || {};
  const product = winInit.product || rawState?.context?.product || {};
  const profile = rawState?.userProfile || rawState?.context?.user || {};
  const name = String(profile.name || winInit.userName || product.userName || '教师工作空间');
  const isAdmin = Boolean(profile.isAdmin || winInit.userType === 'admins' || product.isAdmin);
  const availableModes: AnyRecord[] = Array.isArray(product.availableModes) ? product.availableModes : [];

  const coursesHref = activeProject?.referenceId
    ? `/teacher/courses?dojo=${encodeURIComponent(activeProject.referenceId)}`
    : '/teacher/courses';

  return {
    name,
    initial: name.trim().slice(0, 1).toUpperCase() || 'T',
    isAdmin,
    availableModes,
    coursesHref,
  };
}

export function ChatGPTSidebar({ className = '' }: ChatGPTSidebarProps) {
  const {
    rawState,
    actions,
    threads,
    projects,
    activeProject,
    activeThreadId,
    viewMode,
  } = useNormalizedShellState();

  const [expandedProjects, setExpandedProjects] = useState<Record<string, boolean>>({});
  const [creatingProject, setCreatingProject] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [creatingBusy, setCreatingBusy] = useState(false);

  const [renamingThreadId, setRenamingThreadId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState('');
  const renameCancelledRef = useRef(false);
  const renameInputRef = useRef<HTMLInputElement | null>(null);

  const [rowMenu, setRowMenu] = useState<RowMenuPosition | null>(null);
  const [projectSubmenuOpen, setProjectSubmenuOpen] = useState(false);
  const [dropTargetProjectId, setDropTargetProjectId] = useState<string | null>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);

  const [visibleLimit, setVisibleLimit] = useState(40);
  const [loadingMore, setLoadingMore] = useState(false);

  const sidebarRootRef = useRef<HTMLDivElement | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const menuContainerRef = useRef<HTMLDivElement | null>(null);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const newProjectInputRef = useRef<HTMLInputElement | null>(null);

  const getOverlayPortalTarget = useCallback((): Element => {
    const rootNode = sidebarRootRef.current?.getRootNode?.();
    if (rootNode && 'getElementById' in rootNode) {
      const workbenchRoot = (rootNode as ShadowRoot | Document).getElementById('workbench-root');
      if (workbenchRoot) return workbenchRoot;
    }
    return document.body;
  }, []);

  const runningThreadIds = useMemo(() => {
    const set = new Set<string>();
    const jobs: AnyRecord[] = Array.isArray(rawState?.jobs) ? rawState.jobs : [];
    for (const job of jobs) {
      if (job?.threadId && ['QUEUED', 'RUNNING', 'STREAMING'].includes(String(job.status).toUpperCase())) {
        set.add(String(job.threadId));
      }
    }
    for (const t of threads) {
      if (t?.isStreaming || t?.hasActiveRun || t?.activeRun) {
        set.add(String(t.id));
      }
    }
    if (rawState?.isStreaming && activeThreadId) {
      set.add(activeThreadId);
    }
    return set;
  }, [rawState?.jobs, rawState?.isStreaming, threads, activeThreadId]);

  const threadsByDojoId = useMemo(() => {
    const map = new Map<number, AnyRecord[]>();
    for (const t of threads) {
      if (t.archivedAt || t.status === 'ARCHIVED' || t.status === 'SUPERSEDED') continue;
      if (t.dojoId != null) {
        const dId = Number(t.dojoId);
        const bucket = map.get(dId) || [];
        bucket.push(t);
        map.set(dId, bucket);
      }
    }
    return map;
  }, [threads]);

  const historyGroups = useMemo(() => {
    const sliced = threads.slice(0, visibleLimit);
    return groupThreadsSixTiers(sliced);
  }, [threads, visibleLimit]);

  useEffect(() => {
    if (renamingThreadId && renameInputRef.current) {
      renameInputRef.current.focus({ preventScroll: true });
      renameInputRef.current.select();
    }
  }, [renamingThreadId]);

  useEffect(() => {
    if (creatingProject && newProjectInputRef.current) {
      newProjectInputRef.current.focus({ preventScroll: true });
    }
  }, [creatingProject]);

  useEffect(() => {
    const rootEl = scrollContainerRef.current;
    const targetEl = sentinelRef.current;
    if (!rootEl || !targetEl || typeof IntersectionObserver === 'undefined') return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return;
        if (visibleLimit < threads.length) {
          setVisibleLimit((prev) => prev + 30);
          return;
        }
        if (!loadingMore && typeof actions.loadMoreThreads === 'function' && rawState?.hasMoreThreads) {
          setLoadingMore(true);
          Promise.resolve(actions.loadMoreThreads()).finally(() => setLoadingMore(false));
        }
      },
      { root: rootEl, rootMargin: '0px 0px 160px 0px' },
    );
    observer.observe(targetEl);
    return () => observer.disconnect();
  }, [visibleLimit, threads.length, loadingMore, actions, rawState?.hasMoreThreads]);

  useEffect(() => {
    if (!rowMenu && !accountMenuOpen) return;
    const handlePointerDown = (event: Event) => {
      const path = event.composedPath();
      if (
        rowMenu &&
        menuContainerRef.current &&
        !path.includes(menuContainerRef.current) &&
        (!rowMenu.triggerEl || !path.includes(rowMenu.triggerEl))
      ) {
        setRowMenu(null);
        setProjectSubmenuOpen(false);
      }
      if (accountMenuOpen && accountMenuRef.current && !path.includes(accountMenuRef.current)) {
        setAccountMenuOpen(false);
      }
    };
    const handleSidebarScroll = () => {
      if (rowMenu) {
        setRowMenu(null);
        setProjectSubmenuOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (rowMenu) {
          event.preventDefault();
          event.stopPropagation();
          setRowMenu(null);
          setProjectSubmenuOpen(false);
        } else if (accountMenuOpen) {
          event.preventDefault();
          event.stopPropagation();
          setAccountMenuOpen(false);
        }
      }
    };
    document.addEventListener('pointerdown', handlePointerDown, true);
    document.addEventListener('keydown', handleKeyDown, true);
    const scroller = scrollContainerRef.current;
    scroller?.addEventListener('scroll', handleSidebarScroll, { passive: true });
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown, true);
      document.removeEventListener('keydown', handleKeyDown, true);
      scroller?.removeEventListener('scroll', handleSidebarScroll);
    };
  }, [rowMenu, accountMenuOpen]);

  const handleToggleSidebar = () => {
    if (typeof actions.toggleSidebar === 'function') {
      actions.toggleSidebar();
    } else if (typeof actions.setSidebarOpen === 'function') {
      actions.setSidebarOpen(false);
    }
  };

  const handleNewChat = () => {
    if (typeof actions.startNewChat === 'function') {
      actions.startNewChat();
    } else if (typeof actions.newThread === 'function') {
      actions.newThread();
    }
  };

  const handleOpenSearch = () => {
    if (typeof actions.openModal === 'function') {
      actions.openModal('search');
    }
  };

  const handleOpenLibrary = () => {
    if (typeof actions.openModal === 'function') {
      actions.openModal('library');
    }
  };

  const handleOpenSettings = () => {
    setAccountMenuOpen(false);
    if (typeof actions.openModal === 'function') {
      actions.openModal('settings');
    }
  };

  const handleSelectThread = (threadId: string) => {
    if (renamingThreadId === threadId) return;
    if (typeof actions.selectThread === 'function') {
      void actions.selectThread(threadId);
    } else if (typeof actions.activateThread === 'function') {
      void actions.activateThread(threadId);
    } else if (typeof actions.activate === 'function') {
      void actions.activate(threadId);
    }
  };

  const handleSelectProject = (project: CourseProjectItem) => {
    if (typeof actions.selectProject === 'function') {
      void actions.selectProject(project.referenceId || project.id, project.dojoId);
    } else if (typeof actions.openProject === 'function') {
      void actions.openProject(project.id);
    }
  };

  const beginInlineRename = (thread: AnyRecord) => {
    setRowMenu(null);
    setProjectSubmenuOpen(false);
    renameCancelledRef.current = false;
    setRenamingThreadId(String(thread.id));
    setRenameDraft(String(thread.title || ''));
  };

  const commitInlineRename = useCallback(
    async (thread: AnyRecord) => {
      if (renameCancelledRef.current) {
        renameCancelledRef.current = false;
        return;
      }
      const tid = String(thread.id);
      const nextTitle = renameDraft.trim();
      const prevTitle = String(thread.title || '').trim();
      setRenamingThreadId(null);
      if (!nextTitle || nextTitle === prevTitle) return;

      if (typeof actions.renameThread === 'function') {
        await actions.renameThread(tid, nextTitle);
      } else {
        await api(`/threads/${id(tid)}`, { method: 'PATCH', body: { title: nextTitle } }).catch(() => {});
      }
    },
    [renameDraft, actions],
  );

  const handleTogglePin = async (thread: AnyRecord) => {
    setRowMenu(null);
    const tid = String(thread.id);
    const nextPinned = !thread.pinned;
    if (typeof actions.togglePinThread === 'function') {
      await actions.togglePinThread(tid, nextPinned);
    } else if (typeof actions.pinThread === 'function') {
      await actions.pinThread(tid, nextPinned);
    } else {
      await api(`/threads/${id(tid)}`, { method: 'PATCH', body: { pinned: nextPinned } }).catch(() => {});
    }
  };

  const handleMoveToProject = async (threadId: string, project: CourseProjectItem | null) => {
    setRowMenu(null);
    setProjectSubmenuOpen(false);
    const dojoId = project ? project.dojoId : null;
    const projectId = project ? project.id : null;
    if (typeof actions.moveThreadToProject === 'function') {
      await actions.moveThreadToProject(threadId, dojoId, projectId);
    } else {
      await api(`/threads/${id(threadId)}`, {
        method: 'PATCH',
        body: { dojoId, projectId },
      }).catch(() => {});
    }
  };

  const handleArchiveThread = async (thread: AnyRecord) => {
    setRowMenu(null);
    const tid = String(thread.id);
    if (typeof actions.archiveThread === 'function') {
      await actions.archiveThread(tid, thread.title);
    } else {
      await api(`/threads/${id(tid)}`, { method: 'PATCH', body: { archived: true } }).catch(() => {});
    }
  };

  const handleRequestDeleteThread = (thread: AnyRecord) => {
    setRowMenu(null);
    if (typeof actions.requestDeleteThread === 'function') {
      actions.requestDeleteThread(String(thread.id), String(thread.title || '新对话'));
    } else if (typeof actions.openModal === 'function') {
      actions.openModal('delete-thread', { threadId: String(thread.id), title: String(thread.title || '新对话') });
    }
  };

  const handleCreateProjectSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = newProjectName.trim();
    if (!trimmed || creatingBusy) return;
    setCreatingBusy(true);
    try {
      if (typeof actions.createProject === 'function') {
        await actions.createProject({ name: trimmed });
      } else {
        const created = await api('/projects', { method: 'POST', body: { name: trimmed } });
        const ref = created?.project?.referenceId || created?.project?.id;
        if (ref && typeof actions.selectProject === 'function') {
          await actions.selectProject(ref);
        }
      }
      setCreatingProject(false);
      setNewProjectName('');
    } catch {
      setCreatingProject(false);
    } finally {
      setCreatingBusy(false);
    }
  };

  const profile = resolveUserWorkspaceProfile(rawState, activeProject);

  const renderThreadRow = (thread: AnyRecord, compact = false) => {
    const tid = String(thread.id);
    const isActive = activeThreadId === tid && viewMode === 'chat';
    const isRenaming = renamingThreadId === tid;
    const isMenuOpen = rowMenu?.thread?.id === thread.id;
    const isLive = runningThreadIds.has(tid);

    return (
      <div
        key={tid}
        role="button"
        tabIndex={0}
        data-testid="sidebar-thread-row"
        data-thread-id={tid}
        draggable={!isRenaming}
        onDragStart={(e) => {
          e.dataTransfer.setData('text/x-aisecedu-thread-id', tid);
          e.dataTransfer.effectAllowed = 'move';
        }}
        className={`v4-sidebar-row ${isActive ? 'is-active' : ''} ${isMenuOpen ? 'is-menu-open' : ''}`}
        style={compact ? { height: 32, fontSize: 13.5 } : undefined}
        onClick={() => handleSelectThread(tid)}
        onDoubleClick={(e) => {
          e.stopPropagation();
          beginInlineRename(thread);
        }}
        onKeyDown={(e) => {
          if (isRenaming) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            handleSelectThread(tid);
          } else if (e.key === 'F2') {
            e.preventDefault();
            beginInlineRename(thread);
          }
        }}
      >
        {isRenaming ? (
          <input
            ref={renameInputRef}
            type="text"
            data-testid="sidebar-inline-rename-input"
            className="v4-inline-rename-input"
            aria-label="重命名对话"
            value={renameDraft}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => setRenameDraft(e.target.value)}
            onBlur={() => void commitInlineRename(thread)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                e.stopPropagation();
                void commitInlineRename(thread);
              } else if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                renameCancelledRef.current = true;
                setRenamingThreadId(null);
              }
            }}
          />
        ) : (
          <>
            <div className="v4-row-label-wrap">
              <span>{thread.title || '新对话'}</span>
              <span className="v4-row-fade-mask" aria-hidden="true" />
            </div>
            <div className="v4-row-tail">
              {isLive && <span className="v4-live-dot v4-row-live-only" title="后台正在流式生成" />}
              <button
                type="button"
                className="v4-row-more-btn"
                aria-label={`对话操作：${thread.title || '新对话'}`}
                aria-haspopup="menu"
                aria-expanded={isMenuOpen}
                onClick={(e) => {
                  e.stopPropagation();
                  const triggerEl = e.currentTarget;
                  const rect = triggerEl.getBoundingClientRect();
                  const menuWidth = 204;
                  const estimatedHeight = 236;
                  const margin = 8;
                  const openAbove = rect.bottom + 4 + estimatedHeight > window.innerHeight - margin;
                  const top = openAbove
                    ? Math.max(margin, rect.top - estimatedHeight - 4)
                    : Math.min(window.innerHeight - estimatedHeight - margin, rect.bottom + 4);
                  const left = Math.min(
                    window.innerWidth - menuWidth - margin,
                    Math.max(margin, rect.left),
                  );
                  setProjectSubmenuOpen(false);
                  setRowMenu((prev) =>
                    prev?.thread?.id === thread.id
                      ? null
                      : {
                          thread,
                          top,
                          left,
                          triggerEl,
                        },
                  );
                }}
              >
                <Ellipsis size={15} />
              </button>
            </div>
          </>
        )}
      </div>
    );
  };

  return (
    <div ref={sidebarRootRef} className={`v4-sidebar ${className}`.trim()} data-testid="cgpt-sidebar">
      <div className="v4-sidebar-top">
        <button
          type="button"
          className="v4-icon-btn"
          data-testid="sidebar-collapse-btn"
          aria-label="关闭侧边栏"
          title="关闭侧边栏 ⌘⇧S"
          onClick={handleToggleSidebar}
        >
          <PanelLeftClose size={18} />
        </button>
        <div className="v4-sidebar-top-actions">
          <button
            type="button"
            className="v4-icon-btn"
            data-testid="sidebar-search-btn"
            aria-label="搜索对话"
            title="搜索对话 ⌘K"
            onClick={handleOpenSearch}
          >
            <Search size={18} />
          </button>
          <button
            type="button"
            className="v4-icon-btn"
            data-testid="sidebar-new-chat-btn"
            aria-label="新对话"
            title="新对话 ⌘⇧O"
            onClick={handleNewChat}
          >
            <SquarePen size={18} />
          </button>
        </div>
      </div>

      <div className="v4-sidebar-library-zone">
        <button
          type="button"
          className="v4-sidebar-row"
          data-testid="sidebar-library-btn"
          onClick={handleOpenLibrary}
        >
          <BookOpen size={16} style={{ flexShrink: 0, color: 'var(--cgpt-text-secondary)' }} />
          <span className="v4-row-label-wrap">产物与素材库</span>
        </button>
      </div>

      <div className="v4-sidebar-scroll" ref={scrollContainerRef}>
        <div className="v4-sidebar-section-head">
          <span>课程项目</span>
          <button
            type="button"
            className="v4-icon-btn"
            style={{ minWidth: 24, minHeight: 24, padding: 2 }}
            aria-label="新建课程项目"
            title="新建课程项目"
            onClick={() => setCreatingProject((v) => !v)}
          >
            <Plus size={14} />
          </button>
        </div>

        {creatingProject && (
          <form onSubmit={handleCreateProjectSubmit} style={{ padding: '4px 6px 6px' }}>
            <input
              ref={newProjectInputRef}
              type="text"
              className="v4-inline-rename-input"
              placeholder="输入课程项目名称，回车创建…"
              value={newProjectName}
              disabled={creatingBusy}
              onChange={(e) => setNewProjectName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault();
                  e.stopPropagation();
                  setCreatingProject(false);
                  setNewProjectName('');
                }
              }}
            />
          </form>
        )}

        {projects.map((project) => {
          const projectThreads = threadsByDojoId.get(project.dojoId) || [];
          const expanded = Boolean(expandedProjects[project.id]);
          const isProjectActive =
            activeProject?.id === project.id && viewMode === 'project-landing';
          const hasLive =
            project.hasLiveRun ||
            projectThreads.some((t) => runningThreadIds.has(String(t.id)));
          const isDropTarget = dropTargetProjectId === project.id;

          return (
            <div key={project.id}>
              <div
                role="button"
                tabIndex={0}
                data-testid="sidebar-project-row"
                data-project-ref={project.referenceId}
                className={`v4-sidebar-row ${isProjectActive ? 'is-active' : ''} ${isDropTarget ? 'is-drop-target' : ''}`}
                onClick={() => handleSelectProject(project)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    handleSelectProject(project);
                  }
                }}
                onDragOver={(e) => {
                  if (e.dataTransfer.types.includes('text/x-aisecedu-thread-id')) {
                    e.preventDefault();
                    e.dataTransfer.dropEffect = 'move';
                    setDropTargetProjectId(project.id);
                  }
                }}
                onDragLeave={() => {
                  setDropTargetProjectId((curr) => (curr === project.id ? null : curr));
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  setDropTargetProjectId(null);
                  const droppedThreadId = e.dataTransfer.getData('text/x-aisecedu-thread-id');
                  if (droppedThreadId) {
                    void handleMoveToProject(droppedThreadId, project);
                  }
                }}
              >
                <button
                  type="button"
                  aria-label={expanded ? `折叠 ${project.name}` : `展开 ${project.name} 最近对话`}
                  aria-expanded={expanded}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    width: 18,
                    height: 18,
                    padding: 0,
                    border: 'none',
                    background: 'transparent',
                    color: 'var(--cgpt-text-tertiary)',
                    cursor: 'pointer',
                    flexShrink: 0,
                  }}
                  onClick={(e) => {
                    e.stopPropagation();
                    setExpandedProjects((prev) => ({ ...prev, [project.id]: !prev[project.id] }));
                  }}
                >
                  {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                </button>
                <Folder
                  size={15}
                  style={{ color: project.iconColor || 'var(--cgpt-accent-brand)', flexShrink: 0 }}
                />
                <div className="v4-row-label-wrap">
                  <span>{project.name}</span>
                  <span className="v4-row-fade-mask" aria-hidden="true" />
                </div>
                {hasLive && (
                  <span
                    className="v4-live-dot"
                    data-testid="project-live-dot"
                    title="该项目内有后台共创任务正在运行"
                  />
                )}
              </div>

              {expanded && (
                <div className="v4-project-children">
                  {projectThreads.slice(0, 5).map((t) => renderThreadRow(t, true))}
                  {projectThreads.length > 5 && (
                    <button
                      type="button"
                      className="v4-sidebar-row"
                      style={{ height: 30, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}
                      onClick={() => handleSelectProject(project)}
                    >
                      查看更多（共 {projectThreads.length} 条）…
                    </button>
                  )}
                  {projectThreads.length === 0 && (
                    <div
                      style={{
                        padding: '4px 10px',
                        fontSize: 12,
                        color: 'var(--cgpt-text-tertiary)',
                      }}
                    >
                      拖拽对话至此或点击进入新建
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}

        {historyGroups.map((group) => (
          <div key={group.label}>
            <div className="v4-sidebar-section-head">
              <span>{group.label}</span>
            </div>
            {group.threads.map((thread) => renderThreadRow(thread, false))}
          </div>
        ))}

        {threads.length === 0 && !rawState?.booting && (
          <div
            style={{
              padding: '20px 12px',
              fontSize: 13,
              color: 'var(--cgpt-text-tertiary)',
              textAlign: 'center',
            }}
          >
            暂无历史对话
          </div>
        )}

        <div ref={sentinelRef} style={{ height: 8 }} aria-hidden="true" />
        {loadingMore && (
          <div
            style={{
              padding: '6px 12px',
              fontSize: 12,
              color: 'var(--cgpt-text-tertiary)',
            }}
          >
            加载更多历史会话…
          </div>
        )}
      </div>

      <div className="v4-sidebar-footer" ref={accountMenuRef}>
        <button
          type="button"
          className="v4-account-capsule"
          data-testid="sidebar-account-capsule"
          aria-haspopup="menu"
          aria-expanded={accountMenuOpen}
          onClick={() => setAccountMenuOpen((v) => !v)}
        >
          <span className="v4-avatar-circle" aria-hidden="true">
            {profile.initial}
          </span>
          <span style={{ flex: 1, minWidth: 0, overflow: 'hidden' }}>
            <span
              style={{
                display: 'block',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {profile.name}
            </span>
            <span
              style={{
                display: 'block',
                fontSize: 11.5,
                fontWeight: 400,
                color: 'var(--cgpt-text-tertiary)',
              }}
            >
              教学与共创
            </span>
          </span>
          <ChevronUp size={15} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
        </button>

        {accountMenuOpen && (
          <div
            className="v4-popover-menu"
            role="menu"
            aria-label="账户与空间切换菜单"
            style={{ left: 8, bottom: 60, width: 244 }}
          >
            <div
              style={{
                padding: '6px 10px 4px',
                fontSize: 11.5,
                color: 'var(--cgpt-text-tertiary)',
              }}
            >
              工作空间切换
            </div>
            <div className="v4-menu-item" aria-current="page" style={{ fontWeight: 500 }}>
              <GraduationCap size={15} />
              <span style={{ flex: 1 }}>教学与共创（当前）</span>
              <Check size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
            </div>
            <a className="v4-menu-item" href="/student?mode=learning" role="menuitem">
              <BookOpen size={15} />
              <span>切回学习空间</span>
            </a>
            {profile.isAdmin && (
              <a className="v4-menu-item" href="/admin?mode=admin" role="menuitem">
                <Shield size={15} />
                <span>平台治理</span>
              </a>
            )}

            <div className="v4-menu-divider" />
            <button
              type="button"
              className="v4-menu-item"
              role="menuitem"
              data-testid="open-settings-modal-btn"
              onClick={handleOpenSettings}
            >
              <Settings size={15} />
              <span>设置与技能管理</span>
            </button>
            <a className="v4-menu-item" href="/hacker" role="menuitem">
              <User size={15} />
              <span>个人资料</span>
            </a>
            <a className="v4-menu-item is-danger" href="/logout" role="menuitem">
              <LogOut size={15} />
              <span>退出登录</span>
            </a>
          </div>
        )}
      </div>

      {rowMenu &&
        createPortal(
          <div
            ref={menuContainerRef}
            className="v4-popover-menu"
            data-testid="sidebar-thread-context-menu"
            role="menu"
            aria-label="对话上下文菜单"
            style={{
              position: 'fixed',
              top: rowMenu.top,
              left: rowMenu.left,
              width: 204,
              zIndex: 1200,
            }}
          >
          <button
            type="button"
            className="v4-menu-item"
            role="menuitem"
            data-testid="menu-rename-thread"
            onClick={() => beginInlineRename(rowMenu.thread)}
          >
            <Pencil size={14} />
            <span>重命名</span>
          </button>
          <button
            type="button"
            className="v4-menu-item"
            role="menuitem"
            onClick={() => void handleTogglePin(rowMenu.thread)}
          >
            <Pin size={14} />
            <span>{rowMenu.thread.pinned ? '取消置顶' : '置顶对话'}</span>
          </button>

          <div style={{ position: 'relative' }}>
            <button
              type="button"
              className="v4-menu-item"
              role="menuitem"
              aria-expanded={projectSubmenuOpen}
              onClick={() => setProjectSubmenuOpen((v) => !v)}
            >
              <FolderInput size={14} />
              <span style={{ flex: 1 }}>移入项目</span>
              <ChevronRight size={13} />
            </button>
            {projectSubmenuOpen && (
              <div
                style={{
                  marginTop: 2,
                  paddingLeft: 10,
                  maxHeight: 168,
                  overflowY: 'auto',
                  borderLeft: '1px solid var(--cgpt-border-subtle)',
                }}
              >
                {rowMenu.thread.dojoId != null && (
                  <button
                    type="button"
                    className="v4-menu-item"
                    style={{ fontSize: 12.5, minHeight: 30 }}
                    onClick={() => void handleMoveToProject(String(rowMenu.thread.id), null)}
                  >
                    移出项目（独立对话）
                  </button>
                )}
                {projects.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className="v4-menu-item"
                    style={{ fontSize: 12.5, minHeight: 30 }}
                    onClick={() => void handleMoveToProject(String(rowMenu.thread.id), p)}
                  >
                    <Folder size={13} style={{ color: p.iconColor }} />
                    <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {p.name}
                    </span>
                    {Number(rowMenu.thread.dojoId) === p.dojoId && <Check size={12} />}
                  </button>
                ))}
                {projects.length === 0 && (
                  <div style={{ padding: '4px 8px', fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                    暂无课程项目
                  </div>
                )}
              </div>
            )}
          </div>

          <button
            type="button"
            className="v4-menu-item"
            role="menuitem"
            data-testid="menu-archive-thread"
            onClick={() => void handleArchiveThread(rowMenu.thread)}
          >
            <Archive size={14} />
            <span>归档</span>
          </button>

          <div className="v4-menu-divider" />
          <button
            type="button"
            className="v4-menu-item is-danger"
            role="menuitem"
            data-testid="menu-delete-thread"
            onClick={() => handleRequestDeleteThread(rowMenu.thread)}
          >
            <Trash2 size={14} />
            <span>删除</span>
          </button>
        </div>,
          getOverlayPortalTarget(),
        )}
    </div>
  );
}
