import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  Brain,
  CheckCircle2,
  ChevronRight,
  LoaderCircle,
  RotateCcw,
  ShieldCheck,
  Wrench,
  XCircle,
} from 'lucide-react';
import type { ReasoningStep, ReasoningTrace, TurnStatus } from '../shared/v4-types';

export interface ReasoningDisclosureProps {
  trace: ReasoningTrace;
  turnStatus: TurnStatus;
  onOpenMaterialSource?: (source: NonNullable<ReasoningStep['sourceMaterial']>) => void;
  onRetryCheckpoint?: (jobId?: string) => void;
}

function stepIcon(step: ReasoningStep) {
  if (step.status === 'running') {
    return <LoaderCircle size={13} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />;
  }
  if (step.status === 'failed') {
    return <XCircle size={13} style={{ color: 'var(--cgpt-status-danger)' }} />;
  }
  if (step.status === 'aborted') {
    return <AlertTriangle size={13} style={{ color: 'var(--cgpt-status-warn)' }} />;
  }
  switch (step.kind) {
    case 'material_retrieve':
      return <BookOpen size={13} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />;
    case 'standards_resolve':
    case 'lint_check':
    case 'sandbox_verify':
      return <ShieldCheck size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    case 'thinking':
      return <Brain size={13} style={{ color: 'var(--cgpt-text-secondary)' }} />;
    case 'tool_call':
    case 'artifact_build':
      return <Wrench size={13} style={{ color: 'var(--cgpt-text-secondary)' }} />;
    default:
      return <CheckCircle2 size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />;
  }
}

export function ReasoningDisclosure({
  trace,
  turnStatus,
  onOpenMaterialSource,
  onRetryCheckpoint,
}: ReasoningDisclosureProps) {
  const isStreaming = turnStatus === 'streaming';
  const isAborted = turnStatus === 'aborted';
  const isFailed = turnStatus === 'failed' || trace.steps.some((s) => s.status === 'failed');

  const [expanded, setExpanded] = useState<boolean>(() => {
    if (isFailed) return true;
    return trace.collapsed === false;
  });

  const [elapsedSec, setElapsedSec] = useState<number>(() => {
    if (typeof trace.durationSec === 'number') return trace.durationSec;
    return Math.max(1, Math.round((Date.now() - trace.startedAtMs) / 1000));
  });

  useEffect(() => {
    if (isFailed) {
      setExpanded(true);
    } else if (turnStatus === 'completed' && trace.collapsed !== false) {
      setExpanded(false);
    }
  }, [turnStatus, isFailed, trace.collapsed]);

  useEffect(() => {
    if (!isStreaming) {
      if (typeof trace.durationSec === 'number') {
        setElapsedSec(trace.durationSec);
      } else if (trace.completedAtMs) {
        setElapsedSec(Math.max(1, Math.round((trace.completedAtMs - trace.startedAtMs) / 1000)));
      }
      return;
    }
    const tick = () => {
      setElapsedSec(Math.max(1, Math.round((Date.now() - trace.startedAtMs) / 1000)));
    };
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [isStreaming, trace.startedAtMs, trace.completedAtMs, trace.durationSec]);

  const hasBuild = Boolean(
    trace.hasBuildActions || trace.steps.some((s) => s.kind !== 'thinking'),
  );
  const failedIndex = trace.steps.findIndex((s) => s.status === 'failed');
  const activeStep = [...trace.steps].reverse().find((s) => s.status === 'running');
  const activeSubtitle = activeStep?.title || trace.streamingSummary;

  let summaryText: string;
  if (isStreaming) {
    summaryText = hasBuild
      ? `Thinking & Building... ${elapsedSec}s`
      : `Thinking... ${elapsedSec}s`;
  } else if (isAborted) {
    summaryText = `Thought for ${elapsedSec}s (Stopped)`;
  } else if (isFailed) {
    summaryText = `Stopped at step ${failedIndex >= 0 ? failedIndex + 1 : trace.steps.length || 1}`;
  } else {
    summaryText = hasBuild
      ? `Thought & Built for ${elapsedSec}s`
      : `Thought for ${elapsedSec}s`;
  }

  const panelId = `v4-reasoning-${trace.traceId || trace.startedAtMs}`;

  return (
    <div className="v4-reasoning-box" data-testid="reasoning-disclosure">
      <button
        type="button"
        className="v4-reasoning-trigger"
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={() => setExpanded((v) => !v)}
      >
        {isFailed && (
          <span
            style={{
              width: 6,
              height: 6,
              borderRadius: 9999,
              background: 'var(--cgpt-status-danger)',
              display: 'inline-block',
            }}
          />
        )}
        <span className={isStreaming ? 'v4-shimmer-label' : undefined}>{summaryText}</span>
        {isStreaming && activeSubtitle && (
          <span
            style={{
              fontWeight: 400,
              fontSize: 12.5,
              color: 'var(--cgpt-text-tertiary)',
              maxWidth: 320,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            · {activeSubtitle}
          </span>
        )}
        <ChevronRight
          size={14}
          style={{
            transform: expanded ? 'rotate(90deg)' : 'rotate(0deg)',
            transition: 'transform 160ms ease',
            flexShrink: 0,
          }}
        />
      </button>

      <div id={panelId} className={`v4-reasoning-grid ${expanded ? 'is-open' : ''}`}>
        <div className="v4-reasoning-inner">
          <div className="v4-reasoning-timeline">
            {trace.steps.map((step) => (
              <div key={step.id} className="v4-reasoning-step">
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  {stepIcon(step)}
                  <span style={{ color: 'var(--cgpt-text-primary)', fontWeight: 500 }}>
                    {step.title}
                  </span>
                  {typeof step.durationMs === 'number' && step.durationMs > 0 && (
                    <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>
                      {(step.durationMs / 1000).toFixed(1)}s
                    </span>
                  )}
                  {typeof step.exitCode === 'number' && (
                    <code
                      style={{
                        fontSize: 11,
                        padding: '1px 6px',
                        borderRadius: 9999,
                        background:
                          step.exitCode === 0
                            ? 'rgba(16, 163, 127, 0.12)'
                            : 'rgba(217, 45, 32, 0.12)',
                        color:
                          step.exitCode === 0
                            ? 'var(--cgpt-accent-brand)'
                            : 'var(--cgpt-status-danger)',
                      }}
                    >
                      exit {step.exitCode}
                    </code>
                  )}
                  {step.standardsDigest && (
                    <code
                      style={{
                        fontSize: 11,
                        padding: '1px 6px',
                        borderRadius: 9999,
                        background: 'var(--cgpt-bg-composer)',
                        color: 'var(--cgpt-text-secondary)',
                      }}
                    >
                      SHA-256: {step.standardsDigest.slice(0, 10)}
                    </code>
                  )}
                </div>

                {step.detail && (
                  <div style={{ marginTop: 3, paddingLeft: 19, fontSize: 12.5 }}>
                    {step.detail}
                  </div>
                )}

                {step.sourceMaterial && (
                  <div style={{ marginTop: 4, paddingLeft: 19 }}>
                    <button
                      type="button"
                      onClick={() => onOpenMaterialSource?.(step.sourceMaterial!)}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 5,
                        padding: '2px 8px',
                        borderRadius: 9999,
                        border: '1px solid var(--cgpt-border-subtle)',
                        background: 'var(--cgpt-bg-elevated)',
                        color: 'var(--cgpt-tool-pill-fg)',
                        fontSize: 12,
                        cursor: 'pointer',
                      }}
                    >
                      <BookOpen size={12} />
                      <span>
                        《{step.sourceMaterial.title}》
                        {step.sourceMaterial.pageRange
                          ? ` 第 ${step.sourceMaterial.pageRange} 页`
                          : step.sourceMaterial.pageNumber
                            ? ` 第 ${step.sourceMaterial.pageNumber} 页`
                            : ' 查看原文'}
                      </span>
                    </button>
                  </div>
                )}
              </div>
            ))}

            {trace.rawThinkingText && (
              <div
                style={{
                  fontSize: 13,
                  lineHeight: 1.55,
                  color: 'var(--cgpt-text-secondary)',
                  whiteSpace: 'pre-wrap',
                }}
              >
                {trace.rawThinkingText}
              </div>
            )}

            {(isFailed || isAborted) && onRetryCheckpoint && (
              <div style={{ marginTop: 4 }}>
                <button
                  type="button"
                  className="v4-pill-btn"
                  data-testid="retry-checkpoint-btn"
                  style={{ height: 28, fontSize: 12.5 }}
                  onClick={() => onRetryCheckpoint(trace.retryJobId)}
                >
                  <RotateCcw size={12} />
                  <span>从检查点重试</span>
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
