import React, { useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  Check,
  LoaderCircle,
  RotateCcw,
  Sparkles,
  Wand2,
  X,
} from 'lucide-react';
import { getQuickPolishActions, type StreamingPatchSession } from '../../core/store/canvas-engine';
import { ImeGuard } from '../../core/store/composer-machine';
import type { AnyRecord, CanvasSelectionAnchor } from '../shared/v4-types';

const SPEAKER_NOTES_PATTERN = /(讲者备注|演讲备注|演讲稿|讲稿|speaker\s*notes|备注)/i;

export interface InlineAskToolbarProps {
  artifact: AnyRecord | null;
  selectionAnchor: CanvasSelectionAnchor | null;
  streamingPatch: StreamingPatchSession | null;
  activeDiffHunkIndex: number;
  containerBounds?: DOMRect | null;
  onSubmitInlinePatch: (instruction: string, useOriginalSpeakerNotes: boolean) => Promise<void> | void;
  onDismissSelection: () => void;
  onAcceptDiff: () => Promise<void> | void;
  onRevertDiff: () => void;
  onJumpDiffHunk: (direction: 1 | -1) => void;
}

export function InlineAskToolbar({
  artifact,
  selectionAnchor,
  streamingPatch,
  activeDiffHunkIndex,
  containerBounds,
  onSubmitInlinePatch,
  onDismissSelection,
  onAcceptDiff,
  onRevertDiff,
  onJumpDiffHunk,
}: InlineAskToolbarProps) {
  const [promptOpen, setPromptOpen] = useState(false);
  const [instruction, setInstruction] = useState('');
  const [useOriginalSpeakerNotes, setUseOriginalSpeakerNotes] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const imeGuardRef = useRef(new ImeGuard());

  useEffect(() => {
    setPromptOpen(false);
    setInstruction('');
    setUseOriginalSpeakerNotes(false);
  }, [selectionAnchor?.startLine, selectionAnchor?.endLine, selectionAnchor?.filePath]);

  useEffect(() => {
    if (promptOpen) {
      requestAnimationFrame(() => inputRef.current?.focus({ preventScroll: true }));
    }
  }, [promptOpen]);

  const isCodeArtifact = ['coding', 'practice', 'question-set', 'ctf-challenge'].includes(
    String(artifact?.type || ''),
  );
  const quickChips = isCodeArtifact
    ? [
        { label: '加固边界', prompt: '加强所选代码的边界与空指针防御检查。' },
        { label: '排查泄题', prompt: '检查所选片段是否存在敏感信息或答案泄露风险并修复。' },
        { label: '补注释', prompt: '为所选关键逻辑补充清晰简洁的教学注释。' },
      ]
    : [
        { label: '更精炼', prompt: '将所选段落改写得更精炼紧凑，保留核心概念。' },
        { label: '更通俗', prompt: '用更直观通俗的教学语言重述所选内容。' },
        { label: '补案例', prompt: '在所选位置补充一个贴近真实攻防场景的微案例。' },
      ];

  const isPublishedSlideDeck =
    artifact?.type === 'slide-deck' && String(artifact?.status || '').toUpperCase() === 'PUBLISHED';
  const showSpeakerNotesSlot =
    isPublishedSlideDeck &&
    (SPEAKER_NOTES_PATTERN.test(instruction) ||
      SPEAKER_NOTES_PATTERN.test(selectionAnchor?.selectedText || '') ||
      selectionAnchor?.filePath === 'speaker-notes.md');

  const handleSubmit = async (customPrompt?: string) => {
    const text = (customPrompt ?? instruction).trim();
    if (!text || submitting) return;
    setSubmitting(true);
    try {
      await onSubmitInlinePatch(text, showSpeakerNotesSlot ? useOriginalSpeakerNotes : false);
      setInstruction('');
      setPromptOpen(false);
    } finally {
      setSubmitting(false);
    }
  };

  if (streamingPatch) {
    const changedCount = streamingPatch.diffHunks.filter((h) => h.type !== 'same').length;
    return (
      <div
        data-testid="canvas-diff-review-bar"
        style={{
          position: 'absolute',
          top: 12,
          right: 16,
          zIndex: 25,
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          padding: '6px 10px',
          borderRadius: 9999,
          background: 'var(--cgpt-bg-elevated)',
          boxShadow: 'var(--cgpt-shadow-popover)',
        }}
      >
        {!streamingPatch.isComplete ? (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, padding: '0 6px' }}>
            <LoaderCircle size={13} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />
            <span>正在流式写入第 {streamingPatch.activeSweepLineNumber} 行…</span>
          </span>
        ) : (
          <>
            {changedCount > 1 && (
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 2, fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                <button
                  type="button"
                  className="v4-icon-btn"
                  style={{ minWidth: 24, minHeight: 24, padding: 2 }}
                  title="上一变更块 (Alt+↑)"
                  aria-label="上一变更块"
                  onClick={() => onJumpDiffHunk(-1)}
                >
                  <ArrowUp size={13} />
                </button>
                <span>
                  变更 {Math.min(changedCount, activeDiffHunkIndex + 1)}/{changedCount}
                </span>
                <button
                  type="button"
                  className="v4-icon-btn"
                  style={{ minWidth: 24, minHeight: 24, padding: 2 }}
                  title="下一变更块 (Alt+↓)"
                  aria-label="下一变更块"
                  onClick={() => onJumpDiffHunk(1)}
                >
                  <ArrowDown size={13} />
                </button>
              </div>
            )}
            <button
              type="button"
              className="v4-pill-btn"
              data-testid="canvas-diff-revert"
              style={{ height: 28, fontSize: 12.5 }}
              onClick={onRevertDiff}
            >
              <RotateCcw size={13} />
              <span>撤销</span>
            </button>
            <button
              type="button"
              className="v4-pill-btn is-primary"
              data-testid="canvas-diff-accept"
              style={{ height: 28, fontSize: 12.5 }}
              onClick={() => void onAcceptDiff()}
            >
              <Check size={13} />
              <span>接受</span>
            </button>
          </>
        )}
      </div>
    );
  }

  if (!selectionAnchor) return null;

  const baseTop = containerBounds ? selectionAnchor.rect.bottom - containerBounds.top + 8 : 56;
  const flipAbove = containerBounds && selectionAnchor.rect.bottom > containerBounds.bottom - 110;
  const computedTop = flipAbove && containerBounds
    ? Math.max(10, selectionAnchor.rect.top - containerBounds.top - (promptOpen ? 92 : 46))
    : Math.max(10, baseTop);
  const rawLeft = containerBounds ? selectionAnchor.rect.left - containerBounds.left : 24;
  const maxWidth = promptOpen ? 372 : 340;
  const computedLeft = containerBounds
    ? Math.max(12, Math.min(rawLeft, containerBounds.width - maxWidth - 12))
    : 16;

  return (
    <div
      data-testid="canvas-selection-toolbar"
      style={{
        position: 'absolute',
        top: computedTop,
        left: computedLeft,
        zIndex: 26,
        width: promptOpen ? 360 : 'auto',
        maxWidth: 'calc(100% - 24px)',
        padding: promptOpen ? '8px 10px' : '4px 6px',
        borderRadius: promptOpen ? 16 : 9999,
        background: 'var(--cgpt-bg-elevated)',
        boxShadow: 'var(--cgpt-shadow-popover)',
      }}
    >
      {promptOpen ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Sparkles size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
            <input
              ref={inputRef}
              type="text"
              placeholder={`修改第 ${selectionAnchor.startLine}–${selectionAnchor.endLine} 行…`}
              value={instruction}
              disabled={submitting}
              onCompositionStart={imeGuardRef.current.onCompositionStart}
              onCompositionEnd={imeGuardRef.current.onCompositionEnd}
              onChange={(e) => setInstruction(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault();
                  e.stopPropagation();
                  onDismissSelection();
                } else if (e.key === 'Enter' && !imeGuardRef.current.shouldBlockSubmitKey(e as AnyRecord)) {
                  e.preventDefault();
                  void handleSubmit();
                }
              }}
              style={{
                flex: 1,
                border: 'none',
                background: 'transparent',
                color: 'var(--cgpt-text-primary)',
                fontSize: 13.5,
                outline: 'none',
              }}
            />
            <button
              type="button"
              className="v4-send-circle-btn"
              style={{ width: 26, height: 26 }}
              aria-label="提交局部修订"
              disabled={!instruction.trim() || submitting}
              onClick={() => void handleSubmit()}
            >
              {submitting ? <LoaderCircle size={13} className="v4-spin" /> : <ArrowUp size={14} />}
            </button>
          </div>

          {showSpeakerNotesSlot && (
            <label
              data-testid="speaker-notes-compliance-slot"
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 6,
                paddingTop: 5,
                borderTop: '1px solid var(--cgpt-border-subtle)',
                fontSize: 12,
                lineHeight: 1.4,
                color: 'var(--cgpt-text-secondary)',
                cursor: 'pointer',
              }}
            >
              <input
                type="checkbox"
                checked={useOriginalSpeakerNotes}
                onChange={(e) => setUseOriginalSpeakerNotes(e.target.checked)}
                style={{ marginTop: 2 }}
              />
              <span>允许将本页原讲稿发往外部模型润色（未勾选则仅按页面可见文字重写）</span>
            </label>
          )}
        </div>
      ) : (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <button
            type="button"
            className="v4-pill-btn"
            style={{ height: 28, border: 'none', padding: '0 10px', fontWeight: 600 }}
            onClick={() => setPromptOpen(true)}
          >
            <Sparkles size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />
            <span>Ask ChatGPT</span>
          </button>
          <span style={{ width: 1, height: 16, background: 'var(--cgpt-border-subtle)' }} />
          {quickChips.map((chip) => (
            <button
              key={chip.label}
              type="button"
              className="v4-pill-btn"
              style={{ height: 26, border: 'none', padding: '0 8px', fontSize: 12, color: 'var(--cgpt-text-secondary)' }}
              onClick={() => void handleSubmit(chip.prompt)}
            >
              {chip.label}
            </button>
          ))}
          <button
            type="button"
            className="v4-icon-btn"
            style={{ minWidth: 24, minHeight: 24, padding: 2 }}
            aria-label="关闭划词工具条"
            onClick={onDismissSelection}
          >
            <X size={13} />
          </button>
        </div>
      )}
    </div>
  );
}

export function FloatingPolishWand({
  artifactType,
  disabled,
  onTriggerPolish,
}: {
  artifactType?: string;
  disabled?: boolean;
  onTriggerPolish: (instruction: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const actions = getQuickPolishActions(artifactType);

  return (
    <div
      className="v4-magic-wand-dock"
      onMouseLeave={() => setOpen(false)}
    >
      {open && (
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'flex-end',
            gap: 6,
            marginBottom: 4,
          }}
        >
          {actions.map((item) => (
            <button
              key={item.id}
              type="button"
              className="v4-pill-btn"
              disabled={disabled}
              style={{ boxShadow: 'var(--cgpt-shadow-popover)' }}
              onClick={() => {
                setOpen(false);
                onTriggerPolish(item.instruction);
              }}
            >
              <Sparkles size={12} style={{ color: 'var(--cgpt-accent-brand)' }} />
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      )}
      <button
        type="button"
        className="v4-wand-btn"
        data-testid="canvas-polish-wand"
        aria-label="快捷打磨魔棒"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
      >
        <Wand2 size={17} />
      </button>
    </div>
  );
}
