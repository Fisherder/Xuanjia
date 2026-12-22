import { isTerminalOrVncElement } from './esc-lifo.ts';

export interface KeyEventLike {
  key: string;
  code?: string;
  metaKey?: boolean;
  ctrlKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
  isComposing?: boolean;
  defaultPrevented?: boolean;
  target?: unknown;
  preventDefault?: () => void;
  stopPropagation?: () => void;
}

export type PlatformShortcutAction =
  | 'omnibox'
  | 'toggleSidebar'
  | 'toggleDock'
  | 'switchSpaceLearning'
  | 'switchSpaceTeaching'
  | 'switchSpaceAdmin'
  | 'openShortcuts'
  | 'newConversation'
  | 'escapeTerminalOrFocusComposer'
  | 'toggleTutor'
  | 'prevLesson'
  | 'nextLesson'
  | 'toggleFullscreen'
  | 'completeAndNextLesson'
  | 'noteSelection'
  | 'toggleMirrorPreview';

export const PLATFORM_SHORTCUTS: Record<PlatformShortcutAction, string[]> = {
  omnibox: ['Mod+K'],
  toggleSidebar: ['Mod+Shift+S'],
  toggleDock: ['Mod+Shift+Backslash'],
  switchSpaceLearning: ['Mod+Shift+1'],
  switchSpaceTeaching: ['Mod+Shift+2'],
  switchSpaceAdmin: ['Mod+Shift+3'],
  openShortcuts: ['Mod+Slash', 'Mod+Comma'],
  newConversation: ['Mod+Shift+O', 'Alt+N'],
  escapeTerminalOrFocusComposer: ['Shift+Escape'],
  toggleTutor: ['Mod+J'],
  prevLesson: ['['],
  nextLesson: [']'],
  toggleFullscreen: ['F'],
  completeAndNextLesson: ['Mod+Shift+Enter'],
  noteSelection: ['Mod+Shift+N'],
  toggleMirrorPreview: ['Mod+Shift+P'],
};

const GUARDED_SINGLE_KEY_ACTIONS = new Set<PlatformShortcutAction>([
  'prevLesson',
  'nextLesson',
  'toggleFullscreen',
]);

export function isEditableOrTerminalFocus(element: unknown): boolean {
  if (!element || typeof element !== 'object') return false;
  if (isTerminalOrVncElement(element)) return true;

  const el = element as {
    tagName?: string;
    isContentEditable?: boolean;
    getAttribute?: (name: string) => string | null;
    closest?: (selector: string) => unknown;
  };
  const tag = (el.tagName || '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (el.isContentEditable) return true;
  const ce = el.getAttribute?.('contenteditable');
  if (ce === '' || ce === 'true' || ce === 'plaintext-only') return true;
  if (typeof el.closest === 'function') {
    if (el.closest('input, textarea, select, [contenteditable="true"], [contenteditable=""], [role="textbox"]')) {
      return true;
    }
  }
  return false;
}

function normalizeKeyToken(token: string): string {
  const lower = token.toLowerCase();
  if (lower === '\\' || lower === 'backslash') return 'backslash';
  if (lower === '/' || lower === 'slash') return 'slash';
  if (lower === ',' || lower === 'comma') return 'comma';
  if (lower === ';' || lower === 'semicolon') return 'semicolon';
  if (lower === '[' || lower === 'bracketleft') return '[';
  if (lower === ']' || lower === 'bracketright') return ']';
  if (lower === 'esc' || lower === 'escape') return 'escape';
  if (lower === 'enter' || lower === 'return') return 'enter';
  return lower;
}

export function matchesPlatformCombo(event: KeyEventLike, combo: string): boolean {
  const parts = combo.split('+').map((p) => p.trim()).filter(Boolean);
  if (parts.length === 0) return false;

  let wantMod = false;
  let wantShift = false;
  let wantAlt = false;
  let targetKey = '';

  for (const part of parts) {
    const lower = part.toLowerCase();
    if (lower === 'mod' || lower === 'cmd' || lower === 'ctrl' || lower === 'meta') {
      wantMod = true;
    } else if (lower === 'shift') {
      wantShift = true;
    } else if (lower === 'alt' || lower === 'option') {
      wantAlt = true;
    } else {
      targetKey = normalizeKeyToken(part);
    }
  }

  const hasMod = Boolean(event.metaKey || event.ctrlKey);
  if (hasMod !== wantMod) return false;
  if (Boolean(event.shiftKey) !== wantShift) return false;
  if (Boolean(event.altKey) !== wantAlt) return false;

  const keyNorm = normalizeKeyToken(event.key || '');
  const codeNorm = event.code
    ? normalizeKeyToken(event.code.replace(/^Key/, '').replace(/^Digit/, ''))
    : '';

  return keyNorm === targetKey || codeNorm === targetKey;
}

export class PlatformShortcutDispatcher {
  private handlers: Partial<Record<PlatformShortcutAction, (event: KeyEventLike) => boolean | void>> = {};

  register(handlers: Partial<Record<PlatformShortcutAction, (event: KeyEventLike) => boolean | void>>): void {
    this.handlers = { ...this.handlers, ...handlers };
  }

  dispatch(event: KeyEventLike, activeElement?: unknown): boolean {
    if (event.isComposing || event.defaultPrevented) return false;

    const focusEl =
      activeElement !== undefined
        ? activeElement
        : typeof document !== 'undefined'
          ? document.activeElement
          : null;

    if (matchesPlatformCombo(event, 'Shift+Escape')) {
      const handler = this.handlers.escapeTerminalOrFocusComposer;
      if (handler && handler(event) !== false) {
        event.preventDefault?.();
        event.stopPropagation?.();
        return true;
      }
      return false;
    }

    if (isTerminalOrVncElement(focusEl) || isTerminalOrVncElement(event.target)) {
      return false;
    }

    const inEditable = isEditableOrTerminalFocus(focusEl) || isEditableOrTerminalFocus(event.target);

    for (const action of Object.keys(PLATFORM_SHORTCUTS) as PlatformShortcutAction[]) {
      if (action === 'escapeTerminalOrFocusComposer') continue;
      if (GUARDED_SINGLE_KEY_ACTIONS.has(action) && inEditable) continue;

      const combos = PLATFORM_SHORTCUTS[action];
      if (!combos.some((combo) => matchesPlatformCombo(event, combo))) continue;

      const handler = this.handlers[action];
      if (!handler) continue;
      if (handler(event) !== false) {
        event.preventDefault?.();
        event.stopPropagation?.();
        return true;
      }
    }
    return false;
  }
}
