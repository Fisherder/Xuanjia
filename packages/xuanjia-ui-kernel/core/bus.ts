export const SHELL_CHANNEL_NAME = 'xj:shell:v4';
export const WORKBENCH_PREFS_CHANNEL = 'aisecedu:workbench-prefs';
export const ACCOUNT_SYNC_CHANNEL = 'aisecedu:account-sync:v1';

export type ShellSpaceId = 'portal' | 'learn' | 'teach' | 'govern';

export function normalizeShellSpaceId(raw: string | null | undefined): ShellSpaceId {
  const s = String(raw || '').trim().toLowerCase();
  if (s === 'govern' || s === 'admin') return 'govern';
  if (s === 'teach' || s === 'teaching' || s === 'teacher') return 'teach';
  if (s === 'learn' || s === 'learning' || s === 'student' || s === 'course') return 'learn';
  return 'portal';
}

export interface RecentEntityItem {
  id: string;
  kind: 'course' | 'module' | 'challenge' | 'thread' | 'note' | 'page';
  title: string;
  subtitle?: string;
  href: string;
  space?: ShellSpaceId;
  visitedAt: number;
}

export interface LiveActivitySnapshot {
  runtime?: {
    running: boolean;
    dojoName?: string;
    challengeName?: string;
    challengeId?: string | number;
    serviceName?: string;
    endpoint?: string;
    expiresAt?: string;
    remainingSeconds?: number;
    href?: string;
  } | null;
  aiJobs?: Array<{
    id: string;
    title: string;
    status: string;
    progress?: number;
    href: string;
  }>;
  pendingApprovals?: number;
  updatedAt?: number;
}

export interface GradingBusPayload {
  runId?: string;
  challengeId?: number | string;
  attemptId?: number | string;
  rubricVersionId?: string;
  stageId?: 'snapshot_forensics' | 'deterministic_probe' | 'structural_diff' | 'pedagogical_ai';
  stageIndex?: number;
  progress?: number;
  fsmState?: string;
  totalScore?: number;
  maxScore?: number;
  baseScore?: number;
  thinkingScore?: number;
  disclosurePolicy?: 'IMMEDIATE_COACHING' | 'POST_DEADLINE_RELEASE' | 'EXAM_SILENT';
  snapshotSha256?: string;
  appealId?: string;
  criterionId?: string;
  batchId?: string;
}

export interface ShellBusMessage {
  type:
    | 'theme'
    | 'shortcuts'
    | 'preferences.updated'
    | 'spine.collapsed'
    | 'dock.width'
    | 'space.changed'
    | 'runtime.container.changed'
    | 'ai.job.progress'
    | 'progress.item.updated'
    | 'mirror.preview.toggled'
    | 'threads.archived'
    | 'threads.restored'
    | 'threads.deleted'
    | 'threads-archived-changed'
    | 'grading.run.started'
    | 'grading.run.stage_changed'
    | 'grading.run.completed'
    | 'grading.run.degraded'
    | 'grading.run.quarantined'
    | 'grading.rubric.published'
    | 'grading.appeal.submitted'
    | 'grading.batch.updated';
  source?: string;
  ts?: number;
  appearance?: 'light' | 'dark' | 'system';
  palette?: string;
  motion?: 'full' | 'reduced';
  reducedMotion?: boolean;
  shortcuts?: Record<string, string | string[]>;
  preferences?: {
    appearance?: 'light' | 'dark' | 'system';
    palette?: string;
    reducedMotion?: boolean;
    shortcuts?: Record<string, string | string[]>;
    shortcuts_json?: Record<string, string | string[]>;
  };
  collapsed?: boolean;
  dockMode?: 'companion' | 'canvas' | 'lab';
  dockWidth?: number;
  space?: ShellSpaceId;
  liveActivity?: LiveActivitySnapshot;
  itemProgress?: {
    dojoId?: number | string;
    moduleIndex?: number;
    itemId?: string;
    status?: string;
  };
  previewActive?: boolean;
  threadId?: string;
  grading?: GradingBusPayload;
}

const RECENT_STORAGE_KEY = 'xj:recent-entities:v4';
const MAX_RECENT_ENTITIES = 12;

export function readRecentEntities(storage?: Storage | null): RecentEntityItem[] {
  const store = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
  if (!store) return [];
  try {
    const raw = store.getItem(RECENT_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item) => item && typeof item.href === 'string' && typeof item.title === 'string')
      .slice(0, MAX_RECENT_ENTITIES);
  } catch {
    return [];
  }
}

export function recordRecentEntity(
  item: Omit<RecentEntityItem, 'visitedAt'> & { visitedAt?: number },
  storage?: Storage | null,
): RecentEntityItem[] {
  const store = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
  const entry: RecentEntityItem = {
    ...item,
    visitedAt: item.visitedAt ?? Date.now(),
  };
  const current = readRecentEntities(store).filter((existing) => existing.href !== entry.href);
  const next = [entry, ...current].slice(0, MAX_RECENT_ENTITIES);
  if (store) {
    try {
      store.setItem(RECENT_STORAGE_KEY, JSON.stringify(next));
    } catch {
      return next;
    }
  }
  return next;
}

export function readDockWidth(mode: 'companion' | 'canvas' | 'lab', storage?: Storage | null): number | null {
  const store = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
  if (!store) return null;
  try {
    const raw = store.getItem(`xj:dock-width:${mode}`);
    if (!raw) return null;
    const val = Number(raw);
    return Number.isFinite(val) && val >= 360 ? val : null;
  } catch {
    return null;
  }
}

export function writeDockWidth(mode: 'companion' | 'canvas' | 'lab', widthPx: number, storage?: Storage | null): void {
  const store = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
  if (!store || !Number.isFinite(widthPx)) return;
  try {
    store.setItem(`xj:dock-width:${mode}`, String(Math.round(widthPx)));
  } catch {
    return;
  }
}

export function normalizeLegacyBridgeMessage(raw: unknown, selfOriginId: string): ShellBusMessage | null {
  if (!raw || typeof raw !== 'object') return null;
  const msg = raw as Record<string, any>;
  if (msg.source && msg.source === selfOriginId) return null;

  const prefs = msg.preferences && typeof msg.preferences === 'object' ? msg.preferences : null;
  const appearance = (prefs?.appearance ?? msg.appearance ?? msg.theme) as 'light' | 'dark' | 'system' | undefined;
  const palette = (prefs?.palette ?? msg.palette) as string | undefined;
  const reducedMotion =
    prefs?.reducedMotion !== undefined
      ? Boolean(prefs.reducedMotion)
      : msg.reducedMotion !== undefined
        ? Boolean(msg.reducedMotion)
        : msg.motion !== undefined
          ? msg.motion === 'reduced'
          : undefined;
  const motion = reducedMotion !== undefined ? (reducedMotion ? 'reduced' : 'full') : undefined;

  if (
    msg.type === 'spine.collapsed' ||
    msg.type === 'dock.width' ||
    msg.type === 'space.changed' ||
    msg.type === 'runtime.container.changed' ||
    msg.type === 'ai.job.progress' ||
    msg.type === 'progress.item.updated' ||
    msg.type === 'mirror.preview.toggled' ||
    msg.type === 'grading.run.started' ||
    msg.type === 'grading.run.stage_changed' ||
    msg.type === 'grading.run.completed' ||
    msg.type === 'grading.run.degraded' ||
    msg.type === 'grading.run.quarantined' ||
    msg.type === 'grading.rubric.published' ||
    msg.type === 'grading.appeal.submitted' ||
    msg.type === 'grading.batch.updated'
  ) {
    return msg as ShellBusMessage;
  }

  if (
    msg.type === 'theme' ||
    msg.type === 'preferences.updated' ||
    appearance !== undefined ||
    palette !== undefined ||
    motion !== undefined
  ) {
    return {
      type: 'theme',
      source: msg.source,
      ts: typeof msg.ts === 'number' ? msg.ts : Date.now(),
      appearance,
      palette,
      motion,
      reducedMotion,
      shortcuts: msg.shortcuts ?? prefs?.shortcuts ?? prefs?.shortcuts_json,
    };
  }

  if (msg.type === 'shortcuts' && msg.shortcuts) {
    return {
      type: 'shortcuts',
      source: msg.source,
      ts: typeof msg.ts === 'number' ? msg.ts : Date.now(),
      shortcuts: msg.shortcuts,
    };
  }

  if (
    msg.type === 'threads.archived' ||
    msg.type === 'threads.restored' ||
    msg.type === 'threads.deleted' ||
    msg.type === 'threads-archived-changed'
  ) {
    return {
      type: msg.type,
      source: msg.source,
      ts: typeof msg.ts === 'number' ? msg.ts : Date.now(),
      threadId: msg.threadId,
    };
  }

  return null;
}

export interface BroadcastChannelConstructorLike {
  new (name: string): {
    onmessage: ((event: { data: unknown }) => void) | null;
    postMessage: (data: unknown) => void;
    close: () => void;
  };
}

export class XuanjiaShellBus {
  readonly originId: string;
  private shellChannel: InstanceType<BroadcastChannelConstructorLike> | null = null;
  private legacyChannels: Array<InstanceType<BroadcastChannelConstructorLike>> = [];
  private listeners = new Set<(msg: ShellBusMessage) => void>();
  private seenEvents = new Map<string, number>();

  private readonly ChannelImpl?: BroadcastChannelConstructorLike | null;

  constructor(
    ChannelImpl?: BroadcastChannelConstructorLike | null,
    originId?: string,
  ) {
    this.ChannelImpl = ChannelImpl;
    this.originId = originId || `xj-shell-${Math.random().toString(36).slice(2, 10)}`;
  }

  connect(): () => void {
    this.disconnect();
    const Impl =
      this.ChannelImpl !== undefined
        ? this.ChannelImpl
        : typeof BroadcastChannel !== 'undefined'
          ? (BroadcastChannel as unknown as BroadcastChannelConstructorLike)
          : null;
    if (!Impl) return () => {};

    try {
      this.shellChannel = new Impl(SHELL_CHANNEL_NAME);
      this.shellChannel.onmessage = (ev) => this.handleInbound(ev.data, 'shell');
    } catch {
      this.shellChannel = null;
    }

    for (const name of [WORKBENCH_PREFS_CHANNEL, ACCOUNT_SYNC_CHANNEL]) {
      try {
        const ch = new Impl(name);
        ch.onmessage = (ev) => this.handleInbound(ev.data, 'legacy');
        this.legacyChannels.push(ch);
      } catch {
        continue;
      }
    }

    return () => this.disconnect();
  }

  subscribe(listener: (msg: ShellBusMessage) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  publish(message: Omit<ShellBusMessage, 'source' | 'ts'> & { ts?: number }): void {
    const ts = message.ts ?? Date.now();
    const envelope: ShellBusMessage = {
      ...message,
      source: this.originId,
      ts,
    };
    const key = `${envelope.source}:${envelope.type}:${ts}`;
    this.markSeen(key);

    try {
      this.shellChannel?.postMessage(envelope);
    } catch {
      this.shellChannel = null;
    }

    if (
      envelope.type === 'theme' ||
      envelope.type === 'shortcuts' ||
      envelope.type === 'preferences.updated' ||
      envelope.type === 'threads.archived' ||
      envelope.type === 'threads.restored' ||
      envelope.type === 'threads.deleted' ||
      envelope.type === 'threads-archived-changed'
    ) {
      const legacyEnvelope = {
        ...envelope,
        preferences:
          envelope.preferences ??
          (envelope.appearance || envelope.palette || envelope.motion
            ? {
                appearance: envelope.appearance,
                palette: envelope.palette,
                reducedMotion:
                  envelope.reducedMotion !== undefined
                    ? envelope.reducedMotion
                    : envelope.motion === 'reduced',
                shortcuts: envelope.shortcuts,
              }
            : undefined),
      };
      for (const ch of this.legacyChannels) {
        try {
          ch.postMessage(legacyEnvelope);
        } catch {
          continue;
        }
      }
    }
  }

  disconnect(): void {
    try {
      this.shellChannel?.close();
    } catch {
      this.shellChannel = null;
    }
    this.shellChannel = null;
    for (const ch of this.legacyChannels) {
      try {
        ch.close();
      } catch {
        continue;
      }
    }
    this.legacyChannels = [];
  }

  private markSeen(key: string): boolean {
    if (this.seenEvents.has(key)) return true;
    const now = Date.now();
    this.seenEvents.set(key, now);
    if (this.seenEvents.size > 64) {
      for (const [k, t] of this.seenEvents) {
        if (now - t > 10_000) this.seenEvents.delete(k);
      }
    }
    return false;
  }

  private handleInbound(raw: unknown, originChannel: 'shell' | 'legacy'): void {
    const normalized = normalizeLegacyBridgeMessage(raw, this.originId);
    if (!normalized) return;
    const dedupKey = `${normalized.source || 'ext'}:${normalized.type}:${normalized.ts || 0}`;
    if (this.markSeen(dedupKey)) return;

    if (originChannel === 'legacy' && this.shellChannel) {
      try {
        this.shellChannel.postMessage({
          ...normalized,
          source: normalized.source || this.originId,
        });
      } catch {
        this.shellChannel = null;
      }
    }

    for (const listener of this.listeners) {
      try {
        listener(normalized);
      } catch {
        continue;
      }
    }
  }
}
