export type KeymapMode = 'smart' | 'raw' | 'win-on-mac';

export type RuntimeEnv = 'linux' | 'windows2000' | 'windows11';

export type RemoteWindowType = 'terminal' | 'gui' | 'unknown';

export interface SoftkeyPresetItem {
  id: string;
  label: string;
  shortLabel?: string;
  chord: string;
  description?: string;
  hostAlias?: string;
}

export interface ShortcutEventLike {
  key: string;
  code?: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
  isComposing?: boolean;
  keyCode?: number;
}

export interface SmartShortcutResolution {
  action:
    | 'passthrough'
    | 'sigint'
    | 'clipboard-copy'
    | 'clipboard-cut'
    | 'clipboard-paste'
    | 'chord'
    | 'ime-compose';
  chord?: string;
  hijackClipboard: boolean;
  keys?: string[];
}

export const SOFTKEY_PRESETS: Record<'reverse-win' | 'linux-gui', SoftkeyPresetItem[]> = {
  'reverse-win': [
    { id: 'f2', label: 'F2 断点', shortLabel: 'F2', chord: 'f2', hostAlias: 'Alt+Shift+2' },
    { id: 'f7', label: 'F7 步入', shortLabel: 'F7', chord: 'f7', hostAlias: 'Alt+Shift+7' },
    { id: 'f8', label: 'F8 步过', shortLabel: 'F8', chord: 'f8', hostAlias: 'Alt+Shift+8' },
    { id: 'f9', label: 'F9 运行', shortLabel: 'F9', chord: 'f9', hostAlias: 'Alt+Shift+9' },
    { id: 'ctrl-g', label: 'Ctrl+G 跳转', shortLabel: 'Ctrl+G', chord: 'ctrl-g', hostAlias: 'Alt+Shift+G' },
    { id: 'ctrl-f2', label: 'Ctrl+F2 重载', shortLabel: 'Ctrl+F2', chord: 'ctrl-f2', hostAlias: 'Alt+Shift+R' },
    { id: 'alt-f9', label: 'Alt+F9 用户码', shortLabel: 'Alt+F9', chord: 'alt-f9' },
    { id: 'ctrl-alt-del', label: 'Ctrl+Alt+Del', shortLabel: 'CAD', chord: 'ctrl-alt-del' },
  ],
  'linux-gui': [
    { id: 'ctrl-c', label: 'Ctrl+C 中断', shortLabel: 'Ctrl+C', chord: 'ctrl-c' },
    { id: 'alt-tab', label: 'Alt+Tab', shortLabel: 'Alt+Tab', chord: 'alt-tab' },
    { id: 'f5', label: 'F5', shortLabel: 'F5', chord: 'f5' },
    { id: 'f7', label: 'F7', shortLabel: 'F7', chord: 'f7' },
    { id: 'f8', label: 'F8', shortLabel: 'F8', chord: 'f8' },
    { id: 'f9', label: 'F9', shortLabel: 'F9', chord: 'f9' },
    { id: 'copy-terminal', label: 'Ctrl+Shift+C', shortLabel: '复制', chord: 'copy-terminal' },
    { id: 'paste-terminal', label: 'Ctrl+Shift+V', shortLabel: '粘贴', chord: 'paste-terminal' },
  ],
};

export const FULLSCREEN_KEYBOARD_LOCK_WHITELIST: string[] = [
  'F1',
  'F2',
  'F3',
  'F4',
  'F5',
  'F6',
  'F7',
  'F8',
  'F9',
  'F10',
  'F11',
  'F12',
  'KeyW',
  'KeyT',
  'KeyN',
  'KeyR',
  'KeyL',
  'KeyG',
  'KeyF',
  'KeyP',
  'KeyS',
  'KeyH',
  'KeyJ',
  'Tab',
  'Escape',
];

const BARE_MODIFIER_KEYS = new Set(['control', 'meta', 'alt', 'shift', 'altgraph']);

export function resolveSmartShortcut(
  ev: ShortcutEventLike,
  mode: KeymapMode,
  remoteWindowType: RemoteWindowType = 'gui',
): SmartShortcutResolution {
  if (ev.isComposing || ev.key === 'Process' || ev.keyCode === 229) {
    return { action: 'ime-compose', hijackClipboard: false };
  }

  const key = (ev.key || '').toLowerCase();

  // Physical Ctrl+C must always pass straight through as SIGINT and never hijack clipboard.
  if (ev.ctrlKey && !ev.metaKey && !ev.altKey && !ev.shiftKey && key === 'c') {
    return {
      action: 'sigint',
      chord: 'ctrl-c',
      hijackClipboard: false,
      keys: ['ControlLeft', 'KeyC'],
    };
  }

  if (mode === 'raw' || BARE_MODIFIER_KEYS.has(key)) {
    return { action: 'passthrough', hijackClipboard: false };
  }

  if (ev.metaKey && !ev.ctrlKey && !ev.altKey) {
    if (key === 'c') {
      return {
        action: 'clipboard-copy',
        chord: remoteWindowType === 'terminal' ? 'copy-terminal' : 'copy',
        hijackClipboard: true,
      };
    }
    if (key === 'v') {
      return {
        action: 'clipboard-paste',
        chord: remoteWindowType === 'terminal' ? 'paste-terminal' : 'paste',
        hijackClipboard: true,
      };
    }
    if (key === 'x') {
      return {
        action: 'clipboard-cut',
        chord: 'cut',
        hijackClipboard: true,
      };
    }
    if (key === 'a') {
      return { action: 'chord', chord: 'select-all', hijackClipboard: false };
    }
    if (key === 'z') {
      return { action: 'chord', chord: ev.shiftKey ? 'redo' : 'undo', hijackClipboard: false };
    }
    if (key === 'f' || key === 's' || key === 'g' || mode === 'win-on-mac') {
      return { action: 'chord', chord: `ctrl-${key}`, hijackClipboard: false };
    }
  }

  if (ev.ctrlKey && ev.shiftKey && !ev.metaKey && !ev.altKey) {
    if (key === 'c') {
      return { action: 'clipboard-copy', chord: 'copy-terminal', hijackClipboard: true };
    }
    if (key === 'v') {
      return { action: 'clipboard-paste', chord: 'paste-terminal', hijackClipboard: true };
    }
  }

  if (
    mode === 'smart' &&
    ev.ctrlKey &&
    !ev.metaKey &&
    !ev.altKey &&
    !ev.shiftKey &&
    key === 'v' &&
    remoteWindowType !== 'terminal'
  ) {
    return { action: 'clipboard-paste', chord: 'paste', hijackClipboard: true };
  }

  return { action: 'passthrough', hijackClipboard: false };
}

export interface TrackpadDamperOptions {
  pixelStepThreshold?: number;
  maxTicksPerSec?: number;
  naturalScroll?: boolean;
  tailThresholdPx?: number;
  tailFrames?: number;
  maxTicksPerFrame?: number;
}

export interface WheelEventLike {
  deltaX?: number;
  deltaY: number;
  deltaMode?: number;
  ctrlKey?: boolean;
  physicalCtrlHeldMs?: number;
}

export interface TrackpadDamperResult {
  kind: 'pinch-zoom' | 'scroll' | 'suppressed';
  ticksX: number;
  ticksY: number;
  deltaY?: number;
}

export class TrackpadDamper {
  private pixelStepThreshold: number;
  private readonly maxTicksPerSec: number;
  private naturalScroll: boolean;
  private readonly tailThresholdPx: number;
  private readonly tailFrames: number;
  private readonly maxTicksPerFrame: number;

  private accX = 0;
  private accY = 0;
  private prevAbsY = 0;
  private smallDecelFrames = 0;
  private emittedTimestamps: number[] = [];

  constructor(options: TrackpadDamperOptions = {}) {
    this.pixelStepThreshold = Math.max(8, options.pixelStepThreshold ?? 42);
    this.maxTicksPerSec = Math.max(1, options.maxTicksPerSec ?? 22);
    this.naturalScroll = Boolean(options.naturalScroll);
    this.tailThresholdPx = Math.max(0.5, options.tailThresholdPx ?? 2.5);
    this.tailFrames = Math.max(1, options.tailFrames ?? 3);
    this.maxTicksPerFrame = Math.max(1, options.maxTicksPerFrame ?? 2);
  }

  setNaturalScroll(enabled: boolean): void {
    this.naturalScroll = Boolean(enabled);
  }

  setPixelStepThreshold(px: number): void {
    this.pixelStepThreshold = Math.max(8, px);
  }

  reset(): void {
    this.accX = 0;
    this.accY = 0;
    this.prevAbsY = 0;
    this.smallDecelFrames = 0;
    this.emittedTimestamps = [];
  }

  feed(ev: WheelEventLike, nowMs = Date.now()): TrackpadDamperResult {
    const deltaMode = ev.deltaMode ?? 0;
    if (ev.ctrlKey && deltaMode === 0 && (ev.physicalCtrlHeldMs ?? 0) < 120) {
      return { kind: 'pinch-zoom', ticksX: 0, ticksY: 0, deltaY: ev.deltaY };
    }

    const scale = deltaMode === 1 ? 16 : deltaMode === 2 ? 400 : 1;
    const sign = this.naturalScroll ? -1 : 1;
    const dx = (ev.deltaX ?? 0) * scale * sign;
    const dy = ev.deltaY * scale * sign;
    const absY = Math.abs(dy);

    if (absY > 0 && absY < this.tailThresholdPx && (this.prevAbsY === 0 || absY <= this.prevAbsY)) {
      this.smallDecelFrames += 1;
    } else if (absY >= this.tailThresholdPx) {
      this.smallDecelFrames = 0;
    }
    this.prevAbsY = absY;

    if (this.smallDecelFrames >= this.tailFrames && Math.abs(dx) < this.tailThresholdPx) {
      this.accY = 0;
      return { kind: 'suppressed', ticksX: 0, ticksY: 0 };
    }

    if (dy !== 0 && this.accY !== 0 && Math.sign(dy) !== Math.sign(this.accY)) {
      this.accY = 0;
    }
    if (dx !== 0 && this.accX !== 0 && Math.sign(dx) !== Math.sign(this.accX)) {
      this.accX = 0;
    }

    this.accX += dx;
    this.accY += dy;

    const cutoff = nowMs - 1000;
    this.emittedTimestamps = this.emittedTimestamps.filter((ts) => ts > cutoff);
    let budget = Math.max(0, this.maxTicksPerSec - this.emittedTimestamps.length);

    const rawY = Math.trunc(this.accY / this.pixelStepThreshold);
    const cappedY = Math.sign(rawY) * Math.min(Math.abs(rawY), this.maxTicksPerFrame, budget);
    if (cappedY !== 0) {
      this.accY -= cappedY * this.pixelStepThreshold;
      for (let i = 0; i < Math.abs(cappedY); i++) this.emittedTimestamps.push(nowMs);
      budget = Math.max(0, budget - Math.abs(cappedY));
    } else if (rawY !== 0 && budget === 0) {
      this.accY = Math.sign(this.accY) * Math.min(Math.abs(this.accY), this.pixelStepThreshold);
    }

    const rawX = Math.trunc(this.accX / this.pixelStepThreshold);
    const cappedX = Math.sign(rawX) * Math.min(Math.abs(rawX), this.maxTicksPerFrame, budget);
    if (cappedX !== 0) {
      this.accX -= cappedX * this.pixelStepThreshold;
      for (let i = 0; i < Math.abs(cappedX); i++) this.emittedTimestamps.push(nowMs);
    } else if (rawX !== 0 && budget === 0) {
      this.accX = Math.sign(this.accX) * Math.min(Math.abs(this.accX), this.pixelStepThreshold);
    }

    if (cappedX === 0 && cappedY === 0) {
      return { kind: 'suppressed', ticksX: 0, ticksY: 0 };
    }
    return { kind: 'scroll', ticksX: cappedX, ticksY: cappedY };
  }
}

export interface ReleasedKeyEntry {
  code: string;
  keysym: number;
}

export class StuckKeyGuard {
  private pressed = new Map<string, number>();

  press(code: string, keysym: number): void {
    if (this.pressed.has(code)) {
      this.pressed.delete(code);
    }
    this.pressed.set(code, keysym);
  }

  release(code: string): number | null {
    const keysym = this.pressed.get(code);
    if (keysym === undefined) return null;
    this.pressed.delete(code);
    return keysym;
  }

  has(code: string): boolean {
    return this.pressed.has(code);
  }

  size(): number {
    return this.pressed.size;
  }

  releaseAll(sendKeyUp?: (code: string, keysym: number) => void): ReleasedKeyEntry[] {
    const ordered = Array.from(this.pressed.entries())
      .reverse()
      .map(([code, keysym]) => ({ code, keysym }));
    this.pressed.clear();
    if (sendKeyUp) {
      for (const item of ordered) {
        sendKeyUp(item.code, item.keysym);
      }
    }
    return ordered;
  }
}
