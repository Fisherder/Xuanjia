import type { ConfirmPopoverController } from './confirm-popover.ts';
import { isPreviewScopeMismatchResponse, type PreviewMachine } from './preview-machine.ts';
import type { RovingControlsController } from './roving-controls.ts';
import type { SheetDescriptor, SheetHistoryController } from './sheet-history.ts';
import type { ToastOptions, ToastQueue } from './toast-queue.ts';

export interface ActionRouterDeps {
  sheets: SheetHistoryController;
  confirm: ConfirmPopoverController;
  toasts: ToastQueue;
  preview: PreviewMachine;
  controls: RovingControlsController;
  getCsrfNonce?: () => string;
  onOpenOmnibox?: (prefix: string) => void;
  onToggleSidebar?: () => void;
  onToggleAccountMenu?: () => void;
  onToggleContextMenu?: () => void;
}

export type CustomActionHandler = (el: HTMLElement, event: MouseEvent) => void | Promise<void>;

function escapeHtml(raw: string): string {
  return String(raw || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function buildRowDrawerDescriptor(raw: string, rowEl: HTMLElement): SheetDescriptor | null {
  try {
    const config = JSON.parse(raw);
    const parts: string[] = [];
    if (Array.isArray(config.fields) && config.fields.length) {
      parts.push(
        `<dl class="xj-s3-kv">${config.fields
          .map(
            (pair: [string, string]) =>
              `<dt>${escapeHtml(pair[0])}</dt><dd>${escapeHtml(pair[1] || '—')}</dd>`,
          )
          .join('')}</dl>`,
      );
    }
    const actions = Array.isArray(config.actions)
      ? config.actions.map((act: any) => ({
          id: act.id,
          label: String(act.label || '操作'),
          primary: Boolean(act.primary),
          danger: Boolean(act.danger),
          href: act.href,
          onClick: typeof act.onClick === 'function' ? act.onClick : undefined,
        }))
      : undefined;
    return {
      sheetId: config.sheetId || 'row-detail',
      sheetKey: config.sheetKey || rowEl.dataset.xjSheetKey || rowEl.dataset.id || undefined,
      mode: config.mode || 'companion',
      title: config.title || '详情',
      subtitle: config.summary || config.subtitle || '',
      html: parts.join('') || (config.summary ? `<p style="margin:0;color:var(--cgpt-text-secondary)">${escapeHtml(config.summary)}</p>` : ''),
      actions,
      sourceRowEl: rowEl,
      triggerEl: rowEl,
    };
  } catch {
    return null;
  }
}

export class ActionRouter {
  readonly registry = new Map<string, CustomActionHandler>();
  private deps: ActionRouterDeps;
  private boundHandler: ((event: MouseEvent) => void) | null = null;

  constructor(deps: ActionRouterDeps) {
    this.deps = deps;
    this.registerBuiltins();
  }

  register(actionName: string, handler: CustomActionHandler): () => void {
    this.registry.set(actionName, handler);
    return () => {
      this.registry.delete(actionName);
    };
  }

  mount(): () => void {
    if (typeof document === 'undefined') return () => {};
    this.boundHandler = (event: MouseEvent) => {
      void this.handleClick(event);
    };
    document.addEventListener('click', this.boundHandler);
    return () => {
      if (this.boundHandler) {
        document.removeEventListener('click', this.boundHandler);
        this.boundHandler = null;
      }
    };
  }

  private registerBuiltins(): void {
    this.register('dismiss-alert', (el, event) => {
      event.preventDefault();
      const alertEl = el.closest('.xj-alert, .alert');
      const container = alertEl?.closest('.xj-alerts, [data-xj-alerts]');
      alertEl?.remove();
      if (container && container.querySelectorAll('.xj-alert, .alert').length === 0) {
        container.remove();
      }
    });

    this.register('omnibox', (el, event) => {
      event.preventDefault();
      this.deps.onOpenOmnibox?.(el.dataset.xjPrefix || '');
    });

    this.register('toggle-sidebar', (_el, event) => {
      event.preventDefault();
      this.deps.onToggleSidebar?.();
    });

    this.register('account-menu', (_el, event) => {
      event.preventDefault();
      this.deps.onToggleAccountMenu?.();
    });

    this.register('context-menu', (_el, event) => {
      event.preventDefault();
      this.deps.onToggleContextMenu?.();
    });

    this.register('toggle-preview', (el, event) => {
      event.preventDefault();
      void this.deps.preview.toggle(el.getAttribute('href') || el.dataset.xjPreviewHref || undefined);
    });

    this.register('preview:enter', (el, event) => {
      event.preventDefault();
      void this.deps.preview.enter(el.getAttribute('href') || el.dataset.xjPreviewHref || undefined);
    });

    this.register('preview:exit', (el, event) => {
      event.preventDefault();
      const stay = el.dataset.xjPreviewStay === 'true';
      void this.deps.preview.exit({ stayInPlace: stay, returnToOrigin: !stay });
    });

    const openSheetHandler: CustomActionHandler = (el, event) => {
      event.preventDefault();
      const sheetId = el.dataset.xjSheet || el.dataset.xjDockSheet || 'detail';
      const sheetKey = el.dataset.xjSheetKey || el.dataset.dojoRef || '';
      if (sheetId === 'course-health' && sheetKey && typeof (window as any).XJ_STUDIO?.openCourseHealthDrawer === 'function') {
        (window as any).XJ_STUDIO.openCourseHealthDrawer(sheetKey, el.dataset.dojoName || el.dataset.xjSheetSubtitle || '');
        return;
      }
      this.deps.sheets.open({
        sheetId,
        sheetKey: sheetKey || undefined,
        mode: (el.dataset.xjSheetMode || el.dataset.xjDockMode || 'companion') as 'companion' | 'canvas' | 'lab',
        title: el.dataset.xjSheetTitle || el.dataset.xjDockTitle || el.textContent?.trim() || '详情',
        subtitle: el.dataset.xjSheetSubtitle || el.dataset.xjDockSubtitle,
        url: el.dataset.xjSheetUrl || el.dataset.xjDockUrl,
        html: el.dataset.xjSheetHtml || el.dataset.xjDockHtml,
        triggerEl: el,
      });
    };
    this.register('sheet:open', openSheetHandler);
    this.register('open-sheet', openSheetHandler);

    this.register('menu:toggle', (el, event) => {
      event.preventDefault();
      event.stopPropagation();
      this.deps.controls.toggleActionMenu(el, el.dataset.xjMenuTarget || el.dataset.xjMenu);
    });

    this.register('tab:select', (el, event) => {
      event.preventDefault();
      const group = el.dataset.xjTabGroup || '';
      const targetId = el.dataset.xjTabTarget || el.getAttribute('aria-controls') || '';
      if (!targetId) return;
      const scope = group ? document.querySelector(`[data-xj-tab-container="${group}"]`) || document : document;
      scope.querySelectorAll<HTMLElement>(`[data-xj-action="tab:select"]${group ? `[data-xj-tab-group="${group}"]` : ''}`).forEach((tab) => {
        const active = tab === el;
        tab.classList.toggle('is-active', active);
        tab.setAttribute('aria-selected', active ? 'true' : 'false');
        const panelId = tab.dataset.xjTabTarget || tab.getAttribute('aria-controls') || '';
        if (panelId) {
          const panel = document.getElementById(panelId);
          if (panel) {
            panel.hidden = !active;
            panel.classList.toggle('active', active);
            panel.classList.toggle('show', active);
          }
        }
      });
    });

    this.register('toggle-player-dock', (_el, event) => {
      event.preventDefault();
      window.dispatchEvent(new CustomEvent('xj:toggle-tutor'));
    });

    this.register('clipboard:copy', async (el, event) => {
      event.preventDefault();
      const text = el.dataset.xjCopyText || window.location.href;
      try {
        await navigator.clipboard.writeText(text);
        el.dataset.xjState = 'success';
        this.deps.toasts.push(el.dataset.xjSuccessToast || '已复制到剪贴板', { variant: 'success' });
        window.setTimeout(() => {
          if (el.dataset.xjState === 'success') el.dataset.xjState = 'idle';
        }, 1200);
      } catch {
        this.deps.toasts.push('复制失败，请手动复制', { variant: 'error' });
      }
    });

    this.register('confirm', async (el, event) => {
      event.preventDefault();
      const message = el.dataset.xjConfirm || '确认执行此操作？';
      const ok = await this.deps.confirm.open({
        anchor: el,
        message,
        confirmLabel: el.dataset.xjConfirmCta || '确认',
        tone: el.dataset.xjConfirmTone === 'primary' ? 'primary' : 'danger',
      });
      if (ok && el.dataset.xjConfirmHref) {
        window.location.assign(el.dataset.xjConfirmHref);
      }
    });

    this.register('async:mutate', async (el, event) => {
      event.preventDefault();
      await this.executeAsyncMutate(el);
    });
  }

  private async executeAsyncMutate(el: HTMLElement): Promise<void> {
    if (el.dataset.xjState === 'pending') return;
    if (el.dataset.xjConfirm) {
      const ok = await this.deps.confirm.open({
        anchor: el,
        message: el.dataset.xjConfirm,
        confirmLabel: el.dataset.xjConfirmCta || '确认',
        tone: el.dataset.xjConfirmTone === 'primary' ? 'primary' : 'danger',
      });
      if (!ok) return;
    }

    const endpoint = el.dataset.xjEndpoint;
    if (!endpoint) return;
    const method = (el.dataset.xjMethod || 'POST').toUpperCase();
    const prevMinWidth = el.style.minWidth;
    const rect = el.getBoundingClientRect();
    if (rect.width > 0) el.style.minWidth = `${Math.ceil(rect.width)}px`;
    el.dataset.xjState = 'pending';
    el.setAttribute('aria-busy', 'true');

    let removedEl: HTMLElement | null = null;
    let removedParent: ParentNode | null = null;
    let removedNextSibling: ChildNode | null = null;
    const optRemove = el.dataset.xjOptimisticRemove;
    if (optRemove?.startsWith('closest:')) {
      removedEl = el.closest<HTMLElement>(optRemove.slice('closest:'.length));
      if (removedEl?.parentNode) {
        removedParent = removedEl.parentNode;
        removedNextSibling = removedEl.nextSibling;
        removedEl.hidden = true;
      }
    }

    const sendRequest = async () => {
      const headers: Record<string, string> = {
        Accept: 'application/json',
        'Idempotency-Key': typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`,
      };
      const nonce = this.deps.getCsrfNonce?.() || (window as any).init?.csrfNonce || '';
      if (nonce) headers['CSRF-Token'] = nonce;
      if (this.deps.preview.isActive()) headers['X-XJ-Preview'] = 'student';
      let body: string | undefined;
      if (el.dataset.xjPayload) {
        headers['Content-Type'] = 'application/json';
        body = el.dataset.xjPayload;
      }
      const res = await fetch(endpoint, { method, credentials: 'same-origin', headers, body });
      const data = await res.json().catch(() => null);
      return { ok: res.ok, status: res.status, data };
    };

    try {
      let result = await sendRequest();
      if (isPreviewScopeMismatchResponse(result.status, result.data)) {
        const exitAndRetry = await this.deps.confirm.open({
          anchor: el,
          title: '当前处于学生视角预览',
          message: '教研与治理写操作在学生预览下已隔离保护。是否退出预览并立即重试？',
          confirmLabel: '退出预览并重试',
          tone: 'primary',
        });
        if (exitAndRetry) {
          const exited = await this.deps.preview.exit({ stayInPlace: true });
          if (exited) result = await sendRequest();
        }
      }

      if (!result.ok || result.data?.success === false) {
        throw new Error(result.data?.message || result.data?.error || `操作失败 (${result.status})`);
      }

      if (removedEl) removedEl.remove();
      el.dataset.xjState = 'success';
      const isPreviewSim = Boolean(result.data?.previewMode || result.data?.preview);
      const toastOpts: ToastOptions = {
        variant: isPreviewSim ? 'preview' : 'success',
      };
      if (!isPreviewSim && el.dataset.xjUndoEndpoint) {
        const undoEndpoint = el.dataset.xjUndoEndpoint;
        toastOpts.undoLabel = '撤销';
        toastOpts.durationMs = 5000;
        toastOpts.onUndo = () => {
          const headers: Record<string, string> = { Accept: 'application/json' };
          const nonce = this.deps.getCsrfNonce?.() || (window as any).init?.csrfNonce || '';
          if (nonce) headers['CSRF-Token'] = nonce;
          void fetch(undoEndpoint, { method: 'POST', credentials: 'same-origin', headers }).then((r) => {
            if (r.ok && removedEl && removedParent) {
              removedEl.hidden = false;
              removedParent.insertBefore(removedEl, removedNextSibling);
              this.deps.toasts.push('已撤销操作', { variant: 'info' });
            }
          });
        };
      }
      this.deps.toasts.push(
        isPreviewSim ? '镜像预览：操作已仿真，未写入真实数据' : el.dataset.xjSuccessToast || '操作已完成',
        toastOpts,
      );
      window.setTimeout(() => {
        if (el.dataset.xjState === 'success') el.dataset.xjState = 'idle';
      }, 1200);
    } catch (err) {
      if (removedEl) removedEl.hidden = false;
      el.dataset.xjState = 'error';
      this.deps.toasts.push(err instanceof Error ? err.message : '操作失败，请重试', { variant: 'error' });
      window.setTimeout(() => {
        if (el.dataset.xjState === 'error') el.dataset.xjState = 'idle';
      }, 3000);
    } finally {
      el.removeAttribute('aria-busy');
      el.style.minWidth = prevMinWidth;
    }
  }

  private async handleClick(event: MouseEvent): Promise<void> {
    const target = event.target as HTMLElement | null;
    if (!target) return;

    const menuTrigger = target.closest<HTMLElement>('[data-xj-menu]');
    if (menuTrigger && !menuTrigger.dataset.xjAction) {
      event.preventDefault();
      event.stopPropagation();
      this.deps.controls.toggleActionMenu(menuTrigger);
      return;
    }

    const actionEl = target.closest<HTMLElement>(
      '[data-xj-action], #global-search-trigger, #product-account-toggle, [data-xj-dock-url], [data-xj-dock-html]',
    );
    if (actionEl) {
      if (actionEl.id === 'global-search-trigger') {
        await this.registry.get('omnibox')?.(actionEl, event);
        return;
      }
      if (actionEl.id === 'product-account-toggle') {
        await this.registry.get('account-menu')?.(actionEl, event);
        return;
      }
      const actionName = actionEl.dataset.xjAction;
      if (actionName && this.registry.has(actionName)) {
        await this.registry.get(actionName)?.(actionEl, event);
        return;
      }
      if (actionEl.dataset.xjDockUrl || actionEl.dataset.xjDockHtml) {
        await this.registry.get('sheet:open')?.(actionEl, event);
        return;
      }
    }

    if (target.closest('a, button, input, label, summary, details, [role="menu"]')) return;
    const row = target.closest<HTMLTableRowElement>('tr[data-xj-drawer-row]');
    if (row) {
      const raw = row.getAttribute('data-xj-drawer-payload');
      if (raw) {
        const desc = buildRowDrawerDescriptor(raw, row);
        if (desc) this.deps.sheets.open(desc);
      }
    }
  }
}
