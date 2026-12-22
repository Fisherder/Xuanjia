import { ESCAPE_LEVEL, type EscLifoStack } from './esc-lifo.ts';
import { isEditableOrTerminalFocus } from './shortcuts.ts';

const CHECK_SVG =
  '<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 5 5 9-9"/></svg>';

function dispatchDualEvents(el: HTMLElement): void {
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

function submitHostForm(form: HTMLFormElement | null): void {
  if (!form) return;
  if (typeof form.requestSubmit === 'function') {
    try {
      form.requestSubmit();
      return;
    } catch {
      void 0;
    }
  }
  form.submit();
}

export class RovingControlsController {
  private escStack: EscLifoStack;
  private rootObserver: MutationObserver | null = null;
  private openSelectWrap: HTMLElement | null = null;
  private openSelectEscUnsub: (() => void) | null = null;
  private openMenuEl: HTMLElement | null = null;
  private openMenuTrigger: HTMLElement | null = null;
  private openMenuEscUnsub: (() => void) | null = null;
  private cleanupFns: Array<() => void> = [];
  private selectObservers = new WeakMap<HTMLElement, MutationObserver>();

  constructor(escStack: EscLifoStack) {
    this.escStack = escStack;
  }

  mount(): () => void {
    if (typeof document === 'undefined') return () => {};
    this.hydrateAll(document);

    const onPointerDown = (event: Event) => {
      const target = event.target as HTMLElement | null;
      if (this.openSelectWrap && target && !this.openSelectWrap.contains(target)) {
        this.closeActiveSelect(false);
      }
      if (
        this.openMenuEl &&
        target &&
        !this.openMenuEl.contains(target) &&
        (!this.openMenuTrigger || !this.openMenuTrigger.contains(target))
      ) {
        this.closeActiveMenu(false);
      }
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing || event.defaultPrevented) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      if (isEditableOrTerminalFocus(document.activeElement) || isEditableOrTerminalFocus(event.target)) return;

      if (event.key === '/') {
        const search = document.querySelector<HTMLInputElement>(
          '.xj-filter-bar input[type="search"], .xj-search-field input, input[data-xj-page-search]',
        );
        if (search && search.offsetParent !== null) {
          event.preventDefault();
          search.focus();
          search.select?.();
        }
        return;
      }

      const table = document.querySelector<HTMLTableElement>('table.xj-table[data-xj-keyboard-table], table.xj-table');
      if (!table) return;
      const rows = Array.from(table.querySelectorAll<HTMLTableRowElement>('tbody tr')).filter(
        (r) => !r.hidden && r.offsetParent !== null,
      );
      if (rows.length === 0) return;

      const currentIdx = rows.findIndex((r) => r.dataset.xjRowFocus === 'true');
      if (event.key === 'j' || event.key === 'k') {
        event.preventDefault();
        const nextIdx =
          event.key === 'j'
            ? currentIdx < 0
              ? 0
              : Math.min(rows.length - 1, currentIdx + 1)
            : currentIdx <= 0
              ? 0
              : currentIdx - 1;
        rows.forEach((r, idx) => {
          if (idx === nextIdx) r.dataset.xjRowFocus = 'true';
          else delete r.dataset.xjRowFocus;
        });
        rows[nextIdx].scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        return;
      }

      if (currentIdx >= 0 && event.key === 'Enter') {
        const row = rows[currentIdx];
        if (row.hasAttribute('data-xj-drawer-row')) {
          event.preventDefault();
          row.click();
        } else {
          const link = row.querySelector<HTMLElement>('a[href], button');
          if (link) {
            event.preventDefault();
            link.click();
          }
        }
        return;
      }

      if (currentIdx >= 0 && event.key === 'x') {
        const checkbox = rows[currentIdx].querySelector<HTMLInputElement>('input[type="checkbox"]');
        if (checkbox && !checkbox.disabled) {
          event.preventDefault();
          checkbox.checked = !checkbox.checked;
          dispatchDualEvents(checkbox);
        }
      }
    };

    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('keydown', onKeyDown, false);

    if (typeof MutationObserver !== 'undefined') {
      this.rootObserver = new MutationObserver((mutations) => {
        for (const m of mutations) {
          m.addedNodes.forEach((node) => {
            if (node instanceof HTMLElement) {
              this.hydrateAll(node);
            }
          });
        }
      });
      this.rootObserver.observe(document.body || document.documentElement, {
        childList: true,
        subtree: true,
      });
    }

    this.cleanupFns = [
      () => document.removeEventListener('pointerdown', onPointerDown, true),
      () => document.removeEventListener('keydown', onKeyDown, false),
      () => {
        this.rootObserver?.disconnect();
        this.rootObserver = null;
      },
    ];

    return () => this.dispose();
  }

  dispose(): void {
    this.closeActiveSelect(false);
    this.closeActiveMenu(false);
    for (const fn of this.cleanupFns) fn();
    this.cleanupFns = [];
  }

  hydrateAll(root: ParentNode = document): void {
    if (root instanceof HTMLElement) {
      if (root.matches('[data-xj-select-wrap]')) this.hydrateSelect(root);
      if (root.matches('[data-xj-segmented]')) this.hydrateSegmented(root);
    }
    root.querySelectorAll<HTMLElement>('[data-xj-select-wrap]').forEach((el) => this.hydrateSelect(el));
    root.querySelectorAll<HTMLElement>('[data-xj-segmented]').forEach((el) => this.hydrateSegmented(el));
  }

  toggleActionMenu(trigger: HTMLElement, menuId?: string): void {
    const id = menuId || trigger.getAttribute('data-xj-menu') || trigger.getAttribute('aria-controls') || '';
    const menu =
      (id ? document.getElementById(id) : null) ||
      trigger.parentElement?.querySelector<HTMLElement>('.xj-popover[role="menu"]');
    if (!menu) return;

    if (this.openMenuEl === menu && !menu.hidden) {
      this.closeActiveMenu(true);
      return;
    }

    this.closeActiveSelect(false);
    this.closeActiveMenu(false);

    menu.hidden = false;
    trigger.setAttribute('aria-expanded', 'true');
    const rect = trigger.getBoundingClientRect();
    menu.classList.toggle('is-align-right', rect.left + 220 > window.innerWidth);

    this.openMenuEl = menu;
    this.openMenuTrigger = trigger;
    this.openMenuEscUnsub = this.escStack.push(`xj-menu-${id || 'active'}`, ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
      this.closeActiveMenu(true);
      return true;
    });

    const firstItem = menu.querySelector<HTMLElement>('.xj-menu-item:not([disabled])');
    firstItem?.focus();
  }

  closeActiveMenu(restoreFocus: boolean): void {
    if (!this.openMenuEl) return;
    this.openMenuEl.hidden = true;
    this.openMenuTrigger?.setAttribute('aria-expanded', 'false');
    const trigger = this.openMenuTrigger;
    this.openMenuEl = null;
    this.openMenuTrigger = null;
    this.openMenuEscUnsub?.();
    this.openMenuEscUnsub = null;
    if (restoreFocus && trigger?.isConnected) trigger.focus();
  }

  closeActiveSelect(restoreFocus: boolean): void {
    if (!this.openSelectWrap) return;
    const wrap = this.openSelectWrap;
    const trigger = wrap.querySelector<HTMLButtonElement>('[data-xj-select-trigger]');
    const menu = wrap.querySelector<HTMLElement>('[data-xj-select-menu]');
    if (menu) menu.hidden = true;
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
    this.openSelectWrap = null;
    this.openSelectEscUnsub?.();
    this.openSelectEscUnsub = null;
    if (restoreFocus && trigger?.isConnected) trigger.focus();
  }

  private hydrateSelect(wrap: HTMLElement): void {
    if ((wrap as any).__xjSelectV5Hydrated) return;
    (wrap as any).__xjSelectV5Hydrated = true;

    const nativeEl = wrap.querySelector<HTMLSelectElement | HTMLInputElement>('[data-xj-select-input]');
    const trigger = wrap.querySelector<HTMLButtonElement>('[data-xj-select-trigger]');
    const labelEl = wrap.querySelector<HTMLElement>('[data-xj-select-label]');
    const menu = wrap.querySelector<HTMLElement>('[data-xj-select-menu]');
    if (!nativeEl || !trigger || !menu) return;

    const placeholder = wrap.dataset.xjPlaceholder || '请选择';

    const syncFromNativeSelect = () => {
      if (!(nativeEl instanceof HTMLSelectElement)) return;
      const options = Array.from(nativeEl.options);
      menu.innerHTML = '';
      for (const opt of options) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'xj-select-option';
        btn.setAttribute('role', 'option');
        btn.setAttribute('data-xj-option-value', opt.value);
        btn.setAttribute('aria-selected', 'false');
        if (opt.disabled) btn.disabled = true;
        for (const [k, v] of Object.entries(opt.dataset)) {
          if (v !== undefined) btn.dataset[k] = v;
        }
        const span = document.createElement('span');
        span.textContent = (opt.textContent || opt.label || '').trim();
        btn.appendChild(span);
        btn.insertAdjacentHTML('beforeend', CHECK_SVG);
        menu.appendChild(btn);
      }
      syncVisual();
    };

    const syncVisual = () => {
      const currentVal = nativeEl.value;
      trigger.disabled = Boolean(nativeEl.disabled);
      let matchedText: string | null = null;
      menu.querySelectorAll<HTMLButtonElement>('[data-xj-option-value]').forEach((btn) => {
        const val = btn.getAttribute('data-xj-option-value') || '';
        const isSelected = val === currentVal;
        btn.classList.toggle('is-selected', isSelected);
        btn.setAttribute('aria-selected', isSelected ? 'true' : 'false');
        if (isSelected) {
          matchedText = (btn.querySelector('span')?.textContent || btn.textContent || '').trim();
        }
      });
      if (labelEl) {
        if (matchedText !== null) {
          labelEl.textContent = matchedText;
        } else if (nativeEl instanceof HTMLSelectElement && nativeEl.selectedIndex >= 0) {
          labelEl.textContent = (nativeEl.options[nativeEl.selectedIndex]?.textContent || placeholder).trim();
        } else {
          labelEl.textContent = placeholder;
        }
      }
    };

    if (nativeEl instanceof HTMLSelectElement) {
      if (typeof MutationObserver !== 'undefined') {
        const obs = new MutationObserver(() => syncFromNativeSelect());
        obs.observe(nativeEl, {
          childList: true,
          subtree: true,
          attributes: true,
          attributeFilter: ['disabled', 'selected', 'value', 'label'],
        });
        this.selectObservers.set(wrap, obs);
      }

      const protoValDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
      if (protoValDesc?.get && protoValDesc?.set) {
        Object.defineProperty(nativeEl, 'value', {
          configurable: true,
          get() {
            return protoValDesc.get!.call(this);
          },
          set(next: string) {
            protoValDesc.set!.call(this, next);
            syncVisual();
          },
        });
      }

      const protoIdxDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'selectedIndex');
      if (protoIdxDesc?.get && protoIdxDesc?.set) {
        Object.defineProperty(nativeEl, 'selectedIndex', {
          configurable: true,
          get() {
            return protoIdxDesc.get!.call(this);
          },
          set(next: number) {
            protoIdxDesc.set!.call(this, next);
            syncVisual();
          },
        });
      }

      if (menu.children.length === 0 && nativeEl.options.length > 0) {
        syncFromNativeSelect();
      }
    }

    nativeEl.addEventListener('change', syncVisual);
    nativeEl.addEventListener('input', syncVisual);

    const openMenu = () => {
      if (trigger.disabled) return;
      this.closeActiveMenu(false);
      if (this.openSelectWrap && this.openSelectWrap !== wrap) {
        this.closeActiveSelect(false);
      }
      menu.hidden = false;
      trigger.setAttribute('aria-expanded', 'true');
      const rect = trigger.getBoundingClientRect();
      menu.classList.toggle('is-align-right', rect.left + 240 > window.innerWidth);
      this.openSelectWrap = wrap;
      this.openSelectEscUnsub = this.escStack.push(
        `xj-select-${nativeEl.id || 'active'}`,
        ESCAPE_LEVEL.POPOVER_OR_MENU,
        () => {
          this.closeActiveSelect(true);
          return true;
        },
      );
      const active =
        menu.querySelector<HTMLElement>('.is-selected:not([disabled])') ||
        menu.querySelector<HTMLElement>('[data-xj-option-value]:not([disabled])');
      active?.focus();
    };

    trigger.addEventListener('click', () => {
      if (!menu.hidden) this.closeActiveSelect(true);
      else openMenu();
    });

    menu.addEventListener('click', (event) => {
      const btn = (event.target as HTMLElement | null)?.closest<HTMLButtonElement>('[data-xj-option-value]');
      if (!btn || btn.disabled) return;
      const nextVal = btn.getAttribute('data-xj-option-value') || '';
      const changed = nativeEl.value !== nextVal;
      nativeEl.value = nextVal;
      syncVisual();
      this.closeActiveSelect(true);
      if (changed) {
        dispatchDualEvents(nativeEl);
        if (wrap.dataset.xjAutoSubmit === 'true') {
          submitHostForm(nativeEl.form);
        }
      }
    });

    let typeahead = '';
    let typeaheadTimer: ReturnType<typeof setTimeout> | null = null;

    wrap.addEventListener('keydown', (event) => {
      if (menu.hidden) {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault();
          openMenu();
        }
        return;
      }
      const items = Array.from(menu.querySelectorAll<HTMLButtonElement>('[data-xj-option-value]:not([disabled])'));
      if (!items.length) return;
      const idx = items.indexOf(document.activeElement as HTMLButtonElement);
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        items[(idx + 1) % items.length].focus();
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        items[(idx - 1 + items.length) % items.length].focus();
      } else if (event.key === 'Home') {
        event.preventDefault();
        items[0].focus();
      } else if (event.key === 'End') {
        event.preventDefault();
        items[items.length - 1].focus();
      } else if (event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey) {
        typeahead += event.key.toLowerCase();
        if (typeaheadTimer) clearTimeout(typeaheadTimer);
        typeaheadTimer = setTimeout(() => {
          typeahead = '';
        }, 500);
        const found = items.find((item) => (item.textContent || '').trim().toLowerCase().startsWith(typeahead));
        found?.focus();
      }
    });

    syncVisual();
  }

  private hydrateSegmented(group: HTMLElement): void {
    if ((group as any).__xjSegV5Hydrated) return;
    (group as any).__xjSegV5Hydrated = true;

    const input = group.querySelector<HTMLInputElement>('[data-xj-segmented-input]');
    const buttons = () => Array.from(group.querySelectorAll<HTMLButtonElement>('[data-xj-seg-value]'));

    const syncVisual = (val: string) => {
      const list = buttons();
      let hasActive = false;
      list.forEach((btn) => {
        const active = (btn.getAttribute('data-xj-seg-value') || '') === val;
        if (active) hasActive = true;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-checked', active ? 'true' : 'false');
        btn.tabIndex = active ? 0 : -1;
      });
      if (!hasActive && list.length > 0) {
        list[0].tabIndex = 0;
      }
    };

    const selectButton = (btn: HTMLButtonElement, shouldFocus: boolean) => {
      const nextVal = btn.getAttribute('data-xj-seg-value') || '';
      const prevVal = input ? input.value : '';
      const changed = prevVal !== nextVal;
      if (input) input.value = nextVal;
      syncVisual(nextVal);
      if (shouldFocus) btn.focus();
      if (changed && input) {
        dispatchDualEvents(input);
        if (group.dataset.xjAutoSubmit === 'true') {
          submitHostForm(input.form);
        }
      }
    };

    if (input) {
      const protoDesc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
      if (protoDesc?.get && protoDesc?.set) {
        Object.defineProperty(input, 'value', {
          configurable: true,
          get() {
            return protoDesc.get!.call(this);
          },
          set(next: string) {
            protoDesc.set!.call(this, next == null ? '' : String(next));
            syncVisual(protoDesc.get!.call(this));
          },
        });
      }
      syncVisual(input.value);
    } else {
      const active = group.querySelector<HTMLButtonElement>('.is-active, [aria-checked="true"]');
      syncVisual(active?.getAttribute('data-xj-seg-value') || '');
    }

    group.addEventListener('click', (event) => {
      const btn = (event.target as HTMLElement | null)?.closest<HTMLButtonElement>('[data-xj-seg-value]');
      if (!btn || btn.disabled) return;
      selectButton(btn, false);
    });

    group.addEventListener('keydown', (event) => {
      const list = buttons().filter((b) => !b.disabled);
      if (!list.length) return;
      const idx = list.indexOf(document.activeElement as HTMLButtonElement);
      if (idx < 0) return;

      let nextIdx = -1;
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') nextIdx = (idx + 1) % list.length;
      else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') nextIdx = (idx - 1 + list.length) % list.length;
      else if (event.key === 'Home') nextIdx = 0;
      else if (event.key === 'End') nextIdx = list.length - 1;

      if (nextIdx >= 0) {
        event.preventDefault();
        selectButton(list[nextIdx], true);
      }
    });
  }
}
