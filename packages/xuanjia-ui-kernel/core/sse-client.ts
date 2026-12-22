export interface SseFrame {
  id?: string;
  event: string;
  data: string;
}

export interface StreamingCallbacks {
  onMeta?: (payload: Record<string, any>) => void;
  onDelta?: (deltaText: string, accumulated: string) => void;
  onThought?: (deltaText: string, accumulated: string) => void;
  onDone?: (payload: Record<string, any>) => void;
  onAborted?: (payload: Record<string, any>) => void;
  onError?: (error: Error) => void;
  onEvent?: (frame: SseFrame, parsed: Record<string, any> | null) => void;
}

export interface StreamStartOptions {
  url: string;
  method?: 'POST' | 'GET';
  body?: Record<string, unknown>;
  csrfNonce?: string;
  lastEventId?: string;
  headers?: Record<string, string>;
  stopUrl?: string;
  stopBody?: Record<string, unknown>;
  callbacks: StreamingCallbacks;
}

export function parseSseChunk(buffer: string): { frames: SseFrame[]; remainder: string } {
  const normalized = buffer.replace(/\r\n/g, '\n');
  const blocks = normalized.split('\n\n');
  const remainder = blocks.pop() ?? '';
  const frames: SseFrame[] = [];

  for (const block of blocks) {
    const lines = block.split('\n');
    let id: string | undefined;
    let event = 'message';
    const dataLines: string[] = [];
    for (const line of lines) {
      if (!line || line.startsWith(':')) continue;
      const colonIdx = line.indexOf(':');
      const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
      const value = colonIdx === -1 ? '' : line.slice(colonIdx + 1).replace(/^ /, '');
      if (field === 'id') id = value;
      else if (field === 'event') event = value;
      else if (field === 'data') dataLines.push(value);
    }
    if (dataLines.length > 0 || id !== undefined) {
      frames.push({ id, event, data: dataLines.join('\n') });
    }
  }
  return { frames, remainder };
}

export class XuanjiaSseClient {
  private abortController: AbortController | null = null;
  private lastEventId = '';
  private activeStopUrl = '';
  private activeStopBody: Record<string, unknown> | undefined;
  private activeCsrfNonce = '';
  private pendingDelta = '';
  private accumulatedText = '';
  private pendingThought = '';
  private accumulatedThought = '';
  private rafId: number | null = null;
  private activeCallbacks: StreamingCallbacks | null = null;
  private running = false;

  get isStreaming(): boolean {
    return this.running;
  }

  get cursor(): string {
    return this.lastEventId;
  }

  async start(options: StreamStartOptions): Promise<void> {
    this.cancelLocal();
    this.abortController = new AbortController();
    this.activeCallbacks = options.callbacks;
    this.activeStopUrl = options.stopUrl || '';
    this.activeStopBody = options.stopBody;
    this.activeCsrfNonce = options.csrfNonce || '';
    this.pendingDelta = '';
    this.accumulatedText = '';
    this.pendingThought = '';
    this.accumulatedThought = '';
    if (options.lastEventId) this.lastEventId = options.lastEventId;
    this.running = true;

    const headers: Record<string, string> = {
      Accept: 'text/event-stream',
      ...(options.headers || {}),
    };
    if (options.method !== 'GET') {
      headers['Content-Type'] = 'application/json';
    }
    if (options.csrfNonce) {
      headers['CSRF-Token'] = options.csrfNonce;
    }
    if (this.lastEventId) {
      headers['Last-Event-ID'] = this.lastEventId;
    }

    try {
      const response = await fetch(options.url, {
        method: options.method || 'POST',
        headers,
        body: options.method === 'GET' ? undefined : JSON.stringify(options.body || {}),
        signal: this.abortController.signal,
        credentials: 'same-origin',
      });

      if (!response.ok || !response.body) {
        throw new Error(`SSE request failed (${response.status})`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { frames, remainder } = parseSseChunk(buffer);
        buffer = remainder;
        for (const frame of frames) {
          this.handleFrame(frame);
        }
      }
      this.flushBuffered();
    } catch (error) {
      if ((error as Error)?.name !== 'AbortError') {
        options.callbacks.onError?.(error instanceof Error ? error : new Error(String(error)));
      }
    } finally {
      this.flushBuffered();
      this.running = false;
    }
  }

  async fastStop(extraBody?: Record<string, unknown>): Promise<void> {
    const stopUrl = this.activeStopUrl;
    const body = { ...(this.activeStopBody || {}), ...(extraBody || {}) };
    const csrf = this.activeCsrfNonce;
    this.cancelLocal();

    if (!stopUrl) return;
    try {
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (csrf) headers['CSRF-Token'] = csrf;
      await fetch(stopUrl, {
        method: 'POST',
        headers,
        body: JSON.stringify(body),
        credentials: 'same-origin',
        keepalive: true,
      });
    } catch {
      return;
    }
  }

  cancelLocal(): void {
    if (this.rafId !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.abortController?.abort();
    this.abortController = null;
    this.running = false;
  }

  private scheduleFlush(): void {
    if (this.rafId !== null) return;
    const flush = () => {
      this.rafId = null;
      this.flushBuffered();
    };
    if (typeof requestAnimationFrame === 'function') {
      this.rafId = requestAnimationFrame(flush);
    } else {
      flush();
    }
  }

  private flushBuffered(): void {
    if (this.pendingThought) {
      const chunk = this.pendingThought;
      this.pendingThought = '';
      this.accumulatedThought += chunk;
      this.activeCallbacks?.onThought?.(chunk, this.accumulatedThought);
    }
    if (this.pendingDelta) {
      const chunk = this.pendingDelta;
      this.pendingDelta = '';
      this.accumulatedText += chunk;
      this.activeCallbacks?.onDelta?.(chunk, this.accumulatedText);
    }
  }

  private handleFrame(frame: SseFrame): void {
    if (frame.id) this.lastEventId = frame.id;
    let parsed: Record<string, any> | null = null;
    try {
      parsed = frame.data ? JSON.parse(frame.data) : null;
    } catch {
      parsed = null;
    }
    this.activeCallbacks?.onEvent?.(frame, parsed);

    if (frame.event === 'session.meta') {
      this.activeCallbacks?.onMeta?.(parsed || {});
      return;
    }

    if (frame.event === 'message.delta' || frame.event === 'delta') {
      const text = String(parsed?.delta ?? parsed?.text ?? parsed?.content ?? '');
      if (text) {
        this.pendingDelta += text;
        this.scheduleFlush();
      }
      return;
    }

    if (frame.event === 'reasoning.delta' || frame.event === 'thought.delta') {
      const text = String(parsed?.delta ?? parsed?.text ?? '');
      if (text) {
        this.pendingThought += text;
        this.scheduleFlush();
      }
      return;
    }

    if (frame.event === 'message.done' || frame.event === 'done') {
      this.flushBuffered();
      this.activeCallbacks?.onDone?.(parsed || {});
      return;
    }

    if (frame.event === 'stream.aborted' || frame.event === 'aborted') {
      this.flushBuffered();
      this.activeCallbacks?.onAborted?.(parsed || {});
    }
  }
}
