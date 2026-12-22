import { useMemo } from 'react';
import { api, ApiError, id, key, request, safeLink } from '../../core/api';
import { asConversationFile, type ConversationFile, fileFormatLabel, fileSize, fileUrl } from '../../core/conversation-files';
import { type MaterialPreviewTarget, resolveSeedFavorites, useFavorites } from '../../core/favorites';
import { readLocal, WorkspaceStorage, writeLocal } from '../../core/storage';
import { useWorkbenchActions, useWorkbenchStore, workbenchStore } from '../../core/store/workbench-store';
import type {
  ActiveModalKind,
  ActiveSkillCapsule,
  AnyRecord,
  ArchiveUndoToast,
  ArtifactRevisionBinding,
  CoCreationBlueprint,
  ContextPill,
  CourseProjectItem,
  MessageNodeView,
  PendingTurnItem,
  ReasoningStep,
  ReasoningTrace,
  SandboxVerifyReportView,
  TurnStatus,
  UploadCardItem,
  VisiblePathItem,
} from './v4-types';

export {
  api,
  ApiError,
  asConversationFile,
  fileFormatLabel,
  fileSize,
  fileUrl,
  id,
  key,
  readLocal,
  request,
  resolveSeedFavorites,
  safeLink,
  useFavorites,
  useWorkbenchActions,
  useWorkbenchStore,
  workbenchStore,
  WorkspaceStorage,
  writeLocal,
};
export type { ConversationFile, MaterialPreviewTarget };

export const CORE_TEACHING_SKILLS: ActiveSkillCapsule[] = [
  {
    id: 'simulation',
    slash: '/互动演示',
    label: '互动演示 / 3D 仿真',
    artifactType: 'simulation',
    exerciseMode: 'SIMULATION',
    builtinName: 'simulation',
  },
  {
    id: 'slide-deck',
    slash: '/课件',
    label: '互动课件',
    artifactType: 'slide-deck',
    builtinName: 'teaching-slide-deck',
  },
  {
    id: 'ctf-challenge',
    slash: '/靶机题',
    label: '攻防靶机题',
    artifactType: 'question-set',
    questionType: 'practice',
    exerciseMode: 'CONTAINER',
    builtinName: 'ctf-flag-challenge',
  },
  {
    id: 'coding',
    slash: '/编程题',
    label: '安全编程题',
    artifactType: 'coding',
    questionType: 'coding',
    builtinName: 'secure-coding-lab',
  },
  {
    id: 'quiz',
    slash: '/测验',
    label: '测验与作业',
    artifactType: 'quiz',
    questionType: 'quiz',
    builtinName: 'retrieval-practice-generator',
  },
  {
    id: 'analytics-adapt',
    slash: '/学情改编',
    label: '学情靶向改编',
    builtinName: 'learning-evidence-analysis',
  },
  {
    id: 'ask',
    slash: '/问答',
    label: '资料问答',
    executionMode: 'ask',
  },
  {
    id: 'process-inquiry',
    slash: '/探究学习',
    label: '探究学习',
    artifactType: 'learning-flow',
    learningPattern: 'process-inquiry',
  },
];

const ownerId =
  (typeof document !== 'undefined' &&
    document.getElementById('cocreation-workbench')?.dataset.ownerId) ||
  'teacher';

export const defaultWorkspaceStorage = new WorkspaceStorage(ownerId);

export function parseUtcTimestamp(value?: string): number | null {
  if (!value) return null;
  const normalized = value.endsWith('Z') || /[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`;
  const ts = Date.parse(normalized);
  return Number.isNaN(ts) ? null : ts;
}

export function formatRelativeTime(value?: string): string {
  const ts = parseUtcTimestamp(value);
  if (ts === null) return '';
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return '刚刚';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  const date = new Date(ts);
  const now = new Date();
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (ts >= startToday - 86_400_000) return '昨天';
  if (date.getFullYear() === now.getFullYear()) {
    return `${date.getMonth() + 1}月${date.getDate()}日`;
  }
  return `${date.getFullYear()}年${date.getMonth() + 1}月`;
}

export function groupThreadsSixTiers(threads: AnyRecord[], now = new Date()): Array<{ label: string; threads: AnyRecord[] }> {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dayMs = 86_400_000;
  const fixedOrder = ['置顶', '今天', '昨天', '过去 7 天', '过去 30 天'];
  const buckets = new Map<string, AnyRecord[]>();
  const monthRank = new Map<string, number>();

  for (const thread of threads) {
    if (thread.archivedAt || thread.status === 'ARCHIVED' || thread.status === 'SUPERSEDED') continue;
    let bucketLabel: string;
    if (thread.pinned) {
      bucketLabel = '置顶';
    } else {
      const ts = parseUtcTimestamp(thread.updated || thread.created);
      if (ts === null || ts >= startOfToday) {
        bucketLabel = '今天';
      } else if (ts >= startOfToday - dayMs) {
        bucketLabel = '昨天';
      } else if (ts >= startOfToday - 7 * dayMs) {
        bucketLabel = '过去 7 天';
      } else if (ts >= startOfToday - 30 * dayMs) {
        bucketLabel = '过去 30 天';
      } else {
        const d = new Date(ts);
        bucketLabel = `${d.getFullYear()}年${d.getMonth() + 1}月`;
        const ym = d.getFullYear() * 100 + (d.getMonth() + 1);
        if (!monthRank.has(bucketLabel) || ym > monthRank.get(bucketLabel)!) {
          monthRank.set(bucketLabel, ym);
        }
      }
    }
    const list = buckets.get(bucketLabel) || [];
    list.push(thread);
    buckets.set(bucketLabel, list);
  }

  const ordered: Array<{ label: string; threads: AnyRecord[] }> = [];
  for (const keyName of fixedOrder) {
    const items = buckets.get(keyName);
    if (items?.length) ordered.push({ label: keyName, threads: items });
  }

  const monthLabels = [...monthRank.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([label]) => label);

  for (const mLabel of monthLabels) {
    const items = buckets.get(mLabel);
    if (items?.length) ordered.push({ label: mLabel, threads: items });
  }
  return ordered;
}

export function normalizeBlueprint(raw: AnyRecord | null | undefined, message: AnyRecord): CoCreationBlueprint | null {
  const source = raw || message?.planArtifact || message?.metadata?.coCreationPlan || null;
  const legacyPlan = Array.isArray(message?.metadata?.plan) ? message.metadata.plan : null;
  if (!source && (!legacyPlan || legacyPlan.length === 0)) return null;

  if (source && Array.isArray(source.items)) {
    return {
      id: source.id,
      batchId: source.batchId || message?.metadata?.batchId,
      title: source.title || '共创教学蓝图',
      summary: source.summary,
      status: source.status || 'planning',
      dojoId: source.dojoId,
      moduleIndex: source.moduleIndex,
      items: source.items.map((item: AnyRecord, idx: number) => ({
        index: item.index ?? idx + 1,
        id: String(item.id ?? `item-${idx}`),
        kind: String(item.kind || item.artifactType || 'slide-deck'),
        kindLabel: String(item.kindLabel || artifactTypeLabel(item.kind || item.artifactType)),
        title: String(item.title || `第 ${idx + 1} 项教学内容`),
        metaLabel: String(item.metaLabel || item.description || ''),
        difficulty: item.difficulty || undefined,
        enabled: item.enabled !== false,
        status: item.status || 'pending',
        artifactId: item.artifactId,
        jobId: item.jobId,
        error: item.error,
      })),
    };
  }

  const list = legacyPlan || [];
  return {
    title: message?.metadata?.planTitle || '共创教学蓝图',
    status: message?.metadata?.planStarted ? 'building' : 'planning',
    items: list.map((step: AnyRecord, idx: number) => {
      if (typeof step === 'string') {
        return {
          index: idx + 1,
          id: `plan-${idx}`,
          kind: 'auto',
          kindLabel: '教学环节',
          title: step,
          metaLabel: '',
          enabled: true,
          status: 'pending' as const,
        };
      }
      return {
        index: idx + 1,
        id: String(step.id || `plan-${idx}`),
        kind: String(step.artifactType || step.kind || 'auto'),
        kindLabel: String(step.kindLabel || artifactTypeLabel(step.artifactType || step.kind)),
        title: String(step.title || step.description || step.step || `步骤 ${idx + 1}`),
        metaLabel: String(step.metaLabel || step.subtitle || ''),
        difficulty: step.difficulty,
        enabled: step.enabled !== false,
        status: step.status || 'pending',
        artifactId: step.artifactId,
        jobId: step.jobId,
      };
    }),
  };
}

export function artifactTypeLabel(type?: string): string {
  switch (type) {
    case 'slide-deck':
    case 'interactive-lesson':
      return '互动课件';
    case 'lesson-plan':
      return '教学教案';
    case 'learning-flow':
      return '探究学习';
    case 'coding':
      return '安全编程题';
    case 'practice':
    case 'question-set':
    case 'ctf-challenge':
      return '攻防靶机题';
    case 'quiz':
    case 'assessment':
      return '测验与作业';
    case 'simulation':
      return '互动演示';
    case 'attack-defense-scene':
      return '3D 攻防演示';
    case 'debate':
      return '课堂辩论';
    case 'grade-sheet':
    case 'grade_sheet':
      return '批改成绩单';
    default:
      return '共创产物';
  }
}

export function normalizeReasoningTrace(raw: AnyRecord | null | undefined, metadata: AnyRecord = {}): ReasoningTrace | null {
  if (!raw && !metadata.reasoningTrace && !Array.isArray(metadata.toolCalls)) return null;
  const source = raw || metadata.reasoningTrace || {};
  const rawSteps: AnyRecord[] = Array.isArray(source.steps)
    ? source.steps
    : Array.isArray(metadata.toolCalls)
      ? metadata.toolCalls
      : [];
  const steps: ReasoningStep[] = rawSteps.map((s: AnyRecord, idx: number) => ({
    id: String(s.id || s.callId || `step-${idx}`),
    kind: s.kind || (s.tool?.includes('standard') ? 'standards_resolve' : s.tool?.includes('material') ? 'material_retrieve' : 'tool_call'),
    title: String(s.title || s.message || s.tool || '执行教学工具'),
    detail: s.detail || s.outputSummary || undefined,
    status:
      s.status === 'SUCCEEDED' || s.status === 'completed'
        ? 'completed'
        : s.status === 'FAILED' || s.status === 'failed'
          ? 'failed'
          : s.status === 'ABORTED' || s.status === 'aborted' || s.status === 'CANCELED'
            ? 'aborted'
            : 'running',
    startedAtMs: Number(s.startedAtMs || Date.now()),
    endedAtMs: s.endedAtMs ? Number(s.endedAtMs) : undefined,
    durationMs: s.durationMs ? Number(s.durationMs) : undefined,
    exitCode: typeof s.exitCode === 'number' ? s.exitCode : null,
    jobId: s.jobId,
    sourceMaterial: s.sourceMaterial,
    standardsDigest: s.standardsDigest || s.standardsProvenance?.digest,
    meta: s.meta || s.inputSummary,
  }));

  const hasBuildActions =
    Boolean(source.hasBuildActions) ||
    steps.some((st) => ['tool_call', 'artifact_build', 'sandbox_verify'].includes(st.kind));

  const startedAtMs = Number(source.startedAtMs || Date.now());
  const completedAtMs = source.completedAtMs ? Number(source.completedAtMs) : undefined;
  const durationSec =
    typeof source.durationSec === 'number'
      ? source.durationSec
      : typeof source.durationMs === 'number'
        ? Math.max(1, Math.round(source.durationMs / 1000))
        : completedAtMs
          ? Math.max(1, Math.round((completedAtMs - startedAtMs) / 1000))
          : undefined;

  if (!steps.length && !source.rawThinkingText && !source.streamingSummary) return null;

  return {
    traceId: source.traceId,
    startedAtMs,
    completedAtMs,
    durationSec,
    streamingSummary: String(source.streamingSummary || source.label || ''),
    rawThinkingText: String(source.rawThinkingText || source.thinking || ''),
    steps,
    collapsed: source.collapsed,
    hasBuildActions,
    failedStepIndex: steps.findIndex((st) => st.status === 'failed'),
    retryJobId: source.retryJobId || metadata.jobId,
  };
}

export function normalizeVisiblePath(rawState: AnyRecord): VisiblePathItem[] {
  if (Array.isArray(rawState?.visiblePath)) {
    return rawState.visiblePath.map((entry: AnyRecord) => normalizePathItem(entry));
  }
  const tree = rawState?.conversationTree || rawState?.tree;
  if (tree?.nodesById || tree?.messagesById) {
    const map = tree.nodesById || tree.messagesById;
    const roots: number[] = tree.rootIds || tree.rootChildrenIds || [];
    if (!roots.length) return [];
    const result: VisiblePathItem[] = [];
    let siblings = roots;
    let idx = Math.min(Math.max(0, tree.activeRootIndex ?? siblings.length - 1), siblings.length - 1);
    const seen = new Set<number>();
    while (siblings.length > 0) {
      const idNum = siblings[idx];
      if (idNum === undefined || seen.has(idNum)) break;
      seen.add(idNum);
      const rawNode = map[idNum];
      if (!rawNode) break;
      result.push(
        normalizePathItem({
          node: rawNode,
          siblingIndex: idx + 1,
          siblingCount: siblings.length,
        }),
      );
      siblings = rawNode.childrenIds || [];
      idx = Math.min(Math.max(0, rawNode.activeChildIndex ?? siblings.length - 1), Math.max(0, siblings.length - 1));
    }
    return result;
  }
  const flatMessages: AnyRecord[] = rawState?.activeThread?.messages || rawState?.thread?.messages || [];
  return flatMessages
    .filter((m) => !m?.metadata?.hidden)
    .map((m) =>
      normalizePathItem({
        node: m,
        siblingIndex: 1,
        siblingCount: 1,
      }),
    );
}

function normalizePathItem(entry: AnyRecord): VisiblePathItem {
  const n = entry.node || entry;
  const metadata = n.metadata || {};
  const rawStatus = String(n.status || metadata.status || (metadata.pending ? 'streaming' : 'completed')).toLowerCase();
  const status: TurnStatus =
    rawStatus === 'streaming' || rawStatus === 'running'
      ? 'streaming'
      : rawStatus === 'aborted' || rawStatus === 'canceled' || rawStatus === 'cancelled'
        ? 'aborted'
        : rawStatus === 'failed'
          ? 'failed'
          : 'completed';

  const bindings: ArtifactRevisionBinding[] = Array.isArray(n.artifactBindings)
    ? n.artifactBindings
    : extractBindingsFromCards(n);

  const files: ConversationFile[] = [];
  if (Array.isArray(metadata.files)) {
    for (const f of metadata.files) {
      const parsed = asConversationFile(f);
      if (parsed) files.push(parsed);
    }
  }

  const node: MessageNodeView = {
    id: Number(n.id),
    parentId: n.parentId ?? n.parentMessageId ?? null,
    childrenIds: Array.isArray(n.childrenIds) ? n.childrenIds : [],
    activeChildIndex: Number(n.activeChildIndex ?? 0),
    branchIndex: Number(n.branchIndex ?? 0),
    role: n.role === 'user' ? 'user' : n.role === 'system' ? 'system' : 'assistant',
    content: String(n.content ?? ''),
    status,
    reasoningTrace: normalizeReasoningTrace(n.reasoningTrace, metadata),
    liveProgress: n.liveProgress ?? null,
    contextPills: Array.isArray(n.contextPills)
      ? n.contextPills
      : Array.isArray(metadata.contextPills)
        ? metadata.contextPills
        : [],
    uploads: Array.isArray(n.uploads) ? n.uploads : undefined,
    artifactBindings: bindings,
    deliverableFiles: files,
    blueprint: normalizeBlueprint(n.planArtifact || n.blueprint, n),
    feedback: n.feedback ?? metadata.replyFeedback ?? null,
    metadata,
    cards: Array.isArray(n.cards) ? n.cards : [],
    createdAt: n.createdAt || n.created,
  };

  return {
    node,
    siblingIndex: Number(entry.siblingIndex ?? 1),
    siblingCount: Number(entry.siblingCount ?? 1),
  };
}

function extractBindingsFromCards(n: AnyRecord): ArtifactRevisionBinding[] {
  const cards: AnyRecord[] = Array.isArray(n.cards) ? n.cards : [];
  const list: ArtifactRevisionBinding[] = [];
  for (const card of cards) {
    if (card.type === 'artifact' || card.objectType === 'artifact') {
      list.push({
        artifactId: String(card.objectId || card.artifactId),
        revisionId: card.revisionId,
        revisionNumber: Number(card.revisionNumber || card.state?.revision || 1),
        title: String(card.title || card.state?.title || '共创产物'),
        artifactType: String(card.state?.artifactType || card.artifactType || 'slide-deck'),
        status: card.state?.status,
        previewUrl: card.previewUrl || card.state?.previewUrl,
        downloadUrl: card.downloadUrl || card.state?.downloadUrl,
        autoOpenCanvas:
          typeof card.autoOpenCanvas === 'boolean'
            ? card.autoOpenCanvas
            : typeof card.state?.autoOpenCanvas === 'boolean'
              ? card.state.autoOpenCanvas
              : undefined,
        autoValidation: card.autoValidation ?? card.state?.autoValidation ?? null,
        summary: card.summary || card.state?.summary,
      });
    }
  }
  return list;
}

export function normalizeProjects(rawState: AnyRecord): CourseProjectItem[] {
  const rawProjects: AnyRecord[] = Array.isArray(rawState?.projects) ? rawState.projects : [];
  const teacherDojos: AnyRecord[] = Array.isArray(rawState?.context?.teacherDojos)
    ? rawState.context.teacherDojos
    : Array.isArray(rawState?.teacherDojos)
      ? rawState.teacherDojos
      : [];

  if (rawProjects.length > 0) {
    return rawProjects.map((p) => mapProjectItem(p));
  }
  return teacherDojos.map((d) => mapProjectItem(d));
}

function mapProjectItem(item: AnyRecord): CourseProjectItem {
  const dojoId = Number(item.dojoId ?? item.id ?? 0);
  return {
    id: String(item.projectId || item.id || `proj_${dojoId}`),
    dojoId,
    referenceId: String(item.referenceId || item.reference_id || item.slug || dojoId),
    name: String(item.name || item.title || `课程 ${dojoId}`),
    description: item.description ? String(item.description) : undefined,
    iconColor: String(item.iconColor || item.accentColor || '#10a37f'),
    customInstructions: String(item.customInstructions || item.custom_instructions || ''),
    pinnedMaterialIds: Array.isArray(item.pinnedMaterialIds) ? item.pinnedMaterialIds : [],
    hasLiveRun: Boolean(item.hasLiveRun || item.liveCount > 0 || item.activeRunCount > 0),
    readonlyCourse: Boolean(item.readonlyCourse || item.readonly_course || item.readOnly),
    inviteCode: item.inviteCode || item.joinCode,
    modules: Array.isArray(item.modules)
      ? item.modules.map((m: AnyRecord, idx: number) => ({
          moduleIndex: Number(m.moduleIndex ?? m.module_index ?? m.index ?? idx),
          id: String(m.id || `mod-${idx}`),
          name: String(m.name || m.title || `第 ${idx + 1} 章`),
          description: m.description,
        }))
      : [],
    lockedStandards: Array.isArray(item.lockedStandards) ? item.lockedStandards : [],
    standardsDigest: item.standardsDigest || item.provenance?.digest,
    materialCount: typeof item.materialCount === 'number' ? item.materialCount : undefined,
    threadCount: typeof item.threadCount === 'number' ? item.threadCount : undefined,
  };
}

export function useNormalizedShellState() {
  const rawState = useWorkbenchStore((s: AnyRecord) => s) as AnyRecord;
  const actions = useWorkbenchActions() as AnyRecord;

  const projects = useMemo(() => normalizeProjects(rawState), [rawState?.projects, rawState?.context?.teacherDojos, rawState?.teacherDojos]);
  const visiblePath = useMemo(
    () => normalizeVisiblePath(rawState),
    [rawState?.visiblePath, rawState?.conversationTree, rawState?.tree, rawState?.activeThread, rawState?.thread],
  );

  const activeThread: AnyRecord | null = rawState?.activeThread ?? rawState?.thread ?? null;
  const activeThreadId: string | null = rawState?.activeThreadId ?? activeThread?.id ?? null;
  const activeProjectId: string | null = rawState?.activeProjectId ?? null;
  const activeProjectDojoId: number | null =
    rawState?.activeProjectDojoId ??
    (activeProjectId ? projects.find((p) => p.id === activeProjectId || p.referenceId === activeProjectId)?.dojoId ?? null : null);

  const activeProject = useMemo(
    () =>
      projects.find(
        (p) =>
          (activeProjectId && (p.id === activeProjectId || p.referenceId === activeProjectId)) ||
          (activeProjectDojoId !== null && p.dojoId === activeProjectDojoId),
      ) || null,
    [projects, activeProjectId, activeProjectDojoId],
  );

  const viewMode: 'chat' | 'project-landing' =
    rawState?.mainView === 'project-landing' ||
    rawState?.activeView === 'project' ||
    (Boolean(activeProject) && !activeThreadId && visiblePath.length === 0 && rawState?.isProjectLanding !== false)
      ? 'project-landing'
      : 'chat';

  const sidebarOpen: boolean = rawState?.sidebarOpen !== false;
  const isStreaming: boolean = Boolean(
    rawState?.isStreaming ||
      rawState?.streamState?.status === 'streaming' ||
      visiblePath.some((item) => item.node.status === 'streaming'),
  );

  const canvasState: AnyRecord = rawState?.canvas || rawState?.canvasState || {};
  const canvasOpen: boolean = Boolean(canvasState.isOpen ?? rawState?.canvasOpen ?? rawState?.panelOpen);
  const activeArtifactId: string | null =
    canvasState.activeArtifactId ?? rawState?.activeArtifactId ?? rawState?.selectedArtifact ?? null;

  const artifactsById: Record<string, AnyRecord> =
    rawState?.artifactDetails || rawState?.artifactsById || canvasState?.artifactsById || {};
  const artifactsList: AnyRecord[] = Array.isArray(rawState?.artifacts) ? rawState.artifacts : Object.values(artifactsById);
  const activeArtifact: AnyRecord | null =
    (activeArtifactId ? artifactsById[activeArtifactId] || artifactsList.find((a) => a.id === activeArtifactId) : null) ||
    canvasState.artifact ||
    null;

  const composerState: AnyRecord = rawState?.composer || rawState?.draft || {};
  const promptText: string = String(composerState.text ?? rawState?.promptText ?? '');
  const contextPills: ContextPill[] = Array.isArray(composerState.contextPills)
    ? composerState.contextPills
    : Array.isArray(rawState?.contextPills)
      ? rawState.contextPills
      : [];
  const activeSkill: ActiveSkillCapsule | null = composerState.activeSkill ?? rawState?.activeSkill ?? null;
  const uploads: UploadCardItem[] = Array.isArray(composerState.uploads)
    ? composerState.uploads
    : Array.isArray(rawState?.uploads)
      ? rawState.uploads
      : [];
  const pendingTurns: PendingTurnItem[] = Array.isArray(composerState.pendingTurns)
    ? composerState.pendingTurns
    : Array.isArray(activeThread?.pendingTurns)
      ? activeThread.pendingTurns
      : [];

  const scrollState: AnyRecord = rawState?.scroll || rawState?.scrollState || {};
  const showScrollBottomPill: boolean = Boolean(
    scrollState.showJumpBottomPill ?? scrollState.showScrollBottomPill ?? rawState?.showScrollBottomPill,
  );
  const tailSpacerPx: number = Number(scrollState.tailSpacerPx ?? rawState?.tailSpacerPx ?? 0);
  const scrollTop: number = Number(scrollState.scrollTop ?? rawState?.scrollTop ?? 0);

  const activeModal: ActiveModalKind = (rawState?.activeModal ?? rawState?.modal ?? null) as ActiveModalKind;
  const archiveToast: ArchiveUndoToast | null = rawState?.archiveUndoToast ?? rawState?.archiveToast ?? null;
  const verifyReport: SandboxVerifyReportView | null = canvasState.verifyReport ?? rawState?.verifyReport ?? null;

  return {
    rawState,
    actions,
    threads: (Array.isArray(rawState?.threads) ? rawState.threads : []) as AnyRecord[],
    projects,
    activeProject,
    activeThread,
    activeThreadId,
    visiblePath,
    viewMode,
    sidebarOpen,
    isStreaming,
    canvasOpen,
    canvasState,
    activeArtifactId,
    activeArtifact,
    artifactsById,
    artifactsList,
    activeIntent: (rawState?.activeIntent ?? null) as string | null,
    materials: (Array.isArray(rawState?.materials) ? rawState.materials : []) as AnyRecord[],
    skills: (Array.isArray(rawState?.skills) ? rawState.skills : []) as AnyRecord[],
    promptText,
    contextPills,
    activeSkill,
    uploads,
    pendingTurns,
    showScrollBottomPill,
    tailSpacerPx,
    scrollTop,
    activeModal,
    archiveToast,
    verifyReport,
    connectionHealth: (rawState?.connectionHealth || 'connected') as 'connected' | 'reconnecting' | 'offline',
  };
}
