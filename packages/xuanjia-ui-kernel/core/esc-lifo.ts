export type EscapePriorityLevel = 1 | 2 | 3 | 4 | 5 | 6;

export const ESCAPE_LEVEL = {
  POPOVER_OR_MENU: 1 as EscapePriorityLevel,
  INLINE_TOOLBAR: 2 as EscapePriorityLevel,
  INLINE_EDIT: 3 as EscapePriorityLevel,
  MODAL_OR_DRAWER: 4 as EscapePriorityLevel,
  ACTIVE_STREAM: 5 as EscapePriorityLevel,
  SPLIT_DOCK: 6 as EscapePriorityLevel,
} as const;

export interface EscapeEntry {
  id: string;
  level: EscapePriorityLevel;
  seq: number;
  handler: () => boolean | void;
}

export interface EscapeEventLike {
  key?: string;
  shiftKey?: boolean;
  metaKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  isComposing?: boolean;
  defaultPrevented?: boolean;
  target?: unknown;
  preventDefault?: () => void;
  stopPropagation?: () => void;
}

export function isTerminalOrVncElement(element: unknown): boolean {
  if (!element || typeof element !== 'object') return false;
  const el = element as {
    tagName?: string;
    classList?: { contains?: (cls: string) => boolean };
    closest?: (selector: string) => unknown;
    getAttribute?: (name: string) => string | null;
  };
  const tag = (el.tagName || '').toUpperCase();
  if (tag === 'IFRAME') return true;
  if (el.classList?.contains?.('xterm-helper-textarea')) return true;
  if (typeof el.closest === 'function') {
    if (el.closest('[role="dialog"], [data-xj-host-overlay="true"]')) {
      return false;
    }
    if (
      el.closest(
        '.xterm, .xterm-screen, [data-xj-isolate="runtime"], [data-vnc-canvas], .novnc-canvas, .monaco-editor, .cm-editor',
      )
    ) {
      return true;
    }
  }
  return el.getAttribute?.('data-xj-isolate') === 'runtime';
}

export class EscLifoStack {
  private entries: EscapeEntry[] = [];
  private seqCounter = 0;

  push(id: string, level: EscapePriorityLevel, handler: () => boolean | void): () => void {
    this.remove(id);
    this.entries.push({
      id,
      level,
      seq: ++this.seqCounter,
      handler,
    });
    return () => this.remove(id);
  }

  remove(id: string): void {
    this.entries = this.entries.filter((entry) => entry.id !== id);
  }

  size(): number {
    return this.entries.length;
  }

  peek(): EscapeEntry | null {
    if (this.entries.length === 0) return null;
    const sorted = this.orderedEntries();
    return sorted[0] ?? null;
  }

  dispatch(event?: EscapeEventLike, activeElement?: unknown): boolean {
    if (event?.isComposing || event?.defaultPrevented) return false;
    if (event?.key && event.key !== 'Escape') return false;
    if (event?.shiftKey || event?.metaKey || event?.ctrlKey || event?.altKey) return false;

    const focusEl =
      activeElement !== undefined
        ? activeElement
        : typeof document !== 'undefined'
          ? document.activeElement
          : null;
    if (isTerminalOrVncElement(focusEl) || isTerminalOrVncElement(event?.target)) {
      return false;
    }

    const sorted = this.orderedEntries();
    for (const entry of sorted) {
      const result = entry.handler();
      if (result !== false) {
        event?.preventDefault?.();
        event?.stopPropagation?.();
        return true;
      }
    }
    return false;
  }

  clear(): void {
    this.entries = [];
  }

  private orderedEntries(): EscapeEntry[] {
    return [...this.entries].sort((a, b) => a.level - b.level || b.seq - a.seq);
  }
}
