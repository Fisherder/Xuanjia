import type { BroadcastChannelConstructorLike } from './bus.ts';

export const LAB_SYNC_CHANNEL_NAME = 'xj:lab:sync:v1';

export type LabStepState = 'pending' | 'active' | 'evidence_detected' | 'verified' | 'failed';

export type LabProseAction =
  | 'clipboard'
  | 'exec'
  | 'exec-interrupt'
  | 'open-dir'
  | 'type-text'
  | 'debugger-goto';

export interface LabStepTelemetryItem {
  id: string;
  state: LabStepState;
  evidenceSummary?: string;
}

export type LabSyncMessage =
  | {
      type: 'lab.detached.ready' | 'lab.detached.heartbeat' | 'lab.detached.closed';
      sessionId: string;
      rttMs?: number;
      activeTab?: string;
      ts: number;
    }
  | {
      type: 'lab.prose.inject';
      sessionId: string;
      action: LabProseAction;
      payload: string;
      requestId: string;
    }
  | {
      type: 'lab.prose.ack';
      sessionId: string;
      requestId: string;
      ok: boolean;
      error?: string;
    }
  | {
      type: 'lab.telemetry.steps';
      sessionId: string;
      steps: LabStepTelemetryItem[];
    }
  | {
      type: 'lab.ai.capture.request' | 'lab.ai.capture.response';
      sessionId: string;
      requestId: string;
      mode?: 'viewport' | 'region' | 'terminal-tail';
      imageBase64?: string;
      terminalTail?: string;
    }
  | {
      type: 'lab.challenge.solved';
      sessionId: string;
      challengeId: number | string;
      flagAcceptedAt: number;
    };

export interface DetachedHeartbeatMeta {
  rttMs?: number;
  activeTab?: string;
}

function isLabSyncMessage(raw: unknown): raw is LabSyncMessage {
  if (!raw || typeof raw !== 'object') return false;
  const candidate = raw as Record<string, unknown>;
  return typeof candidate.type === 'string' && typeof candidate.sessionId === 'string';
}

export class LabSyncChannel {
  private channel: InstanceType<BroadcastChannelConstructorLike> | null = null;
  private listeners = new Set<(msg: LabSyncMessage) => void>();
  private cleanupCallbacks = new Set<() => void>();
  private closed = false;

  constructor(ChannelImpl?: BroadcastChannelConstructorLike | null) {
    const Impl =
      ChannelImpl !== undefined
        ? ChannelImpl
        : typeof BroadcastChannel !== 'undefined'
          ? (BroadcastChannel as unknown as BroadcastChannelConstructorLike)
          : null;
    if (!Impl) return;
    try {
      this.channel = new Impl(LAB_SYNC_CHANNEL_NAME);
      this.channel.onmessage = (event) => {
        if (this.closed || !isLabSyncMessage(event.data)) return;
        for (const listener of this.listeners) {
          try {
            listener(event.data);
          } catch {
            continue;
          }
        }
      };
    } catch {
      this.channel = null;
    }
  }

  send(msg: LabSyncMessage): void {
    if (this.closed || !this.channel) return;
    try {
      this.channel.postMessage(msg);
    } catch {
      this.channel = null;
    }
  }

  subscribe(fn: (msg: LabSyncMessage) => void): () => void {
    if (this.closed) return () => {};
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }

  startHeartbeat(
    sessionId: string,
    getMeta?: () => DetachedHeartbeatMeta,
    intervalMs = 2000,
  ): () => void {
    if (this.closed) return () => {};
    const emit = (type: 'lab.detached.ready' | 'lab.detached.heartbeat') => {
      const meta = getMeta ? getMeta() : {};
      this.send({
        type,
        sessionId,
        rttMs: meta?.rttMs,
        activeTab: meta?.activeTab,
        ts: Date.now(),
      });
    };

    emit('lab.detached.ready');
    const timer = setInterval(() => {
      if (this.closed) return;
      emit('lab.detached.heartbeat');
    }, Math.max(100, intervalMs));

    const stop = () => {
      clearInterval(timer);
      this.cleanupCallbacks.delete(stop);
    };
    this.cleanupCallbacks.add(stop);
    return stop;
  }

  watchDetached(sessionId: string, onLost: () => void, timeoutMs = 6000): () => void {
    if (this.closed) return () => {};
    let lost = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const triggerLost = () => {
      if (lost) return;
      lost = true;
      stop();
      onLost();
    };

    const resetTimer = () => {
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(triggerLost, Math.max(50, timeoutMs));
    };

    const unsub = this.subscribe((msg) => {
      if (msg.sessionId !== sessionId) return;
      if (msg.type === 'lab.detached.ready' || msg.type === 'lab.detached.heartbeat') {
        resetTimer();
      } else if (msg.type === 'lab.detached.closed') {
        triggerLost();
      }
    });

    const stop = () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      unsub();
      this.cleanupCallbacks.delete(stop);
    };

    this.cleanupCallbacks.add(stop);
    resetTimer();
    return stop;
  }

  close(): void {
    if (this.closed) return;
    this.closed = true;
    for (const cleanup of Array.from(this.cleanupCallbacks)) {
      cleanup();
    }
    this.cleanupCallbacks.clear();
    this.listeners.clear();
    try {
      this.channel?.close();
    } catch {
      this.channel = null;
    }
    this.channel = null;
  }
}
