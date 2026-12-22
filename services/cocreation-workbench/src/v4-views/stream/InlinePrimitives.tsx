import React, { useEffect, useState } from 'react';
import {
  Check,
  CheckCircle2,
  ChevronRight,
  ExternalLink,
  Layers,
  LoaderCircle,
  Play,
  Rocket,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { classroomDashboardLink, classroomPreparation } from '../../core/classroom-preparation';
import { api, id, key, readLocal, writeLocal } from '../shared/store-bridge';
import type {
  AnyRecord,
  BlueprintOutlineItem,
  CoCreationBlueprint,
  Message,
  MessageNodeView,
  Thread,
} from '../shared/v4-types';

export interface ClarificationPillsProps {
  threadId: string | null;
  message: MessageNodeView;
  busy?: boolean;
  onSubmitAnswers: (payload: {
    content: string;
    questionReply: { sourceMessageId: number; answers: Record<string, string> };
  }) => Promise<void> | void;
}

export function ClarificationPills({
  threadId,
  message,
  busy = false,
  onSubmitAnswers,
}: ClarificationPillsProps) {
  const questions: AnyRecord[] = Array.isArray(message.metadata?.questions)
    ? message.metadata.questions
    : [];
  const storageKey = `aisecedu:requirements:${threadId || 'new'}:${message.id}`;

  const [answers, setAnswers] = useState<Record<string, string>>(() => readLocal(storageKey, {}));
  const [customOpenIds, setCustomOpenIds] = useState<Record<string, boolean>>({});
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    writeLocal(storageKey, answers);
  }, [storageKey, answers]);

  if (!questions.length || message.status === 'streaming') return null;

  if (message.metadata?.questionReplyJobId || message.metadata?.questionAnswered) {
    return (
      <div
        data-testid="clarification-completed-badge"
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          marginTop: 10,
          padding: '4px 10px',
          borderRadius: 9999,
          background: 'rgba(16, 163, 127, 0.1)',
          color: 'var(--cgpt-accent-brand)',
          fontSize: 12.5,
          fontWeight: 500,
        }}
      >
        <Check size={13} />
        <span>需求已确认</span>
      </div>
    );
  }

  const allAnswered = questions.every((q) => Boolean(answers[String(q.id)]?.trim()));

  const handleConfirm = async () => {
    if (!allAnswered || submitting || busy) return;
    setSubmitting(true);
    try {
      const summary = questions
        .map((q, idx) => `${idx + 1}. ${q.text}: ${answers[String(q.id)].trim()}`)
        .join('\n');
      await onSubmitAnswers({
        content: summary,
        questionReply: { sourceMessageId: message.id, answers },
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      data-testid="clarification-pills"
      style={{
        marginTop: 14,
        display: 'flex',
        flexDirection: 'column',
        gap: 14,
      }}
    >
      {questions.map((q, qIdx) => {
        const qId = String(q.id ?? qIdx);
        const choices: string[] = Array.isArray(q.choices) ? q.choices : [];
        const descriptions: string[] = Array.isArray(q.descriptions) ? q.descriptions : [];
        const selected = answers[qId] || '';
        const isCustom =
          Boolean(customOpenIds[qId]) ||
          choices.length === 0 ||
          Boolean(selected && !choices.includes(selected));

        return (
          <div key={qId} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ fontSize: 14.5, fontWeight: 500, color: 'var(--cgpt-text-primary)' }}>
              {qIdx + 1}. {q.text}
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 7 }}>
              {choices.map((choice, cIdx) => {
                const active = selected === choice;
                return (
                  <button
                    key={choice}
                    type="button"
                    aria-pressed={active}
                    className={`v4-pill-btn ${active ? 'is-primary' : ''}`}
                    style={{ height: 'auto', minHeight: 32, padding: '6px 12px', textAlign: 'left' }}
                    title={descriptions[cIdx] || choice}
                    onClick={() => {
                      setAnswers((prev) => ({ ...prev, [qId]: choice }));
                      setCustomOpenIds((prev) => ({ ...prev, [qId]: false }));
                    }}
                  >
                    {active && <Check size={13} />}
                    <span>{choice}</span>
                  </button>
                );
              })}
              {choices.length > 0 && !isCustom && (
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ color: 'var(--cgpt-text-secondary)' }}
                  onClick={() => {
                    setCustomOpenIds((prev) => ({ ...prev, [qId]: true }));
                    setAnswers((prev) => ({ ...prev, [qId]: '' }));
                  }}
                >
                  自己填写…
                </button>
              )}
            </div>
            {isCustom && (
              <input
                type="text"
                aria-label={String(q.text)}
                placeholder="直接输入你的教学偏好…"
                value={choices.includes(selected) ? '' : selected}
                maxLength={750}
                onChange={(e) => setAnswers((prev) => ({ ...prev, [qId]: e.target.value }))}
                style={{
                  width: '100%',
                  maxWidth: 480,
                  height: 36,
                  padding: '0 12px',
                  borderRadius: 10,
                  border: '1px solid var(--cgpt-border-default)',
                  background: 'var(--cgpt-bg-composer)',
                  color: 'var(--cgpt-text-primary)',
                  font: '13.5px var(--cgpt-font-sans)',
                  boxSizing: 'border-box',
                }}
              />
            )}
          </div>
        );
      })}

      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <button
          type="button"
          className="v4-pill-btn is-primary"
          disabled={!allAnswered || submitting || busy}
          onClick={() => void handleConfirm()}
        >
          {submitting ? <LoaderCircle size={13} className="v4-spin" /> : <Check size={13} />}
          <span>确认并继续</span>
        </button>
        <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
          也可以直接在底部输入框用自然语言回复
        </span>
      </div>
    </div>
  );
}

export interface InlineOptionPillsProps {
  threadId: string | null;
  message: MessageNodeView;
  busy?: boolean;
  onSelectOption?: (messageId: number, optionId: string) => Promise<void> | void;
  onOpenArtifact?: (artifactId: string) => void;
  onRefreshThread?: () => Promise<void> | void;
}

export function InlineOptionPills({
  threadId,
  message,
  busy = false,
  onSelectOption,
  onOpenArtifact,
  onRefreshThread,
}: InlineOptionPillsProps) {
  const bundle = message.metadata?.generationOptions;
  const candidateCard = (message.cards || []).find(
    (c) =>
      c.type === 'candidate-set' ||
      c.objectType === 'candidate-set' ||
      c.objectType === 'candidate_set',
  );
  const candidateSetId = candidateCard?.objectId ? String(candidateCard.objectId) : null;

  const [candidateSet, setCandidateSet] = useState<AnyRecord | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [derivePrompt, setDerivePrompt] = useState('');
  const [deriveOpen, setDeriveOpen] = useState(false);
  const [workingId, setWorkingId] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState('');

  useEffect(() => {
    if (!candidateSetId) return;
    const ac = new AbortController();
    api<AnyRecord>(`/candidate-sets/${id(candidateSetId)}`, { signal: ac.signal })
      .then((res) => {
        if (!ac.signal.aborted) setCandidateSet(res?.candidateSet || res);
      })
      .catch(() => {});
    return () => ac.abort();
  }, [candidateSetId]);

  const options: AnyRecord[] = Array.isArray(bundle?.options) ? bundle.options : [];
  const candidates: AnyRecord[] = Array.isArray(candidateSet?.candidates) ? candidateSet.candidates : [];

  if (!options.length && !candidates.length) return null;

  const toggleFusionPick = (cid: string) => {
    setSelectedIds((prev) => {
      if (prev.includes(cid)) return prev.filter((x) => x !== cid);
      if (prev.length >= 4) return prev;
      return [...prev, cid];
    });
  };

  const handleMaterialize = async (candidateId: string) => {
    if (workingId || busy) return;
    setWorkingId(candidateId);
    setStatusMsg('');
    try {
      const res = await api<AnyRecord>(`/candidates/${id(candidateId)}/materialize`, {
        method: 'POST',
        body: {},
      });
      const artId = res?.artifact?.id;
      if (artId) {
        onOpenArtifact?.(String(artId));
      }
      await onRefreshThread?.();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : '打开方案失败，请重试');
    } finally {
      setWorkingId(null);
    }
  };

  const handleDerive = async () => {
    if (!derivePrompt.trim() || workingId || busy) return;
    setWorkingId('derive');
    setStatusMsg('');
    try {
      if (candidateSetId && selectedIds.length > 0) {
        await api(`/candidate-sets/${id(candidateSetId)}/derive`, {
          method: 'POST',
          key: key(),
          body: {
            candidateIds: selectedIds,
            instruction: derivePrompt.trim(),
            candidateCount: Math.min(4, Math.max(2, selectedIds.length)),
          },
        });
        setStatusMsg('已提交融合派生，正在思考轨迹中生成新方案…');
      } else if (threadId && options.length > 0) {
        await api(
          `/threads/${id(threadId)}/messages/${message.id}/generation-options/refine`,
          {
            method: 'POST',
            key: key(),
            body: { content: derivePrompt.trim() },
          },
        );
        setStatusMsg('已提交方案微调，正在刷新方案…');
      }
      setDerivePrompt('');
      setDeriveOpen(false);
      await onRefreshThread?.();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : '融合派生失败，请重试');
    } finally {
      setWorkingId(null);
    }
  };

  const items = candidates.length > 0 ? candidates : options;
  const selection = message.metadata?.generationSelection;
  const started = selection?.status === 'STARTED';

  return (
    <div data-testid="inline-option-pills" style={{ marginTop: 14 }}>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
          gap: 10,
        }}
      >
        {items.map((item, idx) => {
          const itemId = String(item.id || idx);
          const title = String(item.title || item.content?.title || `方案 ${String.fromCharCode(65 + idx)}`);
          const summary = String(item.summary || item.description || item.content?.summary || '');
          const picked = selectedIds.includes(itemId);
          const chosen = selection?.optionId === item.id;

          return (
            <div
              key={itemId}
              style={{
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                gap: 8,
                padding: '12px 14px',
                borderRadius: 14,
                border: `1px solid ${picked || chosen ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-border-default)'}`,
                background: 'var(--cgpt-bg-elevated)',
              }}
            >
              <div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--cgpt-text-secondary)' }}>
                    方案 {String.fromCharCode(65 + idx)}
                  </span>
                  {candidates.length > 1 && (
                    <button
                      type="button"
                      className="v4-pill-btn"
                      style={{ height: 22, padding: '0 8px', fontSize: 11 }}
                      onClick={() => toggleFusionPick(itemId)}
                    >
                      {picked ? '✓ 参与融合' : '+ 勾选融合'}
                    </button>
                  )}
                </div>
                <div style={{ marginTop: 4, fontSize: 14, fontWeight: 600 }}>{title}</div>
                {summary && (
                  <p
                    style={{
                      margin: '4px 0 0',
                      fontSize: 12.5,
                      lineHeight: 1.45,
                      color: 'var(--cgpt-text-secondary)',
                      display: '-webkit-box',
                      WebkitLineClamp: 3,
                      WebkitBoxOrient: 'vertical',
                      overflow: 'hidden',
                    }}
                  >
                    {summary}
                  </p>
                )}
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <button
                  type="button"
                  className={`v4-pill-btn ${chosen ? 'is-primary' : ''}`}
                  style={{ height: 28, fontSize: 12 }}
                  disabled={Boolean(workingId) || busy || (candidates.length === 0 && started)}
                  onClick={() => {
                    if (candidates.length > 0) {
                      void handleMaterialize(itemId);
                    } else {
                      void onSelectOption?.(message.id, itemId);
                    }
                  }}
                >
                  {workingId === itemId ? (
                    <LoaderCircle size={12} className="v4-spin" />
                  ) : (
                    <Play size={12} />
                  )}
                  <span>
                    {candidates.length > 0
                      ? '在画布中打开'
                      : chosen && started
                        ? '已采用'
                        : '采用此方案'}
                  </span>
                </button>
              </div>
            </div>
          );
        })}
      </div>

      <div style={{ marginTop: 10, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <button
          type="button"
          className="v4-pill-btn"
          style={{ height: 28, fontSize: 12 }}
          onClick={() => setDeriveOpen((v) => !v)}
        >
          <Sparkles size={12} />
          <span>
            {selectedIds.length > 0
              ? `融合已选 ${selectedIds.length} 份方案派生…`
              : '融合或微调方案…'}
          </span>
        </button>
        {statusMsg && (
          <span style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>{statusMsg}</span>
        )}
      </div>

      {deriveOpen && (
        <div style={{ marginTop: 8, display: 'flex', gap: 8 }}>
          <input
            type="text"
            placeholder="输入融合或调整要求，例如：结合方案 A 的案例深度与方案 B 的互动节奏…"
            value={derivePrompt}
            onChange={(e) => setDerivePrompt(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void handleDerive();
              }
            }}
            style={{
              flex: 1,
              height: 34,
              padding: '0 12px',
              borderRadius: 9999,
              border: '1px solid var(--cgpt-border-default)',
              background: 'var(--cgpt-bg-composer)',
              color: 'var(--cgpt-text-primary)',
              fontSize: 13,
            }}
          />
          <button
            type="button"
            className="v4-pill-btn is-primary"
            disabled={!derivePrompt.trim() || workingId === 'derive'}
            onClick={() => void handleDerive()}
          >
            生成派生
          </button>
        </div>
      )}
    </div>
  );
}

export interface BlueprintCardProps {
  blueprint: CoCreationBlueprint;
  messageId: number;
  busy?: boolean;
  onStartBuild: (items: BlueprintOutlineItem[], messageId: number) => Promise<void> | void;
  onRetryItem?: (batchId: string, itemIndex: number) => Promise<void> | void;
  onOpenArtifact?: (artifactId: string) => void;
  onPublishChapter?: (blueprint: CoCreationBlueprint) => void;
}

const DIFFICULTY_CYCLE: Array<'L1' | 'L2' | 'L3'> = ['L1', 'L2', 'L3'];
const DIFFICULTY_LABELS: Record<'L1' | 'L2' | 'L3', string> = {
  L1: 'L1 入门',
  L2: 'L2 进阶',
  L3: 'L3 挑战',
};

export function BlueprintCard({
  blueprint,
  messageId,
  busy = false,
  onStartBuild,
  onRetryItem,
  onOpenArtifact,
  onPublishChapter,
}: BlueprintCardProps) {
  const [items, setItems] = useState<BlueprintOutlineItem[]>(blueprint.items);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    setItems(blueprint.items);
  }, [blueprint.items]);

  const isPlanning = blueprint.status === 'planning' && !starting;
  const isCompleted =
    blueprint.status === 'completed' ||
    (items.length > 0 && items.filter((i) => i.enabled).every((i) => i.status === 'completed'));
  const enabledCount = items.filter((i) => i.enabled).length;

  const toggleItem = (idx: number) => {
    if (!isPlanning) return;
    setItems((prev) =>
      prev.map((item) => (item.index === idx ? { ...item, enabled: !item.enabled } : item)),
    );
  };

  const cycleDifficulty = (idx: number) => {
    if (!isPlanning) return;
    setItems((prev) =>
      prev.map((item) => {
        if (item.index !== idx) return item;
        const curr = item.difficulty || 'L1';
        const next = DIFFICULTY_CYCLE[(DIFFICULTY_CYCLE.indexOf(curr) + 1) % DIFFICULTY_CYCLE.length];
        return { ...item, difficulty: next };
      }),
    );
  };

  const handleStart = async () => {
    if (enabledCount === 0 || starting || busy) return;
    setStarting(true);
    try {
      await onStartBuild(items.filter((i) => i.enabled), messageId);
    } finally {
      setStarting(false);
    }
  };

  if (!items || items.length === 0) return null;

  return (
    <section
      data-testid="blueprint-plan-card"
      style={{
        marginTop: 14,
        borderRadius: 14,
        border: '1px solid var(--cgpt-border-default)',
        background: 'var(--cgpt-bg-elevated)',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '12px 16px',
          borderBottom: '1px solid var(--cgpt-border-subtle)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600, fontSize: 14.5 }}>
          <Layers size={16} style={{ color: 'var(--cgpt-accent-brand)' }} />
          <span>{blueprint.title}</span>
          <span style={{ fontSize: 12.5, fontWeight: 400, color: 'var(--cgpt-text-secondary)' }}>
            （{items.length} 项）
          </span>
        </div>
        <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
          {isPlanning ? '可在下方自然语言微调大纲' : isCompleted ? '全部构建完成' : '并行构建中'}
        </span>
      </div>

      <div style={{ padding: '6px 0' }}>
        {items.map((item) => (
          <div
            key={item.id}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              padding: '9px 16px',
              opacity: item.enabled ? 1 : 0.45,
            }}
          >
            {isPlanning ? (
              <button
                type="button"
                aria-label={item.enabled ? `取消选择 ${item.title}` : `启用 ${item.title}`}
                onClick={() => toggleItem(item.index)}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  width: 18,
                  height: 18,
                  borderRadius: 5,
                  border: `1.5px solid ${item.enabled ? 'var(--cgpt-action-invert-bg)' : 'var(--cgpt-border-strong)'}`,
                  background: item.enabled ? 'var(--cgpt-action-invert-bg)' : 'transparent',
                  color: 'var(--cgpt-text-on-invert)',
                  cursor: 'pointer',
                  flexShrink: 0,
                }}
              >
                {item.enabled && <Check size={12} />}
              </button>
            ) : item.status === 'completed' ? (
              <CheckCircle2 size={16} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
            ) : item.status === 'failed' ? (
              <XCircle size={16} style={{ color: 'var(--cgpt-status-danger)', flexShrink: 0 }} />
            ) : (
              <LoaderCircle size={15} className="v4-spin" style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
            )}

            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                  {item.index}. {item.kindLabel}
                </span>
                <span style={{ fontSize: 14, fontWeight: 500, color: 'var(--cgpt-text-primary)' }}>
                  {item.title}
                </span>
              </div>
              {item.metaLabel && (
                <div style={{ marginTop: 2, fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                  {item.metaLabel}
                </div>
              )}
              {item.error && (
                <div style={{ marginTop: 2, fontSize: 12, color: 'var(--cgpt-status-danger)' }}>
                  {item.error}
                </div>
              )}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
              {item.difficulty && (
                <button
                  type="button"
                  disabled={!isPlanning}
                  title={isPlanning ? '点击切换难度等级' : undefined}
                  onClick={() => cycleDifficulty(item.index)}
                  style={{
                    height: 24,
                    padding: '0 8px',
                    borderRadius: 9999,
                    border: '1px solid var(--cgpt-border-subtle)',
                    background: 'var(--cgpt-bg-composer)',
                    color: 'var(--cgpt-text-secondary)',
                    fontSize: 11.5,
                    cursor: isPlanning ? 'pointer' : 'default',
                  }}
                >
                  {DIFFICULTY_LABELS[item.difficulty]}
                </button>
              )}

              {item.status === 'completed' && item.artifactId && (
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ height: 26, fontSize: 12, padding: '0 10px' }}
                  onClick={() => onOpenArtifact?.(item.artifactId!)}
                >
                  <span>在 Canvas 中审阅</span>
                  <ChevronRight size={12} />
                </button>
              )}

              {item.status === 'failed' && blueprint.batchId && (
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ height: 26, fontSize: 12, padding: '0 10px' }}
                  onClick={() => void onRetryItem?.(blueprint.batchId!, item.index)}
                >
                  <RotateCcw size={12} />
                  <span>重试此项</span>
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'flex-end',
          gap: 10,
          padding: '10px 16px',
          borderTop: '1px solid var(--cgpt-border-subtle)',
          background: 'var(--cgpt-bg-sidebar)',
        }}
      >
        {isPlanning ? (
          <button
            type="button"
            className="v4-pill-btn is-primary"
            data-testid="blueprint-start-build-btn"
            disabled={enabledCount === 0 || busy}
            onClick={() => void handleStart()}
          >
            <Play size={13} />
            <span>开始构建</span>
          </button>
        ) : isCompleted ? (
          <button
            type="button"
            className="v4-pill-btn is-primary"
            onClick={() => onPublishChapter?.(blueprint)}
          >
            <Rocket size={13} />
            <span>一键审核并发布整章内容…</span>
          </button>
        ) : (
          <span style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
            已完成 {items.filter((i) => i.status === 'completed').length} / {enabledCount} 项
          </span>
        )}
      </div>
    </section>
  );
}

export interface InlineApprovalCardProps {
  thread: AnyRecord | null;
  message: MessageNodeView;
  busy?: boolean;
  onDecideProposal: (
    messageId: number,
    proposalIndex: number,
    decision: 'APPROVED' | 'REJECTED',
    isClassroomPrepare: boolean,
  ) => Promise<void> | void;
}

export function InlineApprovalCard({
  thread,
  message,
  busy = false,
  onDecideProposal,
}: InlineApprovalCardProps) {
  const proposals: AnyRecord[] = Array.isArray(message.metadata?.toolProposals)
    ? message.metadata.toolProposals
    : [];
  const [decidingIdx, setDecidingIdx] = useState<number | null>(null);

  if (!proposals.length || message.status === 'streaming') return null;

  return (
    <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
      {proposals.map((proposal, index) => {
        const isClassroom = proposal.tool === 'classroom.prepare';
        const refObj = message.metadata?.toolProposalApprovalRequests?.[String(index)];
        const sha256: string = String(refObj?.sha256 || proposal.arguments?.contentHash || '');
        const decisionObj = message.metadata?.toolProposalDecisions?.[String(index)];
        const execResult = message.metadata?.toolExecutionResults?.[String(index)];

        if (!isClassroom && !proposal.requiresConfirmation && !decisionObj) return null;

        const prep =
          isClassroom && thread
            ? classroomPreparation(thread as unknown as Thread, message as unknown as Message, index)
            : null;
        const resolvedDecision = prep?.decision || decisionObj?.decision;
        const succeeded = execResult?.status === 'SUCCEEDED' || Boolean(prep?.sessionId);

        const handleDecision = async (decision: 'APPROVED' | 'REJECTED') => {
          if (decidingIdx !== null || busy) return;
          setDecidingIdx(index);
          try {
            await onDecideProposal(message.id, index, decision, isClassroom);
          } finally {
            setDecidingIdx(null);
          }
        };

        return (
          <section
            key={index}
            data-testid="inline-approval-card"
            style={{
              padding: '12px 14px',
              borderRadius: 14,
              border: '1px solid var(--cgpt-border-default)',
              background: 'var(--cgpt-bg-elevated)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 7, fontWeight: 600, fontSize: 14 }}>
                <ShieldCheck size={16} style={{ color: 'var(--cgpt-status-warn)' }} />
                <span>{isClassroom ? 'R3 课堂准备安全确认' : 'R3 高风险操作确认'}</span>
              </div>
              {sha256 && (
                <code
                  title={`SHA-256: ${sha256}`}
                  style={{
                    fontSize: 11,
                    padding: '2px 7px',
                    borderRadius: 9999,
                    background: 'var(--cgpt-bg-composer)',
                    color: 'var(--cgpt-text-secondary)',
                  }}
                >
                  SHA-256: {sha256.slice(0, 12)}
                </code>
              )}
            </div>

            <p style={{ margin: '6px 0 8px', fontSize: 13.5, color: 'var(--cgpt-text-secondary)' }}>
              {proposal.reason || `请求执行 ${proposal.tool}`}
            </p>

            <details style={{ marginBottom: 10, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
              <summary style={{ cursor: 'pointer' }}>查看操作参数指纹</summary>
              <pre
                style={{
                  margin: '6px 0 0',
                  padding: 10,
                  borderRadius: 8,
                  background: 'var(--cgpt-code-bg)',
                  overflowX: 'auto',
                  fontSize: 12,
                }}
              >
                {JSON.stringify({ tool: proposal.tool, arguments: proposal.arguments }, null, 2)}
              </pre>
            </details>

            {prep?.sessionId && thread?.id ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span style={{ fontSize: 13, color: 'var(--cgpt-accent-brand)', fontWeight: 500 }}>
                  ✓ 课堂已准备就绪
                </span>
                <a
                  className="v4-pill-btn is-primary"
                  style={{ height: 28, fontSize: 12, textDecoration: 'none' }}
                  href={classroomDashboardLink(String(thread.id), prep.sessionId)}
                >
                  <span>查看已准备的课堂</span>
                  <ExternalLink size={12} />
                </a>
              </div>
            ) : succeeded ? (
              <div style={{ fontSize: 13, color: 'var(--cgpt-accent-brand)', fontWeight: 500 }}>
                ✓ 已批准并完成执行
              </div>
            ) : resolvedDecision === 'REJECTED' ? (
              <div style={{ fontSize: 13, color: 'var(--cgpt-text-tertiary)' }}>已拒绝该操作</div>
            ) : (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <button
                  type="button"
                  className="v4-pill-btn"
                  disabled={decidingIdx !== null || busy}
                  onClick={() => void handleDecision('REJECTED')}
                >
                  取消 / 拒绝
                </button>
                <button
                  type="button"
                  className="v4-pill-btn is-primary"
                  disabled={decidingIdx !== null || busy}
                  onClick={() => void handleDecision('APPROVED')}
                >
                  {decidingIdx === index && <LoaderCircle size={12} className="v4-spin" />}
                  <span>{isClassroom ? '批准并准备课堂' : '批准执行'}</span>
                </button>
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}
