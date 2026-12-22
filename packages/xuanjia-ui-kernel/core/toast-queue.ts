export type ToastVariant = 'info' | 'success' | 'warning' | 'error' | 'preview';

export interface ToastOptions {
  variant?: ToastVariant;
  undoLabel?: string;
  onUndo?: () => void;
  durationMs?: number;
  dedupeKey?: string;
  closeable?: boolean;
}

export interface ToastEntry {
  id: string;
  message: string;
  variant: ToastVariant;
  undoLabel?: string;
  onUndo?: () => void;
  durationMs: number;
  closeable: boolean;
  dedupeKey?: string;
  createdAt: number;
}

export class ToastQueue {
  private items: ToastEntry[] = [];
  private listeners = new Set<(items: ToastEntry[]) => void>();
  private timers = new Map<string, ReturnType<typeof setTimeout>>();
  private remaining = new Map<string, number>();
  private startedAt = new Map<string, number>();
  private counter = 0;

  subscribe(listener: (items: ToastEntry[]) => void): () => void {
    this.listeners.add(listener);
    listener([...this.items]);
    return () => {
      this.listeners.delete(listener);
    };
  }

  list(): ToastEntry[] {
    return [...this.items];
  }

  push(message: string, opts: ToastOptions = {}): ToastEntry | null {
    const clean = String(message || '').trim();
    if (!clean) return null;
    const variant: ToastVariant = opts.variant || 'info';
    const dedupeKey = opts.dedupeKey || `${variant}:${clean}`;
    const now = Date.now();
    const existing = this.items.find((item) => item.dedupeKey === dedupeKey && now - item.createdAt < 1200);
    if (existing) return existing;

    const durationMs =
      typeof opts.durationMs === 'number' && Number.isFinite(opts.durationMs)
        ? Math.max(0, opts.durationMs)
        : opts.onUndo
          ? 5000
          : variant === 'error'
            ? 6000
            : variant === 'warning' || variant === 'preview'
              ? 4800
              : 3200;

    const entry: ToastEntry = {
      id: `xj-toast-${++this.counter}`,
      message: clean,
      variant,
      undoLabel: opts.undoLabel,
      onUndo: opts.onUndo,
      durationMs,
      closeable: opts.closeable !== false,
      dedupeKey,
      createdAt: now,
    };

    const next = [...this.items, entry];
    while (next.length > 3) {
      const evicted = next.shift();
      if (evicted) this.clearTimer(evicted.id);
    }
    this.items = next;
    this.schedule(entry.id, durationMs);
    this.emit();
    return entry;
  }

  dismiss(id: string): void {
    this.clearTimer(id);
    this.remaining.delete(id);
    this.startedAt.delete(id);
    const next = this.items.filter((item) => item.id !== id);
    if (next.length !== this.items.length) {
      this.items = next;
      this.emit();
    }
  }

  pause(id: string): void {
    const started = this.startedAt.get(id);
    const rem = this.remaining.get(id);
    if (started !== undefined && rem !== undefined) {
      const elapsed = Date.now() - started;
      this.remaining.set(id, Math.max(200, rem - elapsed));
    }
    this.clearTimer(id);
  }

  resume(id: string): void {
    const rem = this.remaining.get(id);
    if (rem !== undefined && rem > 0) {
      this.schedule(id, rem);
    }
  }

  clear(): void {
    for (const id of this.timers.keys()) this.clearTimer(id);
    this.items = [];
    this.remaining.clear();
    this.startedAt.clear();
    this.emit();
  }

  private schedule(id: string, durationMs: number): void {
    this.clearTimer(id);
    if (durationMs <= 0) return;
    this.remaining.set(id, durationMs);
    this.startedAt.set(id, Date.now());
    const timer = setTimeout(() => {
      this.dismiss(id);
    }, durationMs);
    this.timers.set(id, timer);
  }

  private clearTimer(id: string): void {
    const timer = this.timers.get(id);
    if (timer !== undefined) {
      clearTimeout(timer);
      this.timers.delete(id);
    }
  }

  private emit(): void {
    const snap = [...this.items];
    for (const listener of this.listeners) {
      try {
        listener(snap);
      } catch {
        continue;
      }
    }
  }
}
