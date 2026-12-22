import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  BookmarkPlus,
  Camera,
  ChevronDown,
  ChevronRight,
  Crop,
  Plus,
  Send,
  ShieldAlert,
  Sparkles,
  Square,
  Terminal,
  X,
} from 'lucide-react';
import {
  ESCAPE_LEVEL,
  XuanjiaSseClient,
  type DiagnosticTutorAttachment,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson, escStack, getCsrfNonce } from '../shared/runtime.ts';

const MAX_WEBP_BYTES = 250 * 1024;
const MAX_TERMINAL_LINES = 50;
const FLAG_REDACTION_RE = /(?:pwn\.college|aisecedu|flag|ctf)\{[^}\r\n]{1,256}\}/gi;

export function redactFlagTokens(raw: string): string {
  return String(raw || '').replace(FLAG_REDACTION_RE, '[REDACTED_FLAG]');
}

export function sanitizeTerminalTail(raw: string): string {
  const lines = String(raw || '').split(/\r?\n/);
  const tail = lines.slice(-MAX_TERMINAL_LINES).join('\n');
  return redactFlagTokens(tail).slice(-8000);
}

export function estimateDataUrlBytes(dataUrl: string): number {
  const idx = dataUrl.indexOf(',');
  if (idx < 0) return 0;
  return Math.floor(((dataUrl.length - idx - 1) * 3) / 4);
}

export interface LabContextAttachment {
  screenshotDataUrl?: string;
  activeRuntimeTab?: string;
  terminalTail?: string;
  failedCheckSummary?: string;
  simulationTurn?: number;
  currentStageId?: string;
}

export interface TutorMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  thought?: string;
  thoughtSeconds?: number;
  quote?: string;
  attachedSummary?: string;
  aborted?: boolean;
}

export interface TutorDrawerProps {
  dojoRef: string;
  moduleIndex: number;
  itemId: string;
  itemTitle: string;
  attemptId?: number | string | null;
  isHighStakesExam?: boolean;
  labRunning?: boolean;
  activeRuntimeTab?: string;
  currentStageId?: string;
  simulationTurn?: number;
  failedCheckSummary?: string;
  pendingQuote?: { text: string; anchorRef: string } | null;
  pendingLabContext?: LabContextAttachment | null;
  pendingDiagnosticContext?: DiagnosticTutorAttachment | null;
  gradingDiagnosticContext?: DiagnosticTutorAttachment | null;
  onClearQuote?: () => void;
  onClearLabContext?: () => void;
  onClearDiagnosticContext?: () => void;
  onRequestLabCapture?: (
    mode: 'viewport' | 'region' | 'terminal-tail',
  ) => Promise<Partial<LabContextAttachment> | null>;
  onSaveAsNote?: (content: string, anchorRef?: string) => void;
}

export function TutorDrawer({
  dojoRef,
  moduleIndex,
  itemId,
  itemTitle,
  attemptId,
  isHighStakesExam = false,
  labRunning = false,
  activeRuntimeTab,
  currentStageId,
  simulationTurn,
  failedCheckSummary,
  pendingQuote,
  pendingLabContext,
  pendingDiagnosticContext,
  gradingDiagnosticContext,
  onClearQuote,
  onClearLabContext,
  onClearDiagnosticContext,
  onRequestLabCapture,
  onSaveAsNote,
}: TutorDrawerProps) {
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState<TutorMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [expandedThoughts, setExpandedThoughts] = useState<Record<string, boolean>>({});
  const [attachMenuOpen, setAttachMenuOpen] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [labAttachment, setLabAttachment] = useState<LabContextAttachment | null>(null);
  const [diagnosticAttachment, setDiagnosticAttachment] = useState<DiagnosticTutorAttachment | null>(null);
  const [attachError, setAttachError] = useState<string | null>(null);
  const incomingDiagnostic = pendingDiagnosticContext ?? gradingDiagnosticContext ?? null;
  const canAttachLab = Boolean(labRunning && onRequestLabCapture);
  const canShowAttachBar = canAttachLab || Boolean(failedCheckSummary);
  const sseRef = useRef<XuanjiaSseClient | null>(null);
  const streamStartedAt = useRef<number>(0);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!labRunning) {
      setAttachMenuOpen(false);
      setAttachError(null);
    }
  }, [labRunning]);

  useEffect(() => {
    if (!pendingLabContext) return;
    setLabAttachment((prev) => {
      const merged: LabContextAttachment = { ...(prev || {}), ...pendingLabContext };
      if (merged.terminalTail) merged.terminalTail = sanitizeTerminalTail(merged.terminalTail);
      if (merged.failedCheckSummary) merged.failedCheckSummary = redactFlagTokens(merged.failedCheckSummary);
      if (isHighStakesExam) delete merged.screenshotDataUrl;
      return merged;
    });
  }, [isHighStakesExam, pendingLabContext]);

  useEffect(() => {
    if (!incomingDiagnostic || isHighStakesExam) {
      if (isHighStakesExam) setDiagnosticAttachment(null);
      return;
    }
    setDiagnosticAttachment({
      ...incomingDiagnostic,
      redactedRationale: redactFlagTokens(incomingDiagnostic.redactedRationale),
      redactedDiffSnippet: incomingDiagnostic.redactedDiffSnippet
        ? redactFlagTokens(incomingDiagnostic.redactedDiffSnippet)
        : undefined,
    });
  }, [incomingDiagnostic, isHighStakesExam]);

  useEffect(() => {
    if (!sseRef.current) sseRef.current = new XuanjiaSseClient();
    return () => {
      sseRef.current?.cancelLocal();
    };
  }, []);

  useEffect(() => {
    if (!attachMenuOpen) return;
    return escStack.push('tutor-attach-menu', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
      setAttachMenuOpen(false);
      return true;
    });
  }, [attachMenuOpen]);

  useEffect(() => {
    if (!streaming) return;
    return escStack.push('tutor-sse-stream', ESCAPE_LEVEL.ACTIVE_STREAM, () => {
      void handleStop();
      return true;
    });
  }, [streaming]);

  const handleStop = async () => {
    await sseRef.current?.fastStop({ attemptId, dojoRef, itemId });
    setStreaming(false);
    setMessages((prev) =>
      prev.map((m, idx) => (idx === prev.length - 1 && m.role === 'assistant' ? { ...m, aborted: true } : m)),
    );
  };

  const handleCapture = async (mode: 'viewport' | 'region' | 'terminal-tail' | 'failed-summary') => {
    setAttachMenuOpen(false);
    setAttachError(null);

    if (mode === 'failed-summary') {
      if (!failedCheckSummary) return;
      setLabAttachment((prev) => ({
        ...(prev || {}),
        failedCheckSummary: redactFlagTokens(failedCheckSummary),
        activeRuntimeTab,
        currentStageId,
        simulationTurn,
      }));
      return;
    }

    if ((mode === 'viewport' || mode === 'region') && isHighStakesExam) {
      setAttachError('考场模式已禁用画面截屏分析，请直接通过文字提问。');
      return;
    }

    if (!labRunning || !onRequestLabCapture) {
      return;
    }

    setCapturing(true);
    try {
      const captured = await onRequestLabCapture(mode);
      if (!captured) {
        return;
      }
      if (captured.screenshotDataUrl && estimateDataUrlBytes(captured.screenshotDataUrl) > MAX_WEBP_BYTES) {
        setAttachError('截屏体积超过 250KB WebP 上限，请缩小局部框选范围后重试。');
        return;
      }
      setLabAttachment((prev) => ({
        ...(prev || {}),
        screenshotDataUrl: captured.screenshotDataUrl ?? prev?.screenshotDataUrl,
        terminalTail: captured.terminalTail ? sanitizeTerminalTail(captured.terminalTail) : prev?.terminalTail,
        failedCheckSummary: captured.failedCheckSummary
          ? redactFlagTokens(captured.failedCheckSummary)
          : prev?.failedCheckSummary,
        activeRuntimeTab: captured.activeRuntimeTab || activeRuntimeTab || prev?.activeRuntimeTab,
        currentStageId: captured.currentStageId || currentStageId || prev?.currentStageId,
        simulationTurn: captured.simulationTurn ?? simulationTurn ?? prev?.simulationTurn,
      }));
    } finally {
      setCapturing(false);
    }
  };

  const clearAttachment = () => {
    setLabAttachment(null);
    setAttachError(null);
    onClearLabContext?.();
  };

  const clearDiagnosticAttachment = () => {
    setDiagnosticAttachment(null);
    onClearDiagnosticContext?.();
  };

  const handleSend = async () => {
    const question = input.trim();
    if (!question || streaming) return;
    const quoteText = pendingQuote?.text || '';
    const quoteAnchor = pendingQuote?.anchorRef || '';

    const normalizedDiagnostic: DiagnosticTutorAttachment | undefined =
      diagnosticAttachment && !isHighStakesExam
        ? {
            ...diagnosticAttachment,
            redactedRationale: redactFlagTokens(diagnosticAttachment.redactedRationale),
            redactedDiffSnippet: diagnosticAttachment.redactedDiffSnippet
              ? redactFlagTokens(diagnosticAttachment.redactedDiffSnippet)
              : undefined,
          }
        : undefined;

    const normalizedLabContext: LabContextAttachment | undefined = labAttachment
      ? {
          screenshotDataUrl: isHighStakesExam ? undefined : labAttachment.screenshotDataUrl,
          activeRuntimeTab: labAttachment.activeRuntimeTab || activeRuntimeTab,
          terminalTail: labAttachment.terminalTail ? sanitizeTerminalTail(labAttachment.terminalTail) : undefined,
          failedCheckSummary: labAttachment.failedCheckSummary
            ? redactFlagTokens(labAttachment.failedCheckSummary)
            : undefined,
          simulationTurn: labAttachment.simulationTurn ?? simulationTurn,
          currentStageId: labAttachment.currentStageId || currentStageId,
        }
      : undefined;

    const summaryParts: string[] = [];
    if (normalizedLabContext?.screenshotDataUrl) summaryParts.push('视口快照');
    if (normalizedLabContext?.terminalTail) summaryParts.push('终端脱敏日志');
    if (normalizedLabContext?.failedCheckSummary) summaryParts.push('失败核验摘要');
    if (normalizedDiagnostic) {
      summaryParts.push(
        normalizedDiagnostic.materialAnchor
          ? `批改诊断 · P.${normalizedDiagnostic.materialAnchor.pageNumber}`
          : `批改诊断 · ${normalizedDiagnostic.criterionTitle}`,
      );
    }

    const userMsg: TutorMessage = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: question,
      quote: quoteText || undefined,
      attachedSummary: summaryParts.length > 0 ? summaryParts.join(' · ') : undefined,
    };
    const assistantId = `a-${Date.now() + 1}`;
    const assistantPlaceholder: TutorMessage = {
      id: assistantId,
      role: 'assistant',
      content: '',
      thought: '',
    };

    setMessages((prev) => [...prev, userMsg, assistantPlaceholder]);
    setInput('');
    onClearQuote?.();
    clearAttachment();
    clearDiagnosticAttachment();
    setStreaming(true);
    streamStartedAt.current = Date.now();

    let receivedAnyDelta = false;
    const client = sseRef.current || new XuanjiaSseClient();
    sseRef.current = client;

    await client.start({
      url: '/pwncollege_api/v1/learning/tutor/turns/stream',
      method: 'POST',
      csrfNonce: getCsrfNonce(),
      stopUrl: '/pwncollege_api/v1/learning/tutor/stop',
      stopBody: { attemptId, dojo: dojoRef, moduleIndex, itemId },
      body: {
        question,
        attemptId: attemptId ?? undefined,
        dojo: dojoRef,
        moduleIndex,
        itemId,
        itemTitle,
        hintLevel: 'auto',
        quoteAnchor: quoteText ? `${quoteAnchor}: ${quoteText.slice(0, 480)}` : undefined,
        labContext: normalizedLabContext,
        diagnosticContext: normalizedDiagnostic,
        socraticNoAnswerLeak: Boolean(normalizedDiagnostic),
      },
      callbacks: {
        onThought: (_delta, fullThought) => {
          const secs = Math.max(1, Math.round((Date.now() - streamStartedAt.current) / 1000));
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, thought: fullThought, thoughtSeconds: secs } : m)),
          );
        },
        onDelta: (_delta, fullText) => {
          receivedAnyDelta = true;
          setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, content: fullText } : m)));
          if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
        },
        onDone: (payload) => {
          setStreaming(false);
          const finalContent = String(payload?.content || payload?.reply || '');
          if (finalContent) {
            receivedAnyDelta = true;
            setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, content: finalContent } : m)));
          }
        },
        onAborted: (payload) => {
          setStreaming(false);
          const fallbackMsg =
            payload?.reason === 'SAFETY_REDACTION'
              ? String(payload?.fallback || '为保护实训独立思考，请沿着当前报错线索检查输入边界与状态变化。')
              : undefined;
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? { ...m, content: fallbackMsg || m.content || '已停止生成。', aborted: true }
                : m,
            ),
          );
        },
        onError: async () => {
          if (receivedAnyDelta) {
            setStreaming(false);
            return;
          }
          const legacyBody: Record<string, unknown> = { question };
          if (attemptId !== undefined && attemptId !== null && String(attemptId).trim() !== '') {
            legacyBody.attemptId = attemptId;
          }
          const legacy = await apiJson<any>('/pwncollege_api/v1/learning/tutor', {
            method: 'POST',
            body: legacyBody,
          });
          setStreaming(false);
          const reply =
            legacy.data?.data?.reply ||
            legacy.data?.reply ||
            legacy.data?.message ||
            'AI 助教暂时繁忙，请结合当前章节提示稍后重试。';
          setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, content: String(reply) } : m)));
        },
      },
    });
    setStreaming(false);
  };

  const screenshotKb = labAttachment?.screenshotDataUrl
    ? Math.max(1, Math.round(estimateDataUrlBytes(labAttachment.screenshotDataUrl) / 1024))
    : 0;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {isHighStakesExam && (
        <div
          style={{
            padding: '8px 14px',
            borderBottom: '1px solid var(--cgpt-border-subtle)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            fontSize: 12,
            color: 'var(--cgpt-status-warn)',
          }}
        >
          <span
            data-testid="tutor-exam-lock-badge"
            style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
          >
            <ShieldAlert size={13} />
            考场引导模式（仅提供基础方向提示）
          </span>
        </div>
      )}

      <div
        ref={listRef}
        style={{
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          padding: 14,
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}
      >
        {messages.length === 0 && (
          <div style={{ fontSize: 13.5, color: 'var(--cgpt-text-secondary)', padding: '12px 4px', lineHeight: 1.6 }}>
            围绕当前小节「{itemTitle}」提问，或在左侧划选段落点击 <strong>Ask AI</strong>
            {canAttachLab ? (
              <>
                ，也可点击下方 <strong>附带实验现场</strong> 传入终端输出或视口快照
              </>
            ) : null}
            。助教将结合你的学习进度循序渐进启发思路，不直接泄露答案。
          </div>
        )}
        {messages.map((msg) => (
          <div
            key={msg.id}
            style={{
              alignSelf: msg.role === 'user' ? 'flex-end' : 'stretch',
              maxWidth: msg.role === 'user' ? '86%' : '100%',
              background: msg.role === 'user' ? 'var(--cgpt-bg-user-bubble)' : 'transparent',
              borderRadius: msg.role === 'user' ? 'var(--cgpt-radius-bubble)' : 0,
              padding: msg.role === 'user' ? '10px 14px' : '2px 0',
              fontSize: 14.5,
              lineHeight: 1.6,
            }}
          >
            {msg.attachedSummary && (
              <div
                style={{
                  fontSize: 11.5,
                  color: 'var(--cgpt-accent-brand)',
                  marginBottom: 4,
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                }}
              >
                <Camera size={11} />
                已附带：{msg.attachedSummary}
              </div>
            )}
            {msg.quote && (
              <div
                style={{
                  fontSize: 12.5,
                  color: 'var(--cgpt-text-secondary)',
                  borderLeft: '2px solid var(--cgpt-accent-brand)',
                  paddingLeft: 8,
                  marginBottom: 6,
                }}
              >
                “{msg.quote.slice(0, 140)}”
              </div>
            )}
            {msg.thought && (
              <div style={{ marginBottom: 6 }}>
                <button
                  type="button"
                  className="xj-btn xj-btn-ghost xj-btn-sm"
                  style={{ height: 26, paddingInline: 6, fontSize: 12.5 }}
                  onClick={() => setExpandedThoughts((prev) => ({ ...prev, [msg.id]: !prev[msg.id] }))}
                >
                  {expandedThoughts[msg.id] ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                  <span>Thought for {msg.thoughtSeconds || 1}s</span>
                </button>
                {expandedThoughts[msg.id] && (
                  <div
                    style={{
                      marginTop: 4,
                      padding: '8px 10px',
                      borderRadius: 8,
                      background: 'var(--cgpt-bg-sidebar)',
                      fontSize: 12.5,
                      color: 'var(--cgpt-text-secondary)',
                      whiteSpace: 'pre-wrap',
                    }}
                  >
                    {msg.thought}
                  </div>
                )}
              </div>
            )}
            <div style={{ whiteSpace: 'pre-wrap' }}>{msg.content || (streaming ? '思考中…' : '')}</div>
            {msg.role === 'assistant' && msg.content && onSaveAsNote && (
              <div style={{ marginTop: 6, display: 'flex', gap: 6 }}>
                <button
                  type="button"
                  className="xj-btn xj-btn-ghost xj-btn-sm"
                  style={{ height: 26, fontSize: 12.5 }}
                  onClick={() => onSaveAsNote(msg.content)}
                >
                  <BookmarkPlus size={13} strokeWidth={1.75} />
                  存入随堂笔记
                </button>
              </div>
            )}
          </div>
        ))}
      </div>

      <div
        style={{
          padding: 12,
          borderTop: '1px solid var(--cgpt-border-subtle)',
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
          position: 'relative',
        }}
      >
        {canShowAttachBar && (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <button
              type="button"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              data-testid="tutor-attach-lab-btn"
              aria-expanded={attachMenuOpen}
              disabled={capturing}
              style={{ height: 26, fontSize: 12, borderRadius: 'var(--cgpt-radius-pill)' }}
              onClick={() => setAttachMenuOpen((v) => !v)}
            >
              <Plus size={13} strokeWidth={1.75} />
              {capturing ? '正在采集现场…' : '附带实验现场'}
            </button>
            {labRunning && (
              <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>
                自动隐藏敏感 Flag
              </span>
            )}
          </div>
        )}

        {attachMenuOpen && canShowAttachBar && (
          <div
            data-testid="tutor-attach-menu"
            role="menu"
            style={{
              position: 'absolute',
              left: 12,
              bottom: 'calc(100% - 4px)',
              zIndex: 'var(--cgpt-z-popover, 70)' as any,
              width: 248,
              padding: 6,
              borderRadius: 'var(--cgpt-radius-menu)',
              background: 'var(--cgpt-bg-elevated)',
              border: '1px solid var(--cgpt-border-default)',
              boxShadow: 'var(--cgpt-shadow-popover)',
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
            }}
          >
            {canAttachLab && (
              <>
                <button
                  type="button"
                  role="menuitem"
                  className="xj-menu-item"
                  disabled={isHighStakesExam}
                  title={isHighStakesExam ? '考场模式禁用截屏分析' : '框选实验视口区域 (<=250KB WebP)'}
                  onClick={() => void handleCapture('region')}
                >
                  <Crop size={14} strokeWidth={1.75} />
                  <span style={{ flex: 1, textAlign: 'left' }}>局部框选截屏 (≤250KB WebP)</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="xj-menu-item"
                  disabled={isHighStakesExam}
                  onClick={() => void handleCapture('viewport')}
                >
                  <Camera size={14} strokeWidth={1.75} />
                  <span style={{ flex: 1, textAlign: 'left' }}>当前实验视口快照</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="xj-menu-item"
                  onClick={() => void handleCapture('terminal-tail')}
                >
                  <Terminal size={14} strokeWidth={1.75} />
                  <span style={{ flex: 1, textAlign: 'left' }}>终端最近 50 行（自动脱敏）</span>
                </button>
              </>
            )}
            {failedCheckSummary && (
              <button
                type="button"
                role="menuitem"
                className="xj-menu-item"
                onClick={() => void handleCapture('failed-summary')}
              >
                <AlertTriangle size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-warn)' }} />
                <span style={{ flex: 1, textAlign: 'left' }}>附带失败检查摘要</span>
              </button>
            )}
          </div>
        )}

        {attachError && (
          <div style={{ fontSize: 12, color: 'var(--cgpt-status-warn)' }}>{attachError}</div>
        )}

        {diagnosticAttachment && !isHighStakesExam && (
          <div className="xj-tutor-diagnostic-card" data-testid="tutor-diagnostic-context-preview">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
              <span style={{ fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <Sparkles size={12} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                <span>当前批改诊断上下文（脱敏 · 苏格拉底纠偏）</span>
              </span>
              <button
                type="button"
                className="xj-icon-btn xj-icon-btn-sm"
                aria-label="移除批改诊断上下文"
                onClick={clearDiagnosticAttachment}
              >
                <X size={13} strokeWidth={1.75} />
              </button>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <span style={{ fontWeight: 600 }}>{diagnosticAttachment.criterionTitle}</span>
              <span style={{ fontFamily: 'var(--cgpt-font-mono)', fontSize: 11.5, color: 'var(--cgpt-status-warn)' }}>
                {diagnosticAttachment.awarded} / {diagnosticAttachment.maxPoints} 分
              </span>
            </div>
            {diagnosticAttachment.redactedRationale && (
              <div style={{ color: 'var(--cgpt-text-secondary)', lineHeight: 1.45 }}>
                {diagnosticAttachment.redactedRationale.slice(0, 220)}
              </div>
            )}
            {diagnosticAttachment.redactedDiffSnippet && (
              <pre
                style={{
                  margin: 0,
                  padding: '5px 7px',
                  borderRadius: 6,
                  background: 'var(--cgpt-code-bg)',
                  border: '1px solid var(--cgpt-border-subtle)',
                  fontFamily: 'var(--cgpt-font-mono)',
                  fontSize: 11,
                  whiteSpace: 'pre-wrap',
                  overflowX: 'auto',
                }}
              >
                {diagnosticAttachment.redactedDiffSnippet}
              </pre>
            )}
            {diagnosticAttachment.materialAnchor && (
              <div
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 5,
                  color: 'var(--cgpt-tool-pill-fg)',
                  fontSize: 11.5,
                }}
              >
                <BookOpen size={12} strokeWidth={1.75} />
                <span>
                  《{diagnosticAttachment.materialAnchor.materialTitle}》P.
                  {diagnosticAttachment.materialAnchor.pageNumber} ·{' '}
                  {diagnosticAttachment.materialAnchor.sectionHeading}
                </span>
              </div>
            )}
            <div>
              <button
                type="button"
                className="xj-btn xj-btn-ghost xj-btn-sm"
                style={{ height: 22, paddingInline: 6, fontSize: 11.5, color: 'var(--cgpt-accent-brand)' }}
                onClick={() =>
                  setInput(
                    `请结合「${diagnosticAttachment.criterionTitle}」的诊断线索，一步步引导我排查问题根因（请勿直接给出标准答案代码）。`,
                  )
                }
              >
                填入苏格拉底追问引导词
              </button>
            </div>
          </div>
        )}

        {labAttachment &&
          (labAttachment.screenshotDataUrl || labAttachment.terminalTail || labAttachment.failedCheckSummary) && (
            <div
              data-testid="tutor-lab-context-preview"
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
                padding: '8px 10px',
                borderRadius: 10,
                background: 'var(--cgpt-bg-composer)',
                border: '1px solid var(--cgpt-border-subtle)',
                fontSize: 12,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                <span style={{ fontWeight: 600, color: 'var(--cgpt-text-primary)' }}>
                  已附带实验现场（发送前透明可见）
                </span>
                <button
                  type="button"
                  className="xj-icon-btn xj-icon-btn-sm"
                  aria-label="移除实验现场附件"
                  onClick={clearAttachment}
                >
                  <X size={13} />
                </button>
              </div>
              {labAttachment.screenshotDataUrl && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <img
                    src={labAttachment.screenshotDataUrl}
                    alt="实验视口快照预览"
                    style={{
                      width: 64,
                      height: 40,
                      objectFit: 'cover',
                      borderRadius: 6,
                      border: '1px solid var(--cgpt-border-default)',
                    }}
                  />
                  <span style={{ color: 'var(--cgpt-text-secondary)' }}>WebP 视口快照 · {screenshotKb} KB</span>
                </div>
              )}
              {labAttachment.terminalTail && (
                <div style={{ color: 'var(--cgpt-text-secondary)', fontFamily: 'var(--cgpt-font-mono)', fontSize: 11.5 }}>
                  终端输出：{labAttachment.terminalTail.split('\n').length} 行（已脱敏 Flag）
                </div>
              )}
              {labAttachment.failedCheckSummary && (
                <div style={{ color: 'var(--cgpt-status-warn)' }}>
                  失败核验：{labAttachment.failedCheckSummary.slice(0, 120)}
                </div>
              )}
            </div>
          )}

        {pendingQuote && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
              padding: '6px 10px',
              borderRadius: 10,
              background: 'var(--cgpt-bg-composer)',
              fontSize: 12.5,
            }}
          >
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              引用：{pendingQuote.text}
            </span>
            <button
              type="button"
              className="xj-btn xj-btn-ghost xj-btn-sm"
              style={{ height: 24, paddingInline: 6 }}
              onClick={onClearQuote}
            >
              移除
            </button>
          </div>
        )}

        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end' }}>
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void handleSend();
              }
            }}
            rows={2}
            placeholder="向苏格拉底 AI 助教提问…"
            className="xj-input"
            style={{ height: 'auto', minHeight: 40, maxHeight: 140, padding: '8px 12px', resize: 'vertical' }}
          />
          {streaming ? (
            <button
              type="button"
              className="xj-btn xj-btn-danger"
              data-testid="tutor-stop-btn"
              onClick={() => void handleStop()}
              aria-label="立即停止生成"
            >
              <Square size={14} />
            </button>
          ) : (
            <button
              type="button"
              className="xj-btn xj-btn-primary"
              data-testid="tutor-send-btn"
              disabled={!input.trim()}
              onClick={() => void handleSend()}
              aria-label="发送问题"
            >
              <Send size={14} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
