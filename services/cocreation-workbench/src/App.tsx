import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import { createPortal } from 'react-dom';
import {
  useWorkbenchActions,
  useWorkbenchStore,
  workbenchStore,
} from './core/store/workbench-store';
import {
  ChatGPTSidebar,
  StickyHeader,
  ProjectLandingView,
  ConversationStage,
  ChatGPTComposer,
  CanvasWorkspace,
  GlobalModals,
} from './v4-views';

const FOCUSABLE_SELECTOR = [
  'a[href]:not([disabled])',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'textarea:not([disabled])',
  'select:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

function extractLatestCodeBlock(markdown: string): string | null {
  const regex = /```[^\n]*\n([\s\S]*?)```/g;
  let lastMatch: string | null = null;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(markdown)) !== null) {
    lastMatch = match[1];
  }
  return lastMatch;
}

export function App() {
  const actions = useWorkbenchActions();
  const booting = useWorkbenchStore((s) => s.booting);
  const mainView = useWorkbenchStore((s) => s.mainView);
  const sidebarOpen = useWorkbenchStore((s) => s.sidebarOpen);
  const isCompactViewport = useWorkbenchStore((s) => s.isCompactViewport);
  const canvasOpen = useWorkbenchStore((s) => s.canvas.isOpen);
  const canvasWidthPx = useWorkbenchStore((s) => s.canvas.widthPx);
  const isResizing = useWorkbenchStore((s) => s.canvas.isResizing);
  const visiblePathLen = useWorkbenchStore((s) => s.visiblePath.length);
  const activeProject = useWorkbenchStore((s) => s.activeProject);
  const activeIntent = useWorkbenchStore((s) => s.activeIntent);
  const connectionHealth = useWorkbenchStore((s) => s.connectionHealth);
  const rateLimitRetryAfterSec = useWorkbenchStore((s) => s.rateLimitRetryAfterSec);
  const error = useWorkbenchStore((s) => s.error);
  const notice = useWorkbenchStore((s) => s.notice);
  const srAnnouncement = useWorkbenchStore((s) => s.srAnnouncement);
  const motion = useWorkbenchStore((s) => s.motion);

  const shellRef = useRef<HTMLDivElement | null>(null);
  const sidebarNavRef = useRef<HTMLElement | null>(null);
  const mainStageRef = useRef<HTMLElement | null>(null);
  const canvasAsideRef = useRef<HTMLElement | null>(null);

  const emptyComposerHostRef = useRef<HTMLDivElement | null>(null);
  const projectComposerHostRef = useRef<HTMLDivElement | null>(null);
  const bottomComposerHostRef = useRef<HTMLDivElement | null>(null);
  const composerFlipRef = useRef<HTMLDivElement | null>(null);
  const prevComposerRectRef = useRef<DOMRect | null>(null);

  const [animatingSidebar, setAnimatingSidebar] = useState(false);
  const [keyboardInsetPx, setKeyboardInsetPx] = useState(0);

  const dragStateRef = useRef<{ startX: number; startWidth: number; rafId: number | null; pendingWidth: number } | null>(null);

  const composerPortalContainer = useMemo(() => {
    const el = document.createElement('div');
    el.className = 'cgpt-composer-portal-node';
    el.style.width = '100%';
    return el;
  }, []);

  const isEmptyNewChat = mainView === 'chat' && visiblePathLen === 0;
  const composerPlacement: 'empty-chat' | 'project-landing' | 'bottom-dock' =
    mainView === 'project-landing'
      ? 'project-landing'
      : isEmptyNewChat
        ? 'empty-chat'
        : 'bottom-dock';

  useEffect(() => {
    void actions.boot();
    return () => {
      actions.dispose();
    };
  }, [actions]);

  useEffect(() => {
    const onResize = () => {
      actions.setViewportWidth(window.innerWidth);
    };
    window.addEventListener('resize', onResize, { passive: true });
    return () => window.removeEventListener('resize', onResize);
  }, [actions]);

  useEffect(() => {
    const vv = window.visualViewport;
    if (!vv) return;
    const syncKeyboardInset = () => {
      const inset = Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop));
      setKeyboardInsetPx(inset > 80 ? inset : 0);
    };
    vv.addEventListener('resize', syncKeyboardInset, { passive: true });
    vv.addEventListener('scroll', syncKeyboardInset, { passive: true });
    return () => {
      vv.removeEventListener('resize', syncKeyboardInset);
      vv.removeEventListener('scroll', syncKeyboardInset);
    };
  }, []);

  useEffect(() => {
    const onPopState = () => {
      const params = new URLSearchParams(window.location.search);
      const threadId = params.get('thread');
      if (threadId) {
        void actions.activateThread(threadId, { navigate: false });
      } else {
        actions.startNewChat();
      }
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, [actions]);

  useEffect(() => {
    const sm = workbenchStore.shortcutManager;
    sm.setActionHandlers({
      search: () => {
        const current = workbenchStore.getSnapshot().activeModal;
        if (current === 'search') actions.closeModal();
        else actions.openModal('search');
      },
      newChat: () => {
        const snap = workbenchStore.getSnapshot();
        actions.startNewChat(
          snap.activeProjectDojoId != null
            ? { projectId: snap.activeProjectId, dojoId: snap.activeProjectDojoId }
            : undefined,
        );
      },
      toggleSidebar: () => actions.toggleSidebar(),
      toggleCanvas: () => actions.toggleCanvas(),
      focusComposer: () => {
        window.dispatchEvent(new Event('workbench-focus-composer'));
      },
      copyLatestReply: () => {
        const selection = window.getSelection()?.toString();
        if (selection) return false;
        const latestAssistant = [...workbenchStore.getSnapshot().visiblePath]
          .reverse()
          .find((item) => item.node.role === 'assistant');
        if (!latestAssistant?.node.content) return false;
        void navigator.clipboard?.writeText(latestAssistant.node.content);
        actions.notify('已复制最新回复全文。');
      },
      copyLatestCode: () => {
        const latestAssistant = [...workbenchStore.getSnapshot().visiblePath]
          .reverse()
          .find((item) => item.node.role === 'assistant');
        const code = latestAssistant ? extractLatestCodeBlock(latestAssistant.node.content) : null;
        if (!code) return false;
        void navigator.clipboard?.writeText(code);
        actions.notify('已复制最新代码块。');
      },
      nextDiffHunk: () => {
        const canvas = workbenchStore.getSnapshot().canvas;
        if (!canvas.isOpen || (!canvas.streamingPatch && !canvas.showVersionDiff)) return false;
        actions.jumpDiffHunk(1);
      },
      prevDiffHunk: () => {
        const canvas = workbenchStore.getSnapshot().canvas;
        if (!canvas.isOpen || (!canvas.streamingPatch && !canvas.showVersionDiff)) return false;
        actions.jumpDiffHunk(-1);
      },
      openShortcuts: () => {
        actions.openModal('settings', { settingsTab: 'shortcuts' });
      },
    });

    const unregL4 = actions.pushEscapeLayer('shell-modal-or-drawer', 4, () => {
      const snap = workbenchStore.getSnapshot();
      if (snap.activeModal) {
        actions.closeModal();
        return true;
      }
      if (snap.isCompactViewport && snap.sidebarOpen) {
        actions.setSidebarOpen(false);
        return true;
      }
      return false;
    });

    const unregL5 = actions.pushEscapeLayer('shell-stop-stream', 5, () => {
      const snap = workbenchStore.getSnapshot();
      if (!snap.isStreaming) return false;
      const root = shellRef.current?.getRootNode() as ShadowRoot | Document | undefined;
      const activeEl = root?.activeElement as HTMLElement | null;
      if (activeEl && canvasAsideRef.current?.contains(activeEl)) return false;
      void actions.stopGeneration();
      return true;
    });

    const unregL6 = actions.pushEscapeLayer('shell-close-canvas', 6, () => {
      const snap = workbenchStore.getSnapshot();
      if (!snap.canvas.isOpen || snap.canvas.streamingPatch) return false;
      const root = shellRef.current?.getRootNode() as ShadowRoot | Document | undefined;
      const activeEl = root?.activeElement as HTMLElement | null;
      if (activeEl && canvasAsideRef.current?.contains(activeEl)) {
        actions.closeCanvas();
        return true;
      }
      return false;
    });

    const onShortcutCapture = (event: KeyboardEvent) => {
      sm.handleShortcutKeyDown(event);
    };
    // Dispatch bare Escape in bubble phase so L1-L3 popovers/menus/recorders consume it first.
    const onEscapeBubble = (event: KeyboardEvent) => {
      sm.handleEscapeKeyDown(event);
    };
    window.addEventListener('keydown', onShortcutCapture, true);
    window.addEventListener('keydown', onEscapeBubble, false);

    return () => {
      window.removeEventListener('keydown', onShortcutCapture, true);
      window.removeEventListener('keydown', onEscapeBubble, false);
      unregL4();
      unregL5();
      unregL6();
    };
  }, [actions]);

  // Synchronize inert attribute on collapsed sidebar and background main stage when compact overlay drawer opens.
  useEffect(() => {
    const navEl = sidebarNavRef.current as (HTMLElement & { inert: boolean }) | null;
    const mainEl = mainStageRef.current as (HTMLElement & { inert: boolean }) | null;
    if (navEl) {
      navEl.inert = !sidebarOpen;
    }
    if (mainEl) {
      mainEl.inert = isCompactViewport && sidebarOpen;
    }
  }, [sidebarOpen, isCompactViewport]);

  // Compact overlay drawer focus trap (Tab/Shift+Tab contained inside drawer; restore focus on close).
  useEffect(() => {
    if (!isCompactViewport || !sidebarOpen) return;
    const navEl = sidebarNavRef.current;
    if (!navEl) return;

    const root = navEl.getRootNode() as ShadowRoot | Document;
    const previousActive = (root.activeElement as HTMLElement | null) ?? null;

    const raf = requestAnimationFrame(() => {
      const first = navEl.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      first?.focus({ preventScroll: true });
    });

    const handleTrapKey = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const nodes = Array.from(navEl.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
      if (nodes.length === 0) {
        event.preventDefault();
        return;
      }
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      const current = (root.activeElement as HTMLElement | null) ?? null;
      if (event.shiftKey) {
        if (!current || current === first || !navEl.contains(current)) {
          event.preventDefault();
          last.focus();
        }
      } else if (!current || current === last || !navEl.contains(current)) {
        event.preventDefault();
        first.focus();
      }
    };

    navEl.addEventListener('keydown', handleTrapKey);
    return () => {
      cancelAnimationFrame(raf);
      navEl.removeEventListener('keydown', handleTrapKey);
      if (previousActive && previousActive.isConnected) {
        requestAnimationFrame(() => previousActive.focus({ preventScroll: true }));
      }
    };
  }, [isCompactViewport, sidebarOpen]);

  // Keep a single ChatGPTComposer DOM instance across Empty State, Project Landing, and Bottom Dock with 260ms FLIP.
  useLayoutEffect(() => {
    const targetSlot =
      composerPlacement === 'empty-chat'
        ? emptyComposerHostRef.current
        : composerPlacement === 'project-landing'
          ? projectComposerHostRef.current
          : bottomComposerHostRef.current;
    if (!targetSlot) return;

    const flipEl = composerFlipRef.current;
    const firstRect = prevComposerRectRef.current ?? flipEl?.getBoundingClientRect() ?? null;

    const root = targetSlot.getRootNode() as ShadowRoot | Document;
    const activeEl = root.activeElement as HTMLTextAreaElement | null;
    const wasFocusedInside = Boolean(activeEl && composerPortalContainer.contains(activeEl));
    const selStart = wasFocusedInside ? activeEl?.selectionStart ?? null : null;
    const selEnd = wasFocusedInside ? activeEl?.selectionEnd ?? null : null;

    if (composerPortalContainer.parentElement !== targetSlot) {
      const movableTarget = targetSlot as HTMLElement & { moveBefore?: (node: Node, child: Node | null) => void };
      if (typeof movableTarget.moveBefore === 'function' && composerPortalContainer.isConnected) {
        try {
          movableTarget.moveBefore(composerPortalContainer, null);
        } catch {
          targetSlot.appendChild(composerPortalContainer);
        }
      } else {
        targetSlot.appendChild(composerPortalContainer);
      }

      if (wasFocusedInside && activeEl) {
        activeEl.focus({ preventScroll: true });
        if (selStart !== null && selEnd !== null) {
          try {
            activeEl.setSelectionRange(selStart, selEnd);
          } catch {
            return;
          }
        }
      }
    }

    if (flipEl) {
      const lastRect = flipEl.getBoundingClientRect();
      prevComposerRectRef.current = lastRect;
      const deltaY = firstRect ? firstRect.top - lastRect.top : 0;

      if (Math.abs(deltaY) > 6 && motion !== 'reduced') {
        flipEl.style.transition = 'none';
        flipEl.style.transform = `translate3d(0, ${deltaY}px, 0)`;
        void flipEl.offsetHeight;
        requestAnimationFrame(() => {
          flipEl.style.transition = 'transform 260ms var(--cgpt-ease-spring)';
          flipEl.style.transform = 'translate3d(0, 0, 0)';
        });
      }
    }
  }, [composerPlacement, composerPortalContainer, motion, booting]);

  const computeCanvasBounds = () => {
    const vw = window.innerWidth;
    const sidebarReserved = !isCompactViewport && sidebarOpen ? 260 : 0;
    const minWidth = vw < 1280 ? 400 : 420;
    const maxWidth = Math.max(minWidth, vw - sidebarReserved - 360);
    return { minWidth, maxWidth };
  };

  const handleResizerPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const currentWidth = canvasAsideRef.current?.getBoundingClientRect().width || canvasWidthPx;
    dragStateRef.current = {
      startX: event.clientX,
      startWidth: currentWidth,
      rafId: null,
      pendingWidth: currentWidth,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    actions.setCanvasResizing(true);
  };

  const handleResizerPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragStateRef.current;
    if (!drag) return;
    const { minWidth, maxWidth } = computeCanvasBounds();
    const rawNext = drag.startWidth + (drag.startX - event.clientX);
    drag.pendingWidth = Math.min(maxWidth, Math.max(minWidth, rawNext));

    if (drag.rafId === null) {
      drag.rafId = requestAnimationFrame(() => {
        if (!dragStateRef.current) return;
        const w = dragStateRef.current.pendingWidth;
        dragStateRef.current.rafId = null;
        if (shellRef.current) {
          shellRef.current.style.setProperty('--cgpt-canvas-width', `${Math.round(w)}px`);
        }
        actions.setCanvasWidth(w, false);
      });
    }
  };

  const handleResizerPointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragStateRef.current;
    if (!drag) return;
    if (drag.rafId !== null) cancelAnimationFrame(drag.rafId);
    dragStateRef.current = null;
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      void 0;
    }
    actions.setCanvasResizing(false);
    actions.setCanvasWidth(drag.pendingWidth, true);
  };

  const shellStyle = {
    '--cgpt-canvas-width': `${canvasWidthPx}px`,
    '--cgpt-keyboard-inset': `${keyboardInsetPx}px`,
  } as CSSProperties;

  const composerPlaceholder =
    activeIntent === 'grading'
      ? '拖入学生作业压缩包或成绩表，直接告诉我你的批改要求…'
      : mainView === 'project-landing' && activeProject
        ? `在「${activeProject.name}」中新建对话、设计课件或编写实训题…`
        : '输入教学主题、@引用课程资料或 /调用技能…';

  return (
    <div
      ref={shellRef}
      className="cgpt-app-shell"
      data-testid="cgpt-app-shell"
      data-ready={!booting}
      data-sidebar-open={sidebarOpen}
      data-canvas-open={canvasOpen}
      data-resizing={isResizing}
      data-animating-sidebar={animatingSidebar}
      style={shellStyle}
    >
      {isCompactViewport && sidebarOpen && (
        <div
          className="cgpt-drawer-scrim"
          aria-hidden="true"
          onClick={() => actions.setSidebarOpen(false)}
        />
      )}

      <nav
        ref={sidebarNavRef}
        className="cgpt-sidebar-slot"
        data-testid="cgpt-sidebar"
        data-collapsed={!sidebarOpen}
        aria-label="对话历史与课程项目"
        aria-hidden={!sidebarOpen}
        onTransitionStart={() => setAnimatingSidebar(true)}
        onTransitionEnd={() => setAnimatingSidebar(false)}
      >
        <div className="cgpt-sidebar-inner">
          <ChatGPTSidebar />
        </div>
      </nav>

      <main ref={mainStageRef} className="cgpt-main-stage" aria-label="AI 共创对话流">
        <StickyHeader />

        {connectionHealth === 'reconnecting' && (
          <div className="cgpt-health-banner" role="status" data-testid="stream-reconnecting-banner">
            网络连接波动，正在无缝恢复实时流…
          </div>
        )}

        {connectionHealth === 'rate_limited' && (
          <div className="cgpt-health-banner" role="status">
            模型服务限流，将在 {Math.max(1, rateLimitRetryAfterSec)} 秒后可从检查点继续…
          </div>
        )}

        {error && (
          <div className="cgpt-inline-alert" data-tone="error" role="alert">
            <span>{error}</span>
            <button type="button" className="v4-pill-btn" onClick={() => actions.setError(null)}>
              关闭
            </button>
          </div>
        )}

        {notice && !error && (
          <div className="cgpt-inline-alert" role="status">
            <span>{notice}</span>
            <button type="button" className="v4-pill-btn" onClick={() => actions.notify(null)}>
              关闭
            </button>
          </div>
        )}

        <div className="cgpt-stage-body">
          {booting ? (
            <div className="cgpt-boot-skeleton" role="status">
              正在打开 AI 共创工作台…
            </div>
          ) : mainView === 'project-landing' ? (
            <ProjectLandingView
              composerSlot={<div ref={projectComposerHostRef} style={{ width: '100%' }} />}
            />
          ) : (
            <ConversationStage
              emptyComposerSlot={<div ref={emptyComposerHostRef} style={{ width: '100%' }} />}
            />
          )}
        </div>

        <div
          ref={bottomComposerHostRef}
          className="cgpt-composer-bottom-slot"
          hidden={composerPlacement !== 'bottom-dock'}
        />
      </main>

      {canvasOpen && (
        <>
          <div
            className="cgpt-resizer"
            role="separator"
            aria-label="调整 Canvas 画布宽度"
            aria-orientation="vertical"
            aria-valuenow={canvasWidthPx}
            aria-valuemin={400}
            aria-valuemax={Math.max(420, window.innerWidth - 360)}
            tabIndex={0}
            onPointerDown={handleResizerPointerDown}
            onPointerMove={handleResizerPointerMove}
            onPointerUp={handleResizerPointerUp}
            onPointerCancel={handleResizerPointerUp}
            onDoubleClick={() => actions.resetCanvasWidth()}
            onKeyDown={(event) => {
              const { minWidth, maxWidth } = computeCanvasBounds();
              if (event.key === 'ArrowLeft') {
                event.preventDefault();
                actions.setCanvasWidth(Math.min(maxWidth, canvasWidthPx + 32), true);
              } else if (event.key === 'ArrowRight') {
                event.preventDefault();
                actions.setCanvasWidth(Math.max(minWidth, canvasWidthPx - 32), true);
              } else if (event.key === 'Home') {
                event.preventDefault();
                actions.resetCanvasWidth();
              }
            }}
          />
          <aside
            ref={canvasAsideRef}
            className="cgpt-canvas-slot"
            data-testid="cgpt-canvas-pane"
            aria-label="Canvas 共创工作区"
          >
            <CanvasWorkspace />
          </aside>
        </>
      )}

      {createPortal(
        <div ref={composerFlipRef} className="cgpt-composer-flip-shell">
          <ChatGPTComposer
            placeholder={composerPlaceholder}
            isEmptyLanding={composerPlacement !== 'bottom-dock'}
          />
        </div>,
        composerPortalContainer,
      )}

      <GlobalModals />

      <div className="cgpt-sr-only" role="status" aria-live="polite" aria-atomic="true">
        {srAnnouncement}
      </div>
    </div>
  );
}
