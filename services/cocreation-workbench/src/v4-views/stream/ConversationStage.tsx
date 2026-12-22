import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDown,
  BookOpen,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  ClipboardCheck,
  Code2,
  Columns2,
  Copy,
  Download,
  Ellipsis,
  FileCode2,
  FileText,
  Flag,
  GitBranch,
  Layers,
  ListChecks,
  LoaderCircle,
  Lock,
  Pencil,
  PlayCircle,
  Presentation,
  RefreshCw,
  Search,
  Shield,
  ShieldCheck,
  Square,
  Terminal,
  ThumbsDown,
  ThumbsUp,
  Volume2,
} from 'lucide-react';
import { isArtifactAutoVerified, shouldDefaultOpenInPreview } from '../../core/store/canvas-engine';
import { useReplySpeech } from '../../core/reply-speech';
import {
  api,
  artifactTypeLabel,
  CORE_TEACHING_SKILLS,
  fileFormatLabel,
  fileSize,
  fileUrl,
  id,
  key,
  useNormalizedShellState,
} from '../shared/store-bridge';
import type {
  ActiveSkillCapsule,
  AnyRecord,
  ArtifactRevisionBinding,
  MessageNodeView,
  UploadCardItem,
  VisiblePathItem,
} from '../shared/v4-types';
import {
  BlueprintCard,
  ClarificationPills,
  InlineApprovalCard,
  InlineOptionPills,
} from './InlinePrimitives';
import { InlineGradeSheetCard } from './InlineGradeSheetCard';
import {
  InlineArtifactProgressCard,
  InlineGenerationProgressCard,
  isInlinePreviewArtifactType,
} from './InlineArtifactProgressCard';
import { MarkdownProse } from './MarkdownProse';
import { ReasoningDisclosure } from './ReasoningDisclosure';
import { hasGradingStagedUploads } from '../shared/grade-sheet-utils';

export interface ConversationStageProps {
  emptyComposerSlot?: React.ReactNode;
  className?: string;
}

const DEFAULT_STARTER_CHIPS: Array<{
  id: string;
  label: string;
  skillId: string;
  promptPrefix: string;
  color: string;
  Icon: React.ComponentType<{ size?: number; style?: React.CSSProperties }>;
}> = [
  {
    id: 'starter-demo',
    label: '互动演示 / 3D 仿真',
    skillId: 'simulation',
    promptPrefix: '请制作一个可交互的三维/动态教学演示，主题：',
    color: '#10a37f',
    Icon: PlayCircle,
  },
  {
    id: 'starter-slide',
    label: '互动教学课件',
    skillId: 'slide-deck',
    promptPrefix: '请帮我制作一份可直接授课的互动课件，主题：',
    color: '#0969da',
    Icon: Presentation,
  },
  {
    id: 'starter-ctf',
    label: '攻防靶机题',
    skillId: 'ctf-challenge',
    promptPrefix: '请设计一道带隔离容器与动态 /flag 判题的攻防靶机题，主题：',
    color: '#0d9488',
    Icon: Terminal,
  },
  {
    id: 'starter-coding',
    label: '安全编程题',
    skillId: 'coding',
    promptPrefix: '请遵循本课 coding 规范设计一道安全编程修复题，主题：',
    color: '#7c3aed',
    Icon: Code2,
  },
  {
    id: 'starter-quiz',
    label: '随堂测验',
    skillId: 'quiz',
    promptPrefix: '请设计一套支持自动批改的随堂测验卷，主题：',
    color: '#d97706',
    Icon: ListChecks,
  },
];

const REGENERATE_STRATEGIES = [
  { id: 'direct', label: '直接重试', instruction: '' },
  { id: 'concise', label: '更精炼', instruction: '请将回答与产出改得更精炼紧凑，直击重点。' },
  { id: 'detailed', label: '扩展细节', instruction: '请补充更多底层原理细节、关键代码与课堂实例。' },
  { id: 'harder', label: '提高实训难度', instruction: '请提高本题的攻防或编程难度，增加边界条件考察。' },
  { id: 'easier', label: '降低门槛加脚手架', instruction: '请降低上手门槛，补充更温和的渐进提示与代码脚手架。' },
  { id: 'angle', label: '换一种教学切入点', instruction: '请换一种更生动直观的教学切入点重新设计。' },
];

function resolveFileSmartChips(uploads: UploadCardItem[]): Array<{
  label: string;
  skillId: string;
  prompt: string;
  color: string;
  Icon: React.ComponentType<{ size?: number; style?: React.CSSProperties }>;
}> {
  const first = uploads[0];
  if (!first) return [];

  if (hasGradingStagedUploads(uploads)) {
    return [
      {
        label: '结合平台做题情况与课程资料批改这份作业（百分制）',
        skillId: '',
        prompt: '请结合本课程平台做题记录与课程资料，按百分制（0-100分）批改这份学生作业，并给出每位学生的分数与评语。',
        color: '#10a37f',
        Icon: ClipboardCheck,
      },
      {
        label: '按基础题(70-100) + 思考题(0-100)双成绩批改',
        skillId: '',
        prompt: '请按双成绩批改本次作业：基础题（70-100分）看实验步骤与截图认真程度；思考题（0-100分）看思考题完成质量与平台对应题目的实际通关情况。',
        color: '#0969da',
        Icon: Columns2,
      },
      {
        label: '先核对提交名单、缺交人员与平台上机完成情况',
        skillId: '',
        prompt: '请先核对这份作业的提交名单、缺交人员、册外提交情况，并对照本课程平台实训做题进度汇总给我。',
        color: '#d97706',
        Icon: ListChecks,
      },
    ];
  }

  const lower = `${first.name} ${first.mimeType || ''}`.toLowerCase();

  if (first.isArchive || /\.(zip|tar\.gz|tgz|c|h|cpp|py|sh|dockerfile)$/i.test(lower) || /dockerfile|makefile/i.test(lower)) {
    return [
      {
        label: '标准化为动态 /flag 靶机包',
        skillId: 'ctf-challenge',
        prompt: `请基于我上传的《${first.name}》，标准化为玄甲动态 /flag 攻防靶机包并自动校验。`,
        color: '#10a37f',
        Icon: Shield,
      },
      {
        label: '改造为 make check 安全编程题',
        skillId: 'coding',
        prompt: `请将《${first.name}》改造为符合 authoring_standards 规范的 make check / make submit 编程实训题。`,
        color: '#7c3aed',
        Icon: Code2,
      },
      {
        label: '审计源码是否存在非预期解漏洞',
        skillId: 'coding',
        prompt: `请全面审计《${first.name}》的源码与判题边界，排查非预期解或泄题隐患。`,
        color: '#0969da',
        Icon: Search,
      },
    ];
  }

  if (/\.(docx?|md|txt)$/i.test(lower)) {
    return [
      {
        label: '转化为自动判分 Linux 实训/编程题',
        skillId: 'coding',
        prompt: `请将我上传的《${first.name}》实验指导书转化为可自动判分的 Linux 安全编程/实训题。`,
        color: '#7c3aed',
        Icon: Code2,
      },
      {
        label: '拆解导入为在线自动批改测验卷',
        skillId: 'quiz',
        prompt: `请将《${first.name}》中的习题拆解转化为支持自动判分的随堂测验卷。`,
        color: '#d97706',
        Icon: FileText,
      },
    ];
  }

  return [
    {
      label: '升级为现代化互动课件（保留页码溯源）',
      skillId: 'slide-deck',
      prompt: `请基于我上传的《${first.name}》，升级为带互动检查点与讲者备注的现代化课件，并保留原文页码溯源。`,
      color: '#0969da',
      Icon: Presentation,
    },
    {
      label: '按章节目录一键创建课程大纲',
      skillId: 'slide-deck',
      prompt: `请提取《${first.name}》的章节目录结构，帮我规划对应课程章节大纲。`,
      color: '#10a37f',
      Icon: Layers,
    },
    {
      label: '基于此讲义出 3 道配套实训题',
      skillId: 'ctf-challenge',
      prompt: `请基于《${first.name}》的核心知识点，设计 3 道由浅入深的配套安全实训题。`,
      color: '#d97706',
      Icon: Flag,
    },
  ];
}

function BranchSwitcher({
  siblingIndex,
  siblingCount,
  onSwitch,
}: {
  siblingIndex: number;
  siblingCount: number;
  onSwitch: (delta: -1 | 1) => void;
}) {
  if (siblingCount <= 1) return null;
  return (
    <div
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 2,
        fontSize: 12.5,
        fontWeight: 500,
        color: 'var(--cgpt-text-secondary)',
      }}
    >
      <button
        type="button"
        className="v4-icon-btn"
        data-testid="branch-prev-btn"
        style={{ minWidth: 24, minHeight: 24, padding: 2 }}
        disabled={siblingIndex <= 1}
        aria-label={`切换到上一分支（当前第 ${siblingIndex} 个，共 ${siblingCount} 个）`}
        onClick={() => onSwitch(-1)}
      >
        <ChevronLeft size={14} />
      </button>
      <span data-testid="branch-switcher-label" style={{ minWidth: 28, textAlign: 'center' }}>
        {siblingIndex} / {siblingCount}
      </span>
      <button
        type="button"
        className="v4-icon-btn"
        data-testid="branch-next-btn"
        style={{ minWidth: 24, minHeight: 24, padding: 2 }}
        disabled={siblingIndex >= siblingCount}
        aria-label={`切换到下一分支（当前第 ${siblingIndex} 个，共 ${siblingCount} 个）`}
        onClick={() => onSwitch(1)}
      >
        <ChevronRight size={14} />
      </button>
    </div>
  );
}

function UserMessageItem({
  item,
  isLatestUser,
  onEditBranch,
  onSwitchBranch,
  onOpenPill,
}: {
  item: VisiblePathItem;
  isLatestUser: boolean;
  onEditBranch: (messageId: number, content: string, pills: MessageNodeView['contextPills']) => Promise<void> | void;
  onSwitchBranch: (node: MessageNodeView, nextZeroIdx: number) => void;
  onOpenPill: (pill: MessageNodeView['contextPills'][number]) => void;
}) {
  const { node, siblingIndex, siblingCount } = item;
  const [editing, setEditing] = useState(false);
  const [editText, setEditText] = useState(node.content);
  const [copied, setCopied] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [needsCollapse, setNeedsCollapse] = useState(false);
  const textRef = useRef<HTMLDivElement | null>(null);
  const editAreaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    setEditText(node.content);
  }, [node.content]);

  useEffect(() => {
    const el = textRef.current;
    if (!el) return;
    const lineCount = node.content.split('\n').length;
    setNeedsCollapse(el.scrollHeight > 288 || lineCount > 12);
  }, [node.content]);

  useEffect(() => {
    if (editing && editAreaRef.current) {
      const el = editAreaRef.current;
      el.focus({ preventScroll: true });
      el.setSelectionRange(el.value.length, el.value.length);
    }
  }, [editing]);

  const handleSubmitEdit = async () => {
    const trimmed = editText.trim();
    if (!trimmed) return;
    setEditing(false);
    await onEditBranch(node.id, trimmed, node.contextPills);
  };

  return (
    <article
      className="v4-turn-block v4-user-turn"
      data-testid="user-message-bubble"
      data-message-id={node.id}
      data-latest-user-turn={isLatestUser ? 'true' : undefined}
      aria-label="你的消息"
    >
      {node.contextPills.length > 0 && !editing && (
        <div className="v4-user-attachments-above">
          {node.contextPills.map((pill) => (
            <button
              key={`${pill.kind}-${pill.id}`}
              type="button"
              className="v4-context-pill"
              onClick={() => onOpenPill(pill)}
              style={{ height: 24, fontSize: 12, cursor: 'pointer' }}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                {pill.kind === 'standard' ? <Lock size={11} /> : pill.kind === 'library-item' ? <BookOpen size={11} /> : '@'}
              </span>
              <span>{pill.label}</span>
            </button>
          ))}
        </div>
      )}

      {editing ? (
        <div className="v4-user-edit-card">
          <textarea
            ref={editAreaRef}
            data-testid="branch-edit-textarea"
            className="v4-user-edit-textarea"
            aria-label="编辑消息并创建新分支"
            value={editText}
            rows={Math.max(3, Math.min(10, editText.split('\n').length + 1))}
            onChange={(e) => setEditText(e.target.value)}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return;
              if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                setEditing(false);
                setEditText(node.content);
              } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                void handleSubmitEdit();
              }
            }}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 10 }}>
            <button
              type="button"
              className="v4-pill-btn"
              onClick={() => {
                setEditing(false);
                setEditText(node.content);
              }}
            >
              取消
            </button>
            <button
              type="button"
              className="v4-pill-btn is-primary"
              data-testid="submit-branch-edit"
              disabled={!editText.trim()}
              onClick={() => void handleSubmitEdit()}
            >
              发送
            </button>
          </div>
        </div>
      ) : (
        <div className="v4-user-bubble">
          <div
            ref={textRef}
            className={`v4-user-bubble-text ${needsCollapse && !expanded ? 'is-collapsed' : ''}`}
          >
            {node.content}
          </div>
          {needsCollapse && !expanded && <div className="v4-user-collapse-fade" aria-hidden="true" />}
          {needsCollapse && (
            <button
              type="button"
              className="v4-user-expand-toggle"
              onClick={() => setExpanded((v) => !v)}
            >
              {expanded ? (
                <>
                  <span>收起</span>
                  <ChevronUp size={13} />
                </>
              ) : (
                <>
                  <span>展开全文</span>
                  <ChevronDown size={13} />
                </>
              )}
            </button>
          )}
        </div>
      )}

      {!editing && (
        <div className={`v4-turn-actions ${siblingCount > 1 ? 'is-persistent' : ''}`}>
          <button
            type="button"
            className="v4-icon-btn"
            style={{ minWidth: 28, minHeight: 28, padding: 4 }}
            aria-label={copied ? '已复制' : '复制消息'}
            title={copied ? '已复制' : '复制'}
            onClick={() => {
              void navigator.clipboard?.writeText(node.content).then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1800);
              });
            }}
          >
            {copied ? <Check size={14} /> : <Copy size={14} />}
          </button>
          <button
            type="button"
            className="v4-icon-btn"
            data-testid="edit-message-btn"
            style={{ minWidth: 28, minHeight: 28, padding: 4 }}
            aria-label="编辑消息"
            title="编辑并分叉"
            onClick={() => {
              setEditText(node.content);
              setEditing(true);
            }}
          >
            <Pencil size={14} />
          </button>
          <BranchSwitcher
            siblingIndex={siblingIndex}
            siblingCount={siblingCount}
            onSwitch={(delta) => onSwitchBranch(node, siblingIndex - 1 + delta)}
          />
        </div>
      )}
    </article>
  );
}

function AssistantMessageItem({
  item,
  isLatestTurn,
  isOffscreenEligible,
  thread,
  activeArtifactId,
  canvasOpen,
  busy,
  speech,
  onOpenArtifact,
  onOpenFile,
  onOpenMaterial,
  onSwitchBranch,
  onRegenerate,
  onForkToNewChat,
  onFeedback,
  onRetryCheckpoint,
  onSubmitClarification,
  onSelectOption,
  onStartBlueprint,
  onRetryBatchItem,
  onDecideProposal,
  onEditCodeInCanvas,
}: {
  item: VisiblePathItem;
  isLatestTurn: boolean;
  isOffscreenEligible: boolean;
  thread: AnyRecord | null;
  activeArtifactId: string | null;
  canvasOpen: boolean;
  busy: boolean;
  speech: ReturnType<typeof useReplySpeech>;
  onOpenArtifact: (binding: ArtifactRevisionBinding, selectedStudentNumber?: string | null) => void;
  onOpenFile: (file: NonNullable<MessageNodeView['deliverableFiles']>[number]) => void;
  onOpenMaterial: (source: AnyRecord) => void;
  onSwitchBranch: (node: MessageNodeView, nextZeroIdx: number) => void;
  onRegenerate: (assistantId: number, strategy?: string) => void;
  onForkToNewChat: (messageId: number) => void;
  onFeedback: (messageId: number, value: 'positive' | 'negative' | null) => void;
  onRetryCheckpoint: (jobId?: string) => void;
  onSubmitClarification: (payload: {
    content: string;
    questionReply: { sourceMessageId: number; answers: Record<string, string> };
  }) => Promise<void> | void;
  onSelectOption: (messageId: number, optionId: string) => Promise<void> | void;
  onStartBlueprint: (items: AnyRecord[], messageId: number) => Promise<void> | void;
  onRetryBatchItem: (batchId: string, itemIndex: number) => Promise<void> | void;
  onDecideProposal: (
    messageId: number,
    proposalIndex: number,
    decision: 'APPROVED' | 'REJECTED',
    isClassroomPrepare: boolean,
  ) => Promise<void> | void;
  onEditCodeInCanvas: (code: string, language: string) => void;
}) {
  const { node, siblingIndex, siblingCount } = item;
  const [copied, setCopied] = useState(false);
  const [regenMenuOpen, setRegenMenuOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const regenRef = useRef<HTMLDivElement | null>(null);
  const moreRef = useRef<HTMLDivElement | null>(null);

  const isStreaming = node.status === 'streaming';
  const isSpeaking = speech.speakingId === node.id;

  useEffect(() => {
    if (!regenMenuOpen && !moreMenuOpen) return;
    const closeOutside = (e: Event) => {
      const path = e.composedPath();
      if (regenMenuOpen && regenRef.current && !path.includes(regenRef.current)) {
        setRegenMenuOpen(false);
      }
      if (moreMenuOpen && moreRef.current && !path.includes(moreRef.current)) {
        setMoreMenuOpen(false);
      }
    };
    const closeEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        setRegenMenuOpen(false);
        setMoreMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', closeOutside, true);
    document.addEventListener('keydown', closeEsc, true);
    return () => {
      document.removeEventListener('pointerdown', closeOutside, true);
      document.removeEventListener('keydown', closeEsc, true);
    };
  }, [regenMenuOpen, moreMenuOpen]);

  const handleLinkClick = (href: string, event: React.MouseEvent<HTMLAnchorElement>) => {
    const match = href.match(/^\/teacher\/artifacts\/([^?#/]+)/);
    if (match) {
      event.preventDefault();
      onOpenArtifact({
        artifactId: decodeURIComponent(match[1]),
        revisionNumber: 1,
        title: '共创产物',
        artifactType: 'slide-deck',
      });
    }
  };

  return (
    <article
      className={`v4-turn-block v4-assistant-turn ${isOffscreenEligible ? 'is-offscreen-eligible' : ''}`}
      data-testid="assistant-turn"
      data-message-id={node.id}
      data-turn-status={node.status}
      data-active-assistant-turn={isStreaming ? 'true' : undefined}
      aria-label="玄甲 AI 回复"
    >
      {node.reasoningTrace && (
        <ReasoningDisclosure
          trace={node.reasoningTrace}
          turnStatus={node.status}
          onOpenMaterialSource={(src) => onOpenMaterial(src)}
          onRetryCheckpoint={onRetryCheckpoint}
        />
      )}

      {node.content ? (
        <MarkdownProse
          content={node.content}
          isStreaming={isStreaming}
          onLinkClick={handleLinkClick}
          onEditInCanvas={onEditCodeInCanvas}
        />
      ) : null}

      {isStreaming &&
        (() => {
          const derivedProgress =
            node.liveProgress ||
            (node.reasoningTrace?.hasBuildActions
              ? {
                  stage: node.reasoningTrace.steps.at(-1)?.title || 'working',
                  label:
                    node.reasoningTrace.streamingSummary ||
                    node.reasoningTrace.steps.at(-1)?.detail ||
                    node.reasoningTrace.steps.at(-1)?.title ||
                    '正在生成教学产物…',
                  percent: Math.min(90, 18 + node.reasoningTrace.steps.length * 18),
                  startedAt: node.reasoningTrace.startedAtMs || Date.now(),
                }
              : null);
          if (derivedProgress) {
            return <InlineGenerationProgressCard progress={derivedProgress} />;
          }
          if (!node.content) {
            return (
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--cgpt-text-tertiary)', fontSize: 14 }}>
                <span className="v4-live-dot" />
                <span>正在生成回复…</span>
              </div>
            );
          }
          return null;
        })()}

      {node.artifactBindings.map((binding) => {
        const isOpened = canvasOpen && activeArtifactId === binding.artifactId;
        if (binding.artifactType === 'grade-sheet' || binding.artifactType === 'grade_sheet') {
          return (
            <InlineGradeSheetCard
              key={`${binding.artifactId}-${binding.revisionNumber}`}
              binding={binding}
              isOpenedInSidebar={isOpened}
              onOpenSidebar={(studentNumber) => onOpenArtifact(binding, studentNumber)}
            />
          );
        }
        if (isInlinePreviewArtifactType(binding.artifactType)) {
          return (
            <InlineArtifactProgressCard
              key={`${binding.artifactId}-${binding.revisionNumber}`}
              binding={binding}
              isOpenedInSidebar={isOpened}
              onOpenSidebar={() => onOpenArtifact(binding)}
            />
          );
        }
        const verified = isArtifactAutoVerified(binding);
        return (
          <button
            key={`${binding.artifactId}-${binding.revisionNumber}`}
            type="button"
            className={`v4-canvas-entry-pill ${isOpened ? 'is-active' : ''}`}
            data-testid="canvas-entry-pill"
            onClick={() => onOpenArtifact(binding)}
          >
            <span className="v4-entry-icon-box" aria-hidden="true">
              {binding.isStreamingWrite ? (
                <LoaderCircle size={18} className="v4-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />
              ) : (
                <FileCode2 size={18} />
              )}
            </span>
            <span style={{ flex: 1, minWidth: 0 }}>
              <span
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  fontSize: 14.5,
                  fontWeight: 600,
                }}
              >
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {binding.title}
                </span>
                {verified && (
                  <span className="v4-artifact-pill is-verified" style={{ flexShrink: 0 }}>
                    <ShieldCheck size={11} />
                    <span>已自动校验</span>
                  </span>
                )}
              </span>
              <span
                style={{
                  display: 'block',
                  marginTop: 2,
                  fontSize: 12.5,
                  color: 'var(--cgpt-text-secondary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {binding.isStreamingWrite && binding.streamingLineCount
                  ? `正在写入画布 · 第 ${binding.streamingLineCount} 行…`
                  : `版本 v${binding.revisionNumber} · ${artifactTypeLabel(binding.artifactType)} · 点击在画布中打开`}
              </span>
            </span>
            {isOpened && (
              <span
                style={{
                  fontSize: 11.5,
                  padding: '2px 8px',
                  borderRadius: 9999,
                  background: 'rgba(16, 163, 127, 0.12)',
                  color: 'var(--cgpt-accent-brand)',
                  fontWeight: 500,
                  flexShrink: 0,
                }}
              >
                已打开
              </span>
            )}
          </button>
        );
      })}

      {(node.deliverableFiles || [])
        .filter((file) => {
          const hasGradeSheet = node.artifactBindings.some(
            (b) => b.artifactType === 'grade-sheet' || b.artifactType === 'grade_sheet',
          );
          const hasInlineDemo = node.artifactBindings.some((b) =>
            isInlinePreviewArtifactType(b.artifactType),
          );
          const fmt = String(file.format || '').toLowerCase();
          const name = String(file.filename || '').toLowerCase();
          if (hasGradeSheet && (fmt === 'csv' || fmt === 'xls' || fmt === 'xlsx' || /\.(csv|xls|xlsx)$/.test(name))) {
            return false;
          }
          if (hasInlineDemo && (fmt === 'html' || /\.html?$/.test(name))) {
            return false;
          }
          return true;
        })
        .map((file) => (
        <div
          key={file.id}
          className="v4-canvas-entry-pill"
          style={{ paddingRight: 10 }}
          role="group"
          aria-label={file.filename}
        >
          <button
            type="button"
            onClick={() => onOpenFile(file)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 12,
              flex: 1,
              minWidth: 0,
              border: 'none',
              background: 'transparent',
              color: 'inherit',
              textAlign: 'left',
              cursor: 'pointer',
              padding: 0,
            }}
          >
            <span className="v4-entry-icon-box" aria-hidden="true">
              <FileText size={18} />
            </span>
            <span style={{ flex: 1, minWidth: 0 }}>
              <span
                style={{
                  display: 'block',
                  fontSize: 14,
                  fontWeight: 600,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {file.filename}
              </span>
              <span style={{ display: 'block', marginTop: 2, fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                {fileFormatLabel(file.format)}
                {file.size > 0 ? ` · ${fileSize(file.size)}` : ''} · 点击预览
              </span>
            </span>
          </button>
          <a
            className="v4-icon-btn"
            href={fileUrl(file)}
            download={file.filename}
            aria-label={`下载 ${file.filename}`}
            title="下载原文件"
            onClick={(e) => e.stopPropagation()}
          >
            <Download size={15} />
          </a>
        </div>
      ))}

      <ClarificationPills
        threadId={thread?.id ? String(thread.id) : null}
        message={node}
        busy={busy}
        onSubmitAnswers={onSubmitClarification}
      />

      <InlineOptionPills
        threadId={thread?.id ? String(thread.id) : null}
        message={node}
        busy={busy}
        onSelectOption={onSelectOption}
        onOpenArtifact={(artId) =>
          onOpenArtifact({
            artifactId: artId,
            revisionNumber: 1,
            title: '共创产物',
            artifactType: 'slide-deck',
          })
        }
      />

      {node.blueprint && (
        <BlueprintCard
          blueprint={node.blueprint}
          messageId={node.id}
          busy={busy}
          onStartBuild={onStartBlueprint}
          onRetryItem={onRetryBatchItem}
          onOpenArtifact={(artId) =>
            onOpenArtifact({
              artifactId: artId,
              revisionNumber: 1,
              title: '蓝图产物',
              artifactType: 'slide-deck',
            })
          }
        />
      )}

      <InlineApprovalCard
        thread={thread}
        message={node}
        busy={busy}
        onDecideProposal={onDecideProposal}
      />

      {!isStreaming && (
        <div
          className={`v4-turn-actions ${isLatestTurn || siblingCount > 1 ? 'is-persistent' : ''}`}
          style={{ marginTop: 8 }}
          role="group"
          aria-label="回复操作"
        >
          <button
            type="button"
            className="v4-icon-btn"
            style={{ minWidth: 28, minHeight: 28, padding: 4 }}
            aria-label={copied ? '已复制' : '复制回复'}
            title={copied ? '已复制' : '复制'}
            onClick={() => {
              void navigator.clipboard?.writeText(node.content).then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1800);
              });
            }}
          >
            {copied ? <Check size={14} /> : <Copy size={14} />}
          </button>

          <button
            type="button"
            className="v4-icon-btn"
            style={{ minWidth: 28, minHeight: 28, padding: 4 }}
            aria-label="有帮助"
            aria-pressed={node.feedback === 'positive'}
            title="有帮助"
            onClick={() => onFeedback(node.id, node.feedback === 'positive' ? null : 'positive')}
          >
            <ThumbsUp size={14} />
          </button>

          <button
            type="button"
            className="v4-icon-btn"
            style={{ minWidth: 28, minHeight: 28, padding: 4 }}
            aria-label="需改进"
            aria-pressed={node.feedback === 'negative'}
            title="需改进"
            onClick={() => onFeedback(node.id, node.feedback === 'negative' ? null : 'negative')}
          >
            <ThumbsDown size={14} />
          </button>

          <button
            type="button"
            className="v4-icon-btn"
            style={{ minWidth: 28, minHeight: 28, padding: 4 }}
            aria-label={isSpeaking ? '停止朗读' : '朗读回复'}
            title={speech.supported ? (isSpeaking ? '停止朗读' : '朗读回复') : '当前浏览器不支持语音朗读'}
            disabled={!speech.supported || !node.content.trim()}
            onClick={() => speech.toggle(node.id, node.content)}
          >
            {isSpeaking ? <Square size={13} /> : <Volume2 size={14} />}
          </button>

          <div ref={regenRef} style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
            <button
              type="button"
              className="v4-icon-btn"
              data-testid="regenerate-turn-btn"
              style={{ minWidth: 26, minHeight: 28, padding: '4px 3px 4px 5px', borderTopRightRadius: 0, borderBottomRightRadius: 0 }}
              aria-label="重新生成"
              title="重新生成"
              disabled={busy}
              onClick={() => onRegenerate(node.id)}
            >
              <RefreshCw size={13.5} />
            </button>
            <button
              type="button"
              className="v4-icon-btn"
              style={{ minWidth: 18, minHeight: 28, padding: '4px 3px', borderTopLeftRadius: 0, borderBottomLeftRadius: 0 }}
              aria-label="选择重新生成策略"
              aria-haspopup="menu"
              aria-expanded={regenMenuOpen}
              disabled={busy}
              onClick={() => setRegenMenuOpen((v) => !v)}
            >
              <ChevronDown size={12} />
            </button>
            {regenMenuOpen && (
              <div
                className="v4-popover-menu"
                role="menu"
                style={{ position: 'absolute', bottom: 34, left: 0, width: 188 }}
              >
                {REGENERATE_STRATEGIES.map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    className="v4-menu-item"
                    role="menuitem"
                    onClick={() => {
                      setRegenMenuOpen(false);
                      onRegenerate(node.id, s.instruction || undefined);
                    }}
                  >
                    <span>{s.label}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          <div ref={moreRef} style={{ position: 'relative' }}>
            <button
              type="button"
              className="v4-icon-btn"
              style={{ minWidth: 28, minHeight: 28, padding: 4 }}
              aria-label="更多回复操作"
              aria-haspopup="menu"
              aria-expanded={moreMenuOpen}
              onClick={() => setMoreMenuOpen((v) => !v)}
            >
              <Ellipsis size={15} />
            </button>
            {moreMenuOpen && (
              <div
                className="v4-popover-menu"
                role="menu"
                style={{ position: 'absolute', bottom: 34, left: 0, width: 210 }}
              >
                <button
                  type="button"
                  className="v4-menu-item"
                  role="menuitem"
                  data-testid="branch-in-new-chat-btn"
                  onClick={() => {
                    setMoreMenuOpen(false);
                    onForkToNewChat(node.id);
                  }}
                >
                  <GitBranch size={14} />
                  <span>在新对话中创建分支</span>
                </button>
              </div>
            )}
          </div>

          <BranchSwitcher
            siblingIndex={siblingIndex}
            siblingCount={siblingCount}
            onSwitch={(delta) => onSwitchBranch(node, siblingIndex - 1 + delta)}
          />
        </div>
      )}
    </article>
  );
}

export function ConversationStage({ emptyComposerSlot, className = '' }: ConversationStageProps) {
  const {
    actions,
    activeThread,
    activeThreadId,
    visiblePath,
    canvasOpen,
    activeArtifactId,
    isStreaming,
    uploads,
    showScrollBottomPill,
    tailSpacerPx,
  } = useNormalizedShellState();

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const speech = useReplySpeech(activeThreadId || undefined, () => {});
  const lastPinnedUserIdRef = useRef<number | null>(null);

  useEffect(() => {
    const latestUser = [...visiblePath].reverse().find((item) => item.node.role === 'user')?.node;
    if (!latestUser || latestUser.id === lastPinnedUserIdRef.current) return;
    if (visiblePath.some((item) => item.node.status === 'streaming')) {
      lastPinnedUserIdRef.current = latestUser.id;
      const el = contentRef.current?.querySelector<HTMLElement>(
        `[data-latest-user-turn="true"]`,
      );
      if (el) actions.notifyNewTurnDomMounted?.(el);
    }
  }, [visiblePath, actions]);

  useEffect(() => {
    const vp = viewportRef.current;
    const ct = contentRef.current;
    if (!vp || !ct) return;
    if (typeof actions.attachScrollViewport === 'function') {
      return actions.attachScrollViewport(vp, ct);
    }
    const onScroll = () => {
      actions.setScrollTop?.(vp.scrollTop);
    };
    vp.addEventListener('scroll', onScroll, { passive: true });
    return () => vp.removeEventListener('scroll', onScroll);
  }, [actions, visiblePath.length === 0]);

  const isEmptyState = visiblePath.length === 0;
  const latestUserIndex = useMemo(() => {
    for (let i = visiblePath.length - 1; i >= 0; i--) {
      if (visiblePath[i].node.role === 'user') return i;
    }
    return -1;
  }, [visiblePath]);

  const fileSmartChips = useMemo(
    () => (isEmptyState && !canvasOpen && uploads.length > 0 ? resolveFileSmartChips(uploads) : []),
    [isEmptyState, canvasOpen, uploads],
  );

  const activateStarterSkill = (skillId: string, promptText: string) => {
    if (!skillId) {
      actions.setActiveSkill?.(null);
    } else {
      const skill: ActiveSkillCapsule | undefined = CORE_TEACHING_SKILLS.find((s) => s.id === skillId);
      if (skill) {
        actions.setActiveSkill?.(skill);
      }
    }
    actions.setPromptText?.(promptText);
    window.dispatchEvent(new Event('workbench-focus-composer'));
  };

  const handleSwitchBranch = (node: MessageNodeView, nextZeroIdx: number) => {
    if (typeof actions.switchBranch === 'function') {
      actions.switchBranch(node.parentId, nextZeroIdx);
    } else if (typeof actions.switchMessageBranch === 'function') {
      const delta = nextZeroIdx > node.branchIndex ? 1 : -1;
      actions.switchMessageBranch(node.id, delta);
    }
  };

  const handleEditBranch = async (
    messageId: number,
    content: string,
    pills: MessageNodeView['contextPills'],
  ) => {
    if (typeof actions.editAndBranch === 'function') {
      await actions.editAndBranch(messageId, content, pills);
    } else if (typeof actions.sendTurn === 'function') {
      const target = visiblePath.find((p) => p.node.id === messageId)?.node;
      await actions.sendTurn({
        content,
        parentMessageId: target?.parentId ?? null,
        contextPills: pills,
      });
    }
  };

  const handleRegenerate = (assistantId: number, strategy?: string) => {
    if (typeof actions.regenerateTurn === 'function') {
      void actions.regenerateTurn(assistantId, strategy);
    }
  };

  const handleForkToNewChat = (messageId: number) => {
    if (typeof actions.forkToNewChat === 'function') {
      void actions.forkToNewChat(messageId);
    } else if (activeThreadId) {
      void api(`/threads/${id(activeThreadId)}/fork`, {
        method: 'POST',
        key: key(),
        body: { sourceMessageId: messageId },
      }).then((res: AnyRecord) => {
        if (res?.thread?.id) void actions.selectThread?.(String(res.thread.id));
      });
    }
  };

  const handleFeedback = (messageId: number, value: 'positive' | 'negative' | null) => {
    if (typeof actions.setReplyFeedback === 'function') {
      void actions.setReplyFeedback(messageId, value);
    } else if (activeThreadId) {
      void api(`/threads/${id(activeThreadId)}/messages/${messageId}/feedback`, {
        method: 'POST',
        body: { feedback: value },
      }).catch(() => {});
    }
  };

  const handleDecideProposal = async (
    messageId: number,
    proposalIndex: number,
    decision: 'APPROVED' | 'REJECTED',
    isClassroomPrepare: boolean,
  ) => {
    if (!activeThreadId) return;
    if (typeof actions.decideToolProposal === 'function') {
      await actions.decideToolProposal(messageId, proposalIndex, decision, isClassroomPrepare);
      return;
    }
    const res = await api<AnyRecord>(
      `/threads/${id(activeThreadId)}/messages/${messageId}/tool-proposals/${proposalIndex}/decision`,
      {
        method: 'POST',
        key: key(),
        body: { decision },
      },
    );
    const actionId = res?.action?.id;
    if (decision === 'APPROVED' && actionId) {
      await api(`/actions/${id(String(actionId))}/decision`, {
        method: 'POST',
        key: key(),
        body: { decision: 'APPROVED' },
      }).catch(() => {});
    }
    await actions.refreshActiveThread?.();
  };

  const handleStartBlueprint = async (items: AnyRecord[], messageId: number) => {
    if (typeof actions.startBlueprintBuild === 'function') {
      await actions.startBlueprintBuild(items, messageId);
      return;
    }
    await actions.sendTurn?.({
      content: '按此共创蓝图计划开始构建。',
      planSourceMessageId: messageId,
      blueprintItems: items,
    });
  };

  const handleRetryBatchItem = async (batchId: string, itemIndex: number) => {
    await api(`/generation-batches/${id(batchId)}/items/${itemIndex}/retry`, {
      method: 'POST',
      key: key(),
      body: {},
    }).catch(() => {});
    await actions.refreshActiveThread?.();
  };

  return (
    <div className={`v4-stage-wrap ${className}`.trim()}>
      <div
        ref={viewportRef}
        className="v4-scroll-viewport cgpt-scroll-viewport"
        data-testid="transcript-viewport"
        data-scroll-container="true"
      >
        <div ref={contentRef}>
          {isEmptyState ? (
            <div className="v4-empty-hero" data-testid="new-chat-empty-state">
              <h1 className="v4-empty-greeting">今天想共创什么教学内容？</h1>
              {emptyComposerSlot && (
                <div style={{ width: '100%', marginTop: 28 }}>{emptyComposerSlot}</div>
              )}
              {!canvasOpen && (
                <div className="v4-starter-chips-row" data-testid="starter-chips-row">
                  {fileSmartChips.length > 0
                    ? fileSmartChips.map((chip) => (
                        <button
                          key={chip.label}
                          type="button"
                          className="v4-starter-chip"
                          onClick={() => activateStarterSkill(chip.skillId, chip.prompt)}
                        >
                          <chip.Icon size={15} style={{ color: chip.color }} />
                          <span>{chip.label}</span>
                        </button>
                      ))
                    : DEFAULT_STARTER_CHIPS.map((chip) => (
                        <button
                          key={chip.id}
                          type="button"
                          className="v4-starter-chip"
                          onClick={() => activateStarterSkill(chip.skillId, chip.promptPrefix)}
                        >
                          <chip.Icon size={15} style={{ color: chip.color }} />
                          <span>{chip.label}</span>
                        </button>
                      ))}
                </div>
              )}
            </div>
          ) : (
            <div className="v4-reading-col">
              {visiblePath.map((entry, idx) => {
                const isLatest = idx === visiblePath.length - 1;
                const isOffscreenEligible = idx < visiblePath.length - 4;

                if (entry.node.role === 'user') {
                  return (
                    <UserMessageItem
                      key={entry.node.id}
                      item={entry}
                      isLatestUser={idx === latestUserIndex}
                      onEditBranch={handleEditBranch}
                      onSwitchBranch={handleSwitchBranch}
                      onOpenPill={(pill) => {
                        if (pill.kind === 'material' || pill.kind === 'library-item') {
                          actions.openCanvas?.({
                            kind: 'material',
                            material: {
                              kind: pill.kind === 'library-item' ? 'library' : 'material',
                              id: pill.id,
                              title: pill.label,
                              raw: pill.raw,
                            },
                          });
                        }
                      }}
                    />
                  );
                }

                return (
                  <AssistantMessageItem
                    key={entry.node.id}
                    item={entry}
                    isLatestTurn={isLatest}
                    isOffscreenEligible={isOffscreenEligible}
                    thread={activeThread}
                    activeArtifactId={activeArtifactId}
                    canvasOpen={canvasOpen}
                    busy={isStreaming}
                    speech={speech}
                    onOpenArtifact={(binding, selectedStudentNumber) =>
                      actions.openCanvas?.({
                        kind: 'artifact',
                        artifactId: binding.artifactId,
                        revisionNumber: binding.revisionNumber,
                        viewMode: shouldDefaultOpenInPreview(binding.artifactType) ? 'preview' : undefined,
                        ...(selectedStudentNumber !== undefined ? { selectedStudentNumber } : {}),
                      })
                    }
                    onOpenFile={(file) => actions.openCanvas?.({ kind: 'file', file })}
                    onOpenMaterial={(src) =>
                      actions.openCanvas?.({
                        kind: 'material',
                        material: {
                          kind: src.kind === 'library' ? 'library' : 'material',
                          id: String(src.id),
                          title: String(src.title || '参考教材'),
                        },
                      })
                    }
                    onSwitchBranch={handleSwitchBranch}
                    onRegenerate={handleRegenerate}
                    onForkToNewChat={handleForkToNewChat}
                    onFeedback={handleFeedback}
                    onRetryCheckpoint={(jobId) => {
                      if (jobId) {
                        void api(`/jobs/${id(jobId)}/retry`, { method: 'POST', key: key(), body: {} }).then(() =>
                          actions.refreshActiveThread?.(),
                        );
                      } else {
                        handleRegenerate(entry.node.id);
                      }
                    }}
                    onSubmitClarification={async (payload) => {
                      await actions.sendTurn?.(payload);
                    }}
                    onSelectOption={async (mid, optId) => {
                      if (typeof actions.selectGenerationOption === 'function') {
                        await actions.selectGenerationOption(mid, optId);
                      } else if (activeThreadId) {
                        await api(
                          `/threads/${id(activeThreadId)}/messages/${mid}/generation-options/${id(optId)}/select`,
                          { method: 'POST', key: key(), body: {} },
                        );
                        await actions.refreshActiveThread?.();
                      }
                    }}
                    onStartBlueprint={handleStartBlueprint}
                    onRetryBatchItem={handleRetryBatchItem}
                    onDecideProposal={handleDecideProposal}
                    onEditCodeInCanvas={(code, language) => {
                      actions.openCodeSnippetInCanvas?.(code, language);
                    }}
                  />
                );
              })}

              {tailSpacerPx > 0 && (
                <div style={{ height: tailSpacerPx }} aria-hidden="true" data-testid="pin-top-spacer" />
              )}
            </div>
          )}
        </div>
      </div>

      {!isEmptyState && showScrollBottomPill && (
        <button
          type="button"
          className="v4-jump-bottom-pill"
          data-testid="jump-to-bottom-pill"
          aria-label="回到底部"
          title="回到底部"
          onClick={() => actions.scrollToBottom?.()}
        >
          <ArrowDown size={16} />
        </button>
      )}
    </div>
  );
}
