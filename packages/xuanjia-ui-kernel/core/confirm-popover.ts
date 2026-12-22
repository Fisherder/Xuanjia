import { ESCAPE_LEVEL, type EscLifoStack } from './esc-lifo.ts';

export interface ConfirmPopoverOptions {
  anchor?: HTMLElement | null;
  title?: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: 'danger' | 'primary';
}

export class ConfirmPopoverController {
  private activeEl: HTMLElement | null = null;
  private activeResolve: ((confirmed: boolean) => void) | null = null;
  private activeAnchor: HTMLElement | null = null;
  private cleanupFns: Array<() => void> = [];
  private escStack: EscLifoStack;

  constructor(escStack: EscLifoStack) {
    this.escStack = escStack;
  }

  open(options: ConfirmPopoverOptions): Promise<boolean> {
    this.close(false);
    if (typeof document === 'undefined') return Promise.resolve(false);

    return new Promise<boolean>((resolve) => {
      this.activeResolve = resolve;
      this.activeAnchor = options.anchor ?? (document.activeElement as HTMLElement | null);

      const pop = document.createElement('div');
      pop.className = 'xj-popover xj-confirm-popover';
      pop.setAttribute('role', 'alertdialog');
      pop.setAttribute('aria-modal', 'false');
      pop.dataset.testid = 'xj-confirm-popover';

      if (options.title) {
        const h = document.createElement('p');
        h.className = 'xj-confirm-popover-title';
        h.textContent = options.title;
        pop.appendChild(h);
      }

      const msg = document.createElement('p');
      msg.className = 'xj-confirm-popover-message';
      msg.textContent = options.message;
      pop.appendChild(msg);

      const actions = document.createElement('div');
      actions.className = 'xj-confirm-popover-actions';

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'xj-btn xj-btn-ghost xj-btn-sm';
      cancelBtn.textContent = options.cancelLabel || '取消';
      cancelBtn.addEventListener('click', () => this.close(false));

      const confirmBtn = document.createElement('button');
      confirmBtn.type = 'button';
      confirmBtn.className = `xj-btn ${options.tone === 'primary' ? 'xj-btn-primary' : 'xj-btn-danger'} xj-btn-sm`;
      confirmBtn.textContent = options.confirmLabel || '确认';
      confirmBtn.addEventListener('click', () => this.close(true));

      actions.append(cancelBtn, confirmBtn);
      pop.appendChild(actions);
      document.body.appendChild(pop);
      this.activeEl = pop;

      this.positionPopover(pop, this.activeAnchor);

      const unsubEsc = this.escStack.push('xj-confirm-popover', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
        this.close(false);
        return true;
      });
      const onOutside = (event: Event) => {
        const target = event.target as Node | null;
        if (!target) return;
        if (pop.contains(target) || (this.activeAnchor && this.activeAnchor.contains(target))) return;
        this.close(false);
      };
      const onResizeOrScroll = () => {
        if (this.activeEl) this.positionPopover(this.activeEl, this.activeAnchor);
      };
      document.addEventListener('pointerdown', onOutside, true);
      window.addEventListener('resize', onResizeOrScroll, { passive: true });
      window.addEventListener('scroll', onResizeOrScroll, { capture: true, passive: true });

      this.cleanupFns = [
        unsubEsc,
        () => document.removeEventListener('pointerdown', onOutside, true),
        () => window.removeEventListener('resize', onResizeOrScroll),
        () => window.removeEventListener('scroll', onResizeOrScroll, true),
      ];

      requestAnimationFrame(() => {
        if (options.tone === 'primary') confirmBtn.focus();
        else cancelBtn.focus();
      });
    });
  }

  close(confirmed: boolean): void {
    const resolve = this.activeResolve;
    const anchor = this.activeAnchor;
    this.activeResolve = null;
    this.activeAnchor = null;

    for (const fn of this.cleanupFns) {
      try {
        fn();
      } catch {
        continue;
      }
    }
    this.cleanupFns = [];

    if (this.activeEl) {
      this.activeEl.remove();
      this.activeEl = null;
    }

    if (anchor?.isConnected) {
      anchor.focus();
    }

    resolve?.(confirmed);
  }

  private positionPopover(pop: HTMLElement, anchor: HTMLElement | null): void {
    const popRect = pop.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    if (!anchor || !anchor.isConnected) {
      pop.style.left = `${Math.max(12, Math.round((vw - popRect.width) / 2))}px`;
      pop.style.top = `${Math.max(12, Math.round((vh - popRect.height) / 3))}px`;
      return;
    }
    const rect = anchor.getBoundingClientRect();
    let top = rect.bottom + 8;
    if (top + popRect.height > vh - 12 && rect.top - popRect.height - 8 >= 12) {
      top = rect.top - popRect.height - 8;
    }
    let left = rect.right - popRect.width;
    if (left < 12) left = Math.max(12, rect.left);
    if (left + popRect.width > vw - 12) left = Math.max(12, vw - popRect.width - 12);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }
}
