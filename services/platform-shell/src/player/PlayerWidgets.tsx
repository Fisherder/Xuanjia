import React, { useEffect, useState } from 'react';
import { BookmarkPlus, CheckCircle2, Circle, Sparkles, Zap } from 'lucide-react';
import { ESCAPE_LEVEL } from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson, escStack } from '../shared/runtime.ts';

export interface InlineAskToolbarProps {
  containerRef: React.RefObject<HTMLElement | null>;
  onAskAi: (quote: string, anchorRef: string) => void;
  onAddNote: (quote: string, anchorRef: string) => void;
  onCreateFlashcard: (quote: string, anchorRef: string) => void;
}

export function InlineAskToolbar({
  containerRef,
  onAskAi,
  onAddNote,
  onCreateFlashcard,
}: InlineAskToolbarProps) {
  const [selection, setSelection] = useState<{ text: string; anchorRef: string; top: number; left: number } | null>(
    null,
  );

  useEffect(() => {
    const updateSelection = () => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !sel.rangeCount) {
        setSelection(null);
        return;
      }
      const text = sel.toString().trim();
      if (text.length < 4 || !containerRef.current) {
        setSelection(null);
        return;
      }
      const range = sel.getRangeAt(0);
      if (!containerRef.current.contains(range.commonAncestorContainer)) {
        setSelection(null);
        return;
      }
      const rect = range.getBoundingClientRect();
      const anchorEl =
        (range.commonAncestorContainer instanceof HTMLElement
          ? range.commonAncestorContainer
          : range.commonAncestorContainer.parentElement
        )?.closest<HTMLElement>('[data-xj-anchor], [id]');
      const anchorRef = anchorEl?.dataset.xjAnchor || (anchorEl?.id ? `heading:${anchorEl.id}` : 'quote:0-0');
      setSelection({
        text: text.slice(0, 480),
        anchorRef,
        top: Math.max(60, rect.top - 46),
        left: Math.min(window.innerWidth - 280, Math.max(16, rect.left + rect.width / 2 - 130)),
      });
    };

    document.addEventListener('mouseup', updateSelection);
    document.addEventListener('keyup', updateSelection);
    return () => {
      document.removeEventListener('mouseup', updateSelection);
      document.removeEventListener('keyup', updateSelection);
    };
  }, [containerRef]);

  useEffect(() => {
    if (!selection) return;
    return escStack.push('inline-ask-toolbar', ESCAPE_LEVEL.INLINE_TOOLBAR, () => {
      setSelection(null);
      window.getSelection()?.removeAllRanges();
      return true;
    });
  }, [selection]);

  if (!selection) return null;

  return (
    <div
      className="xj-inline-ask-toolbar"
      data-testid="inline-ask-toolbar"
      style={{ top: selection.top, left: selection.left }}
      onMouseDown={(e) => e.preventDefault()}
    >
      <button
        type="button"
        className="xj-btn xj-btn-ghost xj-btn-sm"
        onClick={() => {
          onAskAi(selection.text, selection.anchorRef);
          setSelection(null);
        }}
      >
        <Sparkles size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />
        Ask AI
      </button>
      <button
        type="button"
        className="xj-btn xj-btn-ghost xj-btn-sm"
        onClick={() => {
          onAddNote(selection.text, selection.anchorRef);
          setSelection(null);
        }}
      >
        <BookmarkPlus size={13} />
        记笔记
      </button>
      <button
        type="button"
        className="xj-btn xj-btn-ghost xj-btn-sm"
        onClick={() => {
          onCreateFlashcard(selection.text, selection.anchorRef);
          setSelection(null);
        }}
      >
        <Zap size={13} style={{ color: 'var(--cgpt-status-warn)' }} />
        生成闪卡
      </button>
    </div>
  );
}

export interface CheckpointData {
  id: string;
  prompt: string;
  options: string[];
  correctIndex?: number;
  explanation?: string;
}

export function CheckpointWidget({
  checkpoint,
  onPassed,
}: {
  checkpoint: CheckpointData;
  onPassed?: () => void;
}) {
  const [selected, setSelected] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<{ correct: boolean; message: string } | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async () => {
    if (selected === null || submitting) return;
    setSubmitting(true);
    const res = await apiJson<any>(
      `/pwncollege_api/v1/learning/checkpoints/${encodeURIComponent(checkpoint.id)}/submit`,
      { method: 'POST', body: { selectedIndex: selected, answer: checkpoint.options[selected] } },
    );
    setSubmitting(false);
    if (res.ok && res.data) {
      const payload = res.data.data || res.data;
      const correct = Boolean(payload.isCorrect ?? payload.correct);
      setFeedback({
        correct,
        message: String(payload.feedback || payload.explanation || (correct ? '回答正确，概念已掌握！' : '还差一点，可点击右侧 AI 助教梳理思路。')),
      });
      if (correct) onPassed?.();
      return;
    }
    const localCorrect = checkpoint.correctIndex !== undefined ? selected === checkpoint.correctIndex : true;
    setFeedback({
      correct: localCorrect,
      message: checkpoint.explanation || (localCorrect ? '回答正确！' : '请再核对一下选项。'),
    });
    if (localCorrect) onPassed?.();
  };

  return (
    <div className="xj-card" data-testid="lesson-checkpoint" style={{ marginBlock: 20 }}>
      <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--cgpt-accent-brand)', marginBottom: 6 }}>
        随堂形成性微测验 · Checkpoint
      </div>
      <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 12 }}>{checkpoint.prompt}</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {checkpoint.options.map((opt, idx) => (
          <button
            key={opt}
            type="button"
            className="xj-menu-item"
            style={{
              border: `1px solid ${selected === idx ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-border-subtle)'}`,
              background: selected === idx ? 'var(--cgpt-table-row-selected)' : 'transparent',
            }}
            onClick={() => setSelected(idx)}
          >
            <span>{String.fromCharCode(65 + idx)}.</span>
            <span>{opt}</span>
          </button>
        ))}
      </div>
      <div style={{ marginTop: 12, display: 'flex', alignItems: 'center', gap: 12 }}>
        <button
          type="button"
          className="xj-btn xj-btn-primary xj-btn-sm"
          disabled={selected === null || submitting}
          onClick={() => void handleSubmit()}
        >
          检查理解
        </button>
        {feedback && (
          <span style={{ fontSize: 13.5, color: feedback.correct ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-status-warn)' }}>
            {feedback.message}
          </span>
        )}
      </div>
    </div>
  );
}

export interface LabStepItem {
  id: string;
  title: string;
  commandHint?: string;
  completed?: boolean;
}

export function StepChecklist({
  steps,
  onToggle,
}: {
  steps: LabStepItem[];
  onToggle: (id: string) => void;
}) {
  if (steps.length === 0) return null;
  const doneCount = steps.filter((s) => s.completed).length;
  const pct = Math.round((doneCount / steps.length) * 100);

  return (
    <div className="xj-card" data-testid="lab-step-checklist" style={{ marginBottom: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
        <strong style={{ fontSize: 14 }}>分步实训验证清单</strong>
        <span style={{ fontSize: 12.5, color: 'var(--cgpt-accent-brand)', fontWeight: 600 }}>
          {doneCount} / {steps.length} ({pct}%)
        </span>
      </div>
      <div className="xj-mastery-bar" style={{ marginBottom: 12 }}>
        <div className="xj-mastery-bar-fill" style={{ width: `${pct}%` }} />
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {steps.map((step, idx) => (
          <button
            key={step.id}
            type="button"
            data-xj-step={idx}
            className="xj-menu-item"
            style={{ padding: '6px 8px' }}
            onClick={() => onToggle(step.id)}
          >
            {step.completed ? (
              <CheckCircle2 size={16} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
            ) : (
              <Circle size={16} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
            )}
            <span style={{ flex: 1, textDecoration: step.completed ? 'line-through' : 'none', opacity: step.completed ? 0.72 : 1 }}>
              {step.title}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

const prewarmRequested = new Set<string>();

export function triggerPredictivePrewarm(dojo: string, moduleId: string, challengeId: string): () => void {
  const key = `${dojo}:${moduleId}:${challengeId}`;
  if (prewarmRequested.has(key)) return () => {};
  const timer = window.setTimeout(() => {
    prewarmRequested.add(key);
    void apiJson('/pwncollege_api/v1/workspace/prewarm', {
      method: 'POST',
      body: { dojo, module: moduleId, challenge: challengeId },
    });
  }, 300);
  return () => window.clearTimeout(timer);
}
