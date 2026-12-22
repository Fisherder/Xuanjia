import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Circle,
  Flag,
  Loader2,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';

export type LiveStepState = 'pending' | 'active' | 'evidence_detected' | 'verified' | 'failed';

export interface LiveStageStep {
  id: string;
  title: string;
  commandHint?: string;
  state: LiveStepState;
  evidenceSummary?: string;
  failureSummary?: string;
}

export interface LiveStageStepperProps {
  steps: LiveStageStep[];
  telemetryUrl?: string | null;
  verifiedFlag?: string | null;
  verifyingStepId?: string | null;
  onTelemetrySteps?: (steps: Array<{ id: string; state: LiveStepState; evidenceSummary?: string }>) => void;
  onRunHostVerify: (stepId: string) => void;
  onApplyVerifiedFlag?: (flag: string) => void;
  onAskAiFailure?: (summary: string, stepId: string) => void;
}

export function LiveStageStepper({
  steps,
  telemetryUrl,
  verifiedFlag,
  verifyingStepId,
  onTelemetrySteps,
  onRunHostVerify,
  onApplyVerifiedFlag,
  onAskAiFailure,
}: LiveStageStepperProps) {
  const [sseConnected, setSseConnected] = useState(false);

  useEffect(() => {
    if (!telemetryUrl || typeof EventSource === 'undefined') {
      setSseConnected(false);
      return;
    }
    let closed = false;
    const source = new EventSource(telemetryUrl, { withCredentials: true });

    const handleStepsPayload = (raw: string) => {
      try {
        const parsed = JSON.parse(raw);
        const rawList = Array.isArray(parsed?.steps)
          ? parsed.steps
          : parsed?.stepId
            ? [
                {
                  id: String(parsed.stepId),
                  state: (parsed.state === 'verified' ? 'evidence_detected' : parsed.state || 'evidence_detected') as LiveStepState,
                  evidenceSummary: parsed.evidenceSummary || parsed.summary || '',
                },
              ]
            : [];
        if (rawList.length > 0 && onTelemetrySteps) {
          const sanitized = rawList.map((entry: any) => ({
            id: String(entry.id || entry.stepId || ''),
            state: (entry.state === 'verified' ? 'evidence_detected' : entry.state || 'pending') as LiveStepState,
            evidenceSummary: typeof entry.evidenceSummary === 'string' ? entry.evidenceSummary : undefined,
          }));
          onTelemetrySteps(sanitized.filter((item: { id: string }) => Boolean(item.id)));
        }
      } catch {
        void 0;
      }
    };

    source.onopen = () => {
      if (!closed) setSseConnected(true);
    };
    source.onerror = () => {
      if (!closed) setSseConnected(false);
    };
    source.addEventListener('stage.evidence', (ev) => handleStepsPayload((ev as MessageEvent).data));
    source.addEventListener('lab.telemetry.steps', (ev) => handleStepsPayload((ev as MessageEvent).data));
    source.onmessage = (ev) => handleStepsPayload(ev.data);

    return () => {
      closed = true;
      setSseConnected(false);
      source.close();
    };
  }, [onTelemetrySteps, telemetryUrl]);

  if (steps.length === 0 && !verifiedFlag) return null;

  const verifiedCount = steps.filter((s) => s.state === 'verified').length;
  const pct = steps.length > 0 ? Math.round((verifiedCount / steps.length) * 100) : 0;

  return (
    <section
      className="xj-card"
      data-testid="live-stage-stepper"
      aria-label="实验步骤"
      style={{ marginBottom: 14, display: 'flex', flexDirection: 'column', gap: 10 }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <strong style={{ fontSize: 13.5 }}>实验步骤</strong>
          {telemetryUrl && (
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                fontSize: 11.5,
                color: sseConnected ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-text-tertiary)',
              }}
            >
              <span
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: 'var(--cgpt-radius-pill)',
                  background: sseConnected ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-text-tertiary)',
                }}
              />
              {sseConnected ? '进度同步中' : '等待同步'}
            </span>
          )}
        </div>
        {steps.length > 0 && (
          <span
            style={{
              fontSize: 12,
              fontWeight: 600,
              color: 'var(--cgpt-accent-brand)',
              fontVariantNumeric: 'tabular-nums',
            }}
          >
            {verifiedCount} / {steps.length} ({pct}%)
          </span>
        )}
      </div>

      {steps.length > 0 && (
        <div className="xj-mastery-bar" style={{ marginBottom: 2 }}>
          <div className="xj-mastery-bar-fill" style={{ width: `${pct}%` }} />
        </div>
      )}

      {verifiedFlag && (
        <div
          data-testid="verified-flag-banner"
          role="status"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 10,
            padding: '8px 12px',
            borderRadius: 10,
            background: 'var(--cgpt-status-success-soft)',
            border: '1px solid color-mix(in srgb, var(--cgpt-accent-brand) 36%, transparent)',
            fontSize: 12.5,
          }}
        >
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--cgpt-text-primary)' }}>
            <ShieldCheck size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
            已通过核验并生成 Flag，可一键提交。
          </span>
          {onApplyVerifiedFlag && (
            <button
              type="button"
              className="xj-btn xj-btn-primary xj-btn-sm"
              data-testid="apply-verified-flag-btn"
              onClick={() => onApplyVerifiedFlag(verifiedFlag)}
            >
              <Flag size={13} />
              一键填入并提交判题
            </button>
          )}
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {steps.map((step, idx) => {
          const isVerifying = verifyingStepId === step.id;
          return (
            <div
              key={step.id}
              data-testid={`live-step-${step.id}`}
              data-step-state={step.state}
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
                padding: '8px 10px',
                borderRadius: 10,
                border:
                  step.state === 'evidence_detected'
                    ? '1px solid color-mix(in srgb, var(--cgpt-accent-brand) 48%, transparent)'
                    : step.state === 'failed'
                      ? '1px solid color-mix(in srgb, var(--cgpt-status-danger) 40%, transparent)'
                      : '1px solid var(--cgpt-border-subtle)',
                background:
                  step.state === 'evidence_detected'
                    ? 'var(--cgpt-status-success-soft)'
                    : step.state === 'failed'
                      ? 'var(--cgpt-status-danger-soft)'
                      : 'var(--cgpt-bg-primary)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {step.state === 'verified' ? (
                  <CheckCircle2 size={15} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
                ) : step.state === 'failed' ? (
                  <AlertCircle size={15} style={{ color: 'var(--cgpt-status-danger)', flexShrink: 0 }} />
                ) : step.state === 'evidence_detected' ? (
                  <ShieldCheck size={15} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
                ) : step.state === 'active' ? (
                  <Loader2 size={15} className="xj-spin" style={{ color: 'var(--cgpt-tool-pill-fg)', flexShrink: 0 }} />
                ) : (
                  <Circle size={15} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
                )}

                <span
                  style={{
                    flex: 1,
                    fontSize: 13,
                    fontWeight: step.state === 'active' || step.state === 'evidence_detected' ? 600 : 500,
                    color: 'var(--cgpt-text-primary)',
                  }}
                >
                  {idx + 1}. {step.title}
                </span>

                {step.state === 'verified' ? (
                  <span style={{ fontSize: 11.5, color: 'var(--cgpt-accent-brand)', fontWeight: 600 }}>
                    已通过
                  </span>
                ) : (
                  <button
                    type="button"
                    className={`xj-btn ${step.state === 'evidence_detected' ? 'xj-btn-primary' : 'xj-btn-secondary'} xj-btn-sm`}
                    data-testid="live-step-verify-btn"
                    disabled={isVerifying}
                    style={{ height: 26, fontSize: 12 }}
                    onClick={() => onRunHostVerify(step.id)}
                  >
                    {isVerifying ? <Loader2 size={12} className="xj-spin" /> : <ShieldCheck size={12} />}
                    {step.state === 'evidence_detected' ? '验证此步骤' : '验证'}
                  </button>
                )}
              </div>

              {step.evidenceSummary && step.state === 'evidence_detected' && (
                <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)', paddingLeft: 23 }}>
                  已检测到进度：{step.evidenceSummary}
                </div>
              )}

              {step.failureSummary && step.state === 'failed' && (
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    paddingLeft: 23,
                    fontSize: 12,
                    color: 'var(--cgpt-status-danger)',
                  }}
                >
                  <span style={{ flex: 1 }}>{step.failureSummary}</span>
                  {onAskAiFailure && (
                    <button
                      type="button"
                      className="xj-btn xj-btn-ghost xj-btn-sm"
                      style={{ height: 24, fontSize: 11.5 }}
                      onClick={() => onAskAiFailure(step.failureSummary || step.title, step.id)}
                    >
                      <Sparkles size={12} />
                      带着报错问 AI
                    </button>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
