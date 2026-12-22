import type { DisplayScaleMode } from './display-scaler.ts';
import type { KeymapMode, RuntimeEnv } from './input-mapper.ts';

export const CONSOLE_V2_CHANNEL = 'xuanjia:console-v2' as const;

export type ClipboardPolicy = 'bidirectional' | 'guest_to_host_only' | 'flag_only' | 'locked';

export type DesktopFocusState =
  | 'HOST_PAGE'
  | 'GUEST_ACTIVE'
  | 'GUEST_LOCKED_FULLSCREEN'
  | 'READONLY_OBSERVER';

export type QualityTier = 'Q3' | 'Q2' | 'Q1' | 'Q0';

export type ConsoleV2HostMessage =
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'init';
      runtimeEnv: RuntimeEnv;
      clipboardPolicy: ClipboardPolicy;
      keymapMode: KeymapMode;
      displayMode: DisplayScaleMode;
      readonly?: boolean;
      workspaceId?: string;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'focus-claim' | 'focus-release' | 'cancel-type-text' | 'reconnect';
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'send-chord';
      chord: string;
      requestId?: string;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'type-text';
      text: string;
      autoEnter?: boolean;
      requestId?: string;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'display-configure';
      displayMode: DisplayScaleMode;
      qualityTier?: QualityTier;
      width?: number;
      height?: number;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'viewport-zoom';
      zoom: number;
      tx: number;
      ty: number;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'clipboard-push';
      text: string;
      requestId?: string;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'capture-snapshot';
      mode?: 'viewport' | 'region';
      requestId?: string;
    };

export type ConsoleV2GuestMessage =
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce?: string;
      type: 'hello';
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'ready';
      connected: boolean;
      readonly?: boolean;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'focus-state';
      state: DesktopFocusState;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'runtime-escape';
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'ime-composition-start';
      initialText?: string;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'clipboard-pull';
      text: string;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'telemetry';
      rttMs?: number;
      fps?: number;
      lossPct?: number;
      qualityTier?: QualityTier;
      activeWindowType?: 'terminal' | 'gui' | 'unknown';
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'connection-state';
      connected: boolean;
      reconnecting?: boolean;
      snapshotDataUrl?: string;
    }
  | {
      channel: typeof CONSOLE_V2_CHANNEL;
      nonce: string;
      type: 'reply';
      requestId?: string;
      ok: boolean;
      result?: unknown;
      error?: string;
    };

export type ConsoleV2Message = ConsoleV2HostMessage | ConsoleV2GuestMessage;

export type DistributiveOmit<T, K extends PropertyKey> = T extends unknown ? Omit<T, K> : never;

export type ConsoleV2HostPayload = DistributiveOmit<ConsoleV2HostMessage, 'channel' | 'nonce'>;

export function createConsoleNonce(): string {
  const bytes = new Uint8Array(32);
  if (typeof globalThis.crypto !== 'undefined' && typeof globalThis.crypto.getRandomValues === 'function') {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function computeFullJitterBackoffMs(
  attempt: number,
  baseMs = 500,
  capMs = 15000,
  rng: () => number = Math.random,
): number {
  const safeAttempt = Math.max(1, Math.floor(attempt));
  const upper = Math.min(capMs, baseMs * Math.pow(2, safeAttempt - 1));
  const sample = Math.max(0, Math.min(1, rng()));
  return Math.floor(sample * upper);
}

export function isClipboardActionAllowed(
  policy: ClipboardPolicy,
  action: 'host-to-guest' | 'guest-to-host' | 'type-text' | 'verified-flag',
): boolean {
  if (action === 'verified-flag') return true;
  if (policy === 'bidirectional') return true;
  if (policy === 'guest_to_host_only') return action === 'guest-to-host';
  return false;
}

const TIER_RANK: Record<QualityTier, number> = {
  Q0: 0,
  Q1: 1,
  Q2: 2,
  Q3: 3,
};

export interface QualityMetricsSample {
  rttMs: number;
  lossPct?: number;
  fps?: number;
  frameChanged?: boolean;
}

export interface QualityHysteresisOptions {
  initialTier?: QualityTier;
  downgradeHoldMs?: number;
  upgradeHoldMs?: number;
  staticLosslessDelayMs?: number;
}

export interface QualityUpdateResult {
  tier: QualityTier;
  desiredTier: QualityTier;
  changed: boolean;
  triggerLosslessRefresh: boolean;
}

export class QualityHysteresisController {
  private tier: QualityTier;
  private readonly downgradeHoldMs: number;
  private readonly upgradeHoldMs: number;
  private readonly staticLosslessDelayMs: number;
  private downgradeSinceMs: number | null = null;
  private upgradeSinceMs: number | null = null;
  private lastFrameChangeMs: number | null = null;
  private losslessSentForStatic = false;

  constructor(options: QualityHysteresisOptions = {}) {
    this.tier = options.initialTier ?? 'Q3';
    this.downgradeHoldMs = options.downgradeHoldMs ?? 2000;
    this.upgradeHoldMs = options.upgradeHoldMs ?? 8000;
    this.staticLosslessDelayMs = options.staticLosslessDelayMs ?? 400;
  }

  getTier(): QualityTier {
    return this.tier;
  }

  setTier(tier: QualityTier): void {
    this.tier = tier;
    this.downgradeSinceMs = null;
    this.upgradeSinceMs = null;
  }

  classify(metrics: QualityMetricsSample): QualityTier {
    const rtt = Math.max(0, metrics.rttMs);
    const loss = Math.max(0, metrics.lossPct ?? 0);
    if (rtt >= 180 || loss >= 3) return 'Q0';
    if (rtt >= 100 || loss >= 1.5) return 'Q1';
    if (rtt >= 45 || loss >= 0.5) return 'Q2';
    return 'Q3';
  }

  update(metrics: QualityMetricsSample, nowMs = Date.now()): QualityUpdateResult {
    const desiredTier = this.classify(metrics);
    const currentRank = TIER_RANK[this.tier];
    const desiredRank = TIER_RANK[desiredTier];
    let changed = false;

    if (desiredRank < currentRank) {
      this.upgradeSinceMs = null;
      if (this.downgradeSinceMs === null) {
        this.downgradeSinceMs = nowMs;
      } else if (nowMs - this.downgradeSinceMs >= this.downgradeHoldMs) {
        this.tier = desiredTier;
        this.downgradeSinceMs = null;
        changed = true;
      }
    } else if (desiredRank > currentRank) {
      this.downgradeSinceMs = null;
      if (this.upgradeSinceMs === null) {
        this.upgradeSinceMs = nowMs;
      } else if (nowMs - this.upgradeSinceMs >= this.upgradeHoldMs) {
        this.tier = desiredTier;
        this.upgradeSinceMs = null;
        changed = true;
      }
    } else {
      this.downgradeSinceMs = null;
      this.upgradeSinceMs = null;
    }

    let triggerLosslessRefresh = false;
    if (metrics.frameChanged === true) {
      this.lastFrameChangeMs = nowMs;
      this.losslessSentForStatic = false;
    } else if (metrics.frameChanged === false) {
      if (
        (this.tier === 'Q1' || this.tier === 'Q0') &&
        this.lastFrameChangeMs !== null &&
        !this.losslessSentForStatic &&
        nowMs - this.lastFrameChangeMs >= this.staticLosslessDelayMs
      ) {
        triggerLosslessRefresh = true;
        this.losslessSentForStatic = true;
      }
    }

    return {
      tier: this.tier,
      desiredTier,
      changed,
      triggerLosslessRefresh,
    };
  }

  shouldTriggerLosslessRefresh(lastFrameChangeMs: number, nowMs = Date.now()): boolean {
    if (this.tier !== 'Q1' && this.tier !== 'Q0') return false;
    return nowMs - lastFrameChangeMs >= this.staticLosslessDelayMs;
  }
}

export type ClipboardDirection = 'host-to-guest' | 'guest-to-host';

interface EchoEntry {
  hash: string;
  direction: ClipboardDirection;
  ts: number;
}

function fallbackHashHex(text: string): string {
  let h1 = 0x811c9dc5;
  let h2 = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    const ch = text.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ ((ch << 5) ^ i), 0x01000193) >>> 0;
  }
  return `fnv-${h1.toString(16).padStart(8, '0')}${h2.toString(16).padStart(8, '0')}-${text.length}`;
}

export class ClipboardEchoGuard {
  private readonly windowMs: number;
  private entries: EchoEntry[] = [];

  constructor(windowMs = 2000) {
    this.windowMs = Math.max(100, windowMs);
  }

  async computeHash(text: string): Promise<string> {
    if (
      typeof globalThis.crypto !== 'undefined' &&
      globalThis.crypto.subtle &&
      typeof globalThis.crypto.subtle.digest === 'function'
    ) {
      const encoded = new TextEncoder().encode(text);
      const digest = await globalThis.crypto.subtle.digest('SHA-256', encoded);
      return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
    }
    return fallbackHashHex(text);
  }

  private prune(nowMs: number): void {
    const cutoff = nowMs - this.windowMs;
    this.entries = this.entries.filter((entry) => entry.ts >= cutoff);
  }

  async record(text: string, direction: ClipboardDirection, nowMs = Date.now()): Promise<string> {
    this.prune(nowMs);
    const hash = await this.computeHash(text);
    this.entries.push({ hash, direction, ts: nowMs });
    return hash;
  }

  async isEcho(text: string, incomingDirection: ClipboardDirection, nowMs = Date.now()): Promise<boolean> {
    this.prune(nowMs);
    const hash = await this.computeHash(text);
    return this.entries.some(
      (entry) => entry.hash === hash && entry.direction !== incomingDirection && nowMs - entry.ts <= this.windowMs,
    );
  }

  clear(): void {
    this.entries = [];
  }
}

export interface PostMessageTargetLike {
  postMessage: (message: unknown, targetOrigin: string) => void;
}

export interface DesktopErgonomicsBridgeOptions {
  allowedOrigins: string[];
  nonce?: string;
  targetWindow?: PostMessageTargetLike | null;
  targetOrigin?: string | null;
}

function isStrictHttpOrigin(origin: string): boolean {
  return /^https?:\/\/[^/\s]+$/i.test(origin);
}

export class DesktopErgonomicsBridge {
  readonly nonce: string;
  private allowed = new Set<string>();
  private targetWindow: PostMessageTargetLike | null = null;
  private targetOrigin: string | null = null;
  private listeners = new Set<(msg: ConsoleV2GuestMessage) => void>();

  constructor(options: DesktopErgonomicsBridgeOptions) {
    this.nonce = options.nonce || createConsoleNonce();
    for (const origin of options.allowedOrigins) {
      if (isStrictHttpOrigin(origin)) {
        this.allowed.add(origin);
      }
    }
    if (options.targetWindow && options.targetOrigin) {
      this.setTarget(options.targetWindow, options.targetOrigin);
    }
  }

  get allowedOrigins(): ReadonlySet<string> {
    return this.allowed;
  }

  isOriginAllowed(origin: string): boolean {
    if (!origin || origin === '*') return false;
    return this.allowed.has(origin);
  }

  setTarget(targetWindow: PostMessageTargetLike | null, targetOrigin: string): void {
    if (!targetWindow || !this.isOriginAllowed(targetOrigin)) {
      this.targetWindow = null;
      this.targetOrigin = null;
      return;
    }
    this.targetWindow = targetWindow;
    this.targetOrigin = targetOrigin;
  }

  send(payload: ConsoleV2HostPayload): boolean {
    if (!this.targetWindow || !this.targetOrigin || !this.isOriginAllowed(this.targetOrigin)) {
      return false;
    }
    const envelope = {
      ...payload,
      channel: CONSOLE_V2_CHANNEL,
      nonce: this.nonce,
    } as ConsoleV2HostMessage;
    try {
      this.targetWindow.postMessage(envelope, this.targetOrigin);
      return true;
    } catch {
      return false;
    }
  }

  receive(event: { origin: string; data: unknown; source?: unknown }): ConsoleV2GuestMessage | null {
    if (!this.isOriginAllowed(event.origin)) return null;
    if (!event.data || typeof event.data !== 'object') return null;
    const raw = event.data as Record<string, unknown>;
    if (raw.channel !== CONSOLE_V2_CHANNEL || typeof raw.type !== 'string') return null;
    if (raw.type !== 'hello' && raw.nonce !== this.nonce) return null;

    const msg = raw as ConsoleV2GuestMessage;
    for (const listener of this.listeners) {
      try {
        listener(msg);
      } catch {
        continue;
      }
    }
    return msg;
  }

  subscribe(fn: (msg: ConsoleV2GuestMessage) => void): () => void {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }

  attachWindow(win?: Pick<Window, 'addEventListener' | 'removeEventListener'>): () => void {
    const target = win ?? (typeof window !== 'undefined' ? window : null);
    if (!target) return () => {};
    const handler = (event: MessageEvent) => {
      this.receive(event);
    };
    target.addEventListener('message', handler);
    return () => {
      target.removeEventListener('message', handler);
    };
  }

  destroy(): void {
    this.listeners.clear();
    this.targetWindow = null;
    this.targetOrigin = null;
  }
}
