import {
  ACCOUNT_SYNC_CHANNEL,
  EscLifoStack,
  matchesPlatformCombo,
  SHELL_CHANNEL_NAME,
  WORKBENCH_PREFS_CHANNEL,
  type EscapePriorityLevel,
} from '../../../../../packages/xuanjia-ui-kernel/index.ts';
import type {
  MotionMode,
  ShortcutActionId,
  ShortcutBindingMap,
  ThemeAppearance,
} from '../types.ts';

export type EscapeLayerPriority = EscapePriorityLevel;

export interface EscapeLayerEntry {
  id: string;
  priority: EscapeLayerPriority;
  seq: number;
  handler: () => boolean | void;
}

export const DEFAULT_SHORTCUT_BINDINGS: ShortcutBindingMap = {
  search: ['Mod+K'],
  newChat: ['Mod+Shift+O', 'Alt+N'],
  toggleSidebar: ['Mod+Shift+S', 'Mod+.'],
  toggleCanvas: ['Mod+Shift+Backslash'],
  focusComposer: ['Shift+Escape'],
  copyLatestReply: ['Mod+Shift+C'],
  copyLatestCode: ['Mod+Shift+Semicolon'],
  nextDiffHunk: ['Alt+ArrowDown', 'F7'],
  prevDiffHunk: ['Alt+ArrowUp', 'Shift+F7'],
  openShortcuts: ['Mod+Slash', 'Mod+Comma'],
};

export class EscapeStackManager {
  private readonly kernel = new EscLifoStack();

  push(id: string, priority: EscapeLayerPriority, handler: () => boolean | void): () => void {
    return this.kernel.push(id, priority, handler);
  }

  remove(id: string): void {
    this.kernel.remove(id);
  }

  peekTop(): EscapeLayerEntry | null {
    const top = this.kernel.peek();
    if (!top) return null;
    return {
      id: top.id,
      priority: top.level,
      seq: top.seq,
      handler: top.handler,
    };
  }

  dispatchEscape(event?: {
    preventDefault?: () => void;
    stopPropagation?: () => void;
    isComposing?: boolean;
    defaultPrevented?: boolean;
  }): boolean {
    return this.kernel.dispatch(event ? { ...event, key: 'Escape' } : { key: 'Escape' });
  }

  clear(): void {
    this.kernel.clear();
  }
}

export interface KeyboardEventLike {
  key: string;
  code?: string;
  metaKey?: boolean;
  ctrlKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
  isComposing?: boolean;
  defaultPrevented?: boolean;
  preventDefault?: () => void;
  stopPropagation?: () => void;
}

export function matchesKeyCombo(event: KeyboardEventLike, combo: string): boolean {
  const normalized = combo
    .replace(/⌘/g, 'Mod')
    .replace(/⇧/g, 'Shift')
    .replace(/⌥/g, 'Alt');
  return matchesPlatformCombo(event, normalized);
}

export function normalizeShortcutsConfig(
  raw?: Partial<Record<string, string | string[]>> | null,
): ShortcutBindingMap {
  const merged: ShortcutBindingMap = { ...DEFAULT_SHORTCUT_BINDINGS };
  if (!raw || typeof raw !== 'object') return merged;

  const normalizedInput: Partial<Record<string, string | string[]>> = { ...raw };
  if (normalizedInput.commandPalette && !normalizedInput.search) {
    normalizedInput.search = normalizedInput.commandPalette;
  }
  if (normalizedInput.copyLastCode && !normalizedInput.copyLatestCode) {
    normalizedInput.copyLatestCode = normalizedInput.copyLastCode;
  }

  for (const actionId of Object.keys(DEFAULT_SHORTCUT_BINDINGS) as ShortcutActionId[]) {
    const custom = normalizedInput[actionId];
    if (typeof custom === 'string' && custom.trim()) {
      merged[actionId] = [custom.trim()];
    } else if (Array.isArray(custom)) {
      const valid = custom.map((s) => String(s).trim()).filter(Boolean);
      if (valid.length > 0) merged[actionId] = valid;
    }
  }
  return merged;
}

export interface BroadcastSyncPayload {
  source?: string;
  ts?: number;
  type:
    | 'theme'
    | 'shortcuts'
    | 'preferences.updated'
    | 'threads.archived'
    | 'threads.restored'
    | 'threads.deleted'
    | 'threads-archived-changed'
    | 'mirror.preview.toggled';
  appearance?: ThemeAppearance;
  palette?: string;
  motion?: MotionMode;
  shortcuts?: Partial<Record<string, string | string[]>>;
  preferences?: {
    appearance?: ThemeAppearance;
    palette?: string;
    reducedMotion?: boolean;
    shortcuts?: Partial<Record<string, string | string[]>>;
    shortcuts_json?: Partial<Record<string, string | string[]>>;
  };
  threadId?: string;
  previewActive?: boolean;
}

export function parseBroadcastMessage(data: unknown, selfOriginId?: string): BroadcastSyncPayload[] {
  if (!data || typeof data !== 'object') return [];
  const msg = data as Record<string, any>;
  if (selfOriginId && msg.source === selfOriginId) return [];

  const events: BroadcastSyncPayload[] = [];
  const prefs = msg.preferences && typeof msg.preferences === 'object' ? msg.preferences : null;

  if (msg.type === 'mirror.preview.toggled' && typeof msg.previewActive === 'boolean') {
    events.push({ type: 'mirror.preview.toggled', previewActive: msg.previewActive });
    return events;
  }

  const appearance = (prefs?.appearance ?? msg.appearance ?? msg.theme) as ThemeAppearance | undefined;
  const palette = (prefs?.palette ?? msg.palette) as string | undefined;
  const reducedMotion =
    prefs?.reducedMotion !== undefined
      ? Boolean(prefs.reducedMotion)
      : msg.reducedMotion !== undefined
        ? Boolean(msg.reducedMotion)
        : undefined;
  const motion: MotionMode | undefined =
    reducedMotion !== undefined ? (reducedMotion ? 'reduced' : 'full') : (msg.motion as MotionMode | undefined);

  if (
    msg.type === 'theme' ||
    msg.type === 'preferences.updated' ||
    appearance !== undefined ||
    palette !== undefined ||
    motion !== undefined
  ) {
    if (appearance !== undefined || palette !== undefined || motion !== undefined) {
      events.push({ type: 'theme', appearance, palette, motion });
    }
  }

  const rawShortcuts =
    (msg.shortcuts && typeof msg.shortcuts === 'object' ? msg.shortcuts : null) ||
    (prefs?.shortcuts && typeof prefs.shortcuts === 'object' ? prefs.shortcuts : null) ||
    (prefs?.shortcuts_json && typeof prefs.shortcuts_json === 'object' ? prefs.shortcuts_json : null);
  if (rawShortcuts) {
    events.push({ type: 'shortcuts', shortcuts: rawShortcuts });
  }

  if (
    msg.type === 'threads.archived' ||
    msg.type === 'threads.restored' ||
    msg.type === 'threads.deleted' ||
    msg.type === 'threads-archived-changed' ||
    msg.archivedChanged ||
    msg.restoredThreadId
  ) {
    events.push({
      type: 'threads-archived-changed',
      threadId: msg.threadId || msg.restoredThreadId,
    });
  }

  return events;
}

const SYNC_CHANNEL_NAMES = [SHELL_CHANNEL_NAME, WORKBENCH_PREFS_CHANNEL, ACCOUNT_SYNC_CHANNEL] as const;

export class ShortcutAndSyncManager {
  readonly escapeStack = new EscapeStackManager();
  private readonly originId = `wb-v4-${Math.random().toString(36).slice(2, 10)}`;
  private lastInboundTs = 0;
  private bindings: ShortcutBindingMap = { ...DEFAULT_SHORTCUT_BINDINGS };
  private channels: BroadcastChannel[] = [];
  private actionHandlers: Partial<Record<ShortcutActionId, (event: KeyboardEventLike) => boolean | void>> = {};

  setBindings(raw?: Partial<Record<string, string | string[]>> | null): ShortcutBindingMap {
    this.bindings = normalizeShortcutsConfig(raw);
    return this.bindings;
  }

  getBindings(): ShortcutBindingMap {
    return this.bindings;
  }

  setActionHandlers(handlers: Partial<Record<ShortcutActionId, (event: KeyboardEventLike) => boolean | void>>): void {
    this.actionHandlers = handlers;
  }

  handleShortcutKeyDown(event: KeyboardEventLike): boolean {
    if (event.isComposing || event.defaultPrevented) return false;
    if (event.key === 'Escape' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
      return false;
    }

    if (matchesKeyCombo(event, 'Mod+Shift+1')) {
      window.location.assign('/student');
      event.preventDefault?.();
      return true;
    }
    if (matchesKeyCombo(event, 'Mod+Shift+2')) {
      window.location.assign('/teacher/courses');
      event.preventDefault?.();
      return true;
    }
    if (matchesKeyCombo(event, 'Mod+Shift+3')) {
      const prod: any = (window as any).init?.product;
      const hasAdmin = Array.isArray(prod?.availableModes) && prod.availableModes.some((m: any) => m.id === 'govern' || m.id === 'admin');
      if (hasAdmin) {
        window.location.assign('/admin');
        event.preventDefault?.();
        return true;
      }
    }

    for (const actionId of Object.keys(this.bindings) as ShortcutActionId[]) {
      const combos = this.bindings[actionId];
      if (!combos.some((combo) => matchesKeyCombo(event, combo))) continue;
      const handler = this.actionHandlers[actionId];
      if (!handler) continue;
      const result = handler(event);
      if (result !== false) {
        event.preventDefault?.();
        event.stopPropagation?.();
        return true;
      }
    }

    return false;
  }

  handleEscapeKeyDown(event: KeyboardEventLike): boolean {
    if (event.isComposing || event.defaultPrevented) return false;
    if (event.key === 'Escape' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
      return this.escapeStack.dispatchEscape(event);
    }
    return false;
  }

  handleGlobalKeyDown(event: KeyboardEventLike): boolean {
    if (event.isComposing || event.defaultPrevented) return false;
    if (event.key === 'Escape' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
      return this.escapeStack.dispatchEscape(event);
    }
    return this.handleShortcutKeyDown(event);
  }

  connectBroadcastSync(onMessage: (payload: BroadcastSyncPayload) => void): () => void {
    this.disconnectBroadcastSync();
    if (typeof BroadcastChannel === 'undefined') {
      return () => {};
    }

    for (const name of SYNC_CHANNEL_NAMES) {
      try {
        const ch = new BroadcastChannel(name);
        ch.onmessage = (ev) => {
          const data = ev.data;
          if (data && typeof data === 'object' && typeof data.ts === 'number') {
            if (data.ts === this.lastInboundTs) return;
            this.lastInboundTs = data.ts;
          }
          const parsedEvents = parseBroadcastMessage(data, this.originId);
          for (const parsed of parsedEvents) {
            onMessage(parsed);
          }
        };
        this.channels.push(ch);
      } catch {
        continue;
      }
    }

    return () => {
      this.disconnectBroadcastSync();
    };
  }

  broadcast(payload: BroadcastSyncPayload): void {
    const envelope = { ...payload, source: this.originId, ts: Date.now() };
    for (const ch of this.channels) {
      try {
        ch.postMessage(envelope);
      } catch {
        continue;
      }
    }
  }

  disconnectBroadcastSync(): void {
    for (const ch of this.channels) {
      try {
        ch.close();
      } catch {
        continue;
      }
    }
    this.channels = [];
  }
}
