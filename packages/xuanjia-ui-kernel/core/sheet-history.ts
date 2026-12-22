export interface SheetActionItem {
  id?: string;
  label: string;
  primary?: boolean;
  danger?: boolean;
  href?: string;
  onClick?: () => void | Promise<void>;
}

export interface SheetDescriptor {
  sheetId?: string;
  sheetKey?: string;
  mode: 'companion' | 'canvas' | 'lab';
  title: string;
  subtitle?: string;
  html?: string;
  htmlNode?: HTMLElement | null;
  url?: string;
  render?: (mount: HTMLElement, signal: AbortSignal) => void | Promise<void>;
  actions?: SheetActionItem[];
  sourceRowEl?: HTMLElement | null;
  triggerEl?: HTMLElement | null;
  syncUrl?: boolean;
  renderKey?: string;
  payload?: Record<string, any>;
}

export type SheetHydrator = (sheetKey: string, signal: AbortSignal) => SheetDescriptor | Promise<SheetDescriptor | null> | null;

export class SheetHistoryController {
  private registry = new Map<string, SheetHydrator>();
  private activeController: AbortController | null = null;
  private activeSourceRow: HTMLElement | null = null;
  private activeTrigger: HTMLElement | null = null;
  private onOpenCallback: ((req: SheetDescriptor, signal: AbortSignal) => void) | null = null;
  private onCloseCallback: (() => void) | null = null;

  bind(handlers: {
    onOpen: (req: SheetDescriptor, signal: AbortSignal) => void;
    onClose: () => void;
  }): () => void {
    this.onOpenCallback = handlers.onOpen;
    this.onCloseCallback = handlers.onClose;
    const onPopState = () => {
      void this.hydrateFromUrl();
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('popstate', onPopState);
      return () => window.removeEventListener('popstate', onPopState);
    }
    return () => {};
  }

  register(sheetId: string, hydrator: SheetHydrator): () => void {
    this.registry.set(sheetId, hydrator);
    return () => {
      this.registry.delete(sheetId);
    };
  }

  open(desc: SheetDescriptor, options: { pushHistory?: boolean } = {}): AbortSignal {
    this.abortPending();
    this.clearSourceRowSelection();

    const controller = new AbortController();
    this.activeController = controller;
    this.activeSourceRow = desc.sourceRowEl ?? null;
    this.activeTrigger = desc.triggerEl ?? (typeof document !== 'undefined' ? (document.activeElement as HTMLElement | null) : null);

    if (this.activeSourceRow) {
      this.activeSourceRow.classList.add('is-selected');
      this.activeSourceRow.dataset.selected = 'true';
    }

    if (desc.syncUrl !== false && desc.sheetId && typeof window !== 'undefined' && typeof history !== 'undefined') {
      try {
        const nextUrl = new URL(window.location.href);
        nextUrl.searchParams.set('sheet', desc.sheetId);
        if (desc.sheetKey) nextUrl.searchParams.set('sheet_key', desc.sheetKey);
        else nextUrl.searchParams.delete('sheet_key');
        const targetHref = `${nextUrl.pathname}${nextUrl.search}${nextUrl.hash}`;
        const currentHref = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        if (targetHref !== currentHref) {
          const state = { ...(history.state || {}), xjSheet: { sheetId: desc.sheetId, sheetKey: desc.sheetKey || '' } };
          if (options.pushHistory !== false) history.pushState(state, '', targetHref);
          else history.replaceState(state, '', targetHref);
        }
      } catch {
        void 0;
      }
    }

    this.onOpenCallback?.(desc, controller.signal);
    return controller.signal;
  }

  close(options: { restoreFocus?: boolean; syncUrl?: boolean } = {}): void {
    this.abortPending();
    this.clearSourceRowSelection();

    if (options.syncUrl !== false && typeof window !== 'undefined' && typeof history !== 'undefined') {
      try {
        const nextUrl = new URL(window.location.href);
        if (nextUrl.searchParams.has('sheet') || nextUrl.searchParams.has('sheet_key')) {
          nextUrl.searchParams.delete('sheet');
          nextUrl.searchParams.delete('sheet_key');
          const cleanHref = `${nextUrl.pathname}${nextUrl.search}${nextUrl.hash}`;
          const nextState = { ...(history.state || {}) };
          delete nextState.xjSheet;
          history.replaceState(nextState, '', cleanHref);
        }
      } catch {
        void 0;
      }
    }

    this.onCloseCallback?.();

    if (options.restoreFocus !== false && this.activeTrigger?.isConnected) {
      this.activeTrigger.focus();
    }
    this.activeTrigger = null;
  }

  async hydrateFromUrl(): Promise<boolean> {
    if (typeof window === 'undefined') return false;
    const params = new URLSearchParams(window.location.search);
    const sheetId = params.get('sheet');
    const sheetKey = params.get('sheet_key') || '';
    if (!sheetId) {
      this.close({ restoreFocus: false, syncUrl: false });
      return false;
    }
    const hydrator = this.registry.get(sheetId);
    if (!hydrator) return false;
    this.abortPending();
    const controller = new AbortController();
    this.activeController = controller;
    try {
      const desc = await hydrator(sheetKey, controller.signal);
      if (controller.signal.aborted || !desc) return false;
      this.open({ ...desc, sheetId, sheetKey, syncUrl: false }, { pushHistory: false });
      return true;
    } catch {
      return false;
    }
  }

  private abortPending(): void {
    if (this.activeController) {
      this.activeController.abort();
      this.activeController = null;
    }
  }

  private clearSourceRowSelection(): void {
    if (this.activeSourceRow) {
      this.activeSourceRow.classList.remove('is-selected');
      delete this.activeSourceRow.dataset.selected;
      this.activeSourceRow = null;
    }
    if (typeof document !== 'undefined') {
      document.querySelectorAll<HTMLElement>('tr.is-selected[data-xj-drawer-row], tr[data-selected="true"][data-xj-drawer-row]').forEach((row) => {
        row.classList.remove('is-selected');
        delete row.dataset.selected;
      });
    }
  }
}
