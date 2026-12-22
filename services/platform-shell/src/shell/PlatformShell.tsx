import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import {
  ActionRouter,
  buildTeacherDeepLink,
  consumeRestoreScroll,
  ESCAPE_LEVEL,
  locateAndPulseAnchor,
  parseXjHash,
  PreviewMachine,
  readDockWidth,
  recordRecentEntity,
  safeInternalPath,
  writeDockWidth,
  type ConfirmPopoverOptions,
  type SheetDescriptor,
  type ShellSpaceId,
  type ToastOptions,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { LiveActivityPill } from '../live-pill/LiveActivityPill.tsx';
import { UniversalOmnibox } from '../omnibox/UniversalOmnibox.tsx';
import {
  AccountPopoverMenu,
  AmberPreviewRibbon,
  ContextTitlePopover,
  ShortcutsReferenceModal,
  ToastStack,
} from './ShellOverlays.tsx';
import {
  applyThemeToDocument,
  confirmPopover,
  escStack,
  getCsrfNonce,
  navigateWithTransition,
  rovingControls,
  sheetHistory,
  shellBus,
  shortcutDispatcher,
  toastQueue,
  type DockOpenRequest,
  type ShellBootstrap,
  type ToastItem,
} from '../shared/runtime.ts';

export interface PlatformShellProps {
  bootstrap: ShellBootstrap;
}

const SPACE_META: Record<ShellSpaceId, { label: string }> = {
  portal: { label: '公开门户' },
  learn: { label: '学习空间' },
  teach: { label: '教学与共创' },
  govern: { label: '平台治理' },
};

function DockBodyContent({
  req,
  signal,
}: {
  req: DockOpenRequest;
  signal: AbortSignal | null;
}) {
  const customMountRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const mount = customMountRef.current;
    if (!mount) return;
    mount.innerHTML = '';
    if (req.htmlNode) {
      mount.appendChild(req.htmlNode);
      return;
    }
    if (typeof req.render === 'function') {
      const activeSignal = signal ?? new AbortController().signal;
      void req.render(mount, activeSignal);
    }
  }, [req, signal]);

  if (req.url) {
    return (
      <iframe
        title={req.title}
        src={req.url}
        style={{ border: 0, width: '100%', height: '100%', flex: 1 }}
      />
    );
  }
  if (req.htmlNode || typeof req.render === 'function') {
    return <div ref={customMountRef} style={{ display: 'flex', flexDirection: 'column', gap: 12 }} />;
  }
  return <div dangerouslySetInnerHTML={{ __html: req.html || '' }} />;
}

export function PlatformShell({ bootstrap }: PlatformShellProps) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(
    () => document.documentElement.dataset.xjSpine === 'collapsed',
  );
  const [narrowViewport, setNarrowViewport] = useState<boolean>(() => window.innerWidth < 1024);
  const [omniboxOpen, setOmniboxOpen] = useState(false);
  const [omniboxPrefix, setOmniboxPrefix] = useState('');
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [contextMenuOpen, setContextMenuOpen] = useState(false);
  const [shortcutsModalOpen, setShortcutsModalOpen] = useState(false);
  const [dockState, setDockState] = useState<{ req: DockOpenRequest; signal: AbortSignal | null } | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [previewStudent, setPreviewStudent] = useState<boolean>(bootstrap.isPreviewStudent);
  const [previewScopeMismatch, setPreviewScopeMismatch] = useState<boolean>(bootstrap.previewScopeMismatch);

  const accountPopoverRef = useRef<HTMLDivElement | null>(null);
  const contextPopoverRef = useRef<HTMLDivElement | null>(null);

  const pushToast = useCallback(
    (
      messageOrOpts:
        | string
        | (ToastOptions & { message?: string; title?: string; duration?: number }),
      opts?: ToastOptions,
    ) => {
      if (messageOrOpts && typeof messageOrOpts === 'object') {
        const text = String(messageOrOpts.message ?? messageOrOpts.title ?? '');
        const merged: ToastOptions = {
          variant: messageOrOpts.variant,
          durationMs: messageOrOpts.durationMs ?? messageOrOpts.duration,
          dedupeKey: messageOrOpts.dedupeKey,
          actionLabel: messageOrOpts.actionLabel,
          onAction: messageOrOpts.onAction,
        };
        return toastQueue.push(text, merged);
      }
      return toastQueue.push(String(messageOrOpts ?? ''), opts);
    },
    [],
  );

  const previewMachine = useMemo(
    () =>
      new PreviewMachine(bootstrap.isPreviewStudent, bootstrap.previewScopeMismatch, {
        bus: shellBus,
        getCsrfNonce,
        onNavigate: (href, dir) => navigateWithTransition(href, dir),
        onToast: (msg, variant) => {
          toastQueue.push(msg, { variant: variant || 'info' });
        },
        onStateChange: (active, mismatch) => {
          setPreviewStudent(active);
          setPreviewScopeMismatch(mismatch);
        },
      }),
    [bootstrap.isPreviewStudent, bootstrap.previewScopeMismatch],
  );

  const syncSpineDom = useCallback((collapsed: boolean) => {
    const shell = document.querySelector<HTMLElement>('[data-xj-shell]');
    const spine = document.getElementById('xj-left-spine');
    document.documentElement.dataset.xjSpine = collapsed ? 'collapsed' : 'expanded';
    if (shell) {
      shell.dataset.s1Collapsed = collapsed ? 'true' : 'false';
      shell.dataset.animatingSidebar = 'true';
      window.setTimeout(() => {
        shell.dataset.animatingSidebar = 'false';
      }, 220);
    }
    if (spine) {
      const isNarrow = window.innerWidth < 1024;
      spine.dataset.collapsed = collapsed ? 'true' : 'false';
      spine.dataset.mobileOpen = isNarrow && !collapsed ? 'true' : 'false';
      if (collapsed) {
        spine.setAttribute('aria-hidden', 'true');
        (spine as any).inert = true;
      } else {
        spine.removeAttribute('aria-hidden');
        (spine as any).inert = false;
      }
    }
    try {
      sessionStorage.setItem('xj:spine:collapsed', collapsed ? '1' : '0');
    } catch {
      return;
    }
  }, []);

  const toggleSidebar = useCallback(
    (force?: boolean, source: 'manual' | 'auto' = 'manual') => {
      setSidebarCollapsed((prev) => {
        const next = typeof force === 'boolean' ? force : !prev;
        syncSpineDom(next);
        shellBus.publish({ type: 'spine.collapsed', collapsed: next });
        if (source === 'manual') {
          window.dispatchEvent(new CustomEvent('xj:sidebar-manual-toggle', { detail: { collapsed: next } }));
        }
        return next;
      });
    },
    [syncSpineDom],
  );

  const applyDockOpenDom = useCallback(
    (req: DockOpenRequest, signal: AbortSignal | null) => {
      const shell = document.querySelector<HTMLElement>('[data-xj-shell]');
      const dock = document.getElementById('xj-dock');
      const resizer = document.getElementById('xj-resizer');
      setDockState({ req, signal });
      if (shell) shell.dataset.dockOpen = 'true';
      if (dock) {
        dock.dataset.open = 'true';
        dock.dataset.dockMode = req.mode || 'companion';
        dock.removeAttribute('aria-hidden');
        (dock as any).inert = false;
        const savedWidth = readDockWidth(req.mode || 'companion');
        if (savedWidth) {
          dock.style.setProperty('--xj-dock-width', `${savedWidth}px`);
        } else {
          dock.style.removeProperty('--xj-dock-width');
        }
      }
      if (resizer) resizer.hidden = false;
      if (window.innerWidth < 1280 && window.innerWidth >= 1024) {
        toggleSidebar(true, 'auto');
      }
    },
    [toggleSidebar],
  );

  const applyDockCloseDom = useCallback(() => {
    const shell = document.querySelector<HTMLElement>('[data-xj-shell]');
    const dock = document.getElementById('xj-dock');
    const resizer = document.getElementById('xj-resizer');
    setDockState(null);
    if (shell) shell.dataset.dockOpen = 'false';
    if (dock) {
      dock.dataset.open = 'false';
      dock.setAttribute('aria-hidden', 'true');
      (dock as any).inert = true;
    }
    if (resizer) resizer.hidden = true;
  }, []);

  const openSheet = useCallback((req: SheetDescriptor) => {
    return sheetHistory.open(req);
  }, []);

  const closeSheet = useCallback(() => {
    sheetHistory.close();
  }, []);

  const togglePreview = useCallback(() => {
    void previewMachine.toggle();
  }, [previewMachine]);

  const navigateSpace = useCallback(
    (targetSpace: ShellSpaceId): boolean => {
      const sp = bootstrap.availableSpaces.find((s) => s.id === targetSpace);
      if (!sp?.href) return false;
      try {
        sessionStorage.setItem(
          `xj:last-route:${bootstrap.space}`,
          window.location.pathname + window.location.search,
        );
      } catch {
        void 0;
      }
      let dest = sp.href;
      try {
        const lastRoute = sessionStorage.getItem(`xj:last-route:${targetSpace}`);
        const safeLast = safeInternalPath(lastRoute);
        if (safeLast) dest = safeLast;
      } catch {
        void 0;
      }
      navigateWithTransition(dest, 'space');
      return true;
    },
    [bootstrap.availableSpaces, bootstrap.space],
  );

  useEffect(() => {
    syncSpineDom(sidebarCollapsed);
    const currentHref = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    const restoreScroll = consumeRestoreScroll(currentHref);
    if (restoreScroll !== null) {
      const stage = document.getElementById('main-content');
      if (stage) stage.scrollTop = restoreScroll;
    }
  }, []);

  useEffect(() => {
    return toastQueue.subscribe(setToasts);
  }, []);

  useEffect(() => {
    const unbindSheet = sheetHistory.bind({
      onOpen: (req, signal) => applyDockOpenDom(req, signal),
      onClose: () => applyDockCloseDom(),
    });
    const disposeControls = rovingControls.mount();
    const actionRouter = new ActionRouter({
      sheets: sheetHistory,
      confirm: confirmPopover,
      toasts: toastQueue,
      preview: previewMachine,
      controls: rovingControls,
      getCsrfNonce,
      onOpenOmnibox: (prefix) => {
        setOmniboxPrefix(prefix);
        setOmniboxOpen(true);
      },
      onToggleSidebar: () => toggleSidebar(),
      onToggleAccountMenu: () => setAccountMenuOpen((v) => !v),
      onToggleContextMenu: () => setContextMenuOpen((v) => !v),
    });
    const disposeActions = actionRouter.mount();

    (window as any).XJ_SHELL = {
      bus: shellBus,
      escStack,
      shortcuts: shortcutDispatcher,
      actions: actionRouter,
      controls: rovingControls,
      sheets: sheetHistory,
      preview: previewMachine,
      openOmnibox: (prefix = '') => {
        setOmniboxPrefix(prefix);
        setOmniboxOpen(true);
      },
      toggleSidebar,
      openSheet,
      openDock: openSheet,
      closeSheet,
      closeDock: closeSheet,
      toast: pushToast,
      confirm: (opts: ConfirmPopoverOptions | string) =>
        confirmPopover.open(typeof opts === 'string' ? { message: opts } : opts),
      togglePreview,
      enterPreview: (href?: string) => previewMachine.enter(href),
      exitPreview: (opts?: { returnToOrigin?: boolean; stayInPlace?: boolean }) => previewMachine.exit(opts),
      buildTeacherDeepLink,
      navigate: navigateWithTransition,
      hydrateControls: (root?: ParentNode) => rovingControls.hydrateAll(root),
    };

    (window as any).xjOpenRowDrawer = (config: any, rowEl?: HTMLElement | null) => {
      if (!config || typeof config !== 'object') return;
      const esc = (s: unknown) =>
        String(s == null ? '' : s)
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;');
      const parts: string[] = [];
      if (Array.isArray(config.fields) && config.fields.length) {
        parts.push(
          `<dl class="xj-s3-kv">${config.fields
            .map((pair: [string, string]) => `<dt>${esc(pair[0])}</dt><dd>${esc(pair[1] || '—')}</dd>`)
            .join('')}</dl>`,
        );
      }
      openSheet({
        sheetId: config.sheetId || 'row-detail',
        sheetKey: config.sheetKey || rowEl?.dataset?.xjSheetKey || undefined,
        mode: config.mode || 'companion',
        title: config.title || '详情',
        subtitle: config.summary || config.subtitle || '',
        html: config.htmlNode ? undefined : parts.join('') || (config.html || ''),
        htmlNode: config.htmlNode || null,
        actions: Array.isArray(config.actions) ? config.actions : undefined,
        sourceRowEl: rowEl || null,
        triggerEl: rowEl || undefined,
      });
    };
    (window as any).xjCloseRowDrawer = closeSheet;
    (window as any).xjHydrateSelects = (root?: ParentNode) => rovingControls.hydrateAll(root);

    void sheetHistory.hydrateFromUrl();

    const onSetSidebarCollapsed = (event: Event) => {
      const detail = (event as CustomEvent<{ collapsed?: boolean; source?: 'manual' | 'auto' }>)?.detail;
      if (typeof detail?.collapsed === 'boolean') {
        toggleSidebar(detail.collapsed, detail.source ?? 'auto');
      }
    };
    window.addEventListener('xj:set-sidebar-collapsed', onSetSidebarCollapsed);

    return () => {
      window.removeEventListener('xj:set-sidebar-collapsed', onSetSidebarCollapsed);
      unbindSheet();
      disposeActions();
      disposeControls();
    };
  }, [applyDockCloseDom, applyDockOpenDom, closeSheet, openSheet, previewMachine, pushToast, togglePreview, toggleSidebar]);

  useEffect(() => {
    const disconnectBus = shellBus.connect();
    const unsubBus = shellBus.subscribe((msg) => {
      if (msg.type === 'theme') {
        applyThemeToDocument(msg.appearance, msg.palette, msg.motion);
      } else if (msg.type === 'spine.collapsed' && typeof msg.collapsed === 'boolean') {
        setSidebarCollapsed(msg.collapsed);
        syncSpineDom(msg.collapsed);
      } else if (msg.type === 'mirror.preview.toggled' && typeof msg.previewActive === 'boolean') {
        previewMachine.syncExternal(msg.previewActive);
      }
    });

    if (bootstrap.authed && bootstrap.title && !window.location.pathname.startsWith('/login')) {
      recordRecentEntity({
        id: `${bootstrap.space}:${window.location.pathname}`,
        kind: bootstrap.dojoRef ? 'course' : 'page',
        title: bootstrap.title,
        subtitle: bootstrap.dojoName || SPACE_META[bootstrap.space]?.label,
        href: window.location.pathname + window.location.search,
        space: bootstrap.space,
      });
    }

    const onResize = () => {
      const narrow = window.innerWidth < 1024;
      setNarrowViewport(narrow);
      const spine = document.getElementById('xj-left-spine');
      if (spine && narrow) {
        spine.dataset.mobileOpen = 'false';
      }
    };
    window.addEventListener('resize', onResize, { passive: true });

    const stage = document.getElementById('main-content');
    const header = document.getElementById('xj-sticky-header');
    const onScroll = () => {
      if (!stage || !header) return;
      header.classList.toggle('is-scrolled', stage.scrollTop > 8);
    };
    stage?.addEventListener('scroll', onScroll, { passive: true });
    onScroll();

    const spineBody = document.querySelector<HTMLElement>('.xj-s1-body');
    const savedScroll = Number(sessionStorage.getItem('xj:spine:scroll') || '0');
    if (spineBody && savedScroll > 0) {
      spineBody.scrollTop = savedScroll;
    }

    const onPageHide = () => {
      try {
        if (spineBody) sessionStorage.setItem('xj:spine:scroll', String(spineBody.scrollTop));
        sessionStorage.setItem(
          'xj:nav:snapshot',
          JSON.stringify({
            spineCollapsed: document.documentElement.dataset.xjSpine === 'collapsed',
            spineScrollTop: spineBody?.scrollTop || 0,
            lastRoute: window.location.pathname + window.location.search,
            ts: Date.now(),
          }),
        );
      } catch {
        return;
      }
    };
    window.addEventListener('pagehide', onPageHide);

    const onHash = () => {
      const target = parseXjHash(window.location.hash);
      if (!target) return;
      locateAndPulseAnchor(target);
      if (target.panel) {
        window.dispatchEvent(new CustomEvent('xj:anchor-panel', { detail: target }));
      }
    };
    onHash();
    window.addEventListener('hashchange', onHash);

    const onRuntimeMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return;
      if (event.data && typeof event.data === 'object' && event.data.type === 'xj:runtime-escape') {
        const headerBtn = Array.from(
          document.querySelectorAll<HTMLElement>('#xj-sticky-header button, #xj-sticky-header a'),
        ).find((el) => el.offsetParent !== null && !el.hasAttribute('disabled'));
        headerBtn?.focus();
        pushToast('已退出终端键盘捕获', { variant: 'info', durationMs: 1800 });
      }
    };
    window.addEventListener('message', onRuntimeMessage);

    return () => {
      disconnectBus();
      unsubBus();
      window.removeEventListener('resize', onResize);
      stage?.removeEventListener('scroll', onScroll);
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('hashchange', onHash);
      window.removeEventListener('message', onRuntimeMessage);
    };
  }, [bootstrap, previewMachine, pushToast, syncSpineDom]);

  useEffect(() => {
    const resizer = document.getElementById('xj-resizer');
    const shell = document.querySelector<HTMLElement>('[data-xj-shell]');
    const dock = document.getElementById('xj-dock');
    if (!resizer || !shell || !dock) return;

    const onPointerDown = (startEvent: PointerEvent) => {
      startEvent.preventDefault();
      resizer.setPointerCapture?.(startEvent.pointerId);
      shell.dataset.resizing = 'true';
      const mode = (dock.dataset.dockMode as 'companion' | 'canvas' | 'lab') || 'companion';
      const minW = mode === 'companion' ? 360 : window.innerWidth >= 1280 ? 400 : 380;
      const maxW = Math.max(minW, window.innerWidth - 360);
      let rafPending = false;
      let latestWidth = dock.getBoundingClientRect().width;

      const onMove = (moveEvent: PointerEvent) => {
        latestWidth = Math.min(maxW, Math.max(minW, window.innerWidth - moveEvent.clientX));
        if (rafPending) return;
        rafPending = true;
        requestAnimationFrame(() => {
          rafPending = false;
          dock.style.setProperty('--xj-dock-width', `${Math.round(latestWidth)}px`);
        });
      };

      const onUp = () => {
        shell.dataset.resizing = 'false';
        writeDockWidth(mode, latestWidth);
        shellBus.publish({ type: 'dock.width', dockMode: mode, dockWidth: Math.round(latestWidth) });
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
      };

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    };

    resizer.addEventListener('pointerdown', onPointerDown);
    return () => resizer.removeEventListener('pointerdown', onPointerDown);
  }, []);

  useEffect(() => {
    shortcutDispatcher.register({
      omnibox: () => {
        setOmniboxPrefix('');
        setOmniboxOpen((v) => !v);
        return true;
      },
      toggleSidebar: () => {
        toggleSidebar();
        return true;
      },
      toggleDock: () => {
        if (dockState) {
          closeSheet();
        } else {
          window.dispatchEvent(new CustomEvent('xj:toggle-dock'));
        }
        return true;
      },
      switchSpaceLearning: () => navigateSpace('learn'),
      switchSpaceTeaching: () => navigateSpace('teach'),
      switchSpaceAdmin: () => navigateSpace('govern'),
      openShortcuts: () => {
        setShortcutsModalOpen((v) => !v);
        return true;
      },
      newConversation: () => {
        if (bootstrap.space === 'teach') {
          navigateWithTransition(buildTeacherDeepLink({ intent: 'general' }), 'forward');
          return true;
        }
        window.dispatchEvent(new CustomEvent('xj:open-tutor-new'));
        return true;
      },
      escapeTerminalOrFocusComposer: () => {
        const headerBtn = Array.from(
          document.querySelectorAll<HTMLElement>('#xj-sticky-header button, #xj-sticky-header a'),
        ).find((el) => el.offsetParent !== null && !el.hasAttribute('disabled'));
        headerBtn?.focus();
        return true;
      },
      toggleTutor: () => {
        window.dispatchEvent(new CustomEvent('xj:toggle-tutor'));
        return true;
      },
      toggleMirrorPreview: () => {
        if (!bootstrap.isTeacher && !bootstrap.isAdmin) return false;
        togglePreview();
        return true;
      },
    });

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
        escStack.dispatch(event);
        return;
      }
      shortcutDispatcher.dispatch(event);
    };

    document.addEventListener('keydown', onKeyDown, true);
    return () => document.removeEventListener('keydown', onKeyDown, true);
  }, [bootstrap, closeSheet, dockState, navigateSpace, togglePreview, toggleSidebar]);

  useEffect(() => {
    if (!dockState) return;
    return escStack.push('split-dock', ESCAPE_LEVEL.SPLIT_DOCK, () => {
      closeSheet();
      return true;
    });
  }, [dockState, closeSheet]);

  useEffect(() => {
    if (!accountMenuOpen) return;
    const unsubEsc = escStack.push('account-menu', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
      setAccountMenuOpen(false);
      return true;
    });
    const onOutside = (e: MouseEvent) => {
      const toggleBtn = document.getElementById('product-account-toggle');
      if (
        accountPopoverRef.current &&
        !accountPopoverRef.current.contains(e.target as Node) &&
        (!toggleBtn || !toggleBtn.contains(e.target as Node))
      ) {
        setAccountMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onOutside, true);
    return () => {
      unsubEsc();
      document.removeEventListener('pointerdown', onOutside, true);
    };
  }, [accountMenuOpen]);

  useEffect(() => {
    if (!contextMenuOpen) return;
    const unsubEsc = escStack.push('context-menu', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
      setContextMenuOpen(false);
      return true;
    });
    const onOutside = (e: MouseEvent) => {
      if (contextPopoverRef.current && !contextPopoverRef.current.contains(e.target as Node)) {
        setContextMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onOutside, true);
    return () => {
      unsubEsc();
      document.removeEventListener('pointerdown', onOutside, true);
    };
  }, [contextMenuOpen]);

  useEffect(() => {
    if (!shortcutsModalOpen) return;
    return escStack.push('shortcuts-modal', ESCAPE_LEVEL.MODAL_OR_DRAWER, () => {
      setShortcutsModalOpen(false);
      return true;
    });
  }, [shortcutsModalOpen]);

  const s1LiveSlot = document.getElementById('xj-s1-live-slot');
  const headerLiveSlot = document.getElementById('xj-header-live-slot');
  const accountSlot = document.getElementById('xj-account-popover-slot');
  const contextSlot = document.getElementById('xj-context-popover-slot');
  const previewRibbonSlot = document.getElementById('xj-preview-ribbon-slot');
  const dockEl = document.getElementById('xj-dock');
  const dockCompact = sidebarCollapsed || narrowViewport;
  const dockRequest = dockState?.req ?? null;

  return (
    <>
      {previewRibbonSlot &&
        (previewStudent || previewScopeMismatch) &&
        createPortal(
          <AmberPreviewRibbon
            active={previewStudent}
            scopeMismatch={previewScopeMismatch}
            onExitStay={() => void previewMachine.exit({ returnToOrigin: false })}
            onExitReturn={() => void previewMachine.exit({ returnToOrigin: true })}
          />,
          previewRibbonSlot,
        )}

      {!dockCompact &&
        s1LiveSlot &&
        createPortal(
          <LiveActivityPill
            authed={bootstrap.authed}
            compact={false}
            initialSnapshot={bootstrap.liveSummary}
            onNotify={(m) => pushToast(m, { variant: 'info' })}
          />,
          s1LiveSlot,
        )}

      {dockCompact &&
        headerLiveSlot &&
        createPortal(
          <LiveActivityPill
            authed={bootstrap.authed}
            compact={true}
            initialSnapshot={bootstrap.liveSummary}
            onNotify={(m) => pushToast(m, { variant: 'info' })}
          />,
          headerLiveSlot,
        )}

      {accountMenuOpen &&
        accountSlot &&
        createPortal(
          <AccountPopoverMenu
            popoverRef={accountPopoverRef}
            bootstrap={bootstrap}
            previewStudent={previewStudent}
            onOpenShortcuts={() => {
              setAccountMenuOpen(false);
              setShortcutsModalOpen(true);
            }}
            onTogglePreview={() => {
              setAccountMenuOpen(false);
              togglePreview();
            }}
          />,
          accountSlot,
        )}

      {contextMenuOpen &&
        contextSlot &&
        createPortal(
          <ContextTitlePopover
            popoverRef={contextPopoverRef}
            bootstrap={bootstrap}
            onCopied={() => pushToast('已复制语义锚点深链', { variant: 'success' })}
            onClose={() => setContextMenuOpen(false)}
          />,
          contextSlot,
        )}

      {dockRequest &&
        dockEl &&
        createPortal(
          <>
            <div className="xj-s3-header">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                <button
                  type="button"
                  className="xj-icon-btn xj-icon-btn-sm"
                  aria-label="关闭侧栏抽屉"
                  onClick={closeSheet}
                >
                  <X size={16} />
                </button>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: 14, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {dockRequest.title}
                  </div>
                  {dockRequest.subtitle && (
                    <div style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {dockRequest.subtitle}
                    </div>
                  )}
                </div>
              </div>
            </div>
            <div className="xj-s3-body" style={{ padding: dockRequest.url ? 0 : 16 }}>
              <DockBodyContent req={dockRequest} signal={dockState?.signal ?? null} />
            </div>
            {Array.isArray(dockRequest.actions) && dockRequest.actions.length > 0 && (
              <div className="xj-s3-footer">
                {dockRequest.actions.map((act, idx) => {
                  const variantCls = act.danger
                    ? 'xj-btn-danger'
                    : act.primary
                      ? 'xj-btn-primary'
                      : 'xj-btn-secondary';
                  if (act.href) {
                    return (
                      <a key={act.id || idx} className={`xj-btn ${variantCls} xj-btn-md`} href={act.href}>
                        {act.label}
                      </a>
                    );
                  }
                  return (
                    <button
                      key={act.id || idx}
                      type="button"
                      className={`xj-btn ${variantCls} xj-btn-md`}
                      onClick={() => void act.onClick?.()}
                    >
                      {act.label}
                    </button>
                  );
                })}
              </div>
            )}
          </>,
          dockEl,
        )}

      <UniversalOmnibox
        open={omniboxOpen}
        initialPrefix={omniboxPrefix}
        bootstrap={bootstrap}
        onClose={() => setOmniboxOpen(false)}
        onToggleSidebar={() => toggleSidebar()}
        onTogglePreview={bootstrap.isTeacher || bootstrap.isAdmin ? togglePreview : undefined}
      />

      {shortcutsModalOpen && <ShortcutsReferenceModal onClose={() => setShortcutsModalOpen(false)} />}

      <ToastStack
        toasts={toasts}
        onDismiss={(id) => toastQueue.dismiss(id)}
        onPause={(id) => toastQueue.pause(id)}
        onResume={(id) => toastQueue.resume(id)}
      />
    </>
  );
}
