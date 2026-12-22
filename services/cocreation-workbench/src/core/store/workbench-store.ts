import { useSyncExternalStore } from 'react';
import {
  PREVIEW_ENDPOINT,
  readStoredCoCreateOrigin,
  safeInternalPath,
  saveCoCreateOrigin,
} from '../../../../../packages/xuanjia-ui-kernel/index.ts';
import { api, ApiError, id, key, request, uploadWithProgress } from '../api.ts';
import { conversationFiles, type ConversationFile } from '../conversation-files.ts';
import type { MaterialPreviewTarget } from '../favorites.ts';
import { WorkspaceStorage } from '../storage.ts';
import {
  applyStreamingCanvasPatchDelta,
  applyVirtualFilesToArtifactPayload,
  computeMyersLineDiffHunks,
  createInitialCanvasState,
  createStreamingPatchSession,
  finalizePatchedDocument,
  resolveArtifactPreviewUrl,
  resolveCanvasPluginId,
  serializeArtifactToVirtualFiles,
  shouldDefaultOpenInPreview,
  stepChangedDiffHunkIndex,
  type CanvasEngineState,
} from './canvas-engine.ts';
import {
  BUILTIN_TEACHING_SKILLS,
  DraftVault,
  enqueuePendingTurnItem,
  filterSkillCapsules,
  ImeGuard,
  MAX_PENDING_TURNS,
  PASTE_ATTACHMENT_CHAR_THRESHOLD,
  resolveImplicitExecutionMode,
} from './composer-machine.ts';
import {
  buildConversationTree,
  createEmptyConversationTree,
  focusMessageInTree,
  insertOptimisticAssistantBranch,
  insertOptimisticTurnPair,
  reconcileOptimisticNodeIds,
  resolveActivePath,
  switchBranchByParent,
  switchMessageBranch,
  updateTreeMessageNode,
} from './conversation-tree.ts';
import { cleanDeepLinkHistory, resolveDeepLinkPlan } from './deeplink-hydrator.ts';
import { SmartScrollMachine, type ScrollMachineSnapshot } from './scroll-machine.ts';
import {
  DEFAULT_SHORTCUT_BINDINGS,
  normalizeShortcutsConfig,
  ShortcutAndSyncManager,
  type EscapeLayerPriority,
} from './shortcut-manager.ts';
import {
  UnifiedStreamController,
  type BatchedStreamFrame,
  type TurnStreamRequestBody,
} from './stream-controller.ts';
import type {
  ActiveModalKind,
  ActiveSkillCapsule,
  AnyRecord,
  ArchiveUndoToast,
  Artifact,
  ArtifactRevisionBinding,
  CanvasOpenTarget,
  CanvasSelectionAnchor,
  CanvasViewMode,
  CoCreationBlueprint,
  ConnectionHealth,
  ContextPill,
  ContextPillKind,
  ConversationTreeState,
  CourseProjectItem,
  GradeSheetData,
  Job,
  LibraryFilterTab,
  MotionMode,
  PendingTurnItem,
  PreviewLensMode,
  PublishScheduleOptions,
  ReasoningStep,
  ReasoningTrace,
  SandboxVerifyReportView,
  SearchThreadHit,
  ServerMessageRow,
  SettingsModalTab,
  ShortcutBindingMap,
  ThemeAppearance,
  Thread,
  TutorPreviewMessage,
  UploadCardItem,
  UserWorkspaceProfile,
  ViewportTier,
  VisiblePathItem,
} from '../types.ts';
import {
  isArchiveUploadFilename,
  isGradingUploadCandidate,
  resolveStagingUploadBadge,
} from '../../v4-views/shared/grade-sheet-utils.ts';

export interface ComposerStateSlice {
  text: string;
  contextPills: ContextPill[];
  activeSkill: ActiveSkillCapsule | null;
  uploads: UploadCardItem[];
  pendingTurns: PendingTurnItem[];
  isDraggingFiles: boolean;
  skillCatalogUnavailable: boolean;
}

export interface WorkbenchState {
  booting: boolean;
  loadingThread: boolean;
  busy: boolean;
  mainView: 'chat' | 'project-landing';
  isProjectLanding: boolean;
  sidebarOpen: boolean;
  sidebarCollapsed: boolean;
  viewportTier: ViewportTier;
  isCompactViewport: boolean;
  headerScrolled: boolean;
  modelPreference: 'general-cocreate' | 'strict-lab-engineering';
  selectedModel: string;
  projects: CourseProjectItem[];
  activeProjectId: string | null;
  activeProjectDojoId: number | null;
  activeProject: CourseProjectItem | null;
  expandedProjectIds: string[];
  threads: Thread[];
  hasMoreThreads: boolean;
  threadsLoadingMore: boolean;
  activeThreadId: string | null;
  activeThread: Thread | null;
  thread: Thread | null;
  renamingThreadId: string | null;
  liveThreadIds: string[];
  tree: ConversationTreeState;
  conversationTree: ConversationTreeState;
  visiblePath: VisiblePathItem[];
  isStreaming: boolean;
  connectionHealth: ConnectionHealth;
  reconnectBackoffMs: number;
  rateLimitRetryAfterSec: number;
  scroll: ScrollMachineSnapshot & { scrollTop: number };
  scrollSnapshot: ScrollMachineSnapshot;
  showScrollBottomPill: boolean;
  tailSpacerPx: number;
  scrollTop: number;
  composer: ComposerStateSlice;
  promptText: string;
  contextPills: ContextPill[];
  activeSkill: ActiveSkillCapsule | null;
  uploads: UploadCardItem[];
  pendingTurns: PendingTurnItem[];
  draft: {
    text: string;
    sources: Array<{ id: string; name: string; type: string }>;
    skills: string[];
    artifactType: string;
    learningPattern: '' | 'process-inquiry';
  };
  composerFlipTick: number;
  canvas: CanvasEngineState;
  canvasState: CanvasEngineState;
  canvasOpen: boolean;
  panelOpen: boolean;
  activeArtifactId: string | null;
  selectedArtifact: string | null;
  artifacts: Artifact[];
  artifactDetails: Record<string, Artifact>;
  artifactsById: Record<string, Artifact>;
  verifyReport: SandboxVerifyReportView;
  context: AnyRecord;
  materials: AnyRecord[];
  libraryItems: AnyRecord[];
  skills: AnyRecord[];
  agentSkills: AnyRecord[];
  jobs: Job[];
  archivedThreads: Thread[];
  activeModal: ActiveModalKind;
  modal: ActiveModalKind;
  modalPayload: AnyRecord | null;
  libraryFilter: LibraryFilterTab;
  settingsTab: SettingsModalTab;
  deleteConfirmThread: { id: string; title: string } | null;
  archiveUndoToast: ArchiveUndoToast | null;
  searchQuery: string;
  searchResults: SearchThreadHit[];
  searchLoading: boolean;
  theme: ThemeAppearance;
  resolvedTheme: 'light' | 'dark';
  palette: string;
  motion: MotionMode;
  shortcuts: ShortcutBindingMap;
  userProfile: UserWorkspaceProfile;
  focusedClassroomSessionId: string | null;
  highlightedMessageId: number | null;
  autoExpandedJobId: string | null;
  notice: string | null;
  error: string | null;
  srAnnouncement: string;
  activeIntent: string | null;
  returnOrigin: { href: string; label: string; scrollTop?: number } | null;
  previewActive: boolean;
  previewScopeMismatch: boolean;
}

function resolveViewportTier(widthPx: number): ViewportTier {
  if (widthPx >= 1280) return 'desktop-wide';
  if (widthPx >= 1024) return 'desktop-compact';
  if (widthPx >= 768) return 'tablet';
  return 'mobile';
}

function resolveInitialTheme(): { theme: ThemeAppearance; resolved: 'light' | 'dark'; palette: string; motion: MotionMode } {
  if (typeof document === 'undefined') {
    return { theme: 'light', resolved: 'light', palette: 'default', motion: 'full' };
  }
  const root = document.documentElement;
  const attrTheme = root.getAttribute('data-aisecedu-theme') || root.dataset.aiseceduTheme;
  const prefersDark = typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches;
  const resolved: 'light' | 'dark' = attrTheme === 'dark' ? 'dark' : attrTheme === 'light' ? 'light' : prefersDark ? 'dark' : 'light';
  const theme: ThemeAppearance = attrTheme === 'dark' || attrTheme === 'light' ? attrTheme : 'system';
  const palette = root.getAttribute('data-aisecedu-palette') || 'default';
  const prefersReduced = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const motion: MotionMode =
    root.getAttribute('data-aisecedu-motion') === 'reduced' || prefersReduced ? 'reduced' : 'full';
  return { theme, resolved, palette, motion };
}

function buildUserProfile(context: AnyRecord): UserWorkspaceProfile {
  const winInit: AnyRecord = typeof window !== 'undefined' ? window.init || {} : {};
  const product: AnyRecord = winInit.product || context?.product || {};
  const userObj: AnyRecord = context?.user || {};
  const name = String(userObj.name || winInit.userName || product.userName || '教师工作空间');
  const role = String(userObj.role || product.currentRole || 'teacher');
  const spaces = Array.isArray(product.availableModes)
    ? product.availableModes.map((m: AnyRecord) => ({
        id: String(m.id || m.role || m.href),
        label: String(m.label || m.name || '工作空间'),
        href: String(m.href || m.homeHref || '/'),
        active: Boolean(m.active || m.current),
      }))
    : [
        { id: 'teach', label: '教学共创', href: '/teacher/courses', active: true },
        { id: 'learn', label: '学习', href: '/student', active: false },
      ];
  const links = [
    { id: 'courses', label: '课程管理中心', href: '/teacher/courses' },
    { id: 'library', label: '跨课程素材库', href: '/teacher/library' },
    { id: 'workspace', label: '安全实训环境', href: '/workspace' },
  ];
  return {
    id: String(userObj.id || winInit.userId || ''),
    name,
    role,
    avatarUrl: userObj.avatarUrl,
    currentSpace: '教学共创空间',
    spaces,
    links,
    logoutHref: '/logout',
  };
}

function mapRawProjects(rawProjects: AnyRecord[], teacherDojos: AnyRecord[]): CourseProjectItem[] {
  const byDojoId = new Map<number, CourseProjectItem>();

  for (const d of teacherDojos) {
    const dojoId = Number(d.id ?? d.dojoId ?? 0);
    if (!dojoId) continue;
    byDojoId.set(dojoId, {
      id: `proj_${dojoId}`,
      dojoId,
      referenceId: String(d.referenceId || d.reference_id || dojoId),
      name: String(d.name || d.title || `课程 ${dojoId}`),
      description: d.description ? String(d.description) : undefined,
      iconColor: '#10a37f',
      customInstructions: '',
      pinnedMaterialIds: [],
      hasLiveRun: false,
      readonlyCourse: Boolean(d.readonlyCourse || d.readonly_course || d.readOnly),
      inviteCode: d.inviteCode || d.joinCode,
      modules: Array.isArray(d.modules)
        ? d.modules.map((m: AnyRecord, idx: number) => ({
            moduleIndex: Number(m.moduleIndex ?? m.index ?? idx),
            id: String(m.id || `mod-${idx}`),
            name: String(m.name || m.title || `第 ${idx + 1} 章`),
            description: m.description,
          }))
        : [],
      lockedStandards: [],
    });
  }

  for (const p of rawProjects) {
    const dojoId = Number(p.dojoId ?? p.dojo_id ?? p.id ?? 0);
    const existing = dojoId ? byDojoId.get(dojoId) : undefined;
    const merged: CourseProjectItem = {
      id: String(p.id || p.projectId || existing?.id || `proj_${dojoId}`),
      dojoId: dojoId || existing?.dojoId || 0,
      referenceId: String(p.referenceId || p.reference_id || existing?.referenceId || dojoId),
      name: String(p.title || p.name || existing?.name || `课程 ${dojoId}`),
      description: p.description ? String(p.description) : existing?.description,
      iconColor: String(p.iconColor || p.accentColor || p.accent_color || existing?.iconColor || '#10a37f'),
      customInstructions: String(p.customInstructions ?? p.custom_instructions ?? existing?.customInstructions ?? ''),
      pinnedMaterialIds: Array.isArray(p.pinnedMaterialIds || p.pinned_material_ids)
        ? (p.pinnedMaterialIds || p.pinned_material_ids)
        : existing?.pinnedMaterialIds || [],
      hasLiveRun: Boolean(p.hasLiveRun || (p.liveCount ?? p.activeRunCount ?? 0) > 0),
      readonlyCourse: Boolean(p.readonlyCourse ?? p.readonly_course ?? existing?.readonlyCourse),
      inviteCode: p.inviteCode || p.joinCode || existing?.inviteCode,
      modules: Array.isArray(p.modules)
        ? p.modules.map((m: AnyRecord, idx: number) => ({
            moduleIndex: Number(m.moduleIndex ?? m.index ?? idx),
            id: String(m.id || `mod-${idx}`),
            name: String(m.name || m.title || `第 ${idx + 1} 章`),
            description: m.description,
          }))
        : existing?.modules || [],
      lockedStandards: Array.isArray(p.lockedStandards) ? p.lockedStandards : existing?.lockedStandards || [],
      standardsDigest: p.standardsDigest || p.provenance?.digest || existing?.standardsDigest,
      materialCount: typeof p.materialCount === 'number' ? p.materialCount : existing?.materialCount,
      threadCount: typeof p.threadCount === 'number' ? p.threadCount : existing?.threadCount,
    };
    if (dojoId) {
      byDojoId.set(dojoId, merged);
    }
  }

  return [...byDojoId.values()];
}

export class WorkbenchStore {
  private listeners = new Set<() => void>();
  private state: WorkbenchState;
  private ownerId: string;
  private storage: WorkspaceStorage;
  private draftVault: DraftVault;
  readonly scrollMachine = new SmartScrollMachine();
  readonly imeGuard = new ImeGuard();
  readonly shortcutManager = new ShortcutAndSyncManager();
  readonly streamController: UnifiedStreamController;

  private tempNodeIdSeq = -100;
  private activeTempIds: { userId?: number; assistantId?: number } = {};
  private archiveUndoTimer: ReturnType<typeof setTimeout> | null = null;
  private searchAbortController: AbortController | null = null;
  private lastPoliteAnnounceTs = 0;
  private threadOffset = 0;
  private readonly threadPageSize = 50;
  private unsubScroll: (() => void) | null = null;
  private unsubBroadcast: (() => void) | null = null;
  private disposed = false;

  readonly actions: WorkbenchActions;
  readonly legacyControllerBridge: AnyRecord;

  constructor(ownerId = '') {
    this.ownerId =
      ownerId ||
      (typeof document !== 'undefined'
        ? document.getElementById('cocreation-workbench')?.dataset.ownerId || 'teacher'
        : 'teacher');
    this.storage = new WorkspaceStorage(this.ownerId);
    this.draftVault = new DraftVault(this.ownerId);

    const initialWidth = typeof window !== 'undefined' ? window.innerWidth : 1440;
    const tier = resolveViewportTier(initialWidth);
    const savedCollapsed = this.storage.value<boolean>('v4SidebarCollapsed', false);
    const isCompact = tier === 'tablet' || tier === 'mobile';
    const sidebarOpen = isCompact ? false : !savedCollapsed;
    const savedCanvasWidth = this.storage.value<number>(
      'v4CanvasWidth',
      Math.max(420, Math.round(initialWidth * 0.54)),
    );
    const themeInfo = resolveInitialTheme();
    const initialTree = createEmptyConversationTree(null);
    const initialCanvas = createInitialCanvasState(savedCanvasWidth);
    const initialScroll = { ...this.scrollMachine.getSnapshot(), scrollTop: 0 };
    const initialDraft = this.draftVault.readSync(DraftVault.makeScopeKey(null, null));

    this.state = {
      booting: true,
      loadingThread: false,
      busy: false,
      mainView: 'chat',
      isProjectLanding: false,
      sidebarOpen,
      sidebarCollapsed: !sidebarOpen,
      viewportTier: tier,
      isCompactViewport: isCompact,
      headerScrolled: false,
      modelPreference: 'general-cocreate',
      selectedModel: 'deepseek-v4.1-flash',
      projects: [],
      activeProjectId: null,
      activeProjectDojoId: null,
      activeProject: null,
      expandedProjectIds: [],
      threads: [],
      hasMoreThreads: false,
      threadsLoadingMore: false,
      activeThreadId: null,
      activeThread: null,
      thread: null,
      renamingThreadId: null,
      liveThreadIds: [],
      tree: initialTree,
      conversationTree: initialTree,
      visiblePath: [],
      isStreaming: false,
      connectionHealth: 'online',
      reconnectBackoffMs: 0,
      rateLimitRetryAfterSec: 0,
      scroll: initialScroll,
      scrollSnapshot: initialScroll,
      showScrollBottomPill: false,
      tailSpacerPx: 0,
      scrollTop: 0,
      composer: {
        text: initialDraft.text,
        contextPills: initialDraft.contextPills,
        activeSkill: initialDraft.activeSkill,
        uploads: [],
        pendingTurns: [],
        isDraggingFiles: false,
        skillCatalogUnavailable: false,
      },
      promptText: initialDraft.text,
      contextPills: initialDraft.contextPills,
      activeSkill: initialDraft.activeSkill,
      uploads: [],
      pendingTurns: [],
      draft: {
        text: initialDraft.text,
        sources: [],
        skills: [],
        artifactType: 'auto',
        learningPattern: '',
      },
      composerFlipTick: 0,
      canvas: initialCanvas,
      canvasState: initialCanvas,
      canvasOpen: false,
      panelOpen: false,
      activeArtifactId: null,
      selectedArtifact: null,
      artifacts: [],
      artifactDetails: {},
      artifactsById: {},
      verifyReport: initialCanvas.verifyReport,
      context: {},
      materials: [],
      libraryItems: [],
      skills: [],
      agentSkills: [],
      jobs: [],
      archivedThreads: [],
      activeModal: null,
      modal: null,
      modalPayload: null,
      libraryFilter: 'favorites',
      settingsTab: 'appearance',
      deleteConfirmThread: null,
      archiveUndoToast: null,
      searchQuery: '',
      searchResults: [],
      searchLoading: false,
      theme: themeInfo.theme,
      resolvedTheme: themeInfo.resolved,
      palette: themeInfo.palette,
      motion: themeInfo.motion,
      shortcuts: { ...DEFAULT_SHORTCUT_BINDINGS },
      userProfile: buildUserProfile({}),
      focusedClassroomSessionId: null,
      highlightedMessageId: null,
      autoExpandedJobId: null,
      notice: null,
      error: null,
      srAnnouncement: '',
      activeIntent: null,
      returnOrigin: (() => {
        if (typeof window !== 'undefined') {
          const qs = new URLSearchParams(window.location.search);
          const rawReturnTo = qs.get('returnTo') ?? qs.get('from');
          const safeHref = safeInternalPath(rawReturnTo, '/teacher');
          if (safeHref) {
            const label = (qs.get('originTitle') ?? qs.get('returnLabel') ?? '').trim() || '原课程章节';
            saveCoCreateOrigin({ href: safeHref, title: label });
            return { href: safeHref, label };
          }
        }
        const stored = readStoredCoCreateOrigin();
        return stored ? { href: stored.href, label: stored.title || '原课程章节', scrollTop: stored.scrollTop } : null;
      })(),
      previewActive:
        typeof document !== 'undefined' &&
        (document.documentElement.dataset.xjPreview === 'student' ||
          Boolean((window as any).init?.product?.previewActive)),
      previewScopeMismatch:
        typeof window !== 'undefined' &&
        Boolean((window as any).init?.product?.previewScopeMismatch),
    };

    this.streamController = new UnifiedStreamController({
      onSessionMeta: (meta) => this.handleStreamSessionMeta(meta),
      onReasoningStart: (payload) => this.handleStreamReasoningStart(payload),
      onReasoningDone: (payload) => this.handleStreamReasoningDone(payload),
      onToolStep: (payload) => this.handleStreamToolStep(payload),
      onBatchedFrame: (frame) => this.handleStreamBatchedFrame(frame),
      onMessageDone: (payload) => this.handleStreamMessageDone(payload),
      onCanvasOpen: (payload) => this.handleStreamCanvasOpen(payload),
      onCanvasRevisionCreated: (payload) => this.handleStreamCanvasRevisionCreated(payload),
      onVerifyLint: (payload) => this.handleStreamVerifyLint(payload),
      onVerifySandboxResult: (payload) => this.handleStreamVerifySandboxResult(payload),
      onStreamAborted: (payload) => this.handleStreamAborted(payload),
      onStreamError: (payload) => this.handleStreamError(payload),
      onConnectionHealth: (health, waitMs) => {
        this.patch({
          connectionHealth: health,
          reconnectBackoffMs: waitMs ?? 0,
          rateLimitRetryAfterSec: health === 'rate_limited' && waitMs ? Math.ceil(waitMs / 1000) : 0,
        });
      },
    });

    this.unsubScroll = this.scrollMachine.subscribe((snap) => {
      const mergedScroll = { ...snap, scrollTop: this.state.scrollTop };
      this.patch({
        scroll: mergedScroll,
        scrollSnapshot: snap,
        showScrollBottomPill: snap.showScrollBottomPill,
        tailSpacerPx: snap.tailSpacerPx,
        headerScrolled: snap.isHeaderScrolled,
      });
    });

    this.actions = this.createActionsObject();
    this.legacyControllerBridge = this.createLegacyControllerBridge();
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): WorkbenchState => this.state;

  private patch(partial: Partial<WorkbenchState>): void {
    const next: WorkbenchState = { ...this.state, ...partial };
    if (partial.tree) {
      next.conversationTree = partial.tree;
      next.visiblePath = resolveActivePath(partial.tree);
    }
    if (partial.canvas) {
      next.canvasState = partial.canvas;
      next.canvasOpen = partial.canvas.isOpen;
      next.panelOpen = partial.canvas.isOpen;
      next.activeArtifactId = partial.canvas.activeArtifactId;
      next.selectedArtifact = partial.canvas.activeArtifactId;
      next.verifyReport = partial.canvas.verifyReport;
    }
    if (partial.composer) {
      next.promptText = partial.composer.text;
      next.contextPills = partial.composer.contextPills;
      next.activeSkill = partial.composer.activeSkill;
      next.uploads = partial.composer.uploads;
      next.pendingTurns = partial.composer.pendingTurns;
      next.draft = {
        text: partial.composer.text,
        sources: partial.composer.contextPills
          .filter((p) => p.kind === 'material' || p.kind === 'library-item')
          .map((p) => ({ id: p.id, name: p.label, type: p.kind })),
        skills: partial.composer.activeSkill ? [partial.composer.activeSkill.id] : [],
        artifactType: partial.composer.activeSkill?.artifactType || 'auto',
        learningPattern: partial.composer.activeSkill?.learningPattern || '',
      };
    }
    if (partial.activeModal !== undefined) {
      next.modal = partial.activeModal;
    }
    if (partial.activeThread !== undefined) {
      next.thread = partial.activeThread;
      next.activeThreadId = partial.activeThread?.id ?? null;
    }
    if (partial.artifactDetails) {
      next.artifactsById = partial.artifactDetails;
    }
    this.state = next;
    this.listeners.forEach((fn) => fn());
  }

  private patchComposer(partial: Partial<ComposerStateSlice>, persistDraft = true): void {
    const nextComposer: ComposerStateSlice = { ...this.state.composer, ...partial };
    this.patch({ composer: nextComposer });
    if (persistDraft) {
      const scopeKey = DraftVault.makeScopeKey(this.state.activeThreadId, this.state.activeProjectDojoId);
      this.draftVault.save(scopeKey, {
        text: nextComposer.text,
        contextPills: nextComposer.contextPills,
        activeSkill: nextComposer.activeSkill,
      });
    }
  }

  private patchCanvas(partial: Partial<CanvasEngineState>): void {
    this.patch({ canvas: { ...this.state.canvas, ...partial } });
  }

  private loadScopeDraft(threadId: string | null, projectDojoId: number | null): void {
    const scopeKey = DraftVault.makeScopeKey(threadId, projectDojoId);
    const syncDraft = this.draftVault.readSync(scopeKey);
    this.patchComposer(
      {
        text: syncDraft.text,
        contextPills: syncDraft.contextPills,
        activeSkill: syncDraft.activeSkill,
      },
      false,
    );
    void this.draftVault.hydrateAsync(scopeKey).then((asyncDraft) => {
      if (this.disposed) return;
      const liveScope = DraftVault.makeScopeKey(this.state.activeThreadId, this.state.activeProjectDojoId);
      if (liveScope !== scopeKey) return;
      if (
        asyncDraft.text !== this.state.composer.text &&
        this.state.composer.text === syncDraft.text
      ) {
        this.patchComposer(
          {
            text: asyncDraft.text,
            contextPills: asyncDraft.contextPills,
            activeSkill: asyncDraft.activeSkill,
          },
          false,
        );
      }
    });
  }

  private announcePolite(message: string, isStageBoundary = false): void {
    const trimmed = message.trim();
    if (!trimmed) return;
    const now = Date.now();
    // WCAG 2.2 AA Screen Reader Anti-Flood: throttle mid-stream updates to >=4000ms while permitting stage boundaries.
    if (!isStageBoundary && now - this.lastPoliteAnnounceTs < 4000) {
      return;
    }
    this.lastPoliteAnnounceTs = now;
    this.patch({ srAnnouncement: trimmed });
  }

  private syncThemeAttributes(theme: ThemeAppearance, palette: string, motion: MotionMode): void {
    const prefersDark =
      typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches;
    const resolved: 'light' | 'dark' =
      theme === 'dark' ? 'dark' : theme === 'light' ? 'light' : prefersDark ? 'dark' : 'light';
    if (typeof document !== 'undefined') {
      document.documentElement.setAttribute('data-aisecedu-theme', resolved);
      document.documentElement.setAttribute('data-aisecedu-palette', palette);
      document.documentElement.setAttribute('data-aisecedu-motion', motion);
      const host = document.getElementById('cocreation-workbench');
      if (host) {
        host.dataset.theme = resolved;
        host.dataset.motion = motion;
      }
    }
    this.patch({ theme, resolvedTheme: resolved, palette, motion });
  }

  private updateBrowserUrl(search: string, replace = false): void {
    if (typeof window === 'undefined' || typeof history === 'undefined') return;
    try {
      const nextUrl = `${window.location.pathname}${search}${window.location.hash || ''}`;
      const currentUrl = `${window.location.pathname}${window.location.search}${window.location.hash || ''}`;
      if (currentUrl !== nextUrl) {
        history[replace ? 'replaceState' : 'pushState'](history.state ?? {}, '', nextUrl);
      }
    } catch {
      return;
    }
  }

  async boot(): Promise<void> {
    this.disposed = false;
    this.unsubBroadcast = this.shortcutManager.connectBroadcastSync((payload) => {
      if (payload.type === 'theme') {
        this.syncThemeAttributes(
          payload.appearance ?? this.state.theme,
          payload.palette ?? this.state.palette,
          payload.motion ?? this.state.motion,
        );
      } else if (payload.type === 'shortcuts' && payload.shortcuts) {
        const nextBindings = this.shortcutManager.setBindings(payload.shortcuts);
        this.patch({ shortcuts: nextBindings });
      } else if (payload.type === 'mirror.preview.toggled' && typeof payload.previewActive === 'boolean') {
        if (!payload.previewActive && typeof document !== 'undefined') {
          document.documentElement.removeAttribute('data-xj-preview');
        }
        this.patch({
          previewActive: payload.previewActive,
          previewScopeMismatch: payload.previewActive ? this.state.previewScopeMismatch : false,
        });
      } else if (payload.type === 'threads-archived-changed') {
        void this.actions.loadThreads({ reset: true });
        if (this.state.activeModal === 'settings') {
          void this.actions.loadArchivedThreads();
        }
      }
    });

    try {
      const [ctxRes, projRes, threadsRes, artifactsRes, jobsRes, skillsRes] = await Promise.allSettled([
        api<AnyRecord>('/context?view=teacher-shell'),
        api<AnyRecord>('/projects'),
        api<AnyRecord>(`/threads?limit=${this.threadPageSize}&view=active`),
        api<AnyRecord>('/artifacts'),
        api<AnyRecord>('/jobs?view=all&limit=100'),
        api<AnyRecord>('/skills'),
      ]);

      const context = ctxRes.status === 'fulfilled' ? ctxRes.value : {};
      const teacherDojos: AnyRecord[] = Array.isArray(context.teacherDojos) ? context.teacherDojos : [];
      const rawProjects: AnyRecord[] =
        projRes.status === 'fulfilled' && Array.isArray(projRes.value?.projects)
          ? projRes.value.projects
          : [];
      const projects = mapRawProjects(rawProjects, teacherDojos);
      const threads: Thread[] =
        threadsRes.status === 'fulfilled' && Array.isArray(threadsRes.value?.threads)
          ? threadsRes.value.threads
          : [];
      const artifacts: Artifact[] =
        artifactsRes.status === 'fulfilled' && Array.isArray(artifactsRes.value?.artifacts)
          ? artifactsRes.value.artifacts
          : [];
      const jobs: Job[] =
        jobsRes.status === 'fulfilled' && Array.isArray(jobsRes.value?.jobs)
          ? jobsRes.value.jobs
          : [];
      const skills: AnyRecord[] =
        skillsRes.status === 'fulfilled'
          ? skillsRes.value?.skills || skillsRes.value?.catalog || []
          : [];

      const skillUnavailable =
        skillsRes.status === 'rejected' &&
        skillsRes.reason instanceof ApiError &&
        skillsRes.reason.status === 503;

      const liveThreadIds = [
        ...new Set(
          jobs
            .filter((j) => j.threadId && !['SUCCEEDED', 'FAILED', 'CANCELED'].includes(j.status))
            .map((j) => String(j.threadId)),
        ),
      ];

      this.threadOffset = threads.length;
      const savedShortcuts = context?.preferences?.shortcuts || context?.shortcuts;
      const shortcuts = this.shortcutManager.setBindings(savedShortcuts);

      this.patch({
        context,
        projects,
        threads,
        hasMoreThreads: threads.length >= this.threadPageSize,
        artifacts,
        jobs,
        liveThreadIds,
        skills,
        userProfile: buildUserProfile(context),
        shortcuts,
        composer: {
          ...this.state.composer,
          skillCatalogUnavailable: skillUnavailable,
        },
      });

      if (typeof window !== 'undefined') {
        const plan = resolveDeepLinkPlan(window.location.search, {
          teacherDojos: projects.map((p) => ({
            id: p.dojoId,
            referenceId: p.referenceId,
            name: p.name,
            modules: p.modules,
          })),
          jobs: jobs.map((j) => ({ id: j.id, threadId: j.threadId })),
          artifacts: artifacts.map((a) => ({
            id: a.id,
            threadId: a.threadId,
            dojoId: a.dojoId,
          })),
        });

        if (plan.returnTo) {
          this.patch({
            returnOrigin: {
              href: plan.returnTo,
              label: plan.returnLabel || '原课程章节',
            },
          });
        }

        if (plan.error) {
          this.patch({ error: plan.error });
        }

        if (plan.mode === 'thread' && plan.targetThreadId) {
          await this.actions.activateThread(plan.targetThreadId, {
            targetMessageId: plan.targetMessageId,
            expandJobId: plan.targetJobId,
            navigate: false,
          });
          if (plan.classroomSessionId) {
            this.patch({ focusedClassroomSessionId: plan.classroomSessionId });
          }
          if (plan.targetFileId && this.state.activeThread) {
            const matchedFile = conversationFiles(this.state.activeThread.messages).find(
              (f) => f.id === plan.targetFileId,
            );
            if (matchedFile) {
              this.actions.openFileInCanvas(matchedFile);
            }
          }
        } else if (plan.mode === 'project_landing' && plan.targetDojoId != null) {
          await this.actions.selectProject(plan.targetDojoRef || plan.targetDojoId, plan.targetDojoId);
        }

        if (plan.intent) {
          this.patch({ activeIntent: plan.intent });
        }

        if (plan.prefillPrompt !== null || plan.contextPills.length > 0 || plan.activeSkill) {
          this.patchComposer({
            text: plan.prefillPrompt ?? this.state.composer.text,
            contextPills: plan.contextPills.length > 0 ? plan.contextPills : this.state.composer.contextPills,
            activeSkill: plan.activeSkill ?? this.state.composer.activeSkill,
          });
        }

        if (plan.targetArtifactId) {
          await this.actions.openArtifactInCanvas(plan.targetArtifactId);
        }

        if (plan.openModal) {
          this.actions.openModal(plan.openModal, {
            libraryFilter: plan.libraryFilter,
          });
        }

        cleanDeepLinkHistory(plan.cleanedSearch);

        if (plan.focusComposer) {
          requestAnimationFrame(() => window.dispatchEvent(new Event('workbench-focus-composer')));
        }
      }
    } catch (err) {
      this.patch({ error: err instanceof Error ? err.message : String(err) });
    } finally {
      this.patch({ booting: false });
    }
  }

  dispose(): void {
    this.disposed = true;
    this.streamController.disconnectLocalOnly();
    this.draftVault.dispose();
    this.unsubScroll?.();
    this.unsubBroadcast?.();
    if (this.archiveUndoTimer) clearTimeout(this.archiveUndoTimer);
    this.searchAbortController?.abort();
  }

  private handleStreamSessionMeta(meta: {
    threadId: string;
    runId?: string;
    userMessageId?: number;
    assistantMessageId?: number;
    branchIndex?: number;
    projectId?: string | null;
    dojoId?: number | null;
    title?: string;
  }): void {
    let nextTree = this.state.tree;
    if (meta.userMessageId || meta.assistantMessageId) {
      nextTree = reconcileOptimisticNodeIds(nextTree, {
        tempUserId: this.activeTempIds.userId,
        realUserId: meta.userMessageId,
        tempAssistantId: this.activeTempIds.assistantId,
        realAssistantId: meta.assistantMessageId,
      });
      if (meta.userMessageId) this.activeTempIds.userId = meta.userMessageId;
      if (meta.assistantMessageId) this.activeTempIds.assistantId = meta.assistantMessageId;
    }

    const updatedThreads = meta.title
      ? this.state.threads.map((t) => (t.id === meta.threadId ? { ...t, title: meta.title! } : t))
      : this.state.threads;

    const updatedActive =
      this.state.activeThread && this.state.activeThread.id === meta.threadId
        ? {
            ...this.state.activeThread,
            ...(meta.title ? { title: meta.title } : {}),
            ...(meta.projectId !== undefined ? { projectId: meta.projectId } : {}),
            ...(meta.dojoId !== undefined ? { dojoId: meta.dojoId } : {}),
          }
        : this.state.activeThread;

    this.patch({
      tree: nextTree,
      threads: updatedThreads,
      activeThread: updatedActive,
      liveThreadIds: [...new Set([...this.state.liveThreadIds, meta.threadId])],
    });
  }

  private handleStreamReasoningStart(payload: { turnMessageId: number | null; traceId: string; label: string }): void {
    const targetId = payload.turnMessageId ?? this.activeTempIds.assistantId ?? this.state.tree.activeLeafId;
    if (targetId == null) return;
    const nextTree = updateTreeMessageNode(this.state.tree, targetId, (node) => ({
      ...node,
      reasoningTrace: {
        traceId: payload.traceId,
        startedAtMs: node.reasoningTrace?.startedAtMs ?? Date.now(),
        streamingSummary: payload.label,
        rawThinkingText: node.reasoningTrace?.rawThinkingText ?? '',
        steps: node.reasoningTrace?.steps ?? [],
        collapsed: node.reasoningTrace?.collapsed ?? true,
        hasBuildActions: node.reasoningTrace?.hasBuildActions,
      },
    }));
    this.patch({ tree: nextTree });
    this.announcePolite('正在思考并构建…', true);
  }

  private handleStreamReasoningDone(payload: {
    turnMessageId: number | null;
    durationMs?: number;
    collapsedLabel?: string;
  }): void {
    const targetId = payload.turnMessageId ?? this.activeTempIds.assistantId ?? this.state.tree.activeLeafId;
    if (targetId == null) return;
    const nextTree = updateTreeMessageNode(this.state.tree, targetId, (node) => {
      if (!node.reasoningTrace) return node;
      const now = Date.now();
      const durationSec =
        typeof payload.durationMs === 'number'
          ? Math.max(1, Math.round(payload.durationMs / 1000))
          : Math.max(1, Math.round((now - node.reasoningTrace.startedAtMs) / 1000));
      return {
        ...node,
        reasoningTrace: {
          ...node.reasoningTrace,
          completedAtMs: now,
          durationSec,
          streamingSummary: payload.collapsedLabel || node.reasoningTrace.streamingSummary,
          collapsed: true,
        },
      };
    });
    this.patch({ tree: nextTree });
  }

  private handleStreamToolStep(payload: {
    turnMessageId: number | null;
    phase: 'call' | 'progress' | 'result';
    step: ReasoningStep;
    approvalRequest?: AnyRecord | null;
  }): void {
    const targetId = payload.turnMessageId ?? this.activeTempIds.assistantId ?? this.state.tree.activeLeafId;
    if (targetId == null) return;
    const nextTree = updateTreeMessageNode(this.state.tree, targetId, (node) => {
      const trace: ReasoningTrace = node.reasoningTrace ?? {
        startedAtMs: Date.now(),
        streamingSummary: payload.step.title,
        rawThinkingText: '',
        steps: [],
        collapsed: true,
      };
      const existingIdx = trace.steps.findIndex((s) => s.id === payload.step.id);
      const nextSteps = [...trace.steps];
      if (existingIdx >= 0) {
        nextSteps[existingIdx] = { ...nextSteps[existingIdx], ...payload.step };
      } else {
        nextSteps.push(payload.step);
      }

      const meta = (payload.step.meta || {}) as AnyRecord;
      const prevProgress = node.liveProgress ?? null;
      let nextLiveProgress = prevProgress;

      if (payload.phase === 'progress' || payload.step.kind === 'artifact_build') {
        const rawPct =
          typeof meta.percent === 'number'
            ? meta.percent
            : typeof meta.progress === 'number'
              ? meta.progress <= 1 && meta.progress > 0
                ? Math.round(meta.progress * 100)
                : Math.round(meta.progress)
              : typeof meta.stepIndex === 'number' && typeof meta.stepTotal === 'number' && meta.stepTotal > 0
                ? Math.round((meta.stepIndex / meta.stepTotal) * 100)
                : prevProgress
                  ? Math.min(92, prevProgress.percent + 10)
                  : 15;
        const clampedPct = Math.max(0, Math.min(100, Number.isFinite(rawPct) ? rawPct : 15));
        const stageText = String(meta.stage || payload.step.title || prevProgress?.stage || 'working');
        const labelText = String(
          meta.label || meta.message || payload.step.detail || payload.step.title || prevProgress?.label || '正在生成…',
        );
        const detailText =
          meta.message && meta.label && String(meta.message) !== String(meta.label)
            ? String(meta.message)
            : meta.detail
              ? String(meta.detail)
              : prevProgress?.detail;

        nextLiveProgress = {
          stage: stageText,
          label: labelText,
          detail: detailText,
          percent: clampedPct,
          stepIndex: typeof meta.stepIndex === 'number' ? meta.stepIndex : prevProgress?.stepIndex,
          stepTotal: typeof meta.stepTotal === 'number' ? meta.stepTotal : prevProgress?.stepTotal,
          artifactType: meta.artifactType ? String(meta.artifactType) : prevProgress?.artifactType,
          title: meta.title ? String(meta.title) : prevProgress?.title,
          startedAt: prevProgress?.startedAt ?? Date.now(),
          retrying: Boolean(meta.retrying || stageText === 'waiting-service'),
          attempt: typeof meta.attempt === 'number' ? meta.attempt : prevProgress?.attempt,
          maxAttempts: typeof meta.maxAttempts === 'number' ? meta.maxAttempts : prevProgress?.maxAttempts,
          nextAttemptAt: meta.nextAttemptAt ? String(meta.nextAttemptAt) : prevProgress?.nextAttemptAt,
        };
      } else if (payload.phase === 'result' && prevProgress && payload.step.status === 'completed') {
        nextLiveProgress = {
          ...prevProgress,
          percent: Math.max(prevProgress.percent, 96),
          label: String(meta.outputSummary || payload.step.detail || prevProgress.label),
          retrying: false,
        };
      }

      return {
        ...node,
        liveProgress: nextLiveProgress,
        reasoningTrace: {
          ...trace,
          hasBuildActions: true,
          streamingSummary: payload.step.detail || payload.step.title || trace.streamingSummary,
          steps: nextSteps,
          failedStepIndex: nextSteps.findIndex((s) => s.status === 'failed'),
          retryJobId: payload.step.jobId || trace.retryJobId,
        },
      };
    });
    this.patch({ tree: nextTree });
    if (payload.step.title) {
      this.announcePolite(`正在执行：${payload.step.title}`, false);
    }
  }

  private handleStreamBatchedFrame(frame: BatchedStreamFrame): void {
    const targetId = frame.turnMessageId ?? this.activeTempIds.assistantId ?? this.state.tree.activeLeafId;
    if (targetId != null && (frame.msgDelta || frame.reasonDelta || frame.reasonSummaryLine)) {
      const nextTree = updateTreeMessageNode(this.state.tree, targetId, (node) => {
        const nextTrace =
          frame.reasonDelta || frame.reasonSummaryLine
            ? {
                ...(node.reasoningTrace ?? {
                  startedAtMs: Date.now(),
                  streamingSummary: '',
                  rawThinkingText: '',
                  steps: [],
                  collapsed: true,
                }),
                rawThinkingText: (node.reasoningTrace?.rawThinkingText ?? '') + frame.reasonDelta,
                streamingSummary: frame.reasonSummaryLine ?? node.reasoningTrace?.streamingSummary ?? '',
              }
            : node.reasoningTrace;
        return {
          ...node,
          content: node.content + frame.msgDelta,
          reasoningTrace: nextTrace,
        };
      });
      this.patch({ tree: nextTree });
    }

    if (frame.patches.length > 0) {
      let patchSession = this.state.canvas.streamingPatch;
      for (const patch of frame.patches) {
        if (!patchSession || patchSession.filePath !== patch.filePath) {
          const targetFile =
            this.state.canvas.virtualFiles.find((f) => f.path === patch.filePath) ||
            this.state.canvas.virtualFiles[0];
          const fullText = targetFile?.content ?? '';
          const anchor =
            patch.mode === 'anchored_replace' && patch.anchor
              ? {
                  startLine: patch.anchor.startLine,
                  endLine: patch.anchor.endLine,
                  selectedText: fullText
                    .split('\n')
                    .slice(Math.max(0, patch.anchor.startLine - 1), patch.anchor.endLine)
                    .join('\n'),
                  prefixContext: [],
                  suffixContext: [],
                }
              : null;
          patchSession = createStreamingPatchSession({
            artifactId: patch.artifactId || this.state.canvas.activeArtifactId || 'draft',
            baseRevision: this.state.canvas.activeRevisionNumber ?? 1,
            filePath: patch.filePath || targetFile?.path || 'content.md',
            fullText,
            anchor,
          });
        }
        patchSession = applyStreamingCanvasPatchDelta(patchSession, patch.delta, patch.isFinalChunk);
      }
      if (patchSession) {
        this.patchCanvas({
          isOpen: true,
          activeFilePath: patchSession.filePath,
          streamingPatch: patchSession,
        });
      }
    }
  }

  private handleStreamMessageDone(payload: {
    turnMessageId: number | null;
    status: string;
    activeLeafMessageId?: number;
    artifactBindings?: ArtifactRevisionBinding[];
    metadata?: AnyRecord;
  }): void {
    const targetId =
      payload.activeLeafMessageId ??
      payload.turnMessageId ??
      this.activeTempIds.assistantId ??
      this.state.tree.activeLeafId;
    let nextTree = this.state.tree;

    if (targetId != null && nextTree.nodesById[targetId]) {
      nextTree = updateTreeMessageNode(nextTree, targetId, (node) => ({
        ...node,
        status: 'completed',
        liveProgress: null,
        artifactBindings:
          payload.artifactBindings && payload.artifactBindings.length > 0
            ? payload.artifactBindings
            : node.artifactBindings,
        metadata: payload.metadata ? { ...node.metadata, ...payload.metadata } : node.metadata,
        reasoningTrace: node.reasoningTrace
          ? {
              ...node.reasoningTrace,
              completedAtMs: node.reasoningTrace.completedAtMs ?? Date.now(),
              collapsed: true,
            }
          : null,
      }));
    }

    const threadId = this.state.activeThreadId;
    this.patch({
      tree: nextTree,
      isStreaming: false,
      busy: false,
      connectionHealth: 'online',
      liveThreadIds: this.state.liveThreadIds.filter((tid) => tid !== threadId),
    });
    this.announcePolite('回复已完成', true);
    if (Array.isArray(payload.artifactBindings)) {
      for (const binding of payload.artifactBindings) {
        if (binding.artifactType === 'grade-sheet' && binding.artifactId) {
          void this.actions.fetchArtifactRevision(binding.artifactId, binding.revisionNumber);
        }
      }
    }
    void this.actions.loadThreads({ reset: true });
    if (threadId) {
      void this.actions.refreshActiveThread();
    }
  }

  private handleStreamCanvasOpen(payload: {
    artifactId: string;
    artifactType: string;
    title: string;
    targetRevision?: number;
    viewMode?: CanvasViewMode;
    activeFilePath?: string;
    autoOpenCanvas?: boolean;
    previewUrl?: string;
    downloadUrl?: string;
    autoValidation?: AnyRecord | null;
  }): void {
    const keepInlineOnly =
      payload.autoOpenCanvas === false ||
      payload.artifactType === 'grade-sheet' ||
      ((payload.artifactType === 'simulation' || payload.artifactType === 'attack-defense-scene') &&
        payload.autoOpenCanvas !== true);

    if (keepInlineOnly) {
      const alreadyOpenHere =
        this.state.canvas.isOpen && this.state.canvas.activeArtifactId === payload.artifactId;
      if (alreadyOpenHere) {
        const resolvedViewMode =
          payload.viewMode ?? (shouldDefaultOpenInPreview(payload.artifactType) ? 'preview' : 'edit');
        void this.actions.openArtifactInCanvas(payload.artifactId, payload.targetRevision, resolvedViewMode);
      } else {
        void this.actions.fetchArtifactRevision(payload.artifactId, payload.targetRevision);
      }
      return;
    }
    this.autoCollapseSidebarIfCompactForCanvas();
    const resolvedViewMode =
      payload.viewMode ?? (shouldDefaultOpenInPreview(payload.artifactType) ? 'preview' : 'edit');
    this.patchCanvas({
      isOpen: true,
      targetKind: 'artifact',
      activeArtifactId: payload.artifactId,
      lastBoundArtifactId: payload.artifactId,
      activeRevisionNumber: payload.targetRevision ?? this.state.canvas.activeRevisionNumber ?? 1,
      pluginId: resolveCanvasPluginId(payload.artifactType),
      viewMode: resolvedViewMode,
      ...(payload.previewUrl ? { previewUrl: payload.previewUrl } : {}),
      ...(payload.activeFilePath ? { activeFilePath: payload.activeFilePath } : {}),
    });
    void this.actions.openArtifactInCanvas(payload.artifactId, payload.targetRevision, resolvedViewMode);
  }

  private handleStreamCanvasRevisionCreated(payload: {
    artifactId: string;
    revisionId: string;
    revisionNumber: number;
    artifactType?: string;
    title?: string;
    sourceMessageId?: number;
    autoOpenCanvas?: boolean;
    previewUrl?: string;
    downloadUrl?: string;
    autoValidation?: AnyRecord | null;
  }): void {
    const cachedArtifact =
      this.state.artifactDetails[payload.artifactId] ||
      this.state.artifacts.find((a) => a.id === payload.artifactId) ||
      (this.state.canvas.artifact?.id === payload.artifactId ? this.state.canvas.artifact : null);
    const knownType = payload.artifactType || cachedArtifact?.type || '';
    const knownTitle = payload.title || cachedArtifact?.title || '共创产物';

    const targetMsgId =
      payload.sourceMessageId ?? this.activeTempIds.assistantId ?? this.state.tree.activeLeafId;
    if (targetMsgId != null) {
      const nextTree = updateTreeMessageNode(this.state.tree, targetMsgId, (node) => {
        const existingIdx = node.artifactBindings.findIndex(
          (b) => b.artifactId === payload.artifactId && b.revisionNumber === payload.revisionNumber,
        );
        const nextBinding: ArtifactRevisionBinding = {
          artifactId: payload.artifactId,
          revisionId: payload.revisionId,
          revisionNumber: payload.revisionNumber,
          title: knownTitle,
          artifactType: knownType || 'slide-deck',
          previewUrl: payload.previewUrl,
          downloadUrl: payload.downloadUrl,
          autoOpenCanvas: payload.autoOpenCanvas,
          autoValidation: payload.autoValidation ?? null,
        };
        if (existingIdx >= 0) {
          const updated = [...node.artifactBindings];
          updated[existingIdx] = { ...updated[existingIdx], ...nextBinding };
          return { ...node, artifactBindings: updated };
        }
        return {
          ...node,
          artifactBindings: [...node.artifactBindings, nextBinding],
        };
      });
      this.patch({ tree: nextTree });
    }

    const isInlineCardDefault =
      payload.autoOpenCanvas === false ||
      knownType === 'grade-sheet' ||
      ((knownType === 'simulation' || knownType === 'attack-defense-scene') && payload.autoOpenCanvas !== true);
    const sidebarAlreadyOnThisArtifact =
      this.state.canvas.isOpen && this.state.canvas.activeArtifactId === payload.artifactId;

    if (isInlineCardDefault) {
      this.announcePolite(`内容已更新至版本 v${payload.revisionNumber}`, true);
      if (sidebarAlreadyOnThisArtifact) {
        const defaultMode = shouldDefaultOpenInPreview(knownType) ? 'preview' : undefined;
        void this.actions.openArtifactInCanvas(payload.artifactId, payload.revisionNumber, defaultMode);
      } else {
        void this.actions.fetchArtifactRevision(payload.artifactId, payload.revisionNumber);
      }
      return;
    }

    if (!knownType) {
      void this.actions.fetchArtifactRevision(payload.artifactId, payload.revisionNumber).then((fetched) => {
        if (!fetched) return;
        if (targetMsgId != null) {
          const syncedTree = updateTreeMessageNode(this.state.tree, targetMsgId, (node) => ({
            ...node,
            artifactBindings: node.artifactBindings.map((b) =>
              b.artifactId === payload.artifactId && b.revisionNumber === payload.revisionNumber
                ? {
                    ...b,
                    title: fetched.title || b.title,
                    artifactType: fetched.type || b.artifactType,
                    previewUrl: fetched.previewUrl || b.previewUrl,
                    downloadUrl: fetched.downloadUrl || b.downloadUrl,
                    autoValidation: fetched.autoValidation ?? b.autoValidation ?? null,
                  }
                : b,
            ),
          }));
          this.patch({ tree: syncedTree });
        }
        if (fetched.type === 'grade-sheet' || fetched.type === 'simulation' || fetched.type === 'attack-defense-scene') {
          this.announcePolite(`内容已更新至版本 v${payload.revisionNumber}`, true);
          return;
        }
        if (sidebarAlreadyOnThisArtifact || !this.state.canvas.isOpen) {
          const defaultMode = shouldDefaultOpenInPreview(fetched.type) ? 'preview' : undefined;
          void this.actions.openArtifactInCanvas(payload.artifactId, payload.revisionNumber, defaultMode);
        }
      });
      return;
    }

    this.patchCanvas({
      activeArtifactId: payload.artifactId,
      lastBoundArtifactId: payload.artifactId,
      activeRevisionNumber: payload.revisionNumber,
    });
    this.announcePolite(`画布已更新至版本 v${payload.revisionNumber}`, true);
    const defaultMode = shouldDefaultOpenInPreview(knownType) ? 'preview' : undefined;
    void this.actions.openArtifactInCanvas(payload.artifactId, payload.revisionNumber, defaultMode);
  }

  private handleStreamVerifyLint(payload: AnyRecord): void {
    const status = String(payload.status || 'PASS').toUpperCase() as SandboxVerifyReportView['status'];
    const checks: AnyRecord[] = Array.isArray(payload.checks) ? payload.checks : [];
    const lintStages = checks.map((c, idx) => ({
      id: String(c.id || `lint_${idx}`),
      stage: 'static_lint',
      title: String(c.message || c.id || '静态规范检查'),
      status: (String(c.status || 'PASS').toUpperCase() as SandboxVerifyReportView['stages'][number]['status']),
      detail: c.detail ? String(c.detail) : undefined,
    }));
    this.patchCanvas({
      verifyReport: {
        ...this.state.canvas.verifyReport,
        status: status === 'BLOCK' || status === 'FAIL' ? status : 'RUNNING',
        standardsDigest: payload.standardsDigest || this.state.canvas.verifyReport.standardsDigest,
        stages: lintStages.length > 0 ? lintStages : this.state.canvas.verifyReport.stages,
      },
    });
  }

  private handleStreamVerifySandboxResult(payload: AnyRecord): void {
    const rawStatus = String(payload.overallStatus ?? payload.status ?? 'IDLE').toUpperCase();
    const status: SandboxVerifyReportView['status'] =
      rawStatus === 'PASS' || rawStatus === 'WARN' || rawStatus === 'FAIL' || rawStatus === 'BLOCK' || rawStatus === 'RUNNING'
        ? rawStatus
        : rawStatus === 'ENVIRONMENT_UNAVAILABLE' || rawStatus === 'STATIC_ONLY'
          ? 'WARN'
          : 'IDLE';
    const rawStages: AnyRecord[] = Array.isArray(payload.stages)
      ? payload.stages
      : payload.stages && typeof payload.stages === 'object'
        ? Object.entries(payload.stages as Record<string, AnyRecord>).map(([stageKey, val]) => ({
            id: stageKey,
            stage: val?.stage || stageKey,
            ...(val && typeof val === 'object' ? val : { detail: String(val ?? '') }),
          }))
        : [];
    this.patchCanvas({
      verifyReport: {
        status,
        durationMs: typeof payload.durationMs === 'number' && payload.durationMs > 0 ? payload.durationMs : undefined,
        standardsDigest: payload.standardsDigest || this.state.canvas.verifyReport.standardsDigest,
        runtimeProfile: payload.runtimeProfile,
        stages: rawStages.map((s, idx) => {
          const stRaw = String(s.status || 'PENDING').toUpperCase();
          const stNorm: SandboxVerifyReportView['stages'][number]['status'] =
            stRaw === 'PASS' || stRaw === 'WARN' || stRaw === 'FAIL' || stRaw === 'BLOCK' || stRaw === 'RUNNING'
              ? stRaw
              : 'PENDING';
          return {
            id: String(s.id || s.stage || `stage_${idx}`),
            stage: String(s.stage || 'verify'),
            title: String(s.title || s.stage || `校验阶段 ${idx + 1}`),
            status: stNorm,
            detail: s.detail ? String(s.detail) : undefined,
            stdoutExcerpt: s.stdoutExcerpt ? String(s.stdoutExcerpt) : undefined,
            durationMs: typeof s.durationMs === 'number' && s.durationMs > 0 ? s.durationMs : undefined,
          };
        }),
        diagnosticPrompt: payload.diagnosticPrompt ?? null,
      },
    });
    if (status === 'PASS') {
      this.announcePolite('自动校验已通过', true);
    } else if (status === 'FAIL' || status === 'BLOCK') {
      this.announcePolite('自动校验发现待修复问题', true);
    }
  }

  private handleStreamAborted(payload: { turnMessageId: number | null; reason?: string }): void {
    const targetId = payload.turnMessageId ?? this.activeTempIds.assistantId ?? this.state.tree.activeLeafId;
    let nextTree = this.state.tree;
    if (targetId != null && nextTree.nodesById[targetId]) {
      nextTree = updateTreeMessageNode(nextTree, targetId, (node) => ({
        ...node,
        status: 'aborted',
        reasoningTrace: node.reasoningTrace
          ? {
              ...node.reasoningTrace,
              completedAtMs: Date.now(),
              collapsed: true,
            }
          : null,
      }));
    }
    const tid = this.state.activeThreadId;
    this.patch({
      tree: nextTree,
      isStreaming: false,
      busy: false,
      liveThreadIds: this.state.liveThreadIds.filter((idStr) => idStr !== tid),
    });
    this.announcePolite('生成已停止', true);
  }

  private handleStreamError(payload: {
    turnMessageId: number | null;
    code?: string;
    message: string;
    retryable?: boolean;
    retryAfterMs?: number;
  }): void {
    const targetId = payload.turnMessageId ?? this.activeTempIds.assistantId ?? this.state.tree.activeLeafId;
    let nextTree = this.state.tree;
    if (targetId != null && nextTree.nodesById[targetId]) {
      nextTree = updateTreeMessageNode(nextTree, targetId, (node) => ({
        ...node,
        status: 'failed',
        metadata: {
          ...node.metadata,
          streamError: payload,
        },
      }));
    }
    const tid = this.state.activeThreadId;
    this.patch({
      tree: nextTree,
      isStreaming: false,
      busy: false,
      error: payload.message,
      liveThreadIds: this.state.liveThreadIds.filter((idStr) => idStr !== tid),
    });
    this.announcePolite('生成遇到异常，可重试继续', true);
  }

  private autoCollapseSidebarIfCompactForCanvas(): void {
    if (this.state.viewportTier === 'desktop-compact' && this.state.sidebarOpen) {
      this.patch({ sidebarOpen: false, sidebarCollapsed: true });
    }
  }

  private async ensureActiveThread(initialTitle?: string): Promise<Thread> {
    if (this.state.activeThread) return this.state.activeThread;
    const title = (initialTitle || this.state.composer.text || '新的教学共创').trim().slice(0, 70) || '新的教学共创';
    const body: AnyRecord = {
      title,
      phase: 'COURSE_SETUP',
    };
    if (this.state.activeProjectDojoId != null) {
      body.dojoId = this.state.activeProjectDojoId;
    }
    if (this.state.activeProjectId) {
      body.projectId = this.state.activeProjectId;
    }
    const res = await api<AnyRecord>('/threads', {
      method: 'POST',
      body,
      key: key(),
    });
    const created: Thread = res.thread || res;
    this.patch({
      activeThread: created,
      mainView: 'chat',
      isProjectLanding: false,
      threads: [created, ...this.state.threads.filter((t) => t.id !== created.id)],
    });
    this.updateBrowserUrl(`?view=conversation&thread=${id(created.id)}`, true);
    return created;
  }

  private createActionsObject(): WorkbenchActions {
    const self = this;

    const selectThreadImpl = async (
      threadId: string,
      optionsOrMessageId?: number | { targetMessageId?: number | null; expandJobId?: string | null; navigate?: boolean },
    ) => {
      const options =
        typeof optionsOrMessageId === 'number'
          ? { targetMessageId: optionsOrMessageId }
          : optionsOrMessageId;
      self.streamController.disconnectLocalOnly();
      self.patch({
        loadingThread: true,
        mainView: 'chat',
        isProjectLanding: false,
        error: null,
        highlightedMessageId: options?.targetMessageId ?? null,
        autoExpandedJobId: options?.expandJobId ?? null,
        ...(self.state.isCompactViewport ? { sidebarOpen: false, sidebarCollapsed: true } : {}),
      });

      try {
        const res = await api<AnyRecord>(`/threads/${id(threadId)}`);
        const thread: Thread = res.thread || res;
        const rawMessages: ServerMessageRow[] = Array.isArray(thread.messages)
          ? (thread.messages as unknown as ServerMessageRow[])
          : [];

        let tree = buildConversationTree(
          thread.id,
          rawMessages,
          options?.targetMessageId ?? thread.activeLeafMessageId ?? null,
        );
        if (options?.targetMessageId != null) {
          tree = focusMessageInTree(tree, options.targetMessageId);
        }

        const matchedProject =
          self.state.projects.find(
            (p) =>
              (thread.projectId && p.id === thread.projectId) ||
              (thread.dojoId != null && p.dojoId === thread.dojoId),
          ) || null;

        const hasStreamingNode = resolveActivePath(tree).some((item) => item.node.status === 'streaming');
        const hasActiveJob =
          Array.isArray(thread.harnessJobs) &&
          thread.harnessJobs.some((j) => !['SUCCEEDED', 'FAILED', 'CANCELED'].includes(j.status));

        self.patch({
          activeThread: thread,
          tree,
          activeProjectId: matchedProject?.id ?? null,
          activeProjectDojoId: matchedProject?.dojoId ?? thread.dojoId ?? null,
          activeProject: matchedProject,
          isStreaming: hasStreamingNode || hasActiveJob,
          composer: {
            ...self.state.composer,
            pendingTurns: Array.isArray(thread.pendingTurns)
              ? thread.pendingTurns.map((pt) => ({
                  jobId: pt.jobId,
                  content: pt.content,
                  revision: pt.revision,
                  status: pt.status,
                  delivery: pt.delivery === 'next-step' ? 'next-step' : 'after-current',
                }))
              : [],
          },
        });

        self.loadScopeDraft(thread.id, matchedProject?.dojoId ?? thread.dojoId ?? null);
        self.scrollMachine.resetForThreadSwitch();

        if (options?.navigate !== false) {
          self.updateBrowserUrl(`?view=conversation&thread=${id(thread.id)}`, false);
        }

        if (hasStreamingNode || hasActiveJob) {
          void self.streamController.connectStream({
            threadId: thread.id,
            mode: 'resume',
            optimisticAssistantId: tree.activeLeafId,
          });
        }
      } catch (err) {
        self.patch({ error: err instanceof Error ? err.message : '加载会话失败' });
      } finally {
        self.patch({ loadingThread: false });
      }
    };

    const startNewChatImpl = (options?: { projectId?: string | null; dojoId?: number | null }) => {
      self.streamController.disconnectLocalOnly();
      const targetProject =
        options?.projectId != null || options?.dojoId != null
          ? self.state.projects.find(
              (p) =>
                (options.projectId && (p.id === options.projectId || p.referenceId === options.projectId)) ||
                (options.dojoId != null && p.dojoId === options.dojoId),
            ) || null
          : null;

      const emptyTree = createEmptyConversationTree(null);
      self.patch({
        activeThread: null,
        tree: emptyTree,
        mainView: 'chat',
        isProjectLanding: false,
        activeProjectId: targetProject?.id ?? null,
        activeProjectDojoId: targetProject?.dojoId ?? null,
        activeProject: targetProject,
        isStreaming: false,
        busy: false,
        error: null,
        focusedClassroomSessionId: null,
        highlightedMessageId: null,
        ...(self.state.isCompactViewport ? { sidebarOpen: false, sidebarCollapsed: true } : {}),
      });
      self.loadScopeDraft(null, targetProject?.dojoId ?? null);
      self.updateBrowserUrl('?view=conversation', false);
      if (typeof window !== 'undefined') {
        requestAnimationFrame(() => window.dispatchEvent(new Event('workbench-focus-composer')));
      }
    };

    const sendTurnImpl = async (options?: {
      content?: string;
      parentMessageId?: number | null;
      contextPills?: ContextPill[];
      activeSkill?: ActiveSkillCapsule | null;
      questionReply?: AnyRecord;
      planSourceMessageId?: number;
      blueprintItems?: AnyRecord[];
      regenerateStrategy?: string;
      extra?: AnyRecord;
    }) => {
      const text = String(options?.content ?? self.state.composer.text).trim();
      const pills = options?.contextPills ?? self.state.composer.contextPills;
      const skill = options?.activeSkill !== undefined ? options.activeSkill : self.state.composer.activeSkill;
      const uploads = self.state.composer.uploads;

      if (!text && uploads.length === 0 && !options?.questionReply && !options?.planSourceMessageId) {
        return;
      }

      const wasEmpty = self.state.visiblePath.length === 0;
      const thread = await self.ensureActiveThread(text);
      const parentId =
        options?.parentMessageId !== undefined ? options.parentMessageId : self.state.tree.activeLeafId;

      const tempUserId = --self.tempNodeIdSeq;
      const tempAssistantId = --self.tempNodeIdSeq;
      self.activeTempIds = { userId: tempUserId, assistantId: tempAssistantId };

      const nextTreeRaw = insertOptimisticTurnPair(
        self.state.tree.threadId === thread.id ? self.state.tree : createEmptyConversationTree(thread.id),
        {
          parentMessageId: parentId,
          userId: tempUserId,
          assistantId: tempAssistantId,
          userContent: text,
          contextPills: pills,
          uploads: uploads.length > 0 ? [...uploads] : undefined,
        },
      );
      const isLikelyDemoPrompt =
        skill?.artifactType === 'simulation' ||
        skill?.artifactType === 'attack-defense-scene' ||
        /(互动演示|三维演示|3d\s*仿真|交互式演示|动态演示|动态模拟|生成演示|就按这个执行|按这个执行|按这个生成|开始生成)/i.test(
          text,
        );
      const isLikelySlidePrompt = skill?.artifactType === 'slide-deck';
      const nextTree =
        isLikelyDemoPrompt || isLikelySlidePrompt
          ? updateTreeMessageNode(nextTreeRaw, tempAssistantId, (node) => ({
              ...node,
              liveProgress: {
                stage: 'understanding',
                label: isLikelyDemoPrompt ? '正在梳理演示脚本与交互设计…' : '正在规划互动课件结构…',
                percent: 8,
                stepIndex: 1,
                stepTotal: 4,
                artifactType: isLikelyDemoPrompt ? 'simulation' : 'slide-deck',
                startedAt: Date.now(),
              },
            }))
          : nextTreeRaw;

      self.patch({
        tree: nextTree,
        isStreaming: true,
        busy: true,
        mainView: 'chat',
        isProjectLanding: false,
        error: null,
        composerFlipTick: wasEmpty ? self.state.composerFlipTick + 1 : self.state.composerFlipTick,
      });

      const isFromComposer =
        options?.content === undefined ||
        (options?.parentMessageId === undefined &&
          !options?.questionReply &&
          !options?.planSourceMessageId &&
          !options?.regenerateStrategy &&
          (text === self.state.composer.text.trim() ||
            (self.state.composer.text.trim() === '' && self.state.composer.uploads.length > 0)));
      if (isFromComposer) {
        self.patchComposer({ text: '', uploads: [] }, true);
        self.draftVault.clear(DraftVault.makeScopeKey(thread.id, self.state.activeProjectDojoId));
      }

      const sourceRefs: Array<{ type: string; id: string; version?: number }> = [];
      for (const pill of pills) {
        if (pill.kind === 'material' || pill.kind === 'library-item') {
          sourceRefs.push({
            type: pill.kind,
            id: pill.id,
            ...(pill.version !== undefined ? { version: pill.version } : {}),
          });
        }
      }
      for (const u of uploads) {
        if (u.materialId && !sourceRefs.some((s) => s.id === u.materialId)) {
          sourceRefs.push({ type: 'material', id: u.materialId });
        }
      }

      const implicitMode = resolveImplicitExecutionMode({
        text,
        contextPills: pills,
        uploads,
        activeSkill: skill,
      });

      const hasGradingUploads = uploads.some(
        (u) =>
          u.gradingKind === 'student_submissions_archive' ||
          u.gradingKind === 'gradebook_sheet',
      );

      const body: TurnStreamRequestBody = {
        content: text,
        parentMessageId: parentId && parentId > 0 ? parentId : null,
        sourceRefs,
        contextPills: pills,
        artifactType: skill?.artifactType || 'auto',
        learningPattern: skill?.learningPattern || '',
        executionMode: implicitMode.executionMode,
        materialQuestion: implicitMode.materialQuestion,
        skills: skill?.builtinName ? [skill.builtinName] : skill ? [skill.id] : [],
        model: self.state.selectedModel,
        ...(self.state.activeIntent === 'grading' || hasGradingUploads ? { intent: 'grading' } : {}),
        ...(options?.questionReply ? { questionReply: options.questionReply } : {}),
        ...(options?.planSourceMessageId ? { planSourceMessageId: options.planSourceMessageId } : {}),
        ...(options?.blueprintItems ? { blueprintItems: options.blueprintItems } : {}),
        ...(options?.regenerateStrategy ? { regenerateStrategy: options.regenerateStrategy } : {}),
        ...(options?.extra || {}),
      };

      void self.streamController.connectStream({
        threadId: thread.id,
        mode: 'new-turn',
        body,
        idempotencyKey: key(),
        optimisticAssistantId: tempAssistantId,
      });
    };

    const cacheArtifactRevision = (hydratedArtifact: Artifact, requestedRev?: number) => {
      const resolvedRev = Number(
        requestedRev ?? hydratedArtifact.revision?.revision ?? hydratedArtifact.currentRevision ?? 1,
      );
      const revKey = `${hydratedArtifact.id}@v${resolvedRev}`;
      const existingLatest = self.state.artifactDetails[hydratedArtifact.id];
      const existingLatestRev = Number(existingLatest?.revision?.revision ?? existingLatest?.currentRevision ?? 0);
      const nextDetails: Record<string, Artifact> = {
        ...self.state.artifactDetails,
        [revKey]: hydratedArtifact,
      };
      if (!existingLatest || resolvedRev >= existingLatestRev) {
        nextDetails[hydratedArtifact.id] = hydratedArtifact;
      }

      const nextArtifacts = self.state.artifacts.some((a) => a.id === hydratedArtifact.id)
        ? self.state.artifacts.map((a) => (a.id === hydratedArtifact.id ? hydratedArtifact : a))
        : [hydratedArtifact, ...self.state.artifacts];

      self.patch({
        artifactDetails: nextDetails,
        artifacts: nextArtifacts,
      });

      if (self.state.canvas.isOpen && self.state.canvas.activeArtifactId === hydratedArtifact.id) {
        const virtualFiles = serializeArtifactToVirtualFiles(hydratedArtifact);
        const pluginId = resolveCanvasPluginId(hydratedArtifact.type);
        self.patchCanvas({
          artifact: hydratedArtifact,
          activeRevisionNumber: resolvedRev,
          revisions: Array.isArray(hydratedArtifact.revisions)
            ? hydratedArtifact.revisions
            : self.state.canvas.revisions,
          pluginId,
          virtualFiles,
          activeFilePath: virtualFiles[0]?.path || self.state.canvas.activeFilePath,
          isDirty: false,
          isReadonlyCourse: Boolean(hydratedArtifact.readonlyCourse),
        });
      }
    };

    const fetchArtifactRevisionImpl = async (
      artifactId: string,
      revisionNumber?: number,
    ): Promise<Artifact | null> => {
      try {
        const query = revisionNumber ? `?revision=${revisionNumber}` : '';
        const res = await api<AnyRecord>(`/artifacts/${id(artifactId)}${query}`);
        const artifact: Artifact = res.artifact || res;
        let revData = artifact.revision;
        if (revisionNumber && Number(revData?.revision ?? artifact.currentRevision) !== revisionNumber) {
          const revRes = await api<AnyRecord>(
            `/artifacts/${id(artifactId)}/revisions/${revisionNumber}`,
          ).catch(() => null);
          if (revRes?.revision) revData = revRes.revision;
        }
        const hydratedArtifact: Artifact = revData ? { ...artifact, revision: revData } : artifact;
        cacheArtifactRevision(hydratedArtifact, revisionNumber);
        return hydratedArtifact;
      } catch {
        return null;
      }
    };

    const openArtifactImpl = async (
      artifactId: string,
      revisionNumber?: number,
      viewMode?: CanvasViewMode,
      selectedStudentNumber?: string | null,
    ) => {
      self.autoCollapseSidebarIfCompactForCanvas();
      self.patchCanvas({
        isOpen: true,
        targetKind: 'artifact',
        activeArtifactId: artifactId,
        lastBoundArtifactId: artifactId,
        selectedFile: null,
        selectedMaterial: null,
        ...(selectedStudentNumber !== undefined ? { selectedGradeStudentNumber: selectedStudentNumber } : {}),
        ...(viewMode ? { viewMode } : {}),
      });

      try {
        const query = revisionNumber ? `?revision=${revisionNumber}` : '';
        const res = await api<AnyRecord>(`/artifacts/${id(artifactId)}${query}`);
        const artifact: Artifact = res.artifact || res;
        let revData = artifact.revision;
        if (revisionNumber && Number(revData?.revision ?? artifact.currentRevision) !== revisionNumber) {
          const revRes = await api<AnyRecord>(
            `/artifacts/${id(artifactId)}/revisions/${revisionNumber}`,
          ).catch(() => null);
          if (revRes?.revision) revData = revRes.revision;
        }
        const hydratedArtifact: Artifact = revData ? { ...artifact, revision: revData } : artifact;
        const virtualFiles = serializeArtifactToVirtualFiles(hydratedArtifact);
        const pluginId = resolveCanvasPluginId(hydratedArtifact.type);
        const resolvedRev = Number(
          revisionNumber ?? hydratedArtifact.revision?.revision ?? hydratedArtifact.currentRevision ?? 1,
        );
        const nextDetails = {
          ...self.state.artifactDetails,
          [artifactId]: hydratedArtifact,
          [`${artifactId}@v${resolvedRev}`]: hydratedArtifact,
        };

        self.patch({
          artifactDetails: nextDetails,
          artifacts: self.state.artifacts.some((a) => a.id === artifactId)
            ? self.state.artifacts.map((a) => (a.id === artifactId ? hydratedArtifact : a))
            : [hydratedArtifact, ...self.state.artifacts],
        });

        const resolvedViewMode: CanvasViewMode =
          viewMode === 'edit' || viewMode === 'preview'
            ? viewMode
            : shouldDefaultOpenInPreview(hydratedArtifact.type)
              ? 'preview'
              : 'edit';
        const resolvedPreviewUrl =
          typeof hydratedArtifact.previewUrl === 'string' && hydratedArtifact.previewUrl.trim()
            ? hydratedArtifact.previewUrl.trim()
            : typeof hydratedArtifact.revision?.previewUrl === 'string' && hydratedArtifact.revision.previewUrl.trim()
              ? hydratedArtifact.revision.previewUrl.trim()
              : shouldDefaultOpenInPreview(hydratedArtifact.type)
                ? resolveArtifactPreviewUrl(hydratedArtifact, resolvedRev)
                : null;

        self.patchCanvas({
          isOpen: true,
          targetKind: 'artifact',
          activeArtifactId: artifactId,
          lastBoundArtifactId: artifactId,
          activeRevisionNumber: resolvedRev,
          artifact: hydratedArtifact,
          revisions: Array.isArray(hydratedArtifact.revisions) ? hydratedArtifact.revisions : [],
          pluginId,
          viewMode: resolvedViewMode,
          previewUrl: resolvedPreviewUrl,
          virtualFiles,
          activeFilePath: virtualFiles[0]?.path || 'content.md',
          isDirty: false,
          isReadonlyCourse: Boolean(hydratedArtifact.readonlyCourse),
          streamingPatch: null,
        });
      } catch (err) {
        self.patch({ error: err instanceof Error ? err.message : '加载画布产物失败' });
      }
    };

    const checkoutRevisionImpl = async (artifactIdOrRev: string | number, maybeRev?: number) => {
      const artifactId =
        typeof artifactIdOrRev === 'string'
          ? artifactIdOrRev
          : self.state.canvas.activeArtifactId;
      const rev = typeof artifactIdOrRev === 'number' ? artifactIdOrRev : maybeRev;
      if (!artifactId || !rev) return;
      await openArtifactImpl(artifactId, rev);
    };

    const switchBranchImpl = (parentId: number | null, nextIndex: number) => {
      const { nextTree } = switchBranchByParent(self.state.tree, parentId, nextIndex, {
        preferredArtifactId: self.state.canvas.activeArtifactId,
        onSyncArtifact: (binding) => {
          if (self.state.canvas.isOpen) {
            void openArtifactImpl(binding.artifactId, binding.revisionNumber);
          }
        },
      });
      self.patch({ tree: nextTree });
      if (self.state.activeThreadId && nextTree.activeLeafId && nextTree.activeLeafId > 0) {
        void api(`/threads/${id(self.state.activeThreadId)}`, {
          method: 'PATCH',
          body: { activeLeafMessageId: nextTree.activeLeafId },
        }).catch(() => {});
      }
    };

    const stepBranchImpl = (messageId: number, delta: -1 | 1) => {
      const { nextTree } = switchMessageBranch(self.state.tree, messageId, delta, {
        preferredArtifactId: self.state.canvas.activeArtifactId,
        onSyncArtifact: (binding) => {
          if (self.state.canvas.isOpen) {
            void openArtifactImpl(binding.artifactId, binding.revisionNumber);
          }
        },
      });
      self.patch({ tree: nextTree });
      if (self.state.activeThreadId && nextTree.activeLeafId && nextTree.activeLeafId > 0) {
        void api(`/threads/${id(self.state.activeThreadId)}`, {
          method: 'PATCH',
          body: { activeLeafMessageId: nextTree.activeLeafId },
        }).catch(() => {});
      }
    };

    const uploadSingleFile = async (file: File, dojoIdOverride?: number | null) => {
      const tempId = key();
      const isImage = file.type.startsWith('image/');
      const isGradingCandidate = isGradingUploadCandidate(file.name);
      const isArchive = isArchiveUploadFilename(file.name);
      const thumbnailUrl = isImage && typeof URL !== 'undefined' ? URL.createObjectURL(file) : undefined;
      const targetDojo = dojoIdOverride ?? self.state.activeProjectDojoId;

      if (isGradingCandidate) {
        const stageForm = new FormData();
        stageForm.set('file', file);
        if (targetDojo != null) stageForm.set('dojoId', String(targetDojo));
        if (self.state.activeThreadId) stageForm.set('threadId', self.state.activeThreadId);

        const { promise, abort } = uploadWithProgress<AnyRecord>('/grading/uploads/stage', stageForm, (pct) => {
          self.patchComposer(
            {
              uploads: self.state.composer.uploads.map((u) =>
                u.id === tempId ? { ...u, progress: pct } : u,
              ),
            },
            false,
          );
        });

        self.patchComposer(
          {
            uploads: [
              ...self.state.composer.uploads,
              {
                id: tempId,
                name: file.name,
                mimeType: file.type,
                size: file.size,
                progress: 5,
                state: 'uploading',
                isArchive,
                abort,
              },
            ],
          },
          false,
        );

        try {
          const staged = await promise;
          const badge = resolveStagingUploadBadge(staged, file.name);
          const stagedMaterialId = staged?.materialId
            ? String(staged.materialId)
            : staged?.material?.id
              ? String(staged.material.id)
              : undefined;

          if (badge.kind === 'ctf_package') {
            const inspected = await actions.inspectArchive(file);
            self.patchComposer(
              {
                uploads: self.state.composer.uploads.map((u) =>
                  u.id === tempId
                    ? {
                        ...u,
                        materialId: stagedMaterialId,
                        progress: 100,
                        state: 'ready',
                        isArchive: true,
                        gradingKind: 'ctf_package',
                        archiveTree: inspected.files || inspected.tree || [],
                        archivePackage: inspected.package || inspected,
                        abort: undefined,
                      }
                    : u,
                ),
              },
              false,
            );
            return;
          }

          self.patchComposer(
            {
              uploads: self.state.composer.uploads.map((u) =>
                u.id === tempId
                  ? {
                      ...u,
                      materialId: stagedMaterialId,
                      progress: 100,
                      state: 'ready',
                      isArchive: isArchive || badge.kind === 'student_submissions_archive',
                      gradingKind: badge.kind || undefined,
                      summaryLabel: badge.summaryLabel,
                      studentCount: badge.studentCount,
                      unitCount: badge.unitCount,
                      inferredAssignmentKey: staged?.inferredAssignmentKey
                        ? String(staged.inferredAssignmentKey)
                        : undefined,
                      abort: undefined,
                    }
                  : u,
              ),
            },
            false,
          );
          return;
        } catch (err) {
          if (err instanceof ApiError && err.code === 'UPLOAD_ABORTED') {
            self.patchComposer(
              { uploads: self.state.composer.uploads.filter((u) => u.id !== tempId) },
              false,
            );
            return;
          }
          if (err instanceof ApiError && (err.status === 404 || err.status === 405) && isArchive) {
            try {
              const inspected = await actions.inspectArchive(file);
              self.patchComposer(
                {
                  uploads: self.state.composer.uploads.map((u) =>
                    u.id === tempId
                      ? {
                          ...u,
                          progress: 100,
                          state: 'ready',
                          isArchive: true,
                          archiveTree: inspected.files || inspected.tree || [],
                          archivePackage: inspected.package || inspected,
                          abort: undefined,
                        }
                      : u,
                  ),
                },
                false,
              );
              return;
            } catch (fallbackErr) {
              self.patchComposer(
                {
                  uploads: self.state.composer.uploads.map((u) =>
                    u.id === tempId
                      ? {
                          ...u,
                          state: 'error',
                          error: fallbackErr instanceof Error ? fallbackErr.message : '压缩包解析失败',
                          abort: undefined,
                        }
                      : u,
                  ),
                },
                false,
              );
              return;
            }
          }
          self.patchComposer(
            {
              uploads: self.state.composer.uploads.map((u) =>
                u.id === tempId
                  ? { ...u, state: 'error', error: err instanceof Error ? err.message : '文件解析失败', abort: undefined }
                  : u,
              ),
            },
            false,
          );
          return;
        }
      }

      const form = new FormData();
      form.set('file', file);
      if (self.state.activeThreadId) form.set('threadId', self.state.activeThreadId);
      if (targetDojo != null) form.set('dojoId', String(targetDojo));
      form.set('conversationUpload', '1');
      form.set('stageOnly', '1');

      const { promise, abort } = uploadWithProgress<AnyRecord>('/materials', form, (pct) => {
        self.patchComposer(
          {
            uploads: self.state.composer.uploads.map((u) =>
              u.id === tempId ? { ...u, progress: pct } : u,
            ),
          },
          false,
        );
      });

      self.patchComposer(
        {
          uploads: [
            ...self.state.composer.uploads,
            {
              id: tempId,
              name: file.name,
              mimeType: file.type,
              size: file.size,
              progress: 5,
              state: 'uploading',
              thumbnailUrl,
              abort,
            },
          ],
        },
        false,
      );

      try {
        const res = await promise;
        const materialId = String(res.materialId || res.material?.id || res.id || '');
        self.patchComposer(
          {
            uploads: self.state.composer.uploads.map((u) =>
              u.id === tempId
                ? {
                    ...u,
                    materialId: materialId || undefined,
                    progress: 100,
                    state: res.indexStatus === 'READY' ? 'ready' : 'indexing',
                    abort: undefined,
                  }
                : u,
            ),
          },
          false,
        );
      } catch (err) {
        if (err instanceof ApiError && err.code === 'UPLOAD_ABORTED') {
          self.patchComposer(
            { uploads: self.state.composer.uploads.filter((u) => u.id !== tempId) },
            false,
          );
          return;
        }
        self.patchComposer(
          {
            uploads: self.state.composer.uploads.map((u) =>
              u.id === tempId
                ? { ...u, state: 'error', error: err instanceof Error ? err.message : '上传失败', abort: undefined }
                : u,
            ),
          },
          false,
        );
      }
    };

    const actions: WorkbenchActions = {
      boot: () => self.boot(),
      dispose: () => self.dispose(),

      toggleSidebar: (forceOpen?: boolean) => {
        const nextOpen = forceOpen !== undefined ? forceOpen : !self.state.sidebarOpen;
        self.patch({ sidebarOpen: nextOpen, sidebarCollapsed: !nextOpen });
        if (!self.state.isCompactViewport) {
          self.storage.set('v4SidebarCollapsed', !nextOpen);
        }
      },
      setSidebarOpen: (open: boolean) => actions.toggleSidebar(open),
      setSidebarCollapsed: (collapsed: boolean) => actions.toggleSidebar(!collapsed),
      setViewportWidth: (widthPx: number) => {
        const nextTier = resolveViewportTier(widthPx);
        const nextCompact = nextTier === 'tablet' || nextTier === 'mobile';
        const prevCompact = self.state.isCompactViewport;
        let nextSidebarOpen = self.state.sidebarOpen;
        if (nextCompact && !prevCompact) {
          nextSidebarOpen = false;
        } else if (!nextCompact && prevCompact) {
          nextSidebarOpen = !self.storage.value<boolean>('v4SidebarCollapsed', false);
        }
        if (nextTier === 'desktop-compact' && self.state.canvas.isOpen) {
          nextSidebarOpen = false;
        }
        self.patch({
          viewportTier: nextTier,
          isCompactViewport: nextCompact,
          sidebarOpen: nextSidebarOpen,
          sidebarCollapsed: !nextSidebarOpen,
        });
      },
      setHeaderScrolled: (scrolled: boolean) => {
        if (self.state.headerScrolled !== scrolled) self.patch({ headerScrolled: scrolled });
      },
      setModelPreference: (pref: 'general-cocreate' | 'strict-lab-engineering') => {
        self.patch({
          modelPreference: pref,
          selectedModel: pref === 'strict-lab-engineering' ? 'deepseek-v4.1-reasoner' : 'deepseek-v4.1-flash',
        });
      },
      setSelectedModel: (modelId: string) => self.patch({ selectedModel: modelId }),
      exitPreview: async () => {
        const headers: Record<string, string> = {
          Accept: 'application/json',
          'Content-Type': 'application/json',
        };
        const nonce = typeof window !== 'undefined' ? (window as any).init?.csrfNonce : '';
        if (nonce) headers['CSRF-Token'] = nonce;
        await fetch(PREVIEW_ENDPOINT, {
          method: 'POST',
          credentials: 'same-origin',
          headers,
          body: JSON.stringify({ active: false }),
        });
        if (typeof document !== 'undefined') {
          document.documentElement.removeAttribute('data-xj-preview');
        }
        self.shortcutManager.broadcast({ type: 'mirror.preview.toggled', previewActive: false });
        self.patch({ previewActive: false, previewScopeMismatch: false, notice: '已退出学生视角预览，可继续保存教研内容' });
      },

      startNewChat: startNewChatImpl,
      newThread: () => startNewChatImpl(),
      activateThread: selectThreadImpl,
      selectThread: selectThreadImpl,
      activate: selectThreadImpl,
      refreshActiveThread: async () => {
        if (!self.state.activeThreadId) return;
        const res = await api<AnyRecord>(`/threads/${id(self.state.activeThreadId)}`);
        const thread: Thread = res.thread || res;
        const rawMessages: ServerMessageRow[] = Array.isArray(thread.messages)
          ? (thread.messages as unknown as ServerMessageRow[])
          : [];
        const tree = buildConversationTree(
          thread.id,
          rawMessages,
          self.state.tree.activeLeafId ?? thread.activeLeafMessageId ?? null,
        );
        self.patch({ activeThread: thread, tree });
      },

      loadThreads: async (options?: { reset?: boolean; projectId?: string | null; dojoId?: number | null }) => {
        const offset = options?.reset ? 0 : self.threadOffset;
        const q = new URLSearchParams({
          limit: String(self.threadPageSize),
          offset: String(offset),
          view: 'active',
        });
        if (options?.projectId) q.set('projectId', options.projectId);
        if (options?.dojoId != null) q.set('dojoId', String(options.dojoId));
        const res = await api<AnyRecord>(`/threads?${q.toString()}`);
        const incoming: Thread[] = Array.isArray(res.threads) ? res.threads : [];
        const merged = options?.reset
          ? incoming
          : [...self.state.threads, ...incoming.filter((t) => !self.state.threads.some((e) => e.id === t.id))];
        self.threadOffset = merged.length;
        self.patch({
          threads: merged,
          hasMoreThreads: incoming.length >= self.threadPageSize,
        });
      },

      loadMoreThreads: async () => {
        if (self.state.threadsLoadingMore || !self.state.hasMoreThreads) return;
        self.patch({ threadsLoadingMore: true });
        try {
          await actions.loadThreads({ reset: false });
        } finally {
          self.patch({ threadsLoadingMore: false });
        }
      },

      startInlineRenameThread: (threadId: string | null) => self.patch({ renamingThreadId: threadId }),

      renameThread: async (threadId: string, nextTitle: string) => {
        const trimmed = nextTitle.trim();
        self.patch({ renamingThreadId: null });
        if (!trimmed) return;
        const prevThreads = self.state.threads;
        self.patch({
          threads: self.state.threads.map((t) => (t.id === threadId ? { ...t, title: trimmed } : t)),
          activeThread:
            self.state.activeThread?.id === threadId
              ? { ...self.state.activeThread, title: trimmed }
              : self.state.activeThread,
        });
        try {
          await api(`/threads/${id(threadId)}`, { method: 'PATCH', body: { title: trimmed } });
        } catch (err) {
          self.patch({ threads: prevThreads, error: err instanceof Error ? err.message : '重命名失败' });
        }
      },

      togglePinThread: async (threadId: string, pinned?: boolean) => {
        const target = self.state.threads.find((t) => t.id === threadId);
        const nextPinned = pinned !== undefined ? pinned : !target?.pinned;
        self.patch({
          threads: self.state.threads.map((t) => (t.id === threadId ? { ...t, pinned: nextPinned } : t)),
        });
        await api(`/threads/${id(threadId)}`, { method: 'PATCH', body: { pinned: nextPinned } }).catch(() => {});
      },
      pinThread: (threadId: string, pinned: boolean) => actions.togglePinThread(threadId, pinned),

      moveThreadToProject: async (threadId: string, dojoId: number | null, projectId?: string | null) => {
        const matchedProject =
          self.state.projects.find(
            (p) => (projectId && p.id === projectId) || (dojoId != null && p.dojoId === dojoId),
          ) || null;
        const resolvedDojo = matchedProject?.dojoId ?? dojoId;
        const resolvedProj = matchedProject?.id ?? projectId ?? null;

        self.patch({
          threads: self.state.threads.map((t) =>
            t.id === threadId ? { ...t, dojoId: resolvedDojo, projectId: resolvedProj } : t,
          ),
          activeThread:
            self.state.activeThread?.id === threadId
              ? { ...self.state.activeThread, dojoId: resolvedDojo, projectId: resolvedProj }
              : self.state.activeThread,
        });
        await api(`/threads/${id(threadId)}`, {
          method: 'PATCH',
          body: { dojoId: resolvedDojo, projectId: resolvedProj },
        }).catch(() => {});
      },

      archiveThread: async (threadId: string, titleOverride?: string) => {
        const target = self.state.threads.find((t) => t.id === threadId);
        const title = titleOverride || target?.title || '未命名对话';
        self.patch({
          threads: self.state.threads.filter((t) => t.id !== threadId),
          archiveUndoToast: { threadId, title, expiresAt: Date.now() + 5000 },
        });
        if (self.state.activeThreadId === threadId) {
          startNewChatImpl();
        }
        if (self.archiveUndoTimer) clearTimeout(self.archiveUndoTimer);
        self.archiveUndoTimer = setTimeout(() => {
          if (self.state.archiveUndoToast?.threadId === threadId) {
            self.patch({ archiveUndoToast: null });
          }
        }, 5000);
        await api(`/threads/${id(threadId)}`, { method: 'PATCH', body: { archived: true } }).catch(() => {});
        self.shortcutManager.broadcast({ type: 'threads.archived', threadId });
      },

      undoArchiveThread: async (threadIdOverride?: string) => {
        const targetId = threadIdOverride || self.state.archiveUndoToast?.threadId;
        if (!targetId) return;
        if (self.archiveUndoTimer) clearTimeout(self.archiveUndoTimer);
        self.patch({ archiveUndoToast: null });
        await actions.restoreArchivedThread(targetId);
      },

      restoreArchivedThread: async (threadId: string) => {
        await api(`/threads/${id(threadId)}`, { method: 'PATCH', body: { archived: false } });
        self.shortcutManager.broadcast({ type: 'threads.restored', threadId });
        await Promise.all([actions.loadThreads({ reset: true }), actions.loadArchivedThreads()]);
      },
      unarchiveThread: (threadId: string) => actions.restoreArchivedThread(threadId),

      requestDeleteThread: (threadId: string, titleOverride?: string) => {
        const target = self.state.threads.find((t) => t.id === threadId);
        self.patch({
          deleteConfirmThread: { id: threadId, title: titleOverride || target?.title || '此对话' },
          activeModal: 'delete-thread',
          modalPayload: { threadId, title: titleOverride || target?.title || '此对话' },
        });
      },

      deleteThread: async (threadId: string) => {
        await api(`/threads/${id(threadId)}`, { method: 'DELETE', body: { confirmed: true } });
        self.shortcutManager.broadcast({ type: 'threads.deleted', threadId });
        self.patch({
          threads: self.state.threads.filter((t) => t.id !== threadId),
          archivedThreads: self.state.archivedThreads.filter((t) => t.id !== threadId),
          deleteConfirmThread: null,
          activeModal: self.state.activeModal === 'delete-thread' ? null : self.state.activeModal,
        });
        if (self.state.activeThreadId === threadId) {
          startNewChatImpl();
        }
      },

      loadProjects: async () => {
        const res = await api<AnyRecord>('/projects');
        const teacherDojos: AnyRecord[] = Array.isArray(self.state.context.teacherDojos)
          ? self.state.context.teacherDojos
          : [];
        const projects = mapRawProjects(Array.isArray(res.projects) ? res.projects : [], teacherDojos);
        self.patch({ projects });
      },

      selectProject: async (projectIdOrRef: string | number | null, dojoIdOverride?: number | null) => {
        if (projectIdOrRef === null) {
          startNewChatImpl();
          return;
        }
        const matched =
          self.state.projects.find(
            (p) =>
              p.id === String(projectIdOrRef) ||
              p.referenceId === String(projectIdOrRef) ||
              (dojoIdOverride != null && p.dojoId === dojoIdOverride) ||
              String(p.dojoId) === String(projectIdOrRef),
          ) || null;

        self.streamController.disconnectLocalOnly();
        self.patch({
          mainView: 'project-landing',
          isProjectLanding: true,
          activeThread: null,
          tree: createEmptyConversationTree(null),
          activeProjectId: matched?.id ?? String(projectIdOrRef),
          activeProjectDojoId: matched?.dojoId ?? dojoIdOverride ?? null,
          activeProject: matched,
          ...(self.state.isCompactViewport ? { sidebarOpen: false, sidebarCollapsed: true } : {}),
        });
        self.loadScopeDraft(null, matched?.dojoId ?? dojoIdOverride ?? null);

        const ref = matched?.referenceId || String(dojoIdOverride ?? projectIdOrRef);
        try {
          const detail = await api<AnyRecord>(`/projects/${id(ref)}`);
          const projData = detail.project || detail;
          const updated: CourseProjectItem = {
            ...(matched || {
              id: String(projData.id || `proj_${ref}`),
              dojoId: Number(projData.dojoId || dojoIdOverride || 0),
              referenceId: String(projData.referenceId || ref),
              name: String(projData.name || projData.title || ref),
              iconColor: '#10a37f',
              customInstructions: '',
              pinnedMaterialIds: [],
              modules: [],
              lockedStandards: [],
            }),
            customInstructions: String(projData.customInstructions ?? matched?.customInstructions ?? ''),
            iconColor: String(projData.iconColor || projData.accentColor || matched?.iconColor || '#10a37f'),
            lockedStandards: Array.isArray(detail.lockedStandards || projData.lockedStandards)
              ? detail.lockedStandards || projData.lockedStandards
              : matched?.lockedStandards || [],
            standardsDigest: detail.standardsDigest || projData.standardsDigest || matched?.standardsDigest,
            materialCount: Array.isArray(detail.materials) ? detail.materials.length : matched?.materialCount,
          };
          self.patch({
            activeProject: updated,
            projects: self.state.projects.map((p) => (p.dojoId === updated.dojoId ? updated : p)),
            ...(Array.isArray(detail.materials) ? { materials: detail.materials } : {}),
          });
        } catch {
          void 0;
        }
      },
      openProject: (projectId: string) => actions.selectProject(projectId),

      toggleProjectExpand: (projectId: string) => {
        const exists = self.state.expandedProjectIds.includes(projectId);
        self.patch({
          expandedProjectIds: exists
            ? self.state.expandedProjectIds.filter((idStr) => idStr !== projectId)
            : [...self.state.expandedProjectIds, projectId],
        });
      },

      createProject: async (input: { name?: string; title?: string; dojoId?: number | null; iconColor?: string }) => {
        const title = (input.title || input.name || '').trim();
        if (!title) return null;
        const res = await api<AnyRecord>('/projects', {
          method: 'POST',
          body: { title, dojoId: input.dojoId ?? null, iconColor: input.iconColor || '#10a37f' },
          key: key(),
        });
        await actions.loadProjects();
        return res.project || res;
      },

      updateProject: async (projectIdOrRef: string | number, patchBody: AnyRecord) => {
        await api(`/projects/${id(String(projectIdOrRef))}`, {
          method: 'PATCH',
          body: patchBody,
        });
        self.patch({
          projects: self.state.projects.map((p) =>
            p.id === String(projectIdOrRef) || p.referenceId === String(projectIdOrRef)
              ? { ...p, ...patchBody }
              : p,
          ),
          activeProject:
            self.state.activeProject &&
            (self.state.activeProject.id === String(projectIdOrRef) ||
              self.state.activeProject.referenceId === String(projectIdOrRef))
              ? { ...self.state.activeProject, ...patchBody }
              : self.state.activeProject,
        });
      },

      updateProjectInstructions: async (projectIdOrRef: string | number, customInstructions: string) => {
        await actions.updateProject(projectIdOrRef, { customInstructions });
      },

      uploadProjectMaterial: async (dojoId: number, file: File) => {
        await uploadSingleFile(file, dojoId);
      },

      uploadProjectMaterials: async (files: File[], dojoId?: number | null) => {
        for (const f of files) {
          await uploadSingleFile(f, dojoId ?? self.state.activeProjectDojoId);
        }
      },

      removeProjectMaterial: async (materialId: string) => {
        await api(`/materials/${id(materialId)}`, { method: 'DELETE' });
        self.patch({
          materials: self.state.materials.filter((m) => String(m.id) !== materialId),
        });
      },

      retryMaterialIndex: async (materialId: string) => {
        await api(`/materials/${id(materialId)}/retry`, { method: 'POST', body: {} });
      },

      switchBranch: switchBranchImpl,
      switchMessageBranch: stepBranchImpl,

      editAndBranch: async (messageId: number, newContent: string, pills?: ContextPill[]) => {
        const target = self.state.tree.nodesById[messageId];
        if (!target) return;
        await sendTurnImpl({
          content: newContent,
          parentMessageId: target.parentId,
          contextPills: pills ?? target.contextPills,
        });
      },

      regenerateTurn: async (assistantId: number, strategy?: string) => {
        const assistantNode = self.state.tree.nodesById[assistantId];
        if (!assistantNode || assistantNode.parentId === null) return;
        const userNode = self.state.tree.nodesById[assistantNode.parentId];
        if (!userNode || !self.state.activeThreadId) return;

        const tempAssistantId = --self.tempNodeIdSeq;
        self.activeTempIds = { userId: userNode.id, assistantId: tempAssistantId };
        const nextTree = insertOptimisticAssistantBranch(self.state.tree, {
          parentUserMessageId: userNode.id,
          assistantId: tempAssistantId,
        });
        self.patch({ tree: nextTree, isStreaming: true, busy: true, error: null });

        void self.streamController.connectStream({
          threadId: self.state.activeThreadId,
          mode: 'new-turn',
          body: {
            content: userNode.content,
            parentMessageId: userNode.id,
            regenerateStrategy: strategy,
            baseArtifactRevision: self.state.canvas.activeRevisionNumber,
            model: self.state.selectedModel,
          },
          idempotencyKey: key(),
          optimisticAssistantId: tempAssistantId,
        });
      },

      forkToNewChat: async (messageId?: number) => {
        const tid = self.state.activeThreadId;
        if (!tid) return;
        const res = await api<AnyRecord>(`/threads/${id(tid)}/fork`, {
          method: 'POST',
          body: messageId ? { sourceMessageId: messageId } : {},
          key: key(),
        });
        const forked: Thread = res.thread || res;
        await actions.loadThreads({ reset: true });
        if (forked?.id) {
          await selectThreadImpl(forked.id);
          self.patch({ notice: '已在新对话中创建分支。' });
        }
      },

      sendTurn: sendTurnImpl,

      stopGeneration: async () => {
        await self.streamController.stopActiveGeneration(self.state.activeThreadId ?? undefined);
      },

      setReplyFeedback: async (messageId: number, value: 'positive' | 'negative' | null) => {
        const tid = self.state.activeThreadId;
        if (!tid) return;
        const nextTree = updateTreeMessageNode(self.state.tree, messageId, (n) => ({
          ...n,
          feedback: value,
        }));
        self.patch({ tree: nextTree });
        await api(`/threads/${id(tid)}/messages/${messageId}/feedback`, {
          method: 'PATCH',
          body: { value },
        }).catch(() => {});
      },

      toggleReasoningCollapse: (messageId: number, collapsed?: boolean) => {
        const nextTree = updateTreeMessageNode(self.state.tree, messageId, (n) =>
          n.reasoningTrace
            ? {
                ...n,
                reasoningTrace: {
                  ...n.reasoningTrace,
                  collapsed: collapsed !== undefined ? collapsed : !n.reasoningTrace.collapsed,
                },
              }
            : n,
        );
        self.patch({ tree: nextTree });
      },

      selectGenerationOption: async (messageId: number, optionId: string, generationPlan?: AnyRecord) => {
        const tid = self.state.activeThreadId;
        if (!tid) return;
        const res = await api<AnyRecord>(
          `/threads/${id(tid)}/messages/${messageId}/generation-options/${id(optionId)}/select`,
          { method: 'POST', key: key(), body: {} },
        );
        if (res.proposal?.tool === 'candidate.generate') {
          const args = res.proposal.arguments || {};
          await sendTurnImpl({
            content: String(args.prompt || '按所选方案继续生成'),
            extra: {
              agentContinuation: true,
              action: 'generate',
              artifactType: args.artifactType,
              candidateMode: Number(args.candidateCount || 1) > 1 ? 'multiple' : 'single',
              candidateCount: Number(args.candidateCount || 1),
              sourceRefs: args.sourceRefs || [],
              generationSelection: { sourceMessageId: messageId, optionId },
            },
          });
        } else if (res.proposal?.tool) {
          await api('/agent-tools/execute', {
            method: 'POST',
            key: key(),
            body: {
              threadId: tid,
              tool: res.proposal.tool,
              arguments: res.proposal.arguments || {},
              confirmed: Boolean(res.proposal.requiresConfirmation),
              sourceJobId: res.sourceJobId,
              generationSelection: { sourceMessageId: messageId, optionId },
              generationPlan,
            },
          });
          await actions.refreshActiveThread();
        }
      },

      startBlueprintBuild: async (items: AnyRecord[], messageId: number) => {
        await sendTurnImpl({
          content: '确认蓝图，开始并行构建教学产物。',
          planSourceMessageId: messageId,
          blueprintItems: items,
        });
      },

      decideToolProposal: async (
        messageId: number,
        proposalIndex: number,
        decision: 'APPROVED' | 'REJECTED',
        isClassroomPrepare?: boolean,
      ) => {
        const tid = self.state.activeThreadId;
        if (!tid) return;
        const node = self.state.tree.nodesById[messageId];
        const approvalRequest = node?.metadata?.toolProposalApprovalRequests?.[String(proposalIndex)];
        const decisionRes = await api<AnyRecord>(
          `/threads/${id(tid)}/messages/${messageId}/tool-proposals/${proposalIndex}/decision`,
          {
            method: 'POST',
            key: key(),
            body: { decision, confirmed: true, approvalRequest },
          },
        );
        if (isClassroomPrepare && decision === 'APPROVED' && decisionRes?.action?.id) {
          await api(`/actions/${id(String(decisionRes.action.id))}/decision`, {
            method: 'POST',
            key: key(),
            body: { decision: 'APPROVED', confirmed: true },
          }).catch(() => {});
        }
        await actions.refreshActiveThread();
      },

      scrollMachine: self.scrollMachine,
      attachScrollViewport: (viewport: HTMLElement | null, content?: HTMLElement | null) => {
        if (!viewport) return;
        return self.scrollMachine.attach(viewport, content ?? null);
      },
      notifyNewTurnDomMounted: (el: HTMLElement | null) => {
        if (el) self.scrollMachine.onNewTurnSubmitted(el);
      },
      scrollToBottom: () => self.scrollMachine.jumpToBottomSmooth(),
      setScrollTop: (scrollTop: number) => {
        self.patch({
          scrollTop,
          scroll: { ...self.state.scroll, scrollTop },
          headerScrolled: scrollTop > 8,
        });
      },

      imeGuard: self.imeGuard,
      imeHandlers: {
        onCompositionStart: self.imeGuard.onCompositionStart,
        onCompositionEnd: self.imeGuard.onCompositionEnd,
        shouldBlockSubmitKey: (ev: any) => self.imeGuard.shouldBlockSubmitKey(ev),
      },

      setPromptText: (text: string) => self.patchComposer({ text }),
      setComposerText: (text: string) => self.patchComposer({ text }),

      addContextPill: (pill: ContextPill) => {
        const exists = self.state.composer.contextPills.some(
          (p) => p.kind === pill.kind && p.id === pill.id,
        );
        if (exists) return;
        self.patchComposer({
          contextPills: [...self.state.composer.contextPills, pill],
        });
      },

      removeContextPill: (kindOrId: string, maybeId?: string) => {
        const nextPills =
          maybeId !== undefined
            ? self.state.composer.contextPills.filter((p) => !(p.kind === kindOrId && p.id === maybeId))
            : self.state.composer.contextPills.filter((p) => p.id !== kindOrId);
        self.patchComposer({ contextPills: nextPills });
      },

      setActiveSkill: (skill: ActiveSkillCapsule | null) => {
        self.patchComposer({ activeSkill: skill });
      },

      queryMentions: async (query: string): Promise<ContextPill[]> => {
        try {
          const qs = new URLSearchParams({ q: query });
          if (self.state.activeProjectDojoId != null) qs.set('dojo', String(self.state.activeProjectDojoId));
          const res = await api<AnyRecord>(`/entities/suggest?${qs.toString()}`);
          const list: AnyRecord[] = Array.isArray(res.entities || res.items) ? res.entities || res.items : [];
          return list.map((item) => ({
            kind: (item.kind || item.type || 'material') as ContextPillKind,
            id: String(item.id),
            label: String(item.label || item.name || item.title || item.id),
            sublabel: item.sublabel || item.description,
            dojoId: item.dojoId,
            dojoRef: item.dojoRef,
            moduleIndex: item.moduleIndex,
            version: item.version,
            locked: Boolean(item.locked),
            raw: item,
          }));
        } catch {
          return [];
        }
      },

      querySkills: (query: string) => filterSkillCapsules(query, self.state.skills),

      addUploadCard: (card: UploadCardItem) => {
        self.patchComposer({ uploads: [...self.state.composer.uploads, card] }, false);
      },

      updateUploadCard: (uploadId: string, patch: Partial<UploadCardItem>) => {
        self.patchComposer(
          {
            uploads: self.state.composer.uploads.map((u) => (u.id === uploadId ? { ...u, ...patch } : u)),
          },
          false,
        );
      },

      removeUploadCard: (uploadId: string) => {
        const target = self.state.composer.uploads.find((u) => u.id === uploadId);
        target?.abort?.();
        self.patchComposer(
          { uploads: self.state.composer.uploads.filter((u) => u.id !== uploadId) },
          false,
        );
      },

      uploadFile: (file: File, dojoId?: number | null) => uploadSingleFile(file, dojoId),
      uploadFiles: async (files: File[], dojoId?: number | null) => {
        for (const f of files) {
          await uploadSingleFile(f, dojoId);
        }
      },

      inspectArchive: async (fileOrMaterialId: File | string): Promise<AnyRecord> => {
        if (typeof fileOrMaterialId === 'string') {
          return api<AnyRecord>('/materials/archive-inspect', {
            method: 'POST',
            body: { materialId: fileOrMaterialId },
            key: key(),
          });
        }
        const form = new FormData();
        form.set('file', fileOrMaterialId);
        if (self.state.activeProjectDojoId != null) {
          form.set('dojoId', String(self.state.activeProjectDojoId));
        }
        return api<AnyRecord>('/materials/archive-inspect', {
          method: 'POST',
          body: form,
          key: key(),
        });
      },

      enqueuePendingTurn: async (contentOverride?: string) => {
        const content = (contentOverride ?? self.state.composer.text).trim();
        if (!content || !self.state.activeThreadId) return;
        if (self.state.composer.pendingTurns.length >= MAX_PENDING_TURNS) {
          self.patch({ error: `待发补充队列上限为 ${MAX_PENDING_TURNS} 条。` });
          return;
        }
        const res = await api<AnyRecord>(`/threads/${id(self.state.activeThreadId)}/messages`, {
          method: 'POST',
          key: key(),
          body: { content, delivery: 'after-current' },
        });
        const nextItem: PendingTurnItem = {
          jobId: String(res.job?.id || key()),
          content,
          revision: Number(res.job?.revision || 1),
          status: String(res.job?.status || 'QUEUED'),
          delivery: 'after-current',
        };
        const updatedQueue = enqueuePendingTurnItem(self.state.composer.pendingTurns, nextItem);
        self.patchComposer({
          text: contentOverride === undefined ? '' : self.state.composer.text,
          pendingTurns: updatedQueue,
        });
      },

      updatePendingTurn: async (jobId: string, content: string, revision: number) => {
        await api(`/jobs/${id(jobId)}/input`, {
          method: 'PATCH',
          body: { content, revision },
        });
        self.patchComposer(
          {
            pendingTurns: self.state.composer.pendingTurns.map((pt) =>
              pt.jobId === jobId ? { ...pt, content, revision: revision + 1 } : pt,
            ),
          },
          false,
        );
      },

      withdrawPendingTurn: async (jobId: string) => {
        await api(`/jobs/${id(jobId)}`, { method: 'DELETE', body: {} }).catch(() => {});
        self.patchComposer(
          {
            pendingTurns: self.state.composer.pendingTurns.filter((pt) => pt.jobId !== jobId),
          },
          false,
        );
      },

      openCanvas: async (target?: CanvasOpenTarget | string, revisionNumber?: number) => {
        self.autoCollapseSidebarIfCompactForCanvas();
        if (!target) {
          const lastId = self.state.canvas.activeArtifactId || self.state.canvas.lastBoundArtifactId;
          if (lastId) {
            await openArtifactImpl(lastId, revisionNumber);
          } else {
            self.patchCanvas({ isOpen: true });
          }
          return;
        }
        if (typeof target === 'string') {
          await openArtifactImpl(target, revisionNumber);
          return;
        }
        if (target.kind === 'artifact' && target.artifactId) {
          await openArtifactImpl(
            target.artifactId,
            target.revisionNumber ?? revisionNumber,
            target.viewMode,
            target.selectedStudentNumber,
          );
        } else if (target.kind === 'file' && target.file) {
          actions.openFileInCanvas(target.file);
        } else if (target.kind === 'material' && target.material) {
          actions.openMaterialInCanvas(target.material);
        }
      },

      openArtifactInCanvas: openArtifactImpl,
      openArtifact: (artifactId: string) => openArtifactImpl(artifactId),
      fetchArtifactRevision: fetchArtifactRevisionImpl,
      selectGradeStudentInCanvas: (studentNumber: string | null) =>
        self.patchCanvas({ selectedGradeStudentNumber: studentNumber }),

      patchCachedGradeSheetMeta: (
        artifactId: string,
        metaPatch: Partial<GradeSheetData>,
        revisionNumber?: number,
      ) => {
        const nextDetails: Record<string, Artifact> = { ...self.state.artifactDetails };
        const keysToUpdate = [artifactId];
        if (revisionNumber != null) keysToUpdate.push(`${artifactId}@v${revisionNumber}`);

        const applyMeta = (art: Artifact): Artifact => {
          const prevContent =
            art.revision?.content && typeof art.revision.content === 'object'
              ? art.revision.content
              : art.content && typeof art.content === 'object'
                ? art.content
                : {};
          const mergedContent = { ...prevContent, ...metaPatch };
          return {
            ...art,
            content: mergedContent,
            revision: art.revision ? { ...art.revision, content: mergedContent } : { content: mergedContent },
          };
        };

        for (const k of keysToUpdate) {
          if (nextDetails[k]) {
            nextDetails[k] = applyMeta(nextDetails[k]);
          }
        }

        self.patch({
          artifactDetails: nextDetails,
          artifacts: self.state.artifacts.map((a) => (a.id === artifactId ? applyMeta(a) : a)),
        });

        if (self.state.canvas.artifact?.id === artifactId) {
          const updatedArt = applyMeta(self.state.canvas.artifact);
          self.patchCanvas({
            artifact: updatedArt,
            virtualFiles: serializeArtifactToVirtualFiles(updatedArt),
          });
        }
      },

      syncGradeSheetContent: async (
        artifactId: string,
        revisionNumber: number,
        nextContent: GradeSheetData,
        options?: { persist?: boolean; instruction?: string },
      ): Promise<Artifact | null> => {
        const revKey = `${artifactId}@v${revisionNumber}`;
        const existing =
          self.state.artifactDetails[revKey] ||
          self.state.artifactDetails[artifactId] ||
          (self.state.canvas.artifact?.id === artifactId ? self.state.canvas.artifact : null);

        const optimisticArtifact: Artifact = existing
          ? {
              ...existing,
              content: nextContent,
              revision: {
                ...(existing.revision || {}),
                revision: revisionNumber,
                content: nextContent,
              },
            }
          : {
              id: artifactId,
              title: nextContent.title || '批改成绩单',
              type: 'grade-sheet',
              status: 'DRAFT',
              currentRevision: revisionNumber,
              content: nextContent,
              revision: { revision: revisionNumber, content: nextContent },
            };

        cacheArtifactRevision(optimisticArtifact, revisionNumber);

        if (options?.persist === false) {
          return optimisticArtifact;
        }

        try {
          const res = await api<AnyRecord>(`/artifacts/${id(artifactId)}`, {
            method: 'PUT',
            key: key(),
            body: {
              instruction: options?.instruction || '教师调整成绩单',
              expectedRevision: existing?.currentRevision ?? revisionNumber,
              content: nextContent,
            },
          });
          const savedArt: Artifact = res?.artifact || res;
          if (savedArt && savedArt.id) {
            const hydrated: Artifact = {
              ...savedArt,
              content: savedArt.revision?.content ?? nextContent,
              revision: savedArt.revision || {
                revision: savedArt.currentRevision ?? revisionNumber,
                content: nextContent,
              },
            };
            cacheArtifactRevision(hydrated, revisionNumber);
            cacheArtifactRevision(hydrated, hydrated.currentRevision);
            return hydrated;
          }
          return optimisticArtifact;
        } catch (err) {
          self.patch({ error: err instanceof Error ? err.message : '保存成绩单修改失败' });
          return null;
        }
      },

      openFileInCanvas: (file: ConversationFile) => {
        self.autoCollapseSidebarIfCompactForCanvas();
        self.patchCanvas({
          isOpen: true,
          targetKind: 'file',
          selectedFile: file,
          selectedMaterial: null,
        });
      },
      openFile: (file: ConversationFile) => actions.openFileInCanvas(file),

      openMaterialInCanvas: (material: MaterialPreviewTarget) => {
        self.autoCollapseSidebarIfCompactForCanvas();
        self.patchCanvas({
          isOpen: true,
          targetKind: 'material',
          selectedMaterial: material,
          selectedFile: null,
        });
      },

      openCodeSnippetInCanvas: (code: string, language = 'text', title = '代码草稿') => {
        self.autoCollapseSidebarIfCompactForCanvas();
        const ext = language === 'python' ? 'py' : language === 'c' ? 'c' : language === 'bash' ? 'sh' : 'txt';
        const filePath = `snippet.${ext}`;
        const syntheticArtifact: Artifact = {
          id: `local_snippet_${Date.now()}`,
          title,
          type: 'coding',
          status: 'DRAFT',
          currentRevision: 1,
          revision: { content: { starterFiles: { [filePath]: code } } },
        };
        self.patchCanvas({
          isOpen: true,
          targetKind: 'artifact',
          activeArtifactId: syntheticArtifact.id,
          lastBoundArtifactId: syntheticArtifact.id,
          activeRevisionNumber: 1,
          artifact: syntheticArtifact,
          pluginId: 'coding-workspace',
          viewMode: 'edit',
          virtualFiles: [{ path: filePath, label: filePath, language, content: code }],
          activeFilePath: filePath,
          isDirty: false,
          isReadonlyCourse: false,
        });
      },

      closeCanvas: () => {
        self.patchCanvas({
          isOpen: false,
          selectionAnchor: null,
          inlineAskOpen: false,
          isResizing: false,
        });
      },

      toggleCanvas: (forceOpen?: boolean) => {
        const nextOpen = forceOpen !== undefined ? forceOpen : !self.state.canvas.isOpen;
        if (!nextOpen) {
          actions.closeCanvas();
        } else {
          void actions.openCanvas();
        }
      },

      setCanvasWidth: (widthPx: number, persist = false) => {
        const clamped = Math.max(400, Math.round(widthPx));
        self.patchCanvas({ widthPx: clamped });
        if (persist) {
          self.storage.set('v4CanvasWidth', clamped);
        }
      },

      setCanvasResizing: (isResizing: boolean) => self.patchCanvas({ isResizing }),

      resetCanvasWidth: () => {
        const vw = typeof window !== 'undefined' ? window.innerWidth : 1440;
        const golden = Math.max(420, Math.round(vw * 0.54));
        actions.setCanvasWidth(golden, true);
      },

      setCanvasViewMode: (viewMode: CanvasViewMode) => self.patchCanvas({ viewMode }),
      setCanvasPreviewLens: (previewLens: PreviewLensMode) => self.patchCanvas({ previewLens }),
      setCanvasPreviewUrl: (previewUrl: string | null) => self.patchCanvas({ previewUrl }),
      setCanvasActiveFile: (filePath: string) => self.patchCanvas({ activeFilePath: filePath }),
      selectCanvasFile: (filePath: string) => self.patchCanvas({ activeFilePath: filePath }),

      updateCanvasFileContent: (filePath: string, nextContent: string) => {
        const nextFiles = self.state.canvas.virtualFiles.map((vf) =>
          vf.path === filePath ? { ...vf, content: nextContent } : vf,
        );
        self.patchCanvas({ virtualFiles: nextFiles, isDirty: true });
      },

      saveCanvasEdit: async (instruction = '画布直编保存') => {
        const art = self.state.canvas.artifact;
        if (!art || self.state.canvas.isReadonlyCourse) return;
        self.patchCanvas({ isSaving: true });
        try {
          const nextPayload = applyVirtualFilesToArtifactPayload(art, self.state.canvas.virtualFiles);
          const activeFile = self.state.canvas.virtualFiles.find(
            (vf) => vf.path === self.state.canvas.activeFilePath,
          );
          await api(`/artifacts/${id(art.id)}`, {
            method: 'PUT',
            key: key(),
            body: {
              instruction,
              expectedRevision: art.currentRevision,
              content: nextPayload,
              ...(activeFile ? { filePath: activeFile.path, fileContent: activeFile.content } : {}),
              ...(self.state.tree.activeLeafId && self.state.tree.activeLeafId > 0
                ? { sourceMessageId: self.state.tree.activeLeafId }
                : {}),
            },
          });
          self.patchCanvas({ isDirty: false });
          await openArtifactImpl(art.id);
          self.patch({ notice: '画布修改已保存为新修订版本。' });
        } catch (err) {
          self.patch({ error: err instanceof Error ? err.message : '保存画布修改失败' });
        } finally {
          self.patchCanvas({ isSaving: false });
        }
      },
      saveCanvasDirectEdit: (instruction?: string) => actions.saveCanvasEdit(instruction),

      renameArtifact: async (artifactIdOrTitle: string, maybeTitle?: string) => {
        const artifactId = maybeTitle !== undefined ? artifactIdOrTitle : self.state.canvas.activeArtifactId;
        const nextTitle = (maybeTitle !== undefined ? maybeTitle : artifactIdOrTitle).trim();
        if (!artifactId || !nextTitle) return;
        await api(`/artifacts/${id(artifactId)}`, {
          method: 'PATCH',
          body: { title: nextTitle },
        }).catch(() => {});
        if (self.state.canvas.artifact?.id === artifactId) {
          self.patchCanvas({ artifact: { ...self.state.canvas.artifact, title: nextTitle } });
        }
        self.patch({
          artifacts: self.state.artifacts.map((a) => (a.id === artifactId ? { ...a, title: nextTitle } : a)),
        });
      },
      renameArtifactTitle: (nextTitle: string) => actions.renameArtifact(nextTitle),

      checkoutCanvasRevision: checkoutRevisionImpl,

      restoreCanvasRevision: async (artifactIdOrRev: string | number, maybeRev?: number) => {
        const artifactId =
          typeof artifactIdOrRev === 'string' ? artifactIdOrRev : self.state.canvas.activeArtifactId;
        const sourceRevision = typeof artifactIdOrRev === 'number' ? artifactIdOrRev : maybeRev;
        if (!artifactId || !sourceRevision) return;
        await api(`/artifacts/${id(artifactId)}/restore`, {
          method: 'POST',
          key: key(),
          body: {
            sourceRevision,
            expectedRevision: self.state.canvas.artifact?.currentRevision ?? sourceRevision,
          },
        });
        await openArtifactImpl(artifactId);
        self.patch({ notice: `已恢复版本 v${sourceRevision} 为新草稿。` });
      },

      toggleCanvasHistoryBar: (open?: boolean) => {
        const next = open !== undefined ? open : !self.state.canvas.historyBarOpen;
        self.patchCanvas({ historyBarOpen: next });
      },

      toggleCanvasVersionDiff: (show?: boolean) => {
        const next = show !== undefined ? show : !self.state.canvas.showVersionDiff;
        self.patchCanvas({ showVersionDiff: next });
      },

      setCanvasCompareRevision: async (revNum: number | null) => {
        const art = self.state.canvas.artifact;
        if (!art || revNum == null) {
          self.patchCanvas({ compareBaseRevision: null, versionDiffHunks: [] });
          return;
        }
        try {
          const baseRes = await api<AnyRecord>(`/artifacts/${id(art.id)}/revisions/${revNum}`);
          const baseArtifact: Artifact = { ...art, revision: baseRes.revision || baseRes };
          const baseFiles = serializeArtifactToVirtualFiles(baseArtifact);
          const baseFile =
            baseFiles.find((f) => f.path === self.state.canvas.activeFilePath) || baseFiles[0];
          const currFile =
            self.state.canvas.virtualFiles.find((f) => f.path === self.state.canvas.activeFilePath) ||
            self.state.canvas.virtualFiles[0];
          const hunks = computeMyersLineDiffHunks(baseFile?.content ?? '', currFile?.content ?? '', 1);
          self.patchCanvas({
            compareBaseRevision: revNum,
            showVersionDiff: true,
            versionDiffHunks: hunks,
          });
        } catch {
          self.patchCanvas({ compareBaseRevision: revNum });
        }
      },

      setCanvasSelection: (anchor: CanvasSelectionAnchor | null) => {
        self.patchCanvas({
          selectionAnchor: anchor,
          inlineAskOpen: anchor ? self.state.canvas.inlineAskOpen : false,
        });
      },

      launchCanvasPreview: async (artifactId?: string) => {
        const art =
          (artifactId ? self.state.artifactDetails[artifactId] : null) || self.state.canvas.artifact;
        if (!art) return null;
        if (art.type === 'learning-flow') {
          const url = `/teacher/artifacts/${id(art.id)}?embed=1`;
          self.patchCanvas({ previewUrl: url });
          return url;
        }
        const data = await api<AnyRecord>('/runtime/launch', {
          method: 'POST',
          key: key(),
          body: {
            role: 'teacher',
            dojoId: art.dojoId,
            moduleIndex: art.moduleIndex,
            target: `/prep/${id(art.id)}`,
          },
        });
        const launchUrl = String(data.launchUrl || data.url || '');
        if (launchUrl) {
          self.patchCanvas({ previewUrl: launchUrl });
        }
        return launchUrl || null;
      },

      requestInlinePatch: async (params: {
        artifactId?: string;
        filePath?: string;
        instruction: string;
        anchor?: CanvasSelectionAnchor | null;
        useOriginalSpeakerNotes?: boolean;
      }) => {
        const art = self.state.canvas.artifact;
        const artifactId = params.artifactId || art?.id;
        if (!artifactId) return;
        const targetPath = params.filePath || params.anchor?.filePath || self.state.canvas.activeFilePath;
        const targetFile =
          self.state.canvas.virtualFiles.find((f) => f.path === targetPath) ||
          self.state.canvas.virtualFiles[0];
        const fullText = targetFile?.content ?? '';
        const anchor = params.anchor !== undefined ? params.anchor : self.state.canvas.selectionAnchor;

        const session = createStreamingPatchSession({
          artifactId,
          baseRevision: self.state.canvas.activeRevisionNumber ?? art?.currentRevision ?? 1,
          filePath: targetPath,
          fullText,
          anchor,
        });

        self.patchCanvas({
          streamingPatch: session,
          selectionAnchor: null,
          inlineAskOpen: false,
          activeDiffHunkIndex: 0,
        });

        await sendTurnImpl({
          content: `[Canvas 局部修订 ${targetPath}] ${params.instruction}`,
          extra: {
            canvasPatchRequest: {
              artifactId,
              expectedRevision: art?.currentRevision ?? 1,
              filePath: targetPath,
              instruction: params.instruction,
              anchor: anchor
                ? {
                    startLine: anchor.startLine,
                    endLine: anchor.endLine,
                    selectedText: anchor.selectedText,
                    prefixContext: anchor.prefixContext,
                    suffixContext: anchor.suffixContext,
                  }
                : null,
              useOriginalSpeakerNotes: Boolean(params.useOriginalSpeakerNotes),
            },
          },
        });
      },

      acceptDiff: async () => {
        const session = self.state.canvas.streamingPatch;
        if (!session) return;
        const mergedContent = finalizePatchedDocument(session, 'accept');
        const nextFiles = self.state.canvas.virtualFiles.map((vf) =>
          vf.path === session.filePath ? { ...vf, content: mergedContent } : vf,
        );
        self.patchCanvas({
          virtualFiles: nextFiles,
          streamingPatch: null,
          isDirty: true,
        });
        await actions.saveCanvasEdit('接受划词局部流式 Diff');
      },

      revertDiff: () => {
        const session = self.state.canvas.streamingPatch;
        if (!session) return;
        const restored = finalizePatchedDocument(session, 'revert');
        const nextFiles = self.state.canvas.virtualFiles.map((vf) =>
          vf.path === session.filePath ? { ...vf, content: restored } : vf,
        );
        self.patchCanvas({
          virtualFiles: nextFiles,
          streamingPatch: null,
          activeDiffHunkIndex: 0,
        });
      },

      jumpDiffHunk: (direction: 1 | -1) => {
        const hunks =
          self.state.canvas.streamingPatch?.diffHunks ||
          (self.state.canvas.showVersionDiff ? self.state.canvas.versionDiffHunks : []);
        if (!hunks.length) return;
        const nextIdx = stepChangedDiffHunkIndex(hunks, self.state.canvas.activeDiffHunkIndex, direction);
        self.patchCanvas({ activeDiffHunkIndex: nextIdx });
      },

      runSandboxVerify: async (artifactIdOverride?: string): Promise<SandboxVerifyReportView> => {
        const artifactId = artifactIdOverride || self.state.canvas.activeArtifactId;
        if (!artifactId) return self.state.canvas.verifyReport;
        const runningReport: SandboxVerifyReportView = {
          status: 'RUNNING',
          stages: [
            { id: 's1', stage: 'standards_lint', title: '五层出题规范与 AST 静态检查', status: 'RUNNING' },
            { id: 's2', stage: 'sandbox_dryrun', title: '零出网临时沙箱夺旗验证', status: 'PENDING' },
          ],
        };
        self.patchCanvas({ verifyReport: runningReport });
        try {
          const res = await api<AnyRecord>(`/artifacts/${id(artifactId)}/sandbox-verify`, {
            method: 'POST',
            key: key(),
            body: {
              expectedRevision: self.state.canvas.activeRevisionNumber ?? 1,
              threadId: self.state.activeThreadId,
            },
          });
          if (res.report) {
            self.handleStreamVerifySandboxResult(res.report);
          }
          return self.state.canvas.verifyReport;
        } catch (err) {
          const failed: SandboxVerifyReportView = {
            status: 'FAIL',
            stages: [
              {
                id: 'err',
                stage: 'sandbox_dryrun',
                title: '验题执行失败',
                status: 'FAIL',
                detail: err instanceof Error ? err.message : '沙箱验题请求失败',
              },
            ],
          };
          self.patchCanvas({ verifyReport: failed });
          return failed;
        }
      },

      sendVerifyFailureToChat: async () => {
        const report = self.state.canvas.verifyReport;
        const failedStages = report.stages.filter((s) => s.status === 'FAIL' || s.status === 'BLOCK');
        const prompt =
          report.diagnosticPrompt ||
          `请根据以下沙箱验题诊断报错自动修复当前画布产物：\n${failedStages
            .map((s) => `- [${s.stage}] ${s.title}: ${s.detail || s.stdoutExcerpt || ''}`)
            .join('\n')}`;
        await sendTurnImpl({ content: prompt });
      },

      toggleTutorPreview: (open?: boolean) => {
        const next = open !== undefined ? open : !self.state.canvas.tutorPreviewOpen;
        self.patchCanvas({ tutorPreviewOpen: next });
      },

      sendTutorPreview: async (artifactIdOrPrompt: string, maybePrompt?: string): Promise<TutorPreviewMessage | null> => {
        const artifactId = maybePrompt !== undefined ? artifactIdOrPrompt : self.state.canvas.activeArtifactId;
        const prompt = (maybePrompt !== undefined ? maybePrompt : artifactIdOrPrompt).trim();
        if (!artifactId || !prompt) return null;

        const studentMsg: TutorPreviewMessage = {
          id: key(),
          role: 'student',
          content: prompt,
          createdAt: new Date().toISOString(),
        };
        self.patchCanvas({
          tutorMessages: [...self.state.canvas.tutorMessages, studentMsg],
          tutorBusy: true,
        });

        try {
          const res = await api<AnyRecord>(`/artifacts/${id(artifactId)}/tutor-preview`, {
            method: 'POST',
            key: key(),
            body: {
              message: prompt,
              history: self.state.canvas.tutorMessages.map((m) => ({ role: m.role, content: m.content })),
            },
          });
          const tutorMsg: TutorPreviewMessage = {
            id: key(),
            role: 'tutor',
            content: String(res.reply || res.answer || res.content || '（助教未返回内容）'),
            policyBlocked: Boolean(res.policyBlocked || res.refusedDirectAnswer),
            createdAt: new Date().toISOString(),
          };
          self.patchCanvas({
            tutorMessages: [...self.state.canvas.tutorMessages, tutorMsg],
            tutorBusy: false,
          });
          return tutorMsg;
        } catch (err) {
          self.patchCanvas({ tutorBusy: false });
          self.patch({ error: err instanceof Error ? err.message : '助教防泄题测试请求失败' });
          return null;
        }
      },

      clearTutorPreview: () => self.patchCanvas({ tutorMessages: [] }),

      publishArtifact: async (
        artifactIdOrParams: string | { artifactId?: string; dojoId: number; moduleIndex: number | null; title?: string; schedule?: PublishScheduleOptions },
        maybeParams?: { dojoId: number; moduleIndex: number | null; newModuleName?: string; schedule?: PublishScheduleOptions },
      ) => {
        const artifactId =
          typeof artifactIdOrParams === 'string'
            ? artifactIdOrParams
            : artifactIdOrParams.artifactId || self.state.canvas.activeArtifactId;
        const params =
          typeof artifactIdOrParams === 'string' ? maybeParams! : artifactIdOrParams;
        if (!artifactId || !params) return;

        const res = await api<AnyRecord>(`/artifacts/${id(artifactId)}/request-publish`, {
          method: 'POST',
          key: key(),
          body: {
            dojoId: params.dojoId,
            moduleIndex: params.moduleIndex,
            newModuleName: (params as AnyRecord).newModuleName,
            schedule: params.schedule,
            expectedRevision: self.state.canvas.activeRevisionNumber ?? 1,
          },
        });
        self.patch({ notice: '发布申请已提交。' });
        await openArtifactImpl(artifactId);
        return res;
      },

      duplicateArtifact: async (artifactIdOverride?: string, targetDojoId?: number | null) => {
        const artifactId = artifactIdOverride || self.state.canvas.activeArtifactId;
        if (!artifactId) return null;
        const res = await api<AnyRecord>(`/artifacts/${id(artifactId)}/duplicate`, {
          method: 'POST',
          key: key(),
          body: targetDojoId != null ? { dojoId: targetDojoId } : {},
        });
        const cloned: Artifact = res.artifact || res;
        if (cloned?.id) {
          await openArtifactImpl(cloned.id);
          self.patch({ notice: '已克隆为可编辑副本。' });
        }
        return cloned || null;
      },

      saveArtifactToLibrary: async (artifactIdOverride?: string) => {
        const artifactId = artifactIdOverride || self.state.canvas.activeArtifactId;
        if (!artifactId) return;
        await api(`/artifacts/${id(artifactId)}/save-to-library`, {
          method: 'POST',
          key: key(),
          body: {},
        });
        self.patch({ notice: '已存入跨课程素材库。' });
      },

      openModal: (
        modal: Exclude<ActiveModalKind, null>,
        options?: { libraryFilter?: LibraryFilterTab; settingsTab?: SettingsModalTab; payload?: AnyRecord; threadId?: string; title?: string },
      ) => {
        self.patch({
          activeModal: modal,
          modalPayload: options?.payload ?? (options?.threadId ? { threadId: options.threadId, title: options.title } : null),
          ...(options?.libraryFilter ? { libraryFilter: options.libraryFilter } : {}),
          ...(options?.settingsTab ? { settingsTab: options.settingsTab } : {}),
          ...(options?.threadId ? { deleteConfirmThread: { id: options.threadId, title: options.title || '此对话' } } : {}),
        });
        if (modal === 'library') {
          void actions.loadLibraryResources();
        } else if (modal === 'settings') {
          void Promise.all([actions.loadAgentSkills(), actions.loadArchivedThreads()]);
        }
      },

      closeModal: () => {
        self.patch({ activeModal: null, modalPayload: null, deleteConfirmThread: null });
      },

      searchThreads: async (query: string, includeArchived = false): Promise<SearchThreadHit[]> => {
        self.searchAbortController?.abort();
        const ac = new AbortController();
        self.searchAbortController = ac;
        self.patch({ searchQuery: query, searchLoading: true });
        try {
          const qs = new URLSearchParams({ q: query });
          if (includeArchived) qs.set('includeArchived', '1');
          const res = await api<AnyRecord>(`/threads/search?${qs.toString()}`, { signal: ac.signal });
          const hits: SearchThreadHit[] = Array.isArray(res.results || res.threads)
            ? (res.results || res.threads).map((h: AnyRecord) => ({
                threadId: String(h.threadId || h.id),
                title: String(h.title || '未命名对话'),
                projectId: h.projectId ?? null,
                dojoId: h.dojoId ?? null,
                projectName: h.projectName,
                updated: h.updated,
                isLive: self.state.liveThreadIds.includes(String(h.threadId || h.id)),
                messageId: h.messageId ?? null,
                headlineHtml: h.headlineHtml || h.headline,
                snippet: h.snippet || h.latestMessage,
              }))
            : [];
          self.patch({ searchResults: hits, searchLoading: false });
          return hits;
        } catch {
          if (!ac.signal.aborted) self.patch({ searchLoading: false });
          return [];
        }
      },

      loadLibraryResources: async () => {
        const [artsRes, matsRes, libRes] = await Promise.allSettled([
          api<AnyRecord>('/artifacts'),
          api<AnyRecord>('/materials?limit=200'),
          request<AnyRecord>('/material-library/items?limit=100'),
        ]);
        self.patch({
          ...(artsRes.status === 'fulfilled' && Array.isArray(artsRes.value?.artifacts)
            ? { artifacts: artsRes.value.artifacts }
            : {}),
          ...(matsRes.status === 'fulfilled' && Array.isArray(matsRes.value?.materials)
            ? { materials: matsRes.value.materials }
            : {}),
          ...(libRes.status === 'fulfilled' && Array.isArray(libRes.value?.items)
            ? { libraryItems: libRes.value.items }
            : {}),
        });
      },

      loadAgentSkills: async () => {
        try {
          const res = await api<AnyRecord>('/agent-skills');
          self.patch({
            agentSkills: Array.isArray(res.skills) ? res.skills : [],
            composer: { ...self.state.composer, skillCatalogUnavailable: false },
          });
        } catch (err) {
          if (err instanceof ApiError && err.status === 503) {
            self.patch({ composer: { ...self.state.composer, skillCatalogUnavailable: true } });
          }
        }
      },

      saveAgentSkill: async (skill: AnyRecord) => {
        if (skill.id) {
          await api(`/agent-skills/${id(String(skill.id))}`, { method: 'PATCH', body: skill });
        } else {
          await api('/agent-skills', { method: 'POST', body: skill, key: key() });
        }
        await actions.loadAgentSkills();
      },

      deleteAgentSkill: async (skillId: string) => {
        await api(`/agent-skills/${id(skillId)}`, { method: 'DELETE' });
        await actions.loadAgentSkills();
      },

      loadArchivedThreads: async (query = '') => {
        const res = await api<AnyRecord>(`/threads?limit=200&view=archived&q=${id(query)}`);
        self.patch({ archivedThreads: Array.isArray(res.threads) ? res.threads : [] });
      },

      updateTheme: async (theme: ThemeAppearance, paletteOrMotion?: string, motion?: MotionMode) => {
        const isSecondMotion = paletteOrMotion === 'reduced' || paletteOrMotion === 'full';
        const nextPalette = !isSecondMotion && paletteOrMotion ? paletteOrMotion : self.state.palette;
        const nextMotion: MotionMode = isSecondMotion
          ? paletteOrMotion
          : motion ?? self.state.motion;
        self.syncThemeAttributes(theme, nextPalette, nextMotion);
        self.shortcutManager.broadcast({
          type: 'preferences.updated',
          appearance: theme,
          palette: nextPalette,
          motion: nextMotion,
          preferences: {
            appearance: theme,
            palette: nextPalette,
            reducedMotion: nextMotion === 'reduced',
          },
        });
        await request('/users/settings', {
          method: 'PATCH',
          body: {
            preferences: {
              appearance: theme,
              palette: nextPalette,
              reducedMotion: nextMotion === 'reduced',
            },
          },
        }).catch(() => {});
        window.AISecEduUI?.applyAppearance?.(theme, nextPalette, true);
      },

      updateShortcuts: async (
        shortcuts: Partial<Record<string, string | string[]>>,
        resetDefaults = false,
      ) => {
        const next = resetDefaults
          ? self.shortcutManager.setBindings(DEFAULT_SHORTCUT_BINDINGS)
          : self.shortcutManager.setBindings({ ...self.state.shortcuts, ...shortcuts });
        const settingsCompatibleShortcuts = {
          ...next,
          commandPalette: next.search[0] || 'Mod+K',
          newChat: next.newChat[0] || 'Mod+Shift+O',
          toggleSidebar: next.toggleSidebar[0] || 'Mod+Shift+S',
          toggleCanvas: next.toggleCanvas[0] || 'Mod+Shift+\\',
          copyLastCode: next.copyLatestCode[0] || 'Mod+Shift+;',
        };
        self.patch({ shortcuts: next });
        self.shortcutManager.broadcast({
          type: 'preferences.updated',
          shortcuts: settingsCompatibleShortcuts,
          preferences: { shortcuts: settingsCompatibleShortcuts },
        });
        await request('/users/settings', {
          method: 'PATCH',
          body: { preferences: { shortcuts: settingsCompatibleShortcuts } },
        }).catch(() => {});
      },

      pushEscapeLayer: (idStr: string, priority: EscapeLayerPriority, handler: () => boolean | void) =>
        self.shortcutManager.escapeStack.push(idStr, priority, handler),

      announcePolite: (message: string, isStageBoundary?: boolean) =>
        self.announcePolite(message, isStageBoundary),

      notify: (notice: string | null) => self.patch({ notice, error: null }),
      setError: (error: string | null) => self.patch({ error }),
    };

    return actions;
  }

  private createLegacyControllerBridge(): AnyRecord {
    const self = this;
    return {
      subscribe: self.subscribe,
      snapshot: () => ({
        thread: self.state.activeThread,
        materials: self.state.materials,
        draft: self.state.draft,
      }),
      openFile: (file: ConversationFile) => self.actions.openFileInCanvas(file),
      openMaterial: (target: MaterialPreviewTarget) => self.actions.openMaterialInCanvas(target),
      setDraft: (patch: { sources?: Array<{ id: string; name: string; type: string }>; text?: string }) => {
        if (patch.text !== undefined) self.actions.setComposerText(patch.text);
        if (Array.isArray(patch.sources)) {
          self.patchComposer({
            contextPills: patch.sources.map((s) => ({
              kind: s.type === 'library-item' ? 'library-item' : 'material',
              id: s.id,
              label: s.name,
            })),
          });
        }
      },
      notify: (msg: string) => self.actions.notify(msg),
      startCoCreateWithMaterial: (source: { id: string; name: string; type: string }, promptText: string) => {
        self.actions.startNewChat();
        self.actions.addContextPill({
          kind: source.type === 'library-item' ? 'library-item' : 'material',
          id: source.id,
          label: source.name,
        });
        self.actions.setComposerText(promptText);
      },
      startCoCreateWithPrompt: (promptText: string) => {
        self.actions.startNewChat();
        self.actions.setComposerText(promptText);
      },
    };
  }
}

export interface WorkbenchActions {
  boot: () => Promise<void>;
  dispose: () => void;
  toggleSidebar: (forceOpen?: boolean) => void;
  setSidebarOpen: (open: boolean) => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setViewportWidth: (widthPx: number) => void;
  setHeaderScrolled: (scrolled: boolean) => void;
  setModelPreference: (pref: 'general-cocreate' | 'strict-lab-engineering') => void;
  setSelectedModel: (modelId: string) => void;
  exitPreview: () => Promise<void>;
  startNewChat: (options?: { projectId?: string | null; dojoId?: number | null }) => void;
  newThread: () => void;
  activateThread: (
    threadId: string,
    options?: number | { targetMessageId?: number | null; expandJobId?: string | null; navigate?: boolean },
  ) => Promise<void>;
  selectThread: (
    threadId: string,
    options?: number | { targetMessageId?: number | null; expandJobId?: string | null; navigate?: boolean },
  ) => Promise<void>;
  activate: (
    threadId: string,
    options?: number | { targetMessageId?: number | null; expandJobId?: string | null; navigate?: boolean },
  ) => Promise<void>;
  refreshActiveThread: () => Promise<void>;
  loadThreads: (options?: { reset?: boolean; projectId?: string | null; dojoId?: number | null }) => Promise<void>;
  loadMoreThreads: () => Promise<void>;
  startInlineRenameThread: (threadId: string | null) => void;
  renameThread: (threadId: string, nextTitle: string) => Promise<void>;
  togglePinThread: (threadId: string, pinned?: boolean) => Promise<void>;
  pinThread: (threadId: string, pinned: boolean) => Promise<void>;
  moveThreadToProject: (threadId: string, dojoId: number | null, projectId?: string | null) => Promise<void>;
  archiveThread: (threadId: string, titleOverride?: string) => Promise<void>;
  undoArchiveThread: (threadIdOverride?: string) => Promise<void>;
  restoreArchivedThread: (threadId: string) => Promise<void>;
  unarchiveThread: (threadId: string) => Promise<void>;
  requestDeleteThread: (threadId: string, titleOverride?: string) => void;
  deleteThread: (threadId: string) => Promise<void>;
  loadProjects: () => Promise<void>;
  selectProject: (projectIdOrRef: string | number | null, dojoIdOverride?: number | null) => Promise<void>;
  openProject: (projectId: string) => Promise<void>;
  toggleProjectExpand: (projectId: string) => void;
  createProject: (input: { name?: string; title?: string; dojoId?: number | null; iconColor?: string }) => Promise<any>;
  updateProject: (projectIdOrRef: string | number, patchBody: AnyRecord) => Promise<void>;
  updateProjectInstructions: (projectIdOrRef: string | number, customInstructions: string) => Promise<void>;
  uploadProjectMaterial: (dojoId: number, file: File) => Promise<void>;
  uploadProjectMaterials: (files: File[], dojoId?: number | null) => Promise<void>;
  removeProjectMaterial: (materialId: string) => Promise<void>;
  retryMaterialIndex: (materialId: string) => Promise<void>;
  switchBranch: (parentId: number | null, nextIndex: number) => void;
  switchMessageBranch: (messageId: number, delta: -1 | 1) => void;
  editAndBranch: (messageId: number, newContent: string, pills?: ContextPill[]) => Promise<void>;
  regenerateTurn: (assistantId: number, strategy?: string) => Promise<void>;
  forkToNewChat: (messageId?: number) => Promise<void>;
  sendTurn: (options?: {
    content?: string;
    parentMessageId?: number | null;
    contextPills?: ContextPill[];
    activeSkill?: ActiveSkillCapsule | null;
    questionReply?: AnyRecord;
    planSourceMessageId?: number;
    blueprintItems?: AnyRecord[];
    regenerateStrategy?: string;
    extra?: AnyRecord;
  }) => Promise<void>;
  stopGeneration: () => Promise<void>;
  setReplyFeedback: (messageId: number, value: 'positive' | 'negative' | null) => Promise<void>;
  toggleReasoningCollapse: (messageId: number, collapsed?: boolean) => void;
  selectGenerationOption: (messageId: number, optionId: string, generationPlan?: AnyRecord) => Promise<void>;
  startBlueprintBuild: (items: AnyRecord[], messageId: number) => Promise<void>;
  decideToolProposal: (
    messageId: number,
    proposalIndex: number,
    decision: 'APPROVED' | 'REJECTED',
    isClassroomPrepare?: boolean,
  ) => Promise<void>;
  scrollMachine: SmartScrollMachine;
  attachScrollViewport: (viewport: HTMLElement | null, content?: HTMLElement | null) => (() => void) | void;
  notifyNewTurnDomMounted: (el: HTMLElement | null) => void;
  scrollToBottom: () => void;
  setScrollTop: (scrollTop: number) => void;
  imeGuard: ImeGuard;
  imeHandlers: {
    onCompositionStart: () => void;
    onCompositionEnd: () => void;
    shouldBlockSubmitKey: (ev: any) => boolean;
  };
  setPromptText: (text: string) => void;
  setComposerText: (text: string) => void;
  addContextPill: (pill: ContextPill) => void;
  removeContextPill: (kindOrId: string, maybeId?: string) => void;
  setActiveSkill: (skill: ActiveSkillCapsule | null) => void;
  queryMentions: (query: string) => Promise<ContextPill[]>;
  querySkills: (query: string) => ActiveSkillCapsule[];
  addUploadCard: (card: UploadCardItem) => void;
  updateUploadCard: (uploadId: string, patch: Partial<UploadCardItem>) => void;
  removeUploadCard: (uploadId: string) => void;
  uploadFile: (file: File, dojoId?: number | null) => Promise<void>;
  uploadFiles: (files: File[], dojoId?: number | null) => Promise<void>;
  inspectArchive: (fileOrMaterialId: File | string) => Promise<AnyRecord>;
  enqueuePendingTurn: (contentOverride?: string) => Promise<void>;
  updatePendingTurn: (jobId: string, content: string, revision: number) => Promise<void>;
  withdrawPendingTurn: (jobId: string) => Promise<void>;
  openCanvas: (target?: CanvasOpenTarget | string, revisionNumber?: number) => Promise<void>;
  openArtifactInCanvas: (
    artifactId: string,
    revisionNumber?: number,
    viewMode?: CanvasViewMode,
    selectedStudentNumber?: string | null,
  ) => Promise<void>;
  openArtifact: (artifactId: string) => Promise<void>;
  fetchArtifactRevision: (artifactId: string, revisionNumber?: number) => Promise<Artifact | null>;
  selectGradeStudentInCanvas: (studentNumber: string | null) => void;
  patchCachedGradeSheetMeta: (
    artifactId: string,
    metaPatch: Partial<GradeSheetData>,
    revisionNumber?: number,
  ) => void;
  syncGradeSheetContent: (
    artifactId: string,
    revisionNumber: number,
    nextContent: GradeSheetData,
    options?: { persist?: boolean; instruction?: string },
  ) => Promise<Artifact | null>;
  openFileInCanvas: (file: ConversationFile) => void;
  openFile: (file: ConversationFile) => void;
  openMaterialInCanvas: (material: MaterialPreviewTarget) => void;
  openCodeSnippetInCanvas: (code: string, language?: string, title?: string) => void;
  closeCanvas: () => void;
  toggleCanvas: (forceOpen?: boolean) => void;
  setCanvasWidth: (widthPx: number, persist?: boolean) => void;
  setCanvasResizing: (isResizing: boolean) => void;
  resetCanvasWidth: () => void;
  setCanvasViewMode: (viewMode: CanvasViewMode) => void;
  setCanvasPreviewLens: (previewLens: PreviewLensMode) => void;
  setCanvasPreviewUrl: (previewUrl: string | null) => void;
  setCanvasActiveFile: (filePath: string) => void;
  selectCanvasFile: (filePath: string) => void;
  updateCanvasFileContent: (filePath: string, nextContent: string) => void;
  saveCanvasEdit: (instruction?: string) => Promise<void>;
  saveCanvasDirectEdit: (instruction?: string) => Promise<void>;
  renameArtifact: (artifactIdOrTitle: string, maybeTitle?: string) => Promise<void>;
  renameArtifactTitle: (nextTitle: string) => Promise<void>;
  checkoutCanvasRevision: (artifactIdOrRev: string | number, maybeRev?: number) => Promise<void>;
  restoreCanvasRevision: (artifactIdOrRev: string | number, maybeRev?: number) => Promise<void>;
  toggleCanvasHistoryBar: (open?: boolean) => void;
  toggleCanvasVersionDiff: (show?: boolean) => void;
  setCanvasCompareRevision: (revNum: number | null) => Promise<void>;
  setCanvasSelection: (anchor: CanvasSelectionAnchor | null) => void;
  launchCanvasPreview: (artifactId?: string) => Promise<string | null>;
  requestInlinePatch: (params: {
    artifactId?: string;
    filePath?: string;
    instruction: string;
    anchor?: CanvasSelectionAnchor | null;
    useOriginalSpeakerNotes?: boolean;
  }) => Promise<void>;
  acceptDiff: () => Promise<void>;
  revertDiff: () => void;
  jumpDiffHunk: (direction: 1 | -1) => void;
  runSandboxVerify: (artifactIdOverride?: string) => Promise<SandboxVerifyReportView>;
  sendVerifyFailureToChat: () => Promise<void>;
  toggleTutorPreview: (open?: boolean) => void;
  sendTutorPreview: (artifactIdOrPrompt: string, maybePrompt?: string) => Promise<TutorPreviewMessage | null>;
  clearTutorPreview: () => void;
  publishArtifact: (
    artifactIdOrParams: string | { artifactId?: string; dojoId: number; moduleIndex: number | null; title?: string; schedule?: PublishScheduleOptions },
    maybeParams?: { dojoId: number; moduleIndex: number | null; newModuleName?: string; schedule?: PublishScheduleOptions },
  ) => Promise<any>;
  duplicateArtifact: (artifactIdOverride?: string, targetDojoId?: number | null) => Promise<Artifact | null>;
  saveArtifactToLibrary: (artifactIdOverride?: string) => Promise<void>;
  openModal: (
    modal: Exclude<ActiveModalKind, null>,
    options?: { libraryFilter?: LibraryFilterTab; settingsTab?: SettingsModalTab; payload?: AnyRecord; threadId?: string; title?: string },
  ) => void;
  closeModal: () => void;
  searchThreads: (query: string, includeArchived?: boolean) => Promise<SearchThreadHit[]>;
  loadLibraryResources: () => Promise<void>;
  loadAgentSkills: () => Promise<void>;
  saveAgentSkill: (skill: AnyRecord) => Promise<void>;
  deleteAgentSkill: (skillId: string) => Promise<void>;
  loadArchivedThreads: (query?: string) => Promise<void>;
  updateTheme: (theme: ThemeAppearance, paletteOrMotion?: string, motion?: MotionMode) => Promise<void>;
  updateShortcuts: (shortcuts: Partial<Record<string, string | string[]>>, resetDefaults?: boolean) => Promise<void>;
  pushEscapeLayer: (idStr: string, priority: EscapeLayerPriority, handler: () => boolean | void) => () => void;
  announcePolite: (message: string, isStageBoundary?: boolean) => void;
  notify: (notice: string | null) => void;
  setError: (error: string | null) => void;
}

export const workbenchStore = new WorkbenchStore();

export function useWorkbenchStore<T = WorkbenchState>(
  selector?: (state: WorkbenchState) => T,
): T {
  return useSyncExternalStore(
    workbenchStore.subscribe,
    () => (selector ? selector(workbenchStore.getSnapshot()) : (workbenchStore.getSnapshot() as unknown as T)),
    () => (selector ? selector(workbenchStore.getSnapshot()) : (workbenchStore.getSnapshot() as unknown as T)),
  );
}

export function useWorkbenchActions(): WorkbenchActions {
  return workbenchStore.actions;
}

export {
  BUILTIN_TEACHING_SKILLS,
  MAX_PENDING_TURNS,
  PASTE_ATTACHMENT_CHAR_THRESHOLD,
  DEFAULT_SHORTCUT_BINDINGS,
  normalizeShortcutsConfig,
};
