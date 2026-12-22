import { asConversationFile, type ConversationFile } from '../conversation-files.ts';
import type {
  AnyRecord,
  ArtifactRevisionBinding,
  BlueprintOutlineItem,
  CoCreationBlueprint,
  ContextPill,
  ConversationTreeState,
  MessageNodeView,
  ReasoningStep,
  ReasoningTrace,
  ServerMessageRow,
  TurnStatus,
  UploadCardItem,
  VisiblePathItem,
} from '../types.ts';

export function createEmptyConversationTree(threadId: string | null = null): ConversationTreeState {
  const nodesById: Record<number, MessageNodeView> = {};
  const rootIds: number[] = [];
  return {
    threadId,
    nodesById,
    messagesById: nodesById,
    rootIds,
    rootChildrenIds: rootIds,
    activeRootIndex: 0,
    activeLeafId: null,
  };
}

function normalizeTurnStatus(rawStatus?: string, metadata?: AnyRecord): TurnStatus {
  const value = String(rawStatus || metadata?.status || 'COMPLETED').toUpperCase();
  if (value === 'STREAMING' || value === 'RUNNING' || value === 'QUEUED') return 'streaming';
  if (value === 'ABORTED' || value === 'CANCELED' || value === 'CANCEL_REQUESTED') return 'aborted';
  if (value === 'FAILED' || value === 'ERROR') return 'failed';
  return 'completed';
}

function hydrateReasoningTrace(
  rawTrace?: AnyRecord | null,
  rawTools?: AnyRecord[],
  metadata?: AnyRecord,
): ReasoningTrace | null {
  const source = rawTrace && Object.keys(rawTrace).length > 0 ? rawTrace : metadata?.reasoningTrace;
  const toolCalls = Array.isArray(rawTools) && rawTools.length > 0
    ? rawTools
    : Array.isArray(metadata?.toolCalls)
      ? metadata.toolCalls
      : [];

  if (!source && toolCalls.length === 0) return null;

  const startedAtMs = Number(source?.startedAtMs || Date.now());
  const completedAtMs = source?.completedAtMs ? Number(source.completedAtMs) : undefined;
  const durationSec =
    typeof source?.durationSec === 'number'
      ? source.durationSec
      : typeof source?.durationMs === 'number'
        ? Math.max(1, Math.round(source.durationMs / 1000))
        : completedAtMs && completedAtMs >= startedAtMs
          ? Math.max(1, Math.round((completedAtMs - startedAtMs) / 1000))
          : undefined;

  const rawSteps: AnyRecord[] = Array.isArray(source?.steps) ? source.steps : [];
  const steps: ReasoningStep[] = rawSteps.map((step, index) => ({
    id: String(step.id || `step_${index}`),
    kind: step.kind || 'thinking',
    title: String(step.title || step.label || '执行步骤'),
    detail: step.detail ? String(step.detail) : undefined,
    status: step.status || 'completed',
    startedAtMs: Number(step.startedAtMs || startedAtMs),
    endedAtMs: step.endedAtMs ? Number(step.endedAtMs) : undefined,
    durationMs: step.durationMs ? Number(step.durationMs) : undefined,
    exitCode: typeof step.exitCode === 'number' ? step.exitCode : null,
    jobId: step.jobId ? String(step.jobId) : undefined,
    sourceMaterial: step.sourceMaterial,
    standardsDigest: step.standardsDigest,
    meta: step.meta,
  }));

  if (steps.length === 0 && toolCalls.length > 0) {
    for (let i = 0; i < toolCalls.length; i++) {
      const tc = toolCalls[i];
      steps.push({
        id: String(tc.callId || tc.id || `tc_${i}`),
        kind: String(tc.tool || '').includes('standards')
          ? 'standards_resolve'
          : String(tc.tool || '').includes('sandbox')
            ? 'sandbox_verify'
            : 'tool_call',
        title: String(tc.title || tc.tool || '调用教学工具'),
        detail: tc.outputSummary ? String(tc.outputSummary) : tc.message ? String(tc.message) : undefined,
        status:
          tc.status === 'FAILED'
            ? 'failed'
            : tc.status === 'RUNNING'
              ? 'running'
              : tc.status === 'ABORTED' || tc.status === 'CANCELED'
                ? 'aborted'
                : 'completed',
        startedAtMs,
        durationMs: typeof tc.durationMs === 'number' ? tc.durationMs : undefined,
        jobId: tc.jobId ? String(tc.jobId) : undefined,
        standardsDigest: tc.standardsProvenance?.digest,
        meta: tc,
      });
    }
  }

  const hasBuildActions =
    Boolean(source?.hasBuildActions) ||
    steps.some((s) => s.kind !== 'thinking');

  return {
    traceId: source?.traceId ? String(source.traceId) : undefined,
    startedAtMs,
    completedAtMs,
    durationSec,
    streamingSummary: String(source?.streamingSummary || source?.collapsedLabel || ''),
    rawThinkingText: String(source?.rawThinkingText || source?.text || ''),
    steps,
    collapsed: source?.collapsed !== false,
    hasBuildActions,
    failedStepIndex: typeof source?.failedStepIndex === 'number' ? source.failedStepIndex : undefined,
    retryJobId: source?.retryJobId ? String(source.retryJobId) : undefined,
  };
}

function hydrateContextPills(row: ServerMessageRow): ContextPill[] {
  const raw = row.contextPills ?? row.context_pills_json ?? row.metadata?.contextPills;
  if (Array.isArray(raw) && raw.length > 0) {
    return raw.map((pill) => ({
      kind: pill.kind || (pill.type === 'library-item' ? 'library-item' : 'material'),
      id: String(pill.id),
      label: String(pill.label || pill.name || pill.title || pill.id),
      sublabel: pill.sublabel,
      dojoId: typeof pill.dojoId === 'number' ? pill.dojoId : undefined,
      dojoRef: pill.dojoRef,
      moduleIndex: typeof pill.moduleIndex === 'number' ? pill.moduleIndex : undefined,
      version: typeof pill.version === 'number' ? pill.version : undefined,
      revision: typeof pill.revision === 'number' ? pill.revision : undefined,
      locked: Boolean(pill.locked),
      status: pill.status,
      raw: pill.raw,
    }));
  }
  const sourceRefs = row.metadata?.sourceRefs;
  if (Array.isArray(sourceRefs) && sourceRefs.length > 0) {
    return sourceRefs.map((ref: AnyRecord) => ({
      kind: ref.type === 'library-item' ? 'library-item' : 'material',
      id: String(ref.id),
      label: String(ref.name || ref.title || ref.id),
      version: typeof ref.version === 'number' ? ref.version : undefined,
    }));
  }
  return [];
}

function extractArtifactBindings(row: ServerMessageRow): ArtifactRevisionBinding[] {
  const bindings: ArtifactRevisionBinding[] = [];
  const seen = new Set<string>();
  const pushBinding = (candidate: AnyRecord | null | undefined) => {
    if (!candidate || typeof candidate !== 'object') return;
    const artifactId = String(candidate.artifactId || candidate.id || '');
    if (!artifactId) return;
    const revisionNumber = Number(candidate.revisionNumber ?? candidate.revision ?? candidate.currentRevision ?? 1);
    const dedupeKey = `${artifactId}@${revisionNumber}`;
    if (seen.has(dedupeKey)) return;
    seen.add(dedupeKey);
    bindings.push({
      artifactId,
      revisionId: candidate.revisionId ? String(candidate.revisionId) : undefined,
      revisionNumber: Number.isFinite(revisionNumber) && revisionNumber > 0 ? revisionNumber : 1,
      title: String(candidate.title || '共创产物'),
      artifactType: String(candidate.artifactType || candidate.type || 'slide-deck'),
      status: candidate.status ? String(candidate.status) : undefined,
      previewUrl: typeof candidate.previewUrl === 'string' ? candidate.previewUrl : undefined,
      downloadUrl: typeof candidate.downloadUrl === 'string' ? candidate.downloadUrl : undefined,
      autoOpenCanvas: typeof candidate.autoOpenCanvas === 'boolean' ? candidate.autoOpenCanvas : undefined,
      autoValidation: candidate.autoValidation ?? null,
      summary: typeof candidate.summary === 'string' ? candidate.summary : undefined,
    });
  };

  if (Array.isArray(row.metadata?.artifactBindings)) {
    for (const item of row.metadata.artifactBindings) pushBinding(item);
  }
  if (row.metadata?.artifact) {
    pushBinding(row.metadata.artifact);
  }
  if (Array.isArray(row.cards)) {
    for (const card of row.cards) {
      const cardState = card?.state && typeof card.state === 'object' ? card.state : null;
      const isArtifactCard =
        Boolean(card?.artifactId) ||
        card?.kind === 'artifact' ||
        card?.type === 'artifact' ||
        card?.cardType === 'artifact' ||
        card?.objectType === 'artifact';
      if (isArtifactCard) {
        pushBinding({
          artifactId: card.artifactId || card.objectId || card.id,
          revisionId: card.revisionId,
          revisionNumber: card.revisionNumber ?? card.revision ?? cardState?.revisionNumber ?? cardState?.revision ?? 1,
          title: card.title || cardState?.title,
          artifactType: card.artifactType || cardState?.artifactType || card.subType || 'slide-deck',
          status: card.status || cardState?.status,
          previewUrl: card.previewUrl || cardState?.previewUrl,
          downloadUrl: card.downloadUrl || cardState?.downloadUrl,
          autoOpenCanvas:
            typeof card.autoOpenCanvas === 'boolean'
              ? card.autoOpenCanvas
              : typeof cardState?.autoOpenCanvas === 'boolean'
                ? cardState.autoOpenCanvas
                : undefined,
          autoValidation: card.autoValidation ?? cardState?.autoValidation ?? null,
          summary: card.summary || cardState?.summary,
        });
      }
    }
  }
  const revId = row.artifactRevisionId ?? row.artifact_revision_id;
  if (revId && bindings.length === 0 && row.metadata?.artifactId) {
    pushBinding({
      artifactId: row.metadata.artifactId,
      revisionId: revId,
      revisionNumber: row.metadata.revisionNumber ?? row.metadata.artifactRevision ?? 1,
      title: row.metadata.artifactTitle || row.metadata.title || '共创产物',
      artifactType: row.metadata.artifactType || 'slide-deck',
    });
  }
  return bindings;
}

function extractDeliverableFiles(metadata?: AnyRecord): ConversationFile[] {
  if (!Array.isArray(metadata?.files)) return [];
  const files: ConversationFile[] = [];
  for (const item of metadata.files) {
    const parsed = asConversationFile(item);
    if (parsed) files.push(parsed);
  }
  return files;
}

function extractBlueprint(metadata?: AnyRecord): CoCreationBlueprint | null {
  const raw = metadata?.coCreationPlan || metadata?.blueprint || metadata?.plan;
  if (!raw) return null;
  if (Array.isArray(raw)) {
    const items: BlueprintOutlineItem[] = raw.map((step: AnyRecord, idx: number) => ({
      index: idx + 1,
      id: String(step.id || `plan_${idx + 1}`),
      kind: String(step.artifactType || step.kind || 'slide-deck'),
      kindLabel: String(step.kindLabel || step.typeLabel || '教学模块'),
      title: String(step.title || step.summary || `步骤 ${idx + 1}`),
      metaLabel: String(step.metaLabel || step.detail || ''),
      difficulty: step.difficulty,
      enabled: step.enabled !== false,
      status: step.status || 'pending',
      artifactId: step.artifactId,
      jobId: step.jobId,
    }));
    return {
      title: String(metadata?.planTitle || '教学共创执行蓝图'),
      status: 'planning',
      items,
    };
  }
  if (typeof raw === 'object') {
    const rawItems: AnyRecord[] = Array.isArray(raw.items)
      ? raw.items
      : Array.isArray(raw.steps)
        ? raw.steps
        : Array.isArray(raw.outline)
          ? raw.outline
          : [];
    return {
      id: raw.id ? String(raw.id) : undefined,
      batchId: raw.batchId ? String(raw.batchId) : undefined,
      title: String(raw.title || '教学共创执行蓝图'),
      summary: raw.summary ? String(raw.summary) : undefined,
      status: raw.status || 'planning',
      dojoId: raw.dojoId ?? null,
      moduleIndex: raw.moduleIndex ?? null,
      items: rawItems.map((step, idx) => ({
        index: idx + 1,
        id: String(step.id || `plan_${idx + 1}`),
        kind: String(step.kind || step.artifactType || 'slide-deck'),
        kindLabel: String(step.kindLabel || '教学单元'),
        title: String(step.title || `单元 ${idx + 1}`),
        metaLabel: String(step.metaLabel || step.description || ''),
        difficulty: step.difficulty,
        enabled: step.enabled !== false,
        status: step.status || 'pending',
        artifactId: step.artifactId,
        jobId: step.jobId,
        error: step.error,
      })),
    };
  }
  return null;
}

export function buildConversationTree(
  threadId: string | null,
  rows: ServerMessageRow[],
  persistedActiveLeafId?: number | null,
): ConversationTreeState {
  if (!rows.length) {
    return createEmptyConversationTree(threadId);
  }

  const nodesById: Record<number, MessageNodeView> = {};
  const normalizedRows = rows.map((row) => ({
    ...row,
    resolvedParentId: row.parentMessageId ?? row.parent_message_id ?? null,
    resolvedBranchIndex: row.branchIndex ?? row.branch_index ?? 0,
  }));

  const isLegacyFlat =
    normalizedRows.length > 1 && normalizedRows.every((r) => r.resolvedParentId === null);

  const ordered = isLegacyFlat
    ? [...normalizedRows].sort((a, b) => a.id - b.id)
    : [...normalizedRows].sort(
        (a, b) => a.resolvedBranchIndex - b.resolvedBranchIndex || a.id - b.id,
      );

  for (let i = 0; i < ordered.length; i++) {
    const row = ordered[i];
    const parentId = isLegacyFlat ? (i === 0 ? null : ordered[i - 1].id) : row.resolvedParentId;
    const metadata = row.metadata && typeof row.metadata === 'object' ? row.metadata : {};
    const role =
      row.role === 'user' || row.role === 'assistant' || row.role === 'system'
        ? row.role
        : 'assistant';

    nodesById[row.id] = {
      id: row.id,
      parentId,
      childrenIds: [],
      activeChildIndex: 0,
      branchIndex: row.resolvedBranchIndex,
      role,
      content: String(row.content ?? ''),
      status: normalizeTurnStatus(row.status, metadata),
      reasoningTrace: hydrateReasoningTrace(
        row.reasoningTrace ?? row.reasoning_trace_json,
        row.toolCalls ?? row.tool_calls_json,
        metadata,
      ),
      contextPills: hydrateContextPills(row),
      artifactBindings: extractArtifactBindings(row),
      deliverableFiles: extractDeliverableFiles(metadata),
      blueprint: extractBlueprint(metadata),
      feedback:
        metadata.replyFeedback === 'positive' || metadata.replyFeedback === 'negative'
          ? metadata.replyFeedback
          : null,
      metadata,
      cards: Array.isArray(row.cards) ? row.cards : undefined,
      createdAt: row.created,
    };
  }

  const rootIds: number[] = [];
  for (const row of ordered) {
    const node = nodesById[row.id];
    if (node.parentId !== null && node.parentId !== node.id && nodesById[node.parentId]) {
      nodesById[node.parentId].childrenIds.push(node.id);
    } else {
      node.parentId = null;
      rootIds.push(node.id);
    }
  }

  let activeRootIndex = Math.max(0, rootIds.length - 1);
  for (const node of Object.values(nodesById)) {
    node.activeChildIndex = Math.max(0, node.childrenIds.length - 1);
  }

  if (persistedActiveLeafId != null && nodesById[persistedActiveLeafId]) {
    const visited = new Set<number>();
    let cursor: MessageNodeView | undefined = nodesById[persistedActiveLeafId];
    while (cursor && !visited.has(cursor.id)) {
      visited.add(cursor.id);
      if (cursor.parentId === null) {
        const rIdx = rootIds.indexOf(cursor.id);
        if (rIdx >= 0) activeRootIndex = rIdx;
        break;
      }
      const parent: MessageNodeView | undefined = nodesById[cursor.parentId];
      if (!parent) break;
      const cIdx = parent.childrenIds.indexOf(cursor.id);
      if (cIdx >= 0) parent.activeChildIndex = cIdx;
      cursor = parent;
    }
  }

  const state: ConversationTreeState = {
    threadId,
    nodesById,
    messagesById: nodesById,
    rootIds,
    rootChildrenIds: rootIds,
    activeRootIndex,
    activeLeafId: null,
  };
  const path = resolveActivePath(state);
  state.activeLeafId = path.at(-1)?.node.id ?? null;
  return state;
}

export function resolveActivePath(tree: ConversationTreeState): VisiblePathItem[] {
  const path: VisiblePathItem[] = [];
  const roots = tree.rootIds;
  if (!roots.length) return path;

  let siblings = roots;
  let activeIdx = Math.min(Math.max(0, tree.activeRootIndex), siblings.length - 1);
  const visited = new Set<number>();

  while (siblings.length > 0) {
    const currentId = siblings[activeIdx];
    if (currentId === undefined || visited.has(currentId)) break;
    visited.add(currentId);

    const node = tree.nodesById[currentId];
    if (!node) break;

    path.push({
      node,
      siblingIndex: activeIdx + 1,
      siblingCount: siblings.length,
    });

    siblings = node.childrenIds;
    activeIdx = Math.min(Math.max(0, node.activeChildIndex), Math.max(0, siblings.length - 1));
  }

  return path;
}

export function findLatestArtifactBindingOnPath(
  path: VisiblePathItem[],
  preferredArtifactId?: string | null,
): ArtifactRevisionBinding | null {
  for (let i = path.length - 1; i >= 0; i--) {
    const bindings = path[i].node.artifactBindings;
    if (!bindings || bindings.length === 0) continue;
    if (preferredArtifactId) {
      const exact = bindings.find((b) => b.artifactId === preferredArtifactId);
      if (exact) return exact;
    }
    return bindings[bindings.length - 1];
  }
  return null;
}

function finalizeSwitchedTree(
  tree: ConversationTreeState,
  nextNodes: Record<number, MessageNodeView>,
  nextRootIndex: number,
  preferredArtifactId?: string | null,
  onSyncArtifact?: (binding: ArtifactRevisionBinding) => void,
): { nextTree: ConversationTreeState; syncedRevision: ArtifactRevisionBinding | null } {
  const nextTree: ConversationTreeState = {
    threadId: tree.threadId,
    nodesById: nextNodes,
    messagesById: nextNodes,
    rootIds: tree.rootIds,
    rootChildrenIds: tree.rootIds,
    activeRootIndex: nextRootIndex,
    activeLeafId: null,
  };
  const nextPath = resolveActivePath(nextTree);
  nextTree.activeLeafId = nextPath.at(-1)?.node.id ?? null;
  const syncedRevision = findLatestArtifactBindingOnPath(nextPath, preferredArtifactId);
  if (syncedRevision && onSyncArtifact) {
    onSyncArtifact(syncedRevision);
  }
  return { nextTree, syncedRevision };
}

export function switchBranchByParent(
  tree: ConversationTreeState,
  parentId: number | null,
  nextIndex: number,
  options?: {
    preferredArtifactId?: string | null;
    onSyncArtifact?: (binding: ArtifactRevisionBinding) => void;
  },
): { nextTree: ConversationTreeState; syncedRevision: ArtifactRevisionBinding | null } {
  if (parentId === null) {
    if (!tree.rootIds.length) return { nextTree: tree, syncedRevision: null };
    const clamped = Math.min(tree.rootIds.length - 1, Math.max(0, nextIndex));
    return finalizeSwitchedTree(
      tree,
      { ...tree.nodesById },
      clamped,
      options?.preferredArtifactId,
      options?.onSyncArtifact,
    );
  }

  const parent = tree.nodesById[parentId];
  if (!parent || !parent.childrenIds.length) {
    return { nextTree: tree, syncedRevision: null };
  }
  const clamped = Math.min(parent.childrenIds.length - 1, Math.max(0, nextIndex));
  const nextNodes = {
    ...tree.nodesById,
    [parent.id]: {
      ...parent,
      activeChildIndex: clamped,
    },
  };
  return finalizeSwitchedTree(
    tree,
    nextNodes,
    tree.activeRootIndex,
    options?.preferredArtifactId,
    options?.onSyncArtifact,
  );
}

export function switchMessageBranch(
  tree: ConversationTreeState,
  targetMessageId: number,
  delta: -1 | 1,
  options?: {
    preferredArtifactId?: string | null;
    onSyncArtifact?: (binding: ArtifactRevisionBinding) => void;
  },
): { nextTree: ConversationTreeState; syncedRevision: ArtifactRevisionBinding | null } {
  const target = tree.nodesById[targetMessageId];
  if (!target) return { nextTree: tree, syncedRevision: null };

  if (target.parentId === null) {
    const currentIdx = tree.rootIds.indexOf(targetMessageId);
    const baseIdx = currentIdx >= 0 ? currentIdx : tree.activeRootIndex;
    return switchBranchByParent(tree, null, baseIdx + delta, options);
  }

  const parent = tree.nodesById[target.parentId];
  if (!parent) return { nextTree: tree, syncedRevision: null };
  const currentIdx = parent.childrenIds.indexOf(targetMessageId);
  const baseIdx = currentIdx >= 0 ? currentIdx : parent.activeChildIndex;
  return switchBranchByParent(tree, parent.id, baseIdx + delta, options);
}

export function focusMessageInTree(
  tree: ConversationTreeState,
  targetMessageId: number,
): ConversationTreeState {
  if (!tree.nodesById[targetMessageId]) return tree;
  const nextNodes = { ...tree.nodesById };
  let nextRootIndex = tree.activeRootIndex;
  const visited = new Set<number>();
  let cursor: MessageNodeView | undefined = nextNodes[targetMessageId];

  while (cursor && !visited.has(cursor.id)) {
    visited.add(cursor.id);
    if (cursor.parentId === null) {
      const rIdx = tree.rootIds.indexOf(cursor.id);
      if (rIdx >= 0) nextRootIndex = rIdx;
      break;
    }
    const parent: MessageNodeView | undefined = nextNodes[cursor.parentId];
    if (!parent) break;
    const cIdx = parent.childrenIds.indexOf(cursor.id);
    if (cIdx >= 0 && parent.activeChildIndex !== cIdx) {
      nextNodes[parent.id] = { ...parent, activeChildIndex: cIdx };
    }
    cursor = parent;
  }

  const nextTree: ConversationTreeState = {
    threadId: tree.threadId,
    nodesById: nextNodes,
    messagesById: nextNodes,
    rootIds: tree.rootIds,
    rootChildrenIds: tree.rootIds,
    activeRootIndex: nextRootIndex,
    activeLeafId: null,
  };
  nextTree.activeLeafId = resolveActivePath(nextTree).at(-1)?.node.id ?? null;
  return nextTree;
}

export function insertOptimisticTurnPair(
  tree: ConversationTreeState,
  params: {
    parentMessageId: number | null;
    userId: number;
    assistantId: number;
    userContent: string;
    contextPills: ContextPill[];
    uploads?: UploadCardItem[];
    createdAt?: string;
  },
): ConversationTreeState {
  const nowIso = params.createdAt || new Date().toISOString();
  const nextNodes = { ...tree.nodesById };
  let nextRoots = [...tree.rootIds];
  let nextRootIndex = tree.activeRootIndex;

  let userBranchIndex = 0;
  if (params.parentMessageId !== null && nextNodes[params.parentMessageId]) {
    const parent = nextNodes[params.parentMessageId];
    const childrenIds = [...parent.childrenIds, params.userId];
    userBranchIndex = childrenIds.length - 1;
    nextNodes[parent.id] = {
      ...parent,
      childrenIds,
      activeChildIndex: userBranchIndex,
    };
  } else {
    nextRoots = [...nextRoots, params.userId];
    userBranchIndex = nextRoots.length - 1;
    nextRootIndex = userBranchIndex;
  }

  nextNodes[params.userId] = {
    id: params.userId,
    parentId: params.parentMessageId !== null && nextNodes[params.parentMessageId] ? params.parentMessageId : null,
    childrenIds: [params.assistantId],
    activeChildIndex: 0,
    branchIndex: userBranchIndex,
    role: 'user',
    content: params.userContent,
    status: 'completed',
    reasoningTrace: null,
    contextPills: params.contextPills,
    uploads: params.uploads,
    artifactBindings: [],
    metadata: {},
    createdAt: nowIso,
  };

  nextNodes[params.assistantId] = {
    id: params.assistantId,
    parentId: params.userId,
    childrenIds: [],
    activeChildIndex: 0,
    branchIndex: 0,
    role: 'assistant',
    content: '',
    status: 'streaming',
    reasoningTrace: {
      startedAtMs: Date.now(),
      streamingSummary: '正在思考…',
      rawThinkingText: '',
      steps: [],
      collapsed: true,
    },
    contextPills: [],
    artifactBindings: [],
    metadata: {},
    createdAt: nowIso,
  };

  return {
    threadId: tree.threadId,
    nodesById: nextNodes,
    messagesById: nextNodes,
    rootIds: nextRoots,
    rootChildrenIds: nextRoots,
    activeRootIndex: nextRootIndex,
    activeLeafId: params.assistantId,
  };
}

export function insertOptimisticAssistantBranch(
  tree: ConversationTreeState,
  params: {
    parentUserMessageId: number;
    assistantId: number;
    createdAt?: string;
  },
): ConversationTreeState {
  const parent = tree.nodesById[params.parentUserMessageId];
  if (!parent) return tree;
  const nowIso = params.createdAt || new Date().toISOString();
  const nextChildren = [...parent.childrenIds, params.assistantId];
  const branchIndex = nextChildren.length - 1;

  const nextNodes: Record<number, MessageNodeView> = {
    ...tree.nodesById,
    [parent.id]: {
      ...parent,
      childrenIds: nextChildren,
      activeChildIndex: branchIndex,
    },
    [params.assistantId]: {
      id: params.assistantId,
      parentId: parent.id,
      childrenIds: [],
      activeChildIndex: 0,
      branchIndex,
      role: 'assistant',
      content: '',
      status: 'streaming',
      reasoningTrace: {
        startedAtMs: Date.now(),
        streamingSummary: '正在重新生成…',
        rawThinkingText: '',
        steps: [],
        collapsed: true,
      },
      contextPills: [],
      artifactBindings: [],
      metadata: {},
      createdAt: nowIso,
    },
  };

  return {
    threadId: tree.threadId,
    nodesById: nextNodes,
    messagesById: nextNodes,
    rootIds: tree.rootIds,
    rootChildrenIds: tree.rootIds,
    activeRootIndex: tree.activeRootIndex,
    activeLeafId: params.assistantId,
  };
}

export function reconcileOptimisticNodeIds(
  tree: ConversationTreeState,
  mapping: {
    tempUserId?: number;
    realUserId?: number;
    tempAssistantId?: number;
    realAssistantId?: number;
  },
): ConversationTreeState {
  let current = tree;

  const swapId = (state: ConversationTreeState, fromId?: number, toId?: number): ConversationTreeState => {
    if (fromId === undefined || toId === undefined || fromId === toId || !state.nodesById[fromId]) {
      return state;
    }
    const targetNode = state.nodesById[fromId];
    const nextNodes: Record<number, MessageNodeView> = {};
    for (const [rawKey, node] of Object.entries(state.nodesById)) {
      const numKey = Number(rawKey);
      if (numKey === fromId) continue;
      nextNodes[numKey] = {
        ...node,
        parentId: node.parentId === fromId ? toId : node.parentId,
        childrenIds: node.childrenIds.map((cid) => (cid === fromId ? toId : cid)),
      };
    }
    nextNodes[toId] = {
      ...targetNode,
      id: toId,
      parentId: targetNode.parentId === fromId ? toId : targetNode.parentId,
      childrenIds: targetNode.childrenIds.map((cid) => (cid === fromId ? toId : cid)),
    };
    const nextRoots = state.rootIds.map((rid) => (rid === fromId ? toId : rid));
    return {
      threadId: state.threadId,
      nodesById: nextNodes,
      messagesById: nextNodes,
      rootIds: nextRoots,
      rootChildrenIds: nextRoots,
      activeRootIndex: state.activeRootIndex,
      activeLeafId: state.activeLeafId === fromId ? toId : state.activeLeafId,
    };
  };

  current = swapId(current, mapping.tempUserId, mapping.realUserId);
  current = swapId(current, mapping.tempAssistantId, mapping.realAssistantId);
  return current;
}

export function updateTreeMessageNode(
  tree: ConversationTreeState,
  messageId: number,
  updater: (node: MessageNodeView) => MessageNodeView,
): ConversationTreeState {
  const existing = tree.nodesById[messageId];
  if (!existing) return tree;
  const updated = updater(existing);
  if (updated === existing) return tree;
  const nextNodes = {
    ...tree.nodesById,
    [messageId]: updated,
  };
  return {
    ...tree,
    nodesById: nextNodes,
    messagesById: nextNodes,
  };
}
