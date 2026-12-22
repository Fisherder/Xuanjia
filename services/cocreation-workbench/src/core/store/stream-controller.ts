import { api, ApiError, getCsrfNonce, id, key } from '../api.ts';
import type {
  AnyRecord,
  ArtifactRevisionBinding,
  CanvasSelectionAnchor,
  CanvasViewMode,
  ContextPill,
  ReasoningStep,
  SSEEventType,
} from '../types.ts';

export interface StreamCursor {
  sessionSeq: number;
  deltaOffset: number;
}

export interface TurnStreamRequestBody {
  content: string;
  parentMessageId?: number | null;
  sourceRefs?: Array<{ type: string; id: string; version?: number }>;
  contextPills?: ContextPill[];
  artifactType?: string;
  learningPattern?: string;
  executionMode?: string;
  materialQuestion?: boolean;
  candidateMode?: string;
  candidateCount?: number;
  model?: string;
  regenerateStrategy?: string;
  baseArtifactRevision?: number | null;
  questionReply?: AnyRecord;
  planSourceMessageId?: number;
  canvasPatchRequest?: {
    artifactId: string;
    expectedRevision: number;
    filePath: string;
    instruction: string;
    anchor?: Pick<CanvasSelectionAnchor, 'startLine' | 'endLine' | 'selectedText' | 'prefixContext' | 'suffixContext'> | null;
    useOriginalSpeakerNotes?: boolean;
  };
  [extraKey: string]: unknown;
}

export interface CanvasPatchEventPayload {
  artifactId: string;
  filePath: string;
  mode?: 'anchored_replace' | 'full_replace';
  anchor?: { startLine: number; endLine: number };
  delta: string;
  isFinalChunk: boolean;
}

export interface BatchedStreamFrame {
  turnMessageId: number | null;
  msgDelta: string;
  reasonDelta: string;
  reasonSummaryLine?: string;
  patches: CanvasPatchEventPayload[];
}

export interface StreamStoreCallbacks {
  onSessionMeta: (meta: {
    threadId: string;
    runId?: string;
    userMessageId?: number;
    assistantMessageId?: number;
    parentMessageId?: number | null;
    branchIndex?: number;
    siblingCount?: number;
    projectId?: string | null;
    dojoId?: number | null;
    moduleIndex?: number | null;
    title?: string;
    model?: string;
    resumed?: boolean;
  }) => void;
  onReasoningStart: (payload: { turnMessageId: number | null; traceId: string; label: string }) => void;
  onReasoningDone: (payload: { turnMessageId: number | null; traceId?: string; durationMs?: number; collapsedLabel?: string; stepCount?: number }) => void;
  onToolStep: (payload: {
    turnMessageId: number | null;
    phase: 'call' | 'progress' | 'result';
    step: ReasoningStep;
    approvalRequest?: AnyRecord | null;
  }) => void;
  onBatchedFrame: (frame: BatchedStreamFrame) => void;
  onMessageDone: (payload: {
    turnMessageId: number | null;
    status: string;
    activeLeafMessageId?: number;
    artifactBindings?: ArtifactRevisionBinding[];
    metadata?: AnyRecord;
  }) => void;
  onCanvasOpen: (payload: {
    artifactId: string;
    artifactType: string;
    title: string;
    baseRevision?: number;
    targetRevision?: number;
    viewMode?: CanvasViewMode;
    activeFilePath?: string;
    autoOpenCanvas?: boolean;
    previewUrl?: string;
    downloadUrl?: string;
    autoValidation?: AnyRecord | null;
  }) => void;
  onCanvasRevisionCreated: (payload: {
    artifactId: string;
    revisionId: string;
    revisionNumber: number;
    artifactType?: string;
    title?: string;
    sourceMessageId?: number;
    diffSummary?: AnyRecord;
    autoOpenCanvas?: boolean;
    previewUrl?: string;
    downloadUrl?: string;
    autoValidation?: AnyRecord | null;
  }) => void;
  onVerifyLint: (payload: AnyRecord) => void;
  onVerifySandboxResult: (payload: AnyRecord) => void;
  onStreamAborted: (payload: { turnMessageId: number | null; reason?: string }) => void;
  onStreamError: (payload: {
    turnMessageId: number | null;
    code?: string;
    message: string;
    retryable?: boolean;
    retryAfterMs?: number;
  }) => void;
  onConnectionHealth: (health: 'online' | 'reconnecting' | 'rate_limited' | 'offline', waitMs?: number) => void;
}

export class FatalStreamError extends Error {
  status: number;
  code?: string;
  retryAfterMs?: number;

  constructor(
    message: string,
    status: number,
    code?: string,
    retryAfterMs?: number,
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfterMs = retryAfterMs;
  }
}

export interface ParsedSseFrame {
  id: string;
  event: string;
  data: string;
}

export class SseFrameParser {
  private buffer = '';
  private eventId = '';
  private eventType = 'message';
  private dataLines: string[] = [];

  feed(chunkText: string): ParsedSseFrame[] {
    this.buffer += chunkText;
    const frames: ParsedSseFrame[] = [];

    let newlineIdx: number;
    while ((newlineIdx = this.buffer.indexOf('\n')) !== -1) {
      const rawLine = this.buffer.slice(0, newlineIdx);
      this.buffer = this.buffer.slice(newlineIdx + 1);
      const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine;

      if (line === '') {
        if (this.dataLines.length > 0) {
          frames.push({
            id: this.eventId,
            event: this.eventType,
            data: this.dataLines.join('\n'),
          });
        }
        this.eventId = '';
        this.eventType = 'message';
        this.dataLines = [];
        continue;
      }

      if (line.startsWith(':')) continue;
      const colon = line.indexOf(':');
      const field = colon === -1 ? line : line.slice(0, colon);
      const val = colon === -1 ? '' : line.slice(colon + (line[colon + 1] === ' ' ? 2 : 1));

      if (field === 'id') this.eventId = val;
      else if (field === 'event') this.eventType = val;
      else if (field === 'data') this.dataLines.push(val);
    }

    return frames;
  }
}

function sleepWithSignal(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve();
      return;
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      resolve();
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

export function computeFullJitterBackoffMs(attempt: number, randomValue = Math.random()): number {
  const cappedExp = Math.min(15_000, 500 * Math.pow(2, Math.max(0, attempt)));
  return Math.round(cappedExp * (0.5 + randomValue * 0.5));
}

export class UnifiedStreamController {
  private abortController: AbortController | null = null;
  private activeThreadId: string | null = null;
  private activeRunId: string | null = null;
  private activeTurnMessageId: number | null = null;
  private lastEventId = '0:0';

  private pendingMessageDelta = '';
  private pendingReasoningDelta = '';
  private pendingReasoningSummary: string | undefined = undefined;
  private pendingCanvasPatches: CanvasPatchEventPayload[] = [];
  private rafHandle: number | ReturnType<typeof setTimeout> | null = null;
  private usingTimeoutRaf = false;

  private readonly callbacks: StreamStoreCallbacks;

  constructor(callbacks: StreamStoreCallbacks) {
    this.callbacks = callbacks;
  }

  isStreaming(): boolean {
    return this.abortController !== null && !this.abortController.signal.aborted;
  }

  getLastEventId(): string {
    return this.lastEventId;
  }

  getActiveThreadId(): string | null {
    return this.activeThreadId;
  }

  setActiveTurnMessageId(messageId: number | null): void {
    this.activeTurnMessageId = messageId;
  }

  readPersistedCursor(threadId: string): string {
    if (typeof sessionStorage === 'undefined') return '0:0';
    try {
      return sessionStorage.getItem(`aisecedu:v4:sse-cursor:${threadId}`) || '0:0';
    } catch {
      return '0:0';
    }
  }

  private persistResumeCursor(threadId: string, cursor: string): void {
    if (typeof sessionStorage === 'undefined') return;
    try {
      sessionStorage.setItem(`aisecedu:v4:sse-cursor:${threadId}`, cursor);
    } catch {
      return;
    }
  }

  disconnectLocalOnly(): void {
    this.flushPendingFrameNow();
    if (this.abortController) {
      this.abortController.abort('local_switch');
      this.abortController = null;
    }
  }

  async connectStream(params: {
    threadId: string;
    mode: 'new-turn' | 'resume';
    body?: TurnStreamRequestBody;
    idempotencyKey?: string;
    resumeFromEventId?: string;
    optimisticAssistantId?: number | null;
  }): Promise<void> {
    this.disconnectLocalOnly();
    const ac = new AbortController();
    this.abortController = ac;
    this.activeThreadId = params.threadId;
    this.activeTurnMessageId = params.optimisticAssistantId ?? null;
    this.lastEventId = params.resumeFromEventId || (params.mode === 'resume' ? this.readPersistedCursor(params.threadId) : '0:0');

    let attempt = 0;
    const turnIdempotencyKey = params.idempotencyKey || key();

    while (!ac.signal.aborted) {
      try {
        const isInitialPost = params.mode === 'new-turn' && attempt === 0;
        const url = isInitialPost
          ? `/pwncollege_api/v1/teaching/threads/${id(params.threadId)}/turns/stream`
          : `/pwncollege_api/v1/teaching/threads/${id(params.threadId)}/stream`;

        const headers: Record<string, string> = {
          Accept: 'text/event-stream',
          'Cache-Control': 'no-cache',
        };
        const csrf = getCsrfNonce();
        if (csrf) headers['CSRF-Token'] = csrf;

        if (isInitialPost) {
          headers['Content-Type'] = 'application/json';
          headers['Idempotency-Key'] = turnIdempotencyKey;
        } else if (this.lastEventId && this.lastEventId !== '0:0') {
          headers['Last-Event-ID'] = this.lastEventId;
        }

        const response = await fetch(url, {
          method: isInitialPost ? 'POST' : 'GET',
          credentials: 'same-origin',
          headers,
          body: isInitialPost ? JSON.stringify(params.body ?? {}) : undefined,
          signal: ac.signal,
        });

        if (isInitialPost && (response.status === 404 || response.status === 405)) {
          await this.fallbackLegacyTurnRequest(
            params.threadId,
            params.body ?? { content: '' },
            turnIdempotencyKey,
            ac.signal,
          );
          break;
        }

        if (!response.ok || !response.body) {
          throw await this.toStreamHttpError(response);
        }

        attempt = 0;
        this.callbacks.onConnectionHealth('online');
        const outcome = await this.consumeEventStream(params.threadId, response.body, ac.signal);
        if (outcome === 'completed') {
          break;
        }
        if (outcome === 'rollover') {
          continue;
        }
      } catch (err) {
        if (ac.signal.aborted) break;
        if (err instanceof FatalStreamError) {
          if (err.status === 429) {
            this.callbacks.onConnectionHealth('rate_limited', err.retryAfterMs ?? 5000);
          }
          this.callbacks.onStreamError({
            turnMessageId: this.activeTurnMessageId,
            code: err.code || (err.status === 429 ? 'RATE_LIMITED' : 'FATAL_HTTP'),
            message: err.message,
            retryable: err.status === 429 || err.status >= 500,
            retryAfterMs: err.retryAfterMs,
          });
          break;
        }
        attempt++;
        const backoffMs = computeFullJitterBackoffMs(attempt);
        this.callbacks.onConnectionHealth('reconnecting', backoffMs);
        await sleepWithSignal(backoffMs, ac.signal);
      }
    }

    if (this.abortController === ac) {
      this.abortController = null;
    }
  }

  async stopActiveGeneration(threadId?: string): Promise<void> {
    const targetThreadId = threadId || this.activeThreadId;
    const runId = this.activeRunId;
    const turnId = this.activeTurnMessageId;

    this.flushPendingFrameNow();
    if (this.abortController) {
      this.abortController.abort('user_stop');
      this.abortController = null;
    }

    this.callbacks.onStreamAborted({
      turnMessageId: turnId,
      reason: 'USER_STOP',
    });

    if (!targetThreadId) return;
    await api(`/threads/${id(targetThreadId)}/stop`, {
      method: 'POST',
      key: key(),
      body: { runId },
    }).catch(() => {});
  }

  private async fallbackLegacyTurnRequest(
    threadId: string,
    body: TurnStreamRequestBody,
    idempotencyKey: string,
    signal: AbortSignal,
  ): Promise<void> {
    const data = await api(`/threads/${id(threadId)}/messages`, {
      method: 'POST',
      body,
      key: idempotencyKey,
      signal,
    });
    const messages: AnyRecord[] = Array.isArray(data?.thread?.messages) ? data.thread.messages : [];
    const lastAssistant = [...messages].reverse().find((m) => m.role === 'assistant');
    const lastUser = [...messages].reverse().find((m) => m.role === 'user');

    this.callbacks.onSessionMeta({
      threadId,
      runId: data?.job?.id,
      userMessageId: lastUser?.id,
      assistantMessageId: lastAssistant?.id,
      title: data?.thread?.title,
    });

    if (lastAssistant?.content) {
      this.pendingMessageDelta += String(lastAssistant.content);
      this.flushPendingFrameNow();
    }

    if (!data?.job || ['SUCCEEDED', 'FAILED', 'CANCELED'].includes(data.job.status)) {
      this.callbacks.onMessageDone({
        turnMessageId: lastAssistant?.id ?? this.activeTurnMessageId,
        status: 'COMPLETED',
        activeLeafMessageId: lastAssistant?.id,
      });
    }
  }

  private async toStreamHttpError(response: Response): Promise<Error> {
    const retryAfter = response.headers.get('Retry-After');
    const retryAfterMs = retryAfter ? (Number(retryAfter) || 5) * 1000 : undefined;
    let message = `流式服务响应异常 (${response.status})`;
    let code: string | undefined;
    try {
      const payload = await response.json();
      const rawErr = typeof payload?.error === 'object' ? payload.error?.message : payload?.error;
      message = rawErr || payload?.message || message;
      code = payload?.errorCode || payload?.error?.code;
    } catch {
      void 0;
    }
    if (response.status === 429 || (response.status >= 400 && response.status < 500 && response.status !== 408)) {
      return new FatalStreamError(message, response.status, code, retryAfterMs);
    }
    return new ApiError(message, response.status, code);
  }

  private async consumeEventStream(
    threadId: string,
    stream: ReadableStream<Uint8Array>,
    signal: AbortSignal,
  ): Promise<'completed' | 'rollover' | 'disconnected'> {
    const reader = stream.getReader();
    const decoder = new TextDecoder('utf-8');
    const parser = new SseFrameParser();
    let requestedRollover = false;

    try {
      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (done) break;
        const text = decoder.decode(value, { stream: true });
        const frames = parser.feed(text);

        for (const frame of frames) {
          if (frame.id) {
            this.lastEventId = frame.id;
            this.persistResumeCursor(threadId, frame.id);
          }
          const action = this.dispatchParsedFrame(frame.event as SSEEventType, frame.data);
          if (action === 'terminal') {
            this.flushPendingFrameNow();
            return 'completed';
          }
          if (action === 'reconnect_rollover') {
            requestedRollover = true;
            this.flushPendingFrameNow();
            return 'rollover';
          }
        }
      }
      this.flushPendingFrameNow();
      if (requestedRollover) return 'rollover';
      return signal.aborted ? 'completed' : 'disconnected';
    } finally {
      reader.releaseLock();
    }
  }

  dispatchParsedFrame(
    eventType: SSEEventType | string,
    rawData: string,
  ): 'continue' | 'terminal' | 'reconnect_rollover' {
    let payload: AnyRecord;
    try {
      payload = JSON.parse(rawData);
    } catch {
      return 'continue';
    }

    if (typeof payload.runId === 'string') {
      this.activeRunId = payload.runId;
    }
    if (typeof payload.turnMessageId === 'number') {
      this.activeTurnMessageId = payload.turnMessageId;
    }

    switch (eventType) {
      case 'session.meta': {
        if (typeof payload.assistantMessageId === 'number') {
          this.activeTurnMessageId = payload.assistantMessageId;
        }
        this.callbacks.onSessionMeta({
          threadId: String(payload.threadId || this.activeThreadId || ''),
          runId: payload.runId,
          userMessageId: payload.userMessageId,
          assistantMessageId: payload.assistantMessageId,
          parentMessageId: payload.parentMessageId,
          branchIndex: payload.branchIndex,
          siblingCount: payload.siblingCount,
          projectId: payload.projectId,
          dojoId: payload.dojoId,
          moduleIndex: payload.moduleIndex,
          title: payload.title,
          model: payload.model,
          resumed: Boolean(payload.resumed),
        });
        return 'continue';
      }

      case 'reasoning.start': {
        this.callbacks.onReasoningStart({
          turnMessageId: this.activeTurnMessageId,
          traceId: String(payload.traceId || 'rt_0'),
          label: String(payload.label || '正在深度思考与规划…'),
        });
        return 'continue';
      }

      case 'reasoning.delta': {
        if (typeof payload.delta === 'string') {
          this.pendingReasoningDelta += payload.delta;
        }
        if (typeof payload.summaryLine === 'string') {
          this.pendingReasoningSummary = payload.summaryLine;
        }
        this.scheduleRafFlush();
        return 'continue';
      }

      case 'reasoning.done': {
        this.flushPendingFrameNow();
        this.callbacks.onReasoningDone({
          turnMessageId: this.activeTurnMessageId,
          traceId: payload.traceId,
          durationMs: payload.durationMs,
          collapsedLabel: payload.collapsedLabel,
          stepCount: payload.stepCount,
        });
        return 'continue';
      }

      case 'tool.call': {
        const toolName = String(payload.tool || 'tool');
        const kind: ReasoningStep['kind'] = toolName.includes('standards')
          ? 'standards_resolve'
          : toolName.includes('material')
            ? 'material_retrieve'
            : toolName.includes('sandbox')
              ? 'sandbox_verify'
              : toolName.includes('lint')
                ? 'lint_check'
                : toolName.includes('artifact') || toolName.includes('build')
                  ? 'artifact_build'
                  : 'tool_call';
        this.callbacks.onToolStep({
          turnMessageId: this.activeTurnMessageId,
          phase: 'call',
          step: {
            id: String(payload.callId || key()),
            kind,
            title: String(payload.title || toolName),
            status: 'running',
            startedAtMs: Date.now(),
            jobId: payload.jobId,
            meta: payload,
          },
        });
        return 'continue';
      }

      case 'tool.progress': {
        this.callbacks.onToolStep({
          turnMessageId: this.activeTurnMessageId,
          phase: 'progress',
          step: {
            id: String(payload.callId || payload.jobId || 'progress'),
            kind: 'artifact_build',
            title: String(payload.label || payload.stage || '正在生成…'),
            detail: payload.message ? String(payload.message) : undefined,
            status: 'running',
            startedAtMs: Date.now(),
            jobId: payload.jobId,
            meta: payload,
          },
        });
        return 'continue';
      }

      case 'tool.result': {
        const failed = payload.status === 'FAILED' || payload.status === 'ERROR';
        this.callbacks.onToolStep({
          turnMessageId: this.activeTurnMessageId,
          phase: 'result',
          approvalRequest: payload.approvalRequest ?? null,
          step: {
            id: String(payload.callId || payload.jobId || 'result'),
            kind: 'tool_call',
            title: String(payload.title || payload.tool || '工具调用已完成'),
            detail: payload.outputSummary ? String(payload.outputSummary) : undefined,
            status: failed ? 'failed' : 'completed',
            startedAtMs: Date.now() - Number(payload.durationMs || 0),
            endedAtMs: Date.now(),
            durationMs: typeof payload.durationMs === 'number' ? payload.durationMs : undefined,
            exitCode: typeof payload.exitCode === 'number' ? payload.exitCode : null,
            jobId: payload.jobId,
            standardsDigest: payload.standardsProvenance?.digest,
            sourceMaterial: payload.sourceMaterial,
            meta: payload,
          },
        });
        return 'continue';
      }

      case 'message.delta': {
        if (typeof payload.delta === 'string') {
          this.pendingMessageDelta += payload.delta;
          this.scheduleRafFlush();
        }
        return 'continue';
      }

      case 'canvas.open': {
        this.flushPendingFrameNow();
        this.callbacks.onCanvasOpen({
          artifactId: String(payload.artifactId),
          artifactType: String(payload.artifactType || 'slide-deck'),
          title: String(payload.title || '共创画布'),
          baseRevision: payload.baseRevision,
          targetRevision: payload.targetRevision,
          viewMode: payload.viewMode === 'edit' || payload.viewMode === 'preview' ? payload.viewMode : undefined,
          activeFilePath: payload.activeFilePath,
          autoOpenCanvas: typeof payload.autoOpenCanvas === 'boolean' ? payload.autoOpenCanvas : undefined,
          previewUrl: typeof payload.previewUrl === 'string' ? payload.previewUrl : undefined,
          downloadUrl: typeof payload.downloadUrl === 'string' ? payload.downloadUrl : undefined,
          autoValidation: payload.autoValidation ?? null,
        });
        return 'continue';
      }

      case 'canvas.patch': {
        this.pendingCanvasPatches.push({
          artifactId: String(payload.artifactId || ''),
          filePath: String(payload.filePath || 'content.md'),
          mode: payload.mode,
          anchor: payload.anchor,
          delta: String(payload.delta ?? ''),
          isFinalChunk: Boolean(payload.isFinalChunk),
        });
        this.scheduleRafFlush();
        return 'continue';
      }

      case 'canvas.revision_created': {
        this.flushPendingFrameNow();
        this.callbacks.onCanvasRevisionCreated({
          artifactId: String(payload.artifactId),
          revisionId: String(payload.revisionId || ''),
          revisionNumber: Number(payload.revisionNumber || 1),
          artifactType: payload.artifactType ? String(payload.artifactType) : undefined,
          title: payload.title ? String(payload.title) : undefined,
          sourceMessageId: payload.sourceMessageId,
          diffSummary: payload.diffSummary,
          autoOpenCanvas: typeof payload.autoOpenCanvas === 'boolean' ? payload.autoOpenCanvas : undefined,
          previewUrl: typeof payload.previewUrl === 'string' ? payload.previewUrl : undefined,
          downloadUrl: typeof payload.downloadUrl === 'string' ? payload.downloadUrl : undefined,
          autoValidation: payload.autoValidation ?? null,
        });
        return 'continue';
      }

      case 'verify.lint': {
        this.callbacks.onVerifyLint(payload);
        return 'continue';
      }

      case 'verify.sandbox_result': {
        this.callbacks.onVerifySandboxResult(payload);
        return 'continue';
      }

      case 'message.done': {
        this.flushPendingFrameNow();
        this.callbacks.onMessageDone({
          turnMessageId: this.activeTurnMessageId,
          status: String(payload.status || 'COMPLETED'),
          activeLeafMessageId: payload.activeLeafMessageId,
          artifactBindings: Array.isArray(payload.artifactBindings) ? payload.artifactBindings : undefined,
          metadata: payload.metadata,
        });
        return 'terminal';
      }

      case 'stream.aborted': {
        this.flushPendingFrameNow();
        this.callbacks.onStreamAborted({
          turnMessageId: this.activeTurnMessageId,
          reason: payload.reason,
        });
        return 'terminal';
      }

      case 'stream.error': {
        this.flushPendingFrameNow();
        this.callbacks.onStreamError({
          turnMessageId: this.activeTurnMessageId,
          code: payload.code,
          message: String(payload.message || '流式生成中断，请稍后重试。'),
          retryable: Boolean(payload.retryable),
          retryAfterMs: payload.retryAfterMs,
        });
        return 'terminal';
      }

      case 'stream.reconnect': {
        if (typeof payload.resumeEventId === 'string' && payload.resumeEventId) {
          this.lastEventId = payload.resumeEventId;
          if (this.activeThreadId) {
            this.persistResumeCursor(this.activeThreadId, payload.resumeEventId);
          }
        }
        return 'reconnect_rollover';
      }

      default:
        return 'continue';
    }
  }

  private scheduleRafFlush(): void {
    if (this.rafHandle !== null) return;
    if (typeof requestAnimationFrame === 'function') {
      this.usingTimeoutRaf = false;
      this.rafHandle = requestAnimationFrame(() => {
        this.rafHandle = null;
        this.flushPendingFrameNow();
      });
    } else {
      this.usingTimeoutRaf = true;
      this.rafHandle = setTimeout(() => {
        this.rafHandle = null;
        this.flushPendingFrameNow();
      }, 16);
    }
  }

  flushPendingFrameNow(): void {
    if (this.rafHandle !== null) {
      if (this.usingTimeoutRaf) {
        clearTimeout(this.rafHandle as ReturnType<typeof setTimeout>);
      } else if (typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(this.rafHandle as number);
      }
      this.rafHandle = null;
    }

    if (
      !this.pendingMessageDelta &&
      !this.pendingReasoningDelta &&
      this.pendingReasoningSummary === undefined &&
      this.pendingCanvasPatches.length === 0
    ) {
      return;
    }

    const frame: BatchedStreamFrame = {
      turnMessageId: this.activeTurnMessageId,
      msgDelta: this.pendingMessageDelta,
      reasonDelta: this.pendingReasoningDelta,
      reasonSummaryLine: this.pendingReasoningSummary,
      patches: this.pendingCanvasPatches,
    };

    this.pendingMessageDelta = '';
    this.pendingReasoningDelta = '';
    this.pendingReasoningSummary = undefined;
    this.pendingCanvasPatches = [];

    this.callbacks.onBatchedFrame(frame);
  }
}
