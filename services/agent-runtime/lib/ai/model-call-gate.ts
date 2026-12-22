export class ModelCapacityError extends Error { name = 'ModelCapacityError'; }

/** One runtime process owns a FIFO queue shared by every teaching job. */
export class ModelCallGate {
  private active = 0;
  private readonly pending: Array<() => void> = [];
  constructor(private readonly limit: number, private readonly maxPending = 256) {}

  get capacity(): number {
    return this.limit;
  }

  async run<T>(operation: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    signal?.throwIfAborted();
    await new Promise<void>((resolve, reject) => {
      const start = () => {
        signal?.removeEventListener('abort', cancel);
        this.active++;
        resolve();
      };
      const cancel = () => {
        const index = this.pending.indexOf(start);
        if (index >= 0) this.pending.splice(index, 1);
        reject(signal?.reason);
      };
      if (this.active < this.limit) start();
      else if (this.pending.length >= this.maxPending) reject(new ModelCapacityError('Model queue is full; retry later'));
      else {
        this.pending.push(start);
        signal?.addEventListener('abort', cancel, { once: true });
      }
    });
    try {
      signal?.throwIfAborted();
      return await operation();
    } finally {
      this.active--;
      this.pending.shift()?.();
    }
  }
}

function parseConcurrency(raw: string | undefined, fallback: number, maxLimit: number): number {
  const parsed = Number(raw);
  return Number.isFinite(parsed) && parsed > 0 ? Math.max(1, Math.min(maxLimit, Math.floor(parsed))) : fallback;
}

const interactiveLimit = parseConcurrency(
  process.env.AISECEDU_INTERACTIVE_MODEL_CONCURRENCY || process.env.AISECEDU_MODEL_CONCURRENCY,
  64,
  256,
);
const batchLimit = parseConcurrency(
  process.env.AISECEDU_BATCH_MODEL_CONCURRENCY,
  24,
  128,
);

const runtime = globalThis as typeof globalThis & {
  __aiseceduInteractiveModelGate?: ModelCallGate;
  __aiseceduBatchModelGate?: ModelCallGate;
};

export const interactiveModelGate = runtime.__aiseceduInteractiveModelGate ??= new ModelCallGate(interactiveLimit, 512);
export const batchModelGate = runtime.__aiseceduBatchModelGate ??= new ModelCallGate(batchLimit, 256);
export const modelCallGate = interactiveModelGate;
