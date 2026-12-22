import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  Circle,
  ExternalLink,
  Eye,
  List,
  Loader2,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  PictureInPicture2,
  Play,
  Sparkles,
  Terminal,
  X,
} from 'lucide-react';
import {
  buildXjHash,
  CONSOLE_V2_CHANNEL,
  ESCAPE_LEVEL,
  LabSyncChannel,
  type ClipboardPolicy,
  type DesktopFocusState,
  type DiagnosticTutorAttachment,
  type DisclosurePolicyMode,
  type MaterialChunkAnchor,
  type RuntimeEnv,
  type StudentDiagnosticReport,
  type XjAnchorTarget,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson, confirmPopover, escStack, getCsrfNonce, isPreviewStudentActive, shellBus, shortcutDispatcher } from '../shared/runtime.ts';
import { DiscussionsPanel } from './DiscussionsPanel.tsx';
import {
  ExecutableProseLayer,
  type DetectedProseEntity,
  type ProseInjectAction,
} from './ExecutableProseLayer.tsx';
import { LiveStageStepper, type LiveStageStep, type LiveStepState } from './LiveStageStepper.tsx';
import { NotesFlashcardsPanel } from './NotesFlashcardsPanel.tsx';
import {
  CheckpointWidget,
  InlineAskToolbar,
  triggerPredictivePrewarm,
  type CheckpointData,
  type LabStepItem,
} from './PlayerWidgets.tsx';
import { SpatialLabLayout, type SpatialLabMode } from './SpatialLabLayout.tsx';
import { TutorDrawer, type LabContextAttachment } from './TutorDrawer.tsx';
import type { GraderConsoleSpec } from './GraderConsole.tsx';
import {
  UnifiedRuntimeDeck,
  type RuntimeDeckTab,
  type UnifiedRuntimeDeckHandle,
} from './UnifiedRuntimeDeck.tsx';

export interface PlayerLessonItem {
  id: string;
  itemType: 'resource' | 'slide' | 'simulation' | 'checkpoint' | 'challenge' | 'coding' | 'debate' | 'rainier';
  title: string;
  href: string;
  estMinutes?: number;
  status?: 'NOT_STARTED' | 'IN_PROGRESS' | 'COMPLETED' | 'MASTERED';
  isChallenge?: boolean;
  solved?: boolean;
  isRunning?: boolean;
  exerciseMode?: string;
  runtimeEnv?: RuntimeEnv;
  clipboardPolicy?: ClipboardPolicy;
  simulationAvailable?: boolean;
  detachedWorkspaceHref?: string;
  containerId?: string | null;
  telemetryUrl?: string | null;
  allowPractice?: boolean;
  workspaceHref?: string;
  contentHtml?: string;
  iframeUrl?: string;
  labServiceUrl?: string;
  challengeId?: string | number;
  attemptId?: number | string | null;
  isHighStakesExam?: boolean;
  readOnlyObserver?: boolean;
  studentRoot?: string;
  workspaceLayout?: { studentRoot?: string };
  disclosurePolicy?: DisclosurePolicyMode;
  gradingSpec?: GraderConsoleSpec;
  checkpoints?: CheckpointData[];
  steps?: LabStepItem[];
}

export interface UnifiedPlayerConfig {
  dojoRef: string;
  dojoName: string;
  moduleIndex: number;
  moduleId: string;
  moduleTitle: string;
  activeItemId: string;
  isAuthenticated?: boolean;
  isPreviewStudent?: boolean;
  readOnlyObserver?: boolean;
  readonlySnapshotSha256?: string;
  runtimeEnv?: RuntimeEnv;
  clipboardPolicy?: ClipboardPolicy;
  simulationAvailable?: boolean;
  detachedWorkspaceHref?: string;
  items: PlayerLessonItem[];
}

type LabFeedback = {
  tone: 'success' | 'error' | 'info';
  message: string;
  linkLabel?: string;
  linkHref?: string;
};

function isGradedChallengeItem(item?: PlayerLessonItem | null): boolean {
  if (!item) return false;
  return Boolean(
    item.isChallenge ||
      (item.challengeId !== undefined && item.challengeId !== null && String(item.challengeId).trim() !== ''),
  );
}

function isItemCompleted(item?: PlayerLessonItem | null): boolean {
  if (!item) return false;
  if (isGradedChallengeItem(item)) {
    return Boolean(item.solved || item.status === 'COMPLETED' || item.status === 'MASTERED');
  }
  return item.status === 'COMPLETED' || item.status === 'MASTERED';
}

function isSimulationItem(item?: PlayerLessonItem | null): boolean {
  if (!item) return false;
  return (
    item.itemType === 'simulation' ||
    String(item.exerciseMode || '').toUpperCase() === 'SIMULATION'
  );
}

function inferRuntimeEnv(item?: PlayerLessonItem | null): RuntimeEnv {
  if (item?.runtimeEnv) return item.runtimeEnv;
  const hay = `${item?.title || ''} ${item?.contentHtml || ''}`.toLowerCase();
  if (hay.includes('win2000') || hay.includes('windows 2000') || hay.includes('ollydbg')) return 'windows2000';
  if (hay.includes('win11') || hay.includes('windows 11') || hay.includes('x64dbg')) return 'windows11';
  return 'linux';
}

export function UnifiedLearningPlayer({ config }: { config: UnifiedPlayerConfig }) {
  const [items, setItems] = useState<PlayerLessonItem[]>(config.items);
  const [activeId, setActiveId] = useState<string>(config.activeItemId || config.items[0]?.id || '');
  const [viewportWidth, setViewportWidth] = useState<number>(() =>
    typeof window !== 'undefined' ? window.innerWidth : 1440,
  );
  const isCompactViewport = viewportWidth <= 1120;
  const hasExternalModuleSpine = useMemo(
    () =>
      typeof document !== 'undefined' &&
      document.querySelectorAll('#xj-left-spine [data-xj-player-item]').length > 0,
    [],
  );
  const [outlineOpen, setOutlineOpen] = useState<boolean>(() =>
    typeof window !== 'undefined' && !hasExternalModuleSpine ? window.innerWidth > 1120 : false,
  );
  const [drawerTab, setDrawerTab] = useState<'tutor' | 'notes' | 'qa'>('tutor');
  const initialRunningItem = useMemo(
    () => config.items.find((it) => Boolean(it.isRunning || it.labServiceUrl)) || null,
    [config.items],
  );
  const [runningLabId, setRunningLabId] = useState<string | null>(() => initialRunningItem?.id || null);
  const [spatialMode, setSpatialMode] = useState<SpatialLabMode>(() => {
    if (!initialRunningItem) return 'ReadingOnly';
    return initialRunningItem.id === (config.activeItemId || config.items[0]?.id) ? 'SplitFocus' : 'LivePiP';
  });
  const [drawerOpen, setDrawerOpen] = useState<boolean>(false);
  const [proseCollapsed, setProseCollapsed] = useState<boolean>(false);
  const autoCollapsedLeftSpineRef = useRef<boolean>(false);
  const userOverrodeSpineRef = useRef<boolean>(false);
  const autoCollapsedProseRef = useRef<boolean>(false);
  const [runtimeTab, setRuntimeTab] = useState<RuntimeDeckTab>(() =>
    isSimulationItem(initialRunningItem) ? 'simulation' : 'desktop',
  );
  const [labFocusState, setLabFocusState] = useState<DesktopFocusState>('HOST_PAGE');
  const [labMetrics, setLabMetrics] = useState<{ rttMs: number | null; fps: number | null }>({ rttMs: null, fps: null });
  const [launchingId, setLaunchingId] = useState<string | null>(null);
  const [launchStatusText, setLaunchStatusText] = useState<string>('');
  const [labFeedback, setLabFeedback] = useState<Record<string, LabFeedback | null>>({});
  const [pendingQuote, setPendingQuote] = useState<{ text: string; anchorRef: string } | null>(null);
  const [pendingLabContext, setPendingLabContext] = useState<LabContextAttachment | null>(null);
  const [pendingDiagnosticContext, setPendingDiagnosticContext] = useState<DiagnosticTutorAttachment | null>(null);
  const [draftNote, setDraftNote] = useState<{ quotedText: string; anchorRef: string; isFlashcard: boolean } | null>(
    null,
  );
  const [verifiedFlags, setVerifiedFlags] = useState<Record<string, string>>({});
  const [verifyingStepId, setVerifyingStepId] = useState<string | null>(null);
  const [simulationTurn, setSimulationTurn] = useState<number | undefined>(undefined);
  const [escapeAnnouncement, setEscapeAnnouncement] = useState<string>('');

  const [liveStepsByItem, setLiveStepsByItem] = useState<Record<string, LiveStageStep[]>>(() => {
    const init: Record<string, LiveStageStep[]> = {};
    for (const it of config.items) {
      if (it.steps?.length) {
        init[it.id] = it.steps.map((s) => ({
          id: s.id,
          title: s.title,
          commandHint: s.commandHint,
          state: s.completed ? 'verified' : 'pending',
        }));
      }
    }
    return init;
  });

  const stageRef = useRef<HTMLDivElement | null>(null);
  const proseArticleRef = useRef<HTMLElement | null>(null);
  const hostEscapeFocusRef = useRef<HTMLDivElement | null>(null);
  const runtimeDeckRef = useRef<UnifiedRuntimeDeckHandle | null>(null);
  const labSyncRef = useRef<LabSyncChannel | null>(null);
  const prewarmCancelRef = useRef<(() => void) | null>(null);
  const launchAbortRef = useRef<AbortController | null>(null);
  const lastHeartbeatAt = useRef<number>(0);
  const lastSolveSyncAt = useRef<number>(0);
  const sessionId = useMemo(
    () => `xj-lab-${config.dojoRef}-${config.moduleId}-${Math.random().toString(36).slice(2, 8)}`,
    [config.dojoRef, config.moduleId],
  );
  const isAuthenticated = config.isAuthenticated !== false;
  const fullscreen = spatialMode === 'CinemaFocus';

  const hasHeaderPrimary = useMemo(
    () => typeof document !== 'undefined' && Boolean(document.querySelector('#xj-sticky-header .xj-btn-primary')),
    [],
  );

  const activeIndex = useMemo(
    () => Math.max(0, items.findIndex((item) => item.id === activeId)),
    [items, activeId],
  );
  const activeItem = items[activeIndex] || items[0];
  const runningLabItem = useMemo(
    () => (runningLabId ? items.find((i) => i.id === runningLabId) || null : null),
    [items, runningLabId],
  );

  const handleHostFocusEscape = useCallback(() => {
    try {
      (navigator as any).keyboard?.unlock?.();
    } catch {
      void 0;
    }
    setLabFocusState('HOST_PAGE');
    hostEscapeFocusRef.current?.focus();
    setEscapeAnnouncement('焦点已返回网页顶栏，可按 Esc 逐层关闭浮层或使用页面快捷键');
    window.setTimeout(() => setEscapeAnnouncement(''), 1800);
  }, []);

  useEffect(() => {
    const channel = new LabSyncChannel();
    labSyncRef.current = channel;
    const unsub = channel.subscribe((msg) => {
      if (msg.sessionId !== sessionId) return;
      if (msg.type === 'lab.telemetry.steps' && runningLabId) {
        setLiveStepsByItem((prev) => {
          const existing = prev[runningLabId] || [];
          const nextMap = new Map(existing.map((s) => [s.id, s]));
          for (const incoming of msg.steps) {
            const cur = nextMap.get(incoming.id);
            const safeState: LiveStepState =
              incoming.state === 'verified' ? 'evidence_detected' : incoming.state;
            if (cur) {
              nextMap.set(incoming.id, {
                ...cur,
                state: cur.state === 'verified' ? 'verified' : safeState,
                evidenceSummary: incoming.evidenceSummary ?? cur.evidenceSummary,
              });
            }
          }
          return { ...prev, [runningLabId]: Array.from(nextMap.values()) };
        });
      }
      if (msg.type === 'lab.challenge.solved') {
        markChallengeSolved(msg.challengeId);
      }
    });
    return () => {
      unsub();
      channel.close();
      labSyncRef.current = null;
    };
  }, [runningLabId, sessionId]);

  useEffect(() => {
    const onResize = () => {
      const w = window.innerWidth;
      setViewportWidth(w);
      if (w <= 1120) {
        setOutlineOpen(false);
        setDrawerOpen(false);
      }
    };
    window.addEventListener('resize', onResize, { passive: true });
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const isDrawerOverlay = viewportWidth < 900;
  const labOpen = Boolean(runningLabId) && spatialMode === 'SplitFocus';
  const tutorOpen = drawerOpen && spatialMode !== 'DualScreen';

  useEffect(() => {
    const onManualSidebarToggle = () => {
      userOverrodeSpineRef.current = true;
      autoCollapsedLeftSpineRef.current = false;
    };
    window.addEventListener('xj:sidebar-manual-toggle', onManualSidebarToggle);
    return () => window.removeEventListener('xj:sidebar-manual-toggle', onManualSidebarToggle);
  }, []);

  useEffect(() => {
    if (viewportWidth < 1024) return;
    if (labOpen && tutorOpen) {
      const shell = document.querySelector<HTMLElement>('[data-xj-shell]');
      const isCurrentlyCollapsed = shell?.dataset.s1Collapsed === 'true';
      if (!isCurrentlyCollapsed) {
        autoCollapsedLeftSpineRef.current = true;
        userOverrodeSpineRef.current = false;
        window.dispatchEvent(
          new CustomEvent('xj:set-sidebar-collapsed', { detail: { collapsed: true, source: 'auto' } }),
        );
      }
    } else if (autoCollapsedLeftSpineRef.current && !userOverrodeSpineRef.current) {
      autoCollapsedLeftSpineRef.current = false;
      window.dispatchEvent(
        new CustomEvent('xj:set-sidebar-collapsed', { detail: { collapsed: false, source: 'auto' } }),
      );
    }
  }, [labOpen, tutorOpen, viewportWidth]);

  useEffect(() => {
    return () => {
      if (autoCollapsedLeftSpineRef.current && !userOverrodeSpineRef.current) {
        autoCollapsedLeftSpineRef.current = false;
        window.dispatchEvent(
          new CustomEvent('xj:set-sidebar-collapsed', { detail: { collapsed: false, source: 'auto' } }),
        );
      }
    };
  }, []);

  useEffect(() => {
    if (!labOpen) {
      autoCollapsedProseRef.current = false;
      setProseCollapsed(false);
      return;
    }
    if (tutorOpen && viewportWidth >= 900 && viewportWidth < 1280) {
      setProseCollapsed((prev) => {
        if (!prev) autoCollapsedProseRef.current = true;
        return true;
      });
    } else if ((!tutorOpen || viewportWidth >= 1280) && autoCollapsedProseRef.current) {
      autoCollapsedProseRef.current = false;
      setProseCollapsed(false);
    }
  }, [labOpen, tutorOpen, viewportWidth]);

  useEffect(() => {
    if (!isDrawerOverlay || (!outlineOpen && !drawerOpen)) return;
    return escStack.push('player-overlay-drawer', ESCAPE_LEVEL.MODAL_OR_DRAWER, () => {
      if (drawerOpen) {
        setDrawerOpen(false);
        return true;
      }
      if (outlineOpen) {
        setOutlineOpen(false);
        return true;
      }
      return false;
    });
  }, [drawerOpen, isDrawerOverlay, outlineOpen]);

  const reportResumeHeartbeat = useCallback(
    (item: PlayerLessonItem, statusOverride?: string, useBeacon = false) => {
      if (isPreviewStudentActive() || config.readOnlyObserver) return;
      const now = Date.now();
      if (!useBeacon && !statusOverride && now - lastHeartbeatAt.current < 5000) return;
      lastHeartbeatAt.current = now;
      const scrollEl = stageRef.current;
      const ratio =
        scrollEl && scrollEl.scrollHeight > scrollEl.clientHeight
          ? Number((scrollEl.scrollTop / (scrollEl.scrollHeight - scrollEl.clientHeight)).toFixed(2))
          : 0;
      const payload = {
        dojo: config.dojoRef,
        moduleIndex: config.moduleIndex,
        itemType: item.itemType,
        itemId: item.id,
        status: statusOverride || item.status || 'IN_PROGRESS',
        resumeCursor: { scrollRatio: ratio },
      };
      if (useBeacon) {
        if (typeof fetch === 'function') {
          void fetch('/pwncollege_api/v1/learning/resume-state', {
            method: 'PATCH',
            credentials: 'same-origin',
            keepalive: true,
            headers: {
              Accept: 'application/json',
              'Content-Type': 'application/json',
              'CSRF-Token': getCsrfNonce(),
            },
            body: JSON.stringify(payload),
          }).catch(() => void 0);
          return;
        }
        if (typeof navigator.sendBeacon === 'function') {
          const blob = new Blob([JSON.stringify(payload)], { type: 'application/json' });
          navigator.sendBeacon('/pwncollege_api/v1/learning/resume-state', blob);
          return;
        }
      }
      void apiJson('/pwncollege_api/v1/learning/resume-state', {
        method: 'PATCH',
        body: payload,
        headers: { 'CSRF-Token': getCsrfNonce() },
      });
    },
    [config.dojoRef, config.moduleIndex],
  );

  const switchItem = useCallback(
    (target: PlayerLessonItem) => {
      if (!target || target.id === activeId) return;
      setActiveId(target.id);
      if (isCompactViewport) setOutlineOpen(false);
      if (runningLabId && spatialMode !== 'DualScreen' && spatialMode !== 'ReadingOnly') {
        if (target.id === runningLabId) {
          setSpatialMode('SplitFocus');
        } else {
          setSpatialMode('LivePiP');
        }
      }
      if (target.href && typeof history.pushState === 'function') {
        try {
          history.pushState({ xjPlayerItemId: target.id }, '', target.href);
        } catch {
          void 0;
        }
      }
      if (stageRef.current) stageRef.current.scrollTop = 0;
      reportResumeHeartbeat(target);
    },
    [activeId, isCompactViewport, reportResumeHeartbeat, runningLabId, spatialMode],
  );

  const markChallengeSolved = useCallback(
    (challengeId?: string | number | null, itemId?: string) => {
      const targetCid = challengeId !== undefined && challengeId !== null ? String(challengeId) : '';
      let matchedItem: PlayerLessonItem | null = null;
      setItems((prev) =>
        prev.map((it) => {
          const cidMatch = targetCid && it.challengeId !== undefined && String(it.challengeId) === targetCid;
          const idMatch = itemId && it.id === itemId;
          if (!cidMatch && !idMatch) return it;
          matchedItem = { ...it, solved: true, status: 'COMPLETED' };
          return matchedItem;
        }),
      );
      if (matchedItem) {
        const solvedItem = matchedItem as PlayerLessonItem;
        reportResumeHeartbeat(solvedItem, 'MASTERED');
        shellBus.publish({
          type: 'progress.item.updated',
          itemProgress: {
            dojoId: config.dojoRef,
            moduleIndex: config.moduleIndex,
            itemId: solvedItem.id,
            status: 'MASTERED',
          },
        });
      }
    },
    [config.dojoRef, config.moduleIndex, reportResumeHeartbeat],
  );

  const refreshSolveStatuses = useCallback(async () => {
    if (!isAuthenticated) return;
    const now = Date.now();
    if (now - lastSolveSyncAt.current < 5000) return;
    lastSolveSyncAt.current = now;
    try {
      const resp = await apiJson<any>(
        `/pwncollege_api/v1/learning/syllabus-progress/${encodeURIComponent(config.dojoRef)}`,
      );
      if (!resp.ok || !resp.data) return;
      const modules = Array.isArray(resp.data.modules) ? resp.data.modules : [];
      const solvedByItemId = new Set<string>();
      const solvedByChallengeId = new Set<string>();
      const statusByItemId = new Map<string, PlayerLessonItem['status']>();
      for (const mod of modules) {
        if (mod.id !== config.moduleId && Number(mod.moduleIndex) !== Number(config.moduleIndex)) continue;
        for (const row of Array.isArray(mod.items) ? mod.items : []) {
          const st = String(row.status || '').toUpperCase();
          if (row.itemId && (st === 'COMPLETED' || st === 'MASTERED' || st === 'IN_PROGRESS')) {
            statusByItemId.set(String(row.itemId), st as PlayerLessonItem['status']);
          }
          if (row.solved || st === 'MASTERED') {
            if (row.itemId) solvedByItemId.add(String(row.itemId));
            if (row.challengeId !== undefined && row.challengeId !== null) {
              solvedByChallengeId.add(String(row.challengeId));
            }
          }
        }
      }
      if (!solvedByItemId.size && !solvedByChallengeId.size && !statusByItemId.size) return;
      setItems((prev) =>
        prev.map((it) => {
          if (isGradedChallengeItem(it)) {
            if (it.solved) return it;
            const hit =
              solvedByItemId.has(it.id) ||
              (it.challengeId !== undefined && solvedByChallengeId.has(String(it.challengeId)));
            if (!hit) return it;
            return { ...it, solved: true, status: 'COMPLETED' };
          }
          const remoteStatus = statusByItemId.get(it.id);
          if (!remoteStatus || it.status === 'COMPLETED' || it.status === 'MASTERED') return it;
          if (remoteStatus === it.status) return it;
          return { ...it, status: remoteStatus };
        }),
      );
    } catch {
      void 0;
    }
  }, [config.dojoRef, config.moduleId, config.moduleIndex, isAuthenticated]);

  const launchChallengeLab = useCallback(
    async (item: PlayerLessonItem, practice = false) => {
      if (!item || !isGradedChallengeItem(item)) return;
      if (!isAuthenticated) {
        const nextUrl = `${window.location.pathname}${window.location.hash}`;
        window.location.assign(`/login?next=${encodeURIComponent(nextUrl)}`);
        return;
      }
      launchAbortRef.current?.abort();
      const controller = new AbortController();
      launchAbortRef.current = controller;
      setLaunchingId(item.id);
      setLaunchStatusText(practice ? '正在启动练习模式环境…' : '正在分配并启动实训环境…');
      setLabFeedback((prev) => ({
        ...prev,
        [item.id]: {
          tone: 'info',
          message: practice ? '正在启动练习模式 (sudo) 环境，请稍候…' : '正在启动独立实训环境，请稍候…',
        },
      }));

      try {
        const requestKey = `xj-launch-${item.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        const res = await fetch('/pwncollege_api/v1/docker', {
          method: 'POST',
          credentials: 'same-origin',
          signal: controller.signal,
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            'CSRF-Token': getCsrfNonce(),
            Prefer: 'respond-async',
            'Idempotency-Key': requestKey,
          },
          body: JSON.stringify({
            dojo: config.dojoRef,
            module: config.moduleId,
            challenge: item.id,
            practice,
          }),
        });
        if (res.status === 403) {
          const nextUrl = `${window.location.pathname}${window.location.hash}`;
          window.location.assign(`/login?next=${encodeURIComponent(nextUrl)}`);
          return;
        }
        let result = await res.json().catch(() => ({ success: false, error: `启动失败 (HTTP ${res.status})` }));
        if (result && result.accepted && result.operationId) {
          setLaunchStatusText('正在挂载实验镜像与工作目录…');
          const deadline = Date.now() + 240000;
          while (Date.now() < deadline && !controller.signal.aborted) {
            const opRes = await fetch(
              `/pwncollege_api/v1/docker/operations/${encodeURIComponent(String(result.operationId))}`,
              {
                method: 'GET',
                credentials: 'same-origin',
                cache: 'no-store',
                signal: controller.signal,
                headers: { Accept: 'application/json' },
              },
            );
            const opData = await opRes.json().catch(() => null);
            const job = opData?.operation;
            if (job && (job.status === 'succeeded' || job.status === 'failed')) {
              if (job.status === 'failed') {
                result = { success: false, error: job.error || job.result?.error || '实训环境启动失败' };
              } else {
                result = job.result || { success: true };
              }
              break;
            }
            await new Promise((resolve) => setTimeout(resolve, 1200));
          }
        }
        if (controller.signal.aborted) return;
        if (!result?.success) {
          setLabFeedback((prev) => ({
            ...prev,
            [item.id]: { tone: 'error', message: String(result?.error || '启动实训环境失败，请稍后重试。') },
          }));
          return;
        }

        const isSim = String(result.exerciseMode || item.exerciseMode || '').toUpperCase() === 'SIMULATION';
        const isHybrid = String(result.exerciseMode || item.exerciseMode || '').toUpperCase() === 'HYBRID';
        const embedUrl = `/workspace?embed=1&t=${Date.now()}`;
        const containerId = result.containerId || result.container_id || item.containerId || null;

        setItems((prev) =>
          prev.map((it) => {
            if (it.id === item.id) {
              return {
                ...it,
                isRunning: true,
                exerciseMode: result.exerciseMode || it.exerciseMode,
                containerId,
                telemetryUrl: containerId ? `/w/${encodeURIComponent(String(containerId))}/6086/telemetry/stream` : it.telemetryUrl,
                labServiceUrl: isSim ? '' : embedUrl,
                status: it.solved ? 'COMPLETED' : 'IN_PROGRESS',
              };
            }
            if (!isGradedChallengeItem(it)) return it;
            return { ...it, isRunning: false, labServiceUrl: '' };
          }),
        );

        setRunningLabId(item.id);
        setSpatialMode('SplitFocus');
        setRuntimeTab(isSim || isHybrid ? 'simulation' : 'desktop');
        setLabFeedback((prev) => ({
          ...prev,
          [item.id]: null,
        }));
        reportResumeHeartbeat(item, 'IN_PROGRESS');
      } catch (err: any) {
        if (err?.name === 'AbortError') return;
        setLabFeedback((prev) => ({
          ...prev,
          [item.id]: { tone: 'error', message: err?.message || '连接实训环境时发生网络异常，请重试。' },
        }));
      } finally {
        if (!controller.signal.aborted) {
          setLaunchingId(null);
          setLaunchStatusText('');
        }
      }
    },
    [config.dojoRef, config.moduleId, isAuthenticated, reportResumeHeartbeat, sessionId],
  );

  const submitChallengeFlag = useCallback(
    async (item: PlayerLessonItem, rawSubmission: string): Promise<{ ok: boolean; message?: string }> => {
      const submission = String(rawSubmission || '').trim();
      if (!item || !isGradedChallengeItem(item)) return { ok: false, message: '当前项不是可提交 Flag 的实训题目。' };
      if (!submission) {
        const msg = '请先输入实验获取的 Flag 再提交验证。';
        setLabFeedback((prev) => ({
          ...prev,
          [item.id]: { tone: 'error', message: msg },
        }));
        return { ok: false, message: msg };
      }
      if (submission === 'pwn.college{practice}') {
        const msg = '这是练习模式 Flag，无法计入正式完成。请以普通模式重启实训环境获取真实 Flag。';
        setLabFeedback((prev) => ({
          ...prev,
          [item.id]: {
            tone: 'error',
            message: msg,
          },
        }));
        return { ok: false, message: msg };
      }
      const challengeId = Number(item.challengeId);
      if (!Number.isInteger(challengeId) || challengeId < 1) {
        const msg = '题目编号无效，请刷新页面后重试。';
        setLabFeedback((prev) => ({
          ...prev,
          [item.id]: { tone: 'error', message: msg },
        }));
        return { ok: false, message: msg };
      }
      try {
        const isStageFlag = /^pwn\.college\{hw01\.(basic|thinking)\./.test(submission);
        const url = isStageFlag ? '/pwncollege_api/v1/workspace/environment/flags' : '/api/v1/challenges/attempt';
        const body = isStageFlag ? { challengeId, submission } : { challenge_id: challengeId, submission };
        const res = await fetch(url, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            'CSRF-Token': getCsrfNonce(),
          },
          body: JSON.stringify(body),
        });
        const payload = await res.json().catch(() => null);
        const result = payload && payload.data ? payload.data : payload;
        if (!result || (!result.status && !result.success)) {
          throw new Error(result?.error || `Flag 验证请求失败 (HTTP ${res.status})`);
        }
        if (result.status === 'authentication_required') {
          const nextUrl = `${window.location.pathname}${window.location.hash}`;
          window.location.assign(`/login?next=${encodeURIComponent(nextUrl)}`);
          return { ok: false, message: '请先登录后再提交 Flag。' };
        }
        if (result.status === 'correct' || result.status === 'already_solved') {
          setVerifiedFlags((prev) => {
            const copy = { ...prev };
            delete copy[item.id];
            return copy;
          });
          markChallengeSolved(challengeId, item.id);
          const msg =
            result.status === 'already_solved'
              ? `已完成「${item.title}」，系统判题记录已同步！`
              : `恭喜！已通过「${item.title}」系统判题验证，作业自动标记完成。`;
          setLabFeedback((prev) => ({
            ...prev,
            [item.id]: {
              tone: 'success',
              message: msg,
              linkLabel: '查看评分报告',
              linkHref: `/learning/scores/latest/${challengeId}`,
            },
          }));
          (window as any).XJ_SHELL?.toast?.(`已通过「${item.title}」判题验证！`, { variant: 'success' });
          return { ok: true, message: msg };
        }
        if (result.status === 'stage_correct') {
          const msg = String(result.message || '阶段 Flag 验证通过！');
          setLabFeedback((prev) => ({
            ...prev,
            [item.id]: {
              tone: 'success',
              message: msg,
              linkLabel: '查看分级成绩',
              linkHref: '/workspace/environment',
            },
          }));
          return { ok: true, message: msg };
        }
        if (result.status === 'incorrect') {
          const msg = 'Flag 不正确，请检查实验输出或确认未开启练习模式。';
          setLabFeedback((prev) => ({
            ...prev,
            [item.id]: { tone: 'error', message: msg },
          }));
          return { ok: false, message: msg };
        }
        const fallbackMsg = String(result.message || result.error || 'Flag 未通过验证。');
        setLabFeedback((prev) => ({
          ...prev,
          [item.id]: { tone: 'error', message: fallbackMsg },
        }));
        return { ok: false, message: fallbackMsg };
      } catch (err: any) {
        const msg = err?.message || 'Flag 提交失败，请检查网络后重试。';
        setLabFeedback((prev) => ({
          ...prev,
          [item.id]: { tone: 'error', message: msg },
        }));
        return { ok: false, message: msg };
      }
    },
    [markChallengeSolved],
  );

  const stopChallengeLab = useCallback(
    async (anchorEl?: HTMLElement | null) => {
      if (!runningLabItem) return;
      const confirmed = await confirmPopover.open({
        anchor: anchorEl || hostEscapeFocusRef.current || document.body,
        title: '停止实训环境',
        message: '正在运行的进程会结束，已保存的文件仍会保留。',
        confirmLabel: '停止环境',
        cancelLabel: '取消',
      });
      if (!confirmed) return;
      try {
        const res = await fetch('/pwncollege_api/v1/docker', {
          method: 'DELETE',
          credentials: 'same-origin',
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            'CSRF-Token': getCsrfNonce(),
            Prefer: 'respond-async',
            'Idempotency-Key': `xj-stop-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          },
          body: '{}',
        });
        const payload = await res.json().catch(() => null);
        if (payload?.accepted && payload?.operationId) {
          const deadline = Date.now() + 120000;
          while (Date.now() < deadline) {
            const opRes = await fetch(
              `/pwncollege_api/v1/docker/operations/${encodeURIComponent(String(payload.operationId))}`,
              { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } },
            );
            const opData = await opRes.json().catch(() => null);
            const job = opData?.operation;
            if (job && (job.status === 'succeeded' || job.status === 'failed')) {
              if (job.status === 'failed') {
                throw new Error(job.error || job.result?.error || '停止环境失败');
              }
              break;
            }
            await new Promise((r) => setTimeout(r, 1000));
          }
        } else if (!res.ok && !payload?.alreadyStopped) {
          throw new Error(payload?.error || `停止环境失败 (HTTP ${res.status})`);
        }
        setRunningLabId(null);
        setSpatialMode('ReadingOnly');
        setItems((prev) => prev.map((it) => (isGradedChallengeItem(it) ? { ...it, isRunning: false, labServiceUrl: '' } : it)));
        window.dispatchEvent(new CustomEvent('aisecedu:workspace-status', { detail: { running: false } }));
        (window as any).XJ_SHELL?.toast?.('实训环境已停止，已保存的文件仍保留。', { variant: 'info' });
      } catch (err: any) {
        (window as any).XJ_SHELL?.toast?.(err?.message || '停止实训环境失败，请重试。', { variant: 'error' });
      }
    },
    [runningLabItem],
  );

  const resetChallengeLab = useCallback(
    async (anchorEl?: HTMLElement | null) => {
      if (!runningLabItem) return;
      const confirmed = await confirmPopover.open({
        anchor: anchorEl || hostEscapeFocusRef.current || document.body,
        title: '重置当前题目',
        message: '将本题工作区恢复为初始状态，其他题目文件与历史成绩保留。',
        confirmLabel: '确认重置',
        cancelLabel: '取消',
        tone: 'danger',
      });
      if (!confirmed) return;
      try {
        let resetBody: Record<string, any> = {};
        const previewRes = await apiJson<any>('/pwncollege_api/v1/docker/reset');
        if (previewRes.ok && previewRes.data) {
          resetBody = {
            challengeId: previewRes.data.challengeId,
            dojoId: previewRes.data.dojoId,
            containerId: previewRes.data.containerId,
            scope: previewRes.data.scope,
          };
        }
        const res = await fetch('/pwncollege_api/v1/docker/reset', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            'CSRF-Token': getCsrfNonce(),
            Prefer: 'respond-async',
            'Idempotency-Key': `xj-reset-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          },
          body: JSON.stringify(resetBody),
        });
        const payload = await res.json().catch(() => null);
        if (payload?.accepted && payload?.operationId) {
          const deadline = Date.now() + 180000;
          while (Date.now() < deadline) {
            const opRes = await fetch(
              `/pwncollege_api/v1/docker/operations/${encodeURIComponent(String(payload.operationId))}`,
              { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } },
            );
            const opData = await opRes.json().catch(() => null);
            const job = opData?.operation;
            if (job && (job.status === 'succeeded' || job.status === 'failed')) {
              if (job.status === 'failed') {
                throw new Error(job.error || job.result?.error || '重置题目失败');
              }
              break;
            }
            await new Promise((r) => setTimeout(r, 1000));
          }
        } else if (!res.ok) {
          throw new Error(payload?.error || `重置题目失败 (HTTP ${res.status})`);
        }
        const refreshedUrl = `/workspace?embed=1&t=${Date.now()}`;
        setItems((prev) =>
          prev.map((it) => (it.id === runningLabItem.id ? { ...it, labServiceUrl: refreshedUrl } : it)),
        );
        (window as any).XJ_SHELL?.toast?.('当前题目已恢复起始状态。', { variant: 'success' });
      } catch (err: any) {
        (window as any).XJ_SHELL?.toast?.(err?.message || '重置题目失败，请重试。', { variant: 'error' });
      }
    },
    [runningLabItem],
  );

  const handleCompleteAndNext = useCallback(() => {
    if (!activeItem) return;
    if (isGradedChallengeItem(activeItem)) {
      if (isItemCompleted(activeItem)) {
        const next = items[activeIndex + 1];
        if (next) switchItem(next);
        else (window as any).XJ_SHELL?.toast?.('本章实训已全部通过验证！', { variant: 'success' });
      } else {
        (window as any).XJ_SHELL?.toast?.('该实训需启动环境并提交正确 Flag 通过系统自动判题', { variant: 'info' });
      }
      return;
    }
    setItems((prev) => prev.map((it) => (it.id === activeItem.id ? { ...it, status: 'COMPLETED' } : it)));
    reportResumeHeartbeat(activeItem, 'COMPLETED');
    shellBus.publish({
      type: 'progress.item.updated',
      itemProgress: {
        dojoId: config.dojoRef,
        moduleIndex: config.moduleIndex,
        itemId: activeItem.id,
        status: 'COMPLETED',
      },
    });
    const next = items[activeIndex + 1];
    if (next) switchItem(next);
    else (window as any).XJ_SHELL?.toast?.('本节阅读资料已完成！', { variant: 'success' });
  }, [activeIndex, activeItem, config.dojoRef, config.moduleIndex, items, reportResumeHeartbeat, switchItem]);

  const handlePopOutDualScreen = useCallback(() => {
    const baseHref =
      runningLabItem?.detachedWorkspaceHref || config.detachedWorkspaceHref || '/workspace?detached=1';
    const sep = baseHref.includes('?') ? '&' : '?';
    const url = `${baseHref}${sep}session=${encodeURIComponent(sessionId)}`;
    window.open(url, `xj-detached-${sessionId}`, 'noopener');
    setSpatialMode('DualScreen');
    setDrawerOpen(false);
  }, [config.detachedWorkspaceHref, runningLabItem?.detachedWorkspaceHref, sessionId]);

  const handleProseInject = useCallback(
    async (action: ProseInjectAction, payload: string, _entity: DetectedProseEntity): Promise<boolean> => {
      if (spatialMode === 'DualScreen' && labSyncRef.current && action !== 'open-url') {
        labSyncRef.current.send({
          type: 'lab.prose.inject',
          sessionId,
          action,
          payload,
          requestId: `prose-${Date.now()}`,
        });
        return true;
      }
      if (runtimeDeckRef.current) {
        return runtimeDeckRef.current.injectProse(action, payload);
      }
      if (action === 'clipboard' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(payload).catch(() => void 0);
        return true;
      }
      if (action === 'open-url') {
        window.open(payload, '_blank', 'noopener,noreferrer');
        return true;
      }
      (window as any).XJ_SHELL?.toast?.('请先启动右侧实训环境后再一键注入指令。', { variant: 'info' });
      return false;
    },
    [sessionId, spatialMode],
  );

  useEffect(() => {
    const onPopState = (ev: PopStateEvent) => {
      const targetId = ev.state?.xjPlayerItemId;
      if (targetId && items.some((i) => i.id === targetId)) {
        setActiveId(targetId);
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === 'hidden' && activeItem) {
        reportResumeHeartbeat(activeItem, undefined, true);
      } else if (document.visibilityState === 'visible') {
        void refreshSolveStatuses();
      }
    };
    const onFocus = () => {
      void refreshSolveStatuses();
    };
    const onWindowMessage = (ev: MessageEvent) => {
      if (ev.origin !== window.location.origin) return;
      const data = ev.data;
      if (!data || typeof data !== 'object') return;
      if (data.type === 'xj:challenge-solved' && data.challengeId) {
        markChallengeSolved(data.challengeId);
        (window as any).XJ_SHELL?.toast?.('已通过系统判题，完成状态已自动同步！', { variant: 'success' });
        return;
      }
      if (
        data.type === 'xj:runtime-escape' ||
        (data.channel === CONSOLE_V2_CHANNEL && data.type === 'runtime-escape')
      ) {
        handleHostFocusEscape();
      }
    };
    const onCustomEscape = () => handleHostFocusEscape();
    const onToggleTutor = () => {
      setDrawerOpen((v) => !v);
      setDrawerTab('tutor');
    };
    const onAnchorPanel = (ev: Event) => {
      const target = (ev as CustomEvent<XjAnchorTarget>).detail;
      if (!target?.panel) return;
      if (target.panel === 'tutor' || target.panel === 'notes' || target.panel === 'qa') {
        setDrawerOpen(true);
        setDrawerTab(target.panel);
      }
    };

    const onWorkspaceStatus = (ev: Event) => {
      const detail = (ev as CustomEvent)?.detail;
      if (detail && detail.running === false) {
        setRunningLabId(null);
        setSpatialMode('ReadingOnly');
        setItems((prev) =>
          prev.map((it) => (isGradedChallengeItem(it) ? { ...it, isRunning: false, labServiceUrl: '' } : it)),
        );
      }
    };

    window.addEventListener('popstate', onPopState);
    window.addEventListener('focus', onFocus);
    window.addEventListener('message', onWindowMessage);
    window.addEventListener('xj:runtime-escape', onCustomEscape);
    window.addEventListener('aisecedu:workspace-status', onWorkspaceStatus);
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('xj:toggle-tutor', onToggleTutor);
    window.addEventListener('xj:anchor-panel', onAnchorPanel);

    shortcutDispatcher.register({
      prevLesson: () => {
        const prev = items[activeIndex - 1];
        if (!prev) return false;
        switchItem(prev);
        return true;
      },
      nextLesson: () => {
        const next = items[activeIndex + 1];
        if (!next) return false;
        switchItem(next);
        return true;
      },
      completeAndNextLesson: () => {
        handleCompleteAndNext();
        return true;
      },
      toggleFullscreen: () => {
        setSpatialMode((prev) =>
          prev === 'CinemaFocus' ? (runningLabId ? 'SplitFocus' : 'ReadingOnly') : runningLabId ? 'CinemaFocus' : prev,
        );
        return true;
      },
      escapeTerminalOrFocusComposer: () => {
        handleHostFocusEscape();
        return true;
      },
      noteSelection: () => {
        const text = window.getSelection()?.toString().trim();
        if (!text) return false;
        setDraftNote({
          quotedText: text.slice(0, 480),
          anchorRef: buildXjHash({ item: activeItem?.id }),
          isFlashcard: false,
        });
        setDrawerOpen(true);
        setDrawerTab('notes');
        return true;
      },
    });

    const onSpineClick = (event: Event) => {
      const target = (event.target as HTMLElement | null)?.closest<HTMLElement>(
        '#xj-left-spine [data-xj-player-item]',
      );
      if (!target) return;
      const targetId = target.getAttribute('data-xj-item-id') || '';
      const matched = items.find((it) => it.id === targetId);
      if (!matched) return;
      event.preventDefault();
      switchItem(matched);
    };

    const onSpineHover = (event: Event) => {
      const target = (event.target as HTMLElement | null)?.closest<HTMLElement>(
        '#xj-left-spine [data-xj-player-item]',
      );
      if (!target) return;
      const targetId = target.getAttribute('data-xj-item-id') || '';
      const matched = items.find((it) => it.id === targetId);
      if (!matched || !isGradedChallengeItem(matched)) return;
      prewarmCancelRef.current?.();
      prewarmCancelRef.current = triggerPredictivePrewarm(config.dojoRef, config.moduleId, matched.id);
    };

    document.addEventListener('click', onSpineClick);
    document.addEventListener('pointerover', onSpineHover);

    return () => {
      document.removeEventListener('click', onSpineClick);
      document.removeEventListener('pointerover', onSpineHover);
      window.removeEventListener('popstate', onPopState);
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('message', onWindowMessage);
      window.removeEventListener('xj:runtime-escape', onCustomEscape);
      window.removeEventListener('aisecedu:workspace-status', onWorkspaceStatus);
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('xj:toggle-tutor', onToggleTutor);
      window.removeEventListener('xj:anchor-panel', onAnchorPanel);
    };
  }, [
    activeIndex,
    activeItem,
    config.dojoRef,
    config.moduleId,
    handleCompleteAndNext,
    handleHostFocusEscape,
    items,
    markChallengeSolved,
    refreshSolveStatuses,
    reportResumeHeartbeat,
    runningLabId,
    switchItem,
  ]);

  useEffect(() => {
    return () => {
      launchAbortRef.current?.abort();
      prewarmCancelRef.current?.();
    };
  }, []);

  useEffect(() => {
    if (!hasExternalModuleSpine || typeof document === 'undefined') return;
    document.querySelectorAll<HTMLElement>('#xj-left-spine [data-xj-player-item]').forEach((el) => {
      const id = el.getAttribute('data-xj-item-id') || '';
      const isCurrent = id === activeId;
      const matched = items.find((it) => it.id === id);
      el.classList.toggle('is-active', isCurrent);
      if (isCurrent) el.setAttribute('aria-current', 'page');
      else el.removeAttribute('aria-current');
      const ring = el.querySelector<HTMLElement>('.xj-status-ring');
      if (ring && matched) {
        const done = isItemCompleted(matched);
        const partial = !done && (isCurrent || Boolean(matched.isRunning) || matched.status === 'IN_PROGRESS');
        const nextState = done ? 'completed' : partial ? 'in_progress' : 'not_started';
        ring.classList.toggle('is-done', done);
        ring.classList.toggle('is-partial', partial);
        ring.dataset.state = nextState;
        if (done) {
          if (!ring.querySelector('svg')) {
            ring.innerHTML =
              '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"></polyline></svg>';
          }
        } else if (ring.innerHTML !== '') {
          ring.innerHTML = '';
        }
      }
    });
  }, [activeId, hasExternalModuleSpine, items]);

  if (!activeItem) return null;

  const prevItem = items[activeIndex - 1] || null;
  const nextItem = items[activeIndex + 1] || null;
  const currentSteps = liveStepsByItem[activeItem.id] || [];
  const activeIsChallenge = isGradedChallengeItem(activeItem);
  const activeIsSolved = isItemCompleted(activeItem);
  const activeIsRunning = Boolean(activeItem.isRunning || activeItem.labServiceUrl || runningLabId === activeItem.id);
  const activeIsLaunching = launchingId === activeItem.id;
  const activeFeedback = labFeedback[activeItem.id] || null;
  const hasAnyRunningLab = Boolean(runningLabItem);
  const verifiedStepCount = currentSteps.filter((s) => s.state === 'verified').length;
  const isReadOnlyObserver = Boolean(config.readOnlyObserver || runningLabItem?.readOnlyObserver || activeItem.readOnlyObserver);

  const handleLocateMaterialAnchor = useCallback((anchor: MaterialChunkAnchor) => {
    const container = stageRef.current;
    if (container && anchor.playerAnchorRef) {
      const target = container.querySelector<HTMLElement>(`[data-xj-anchor="${CSS.escape(anchor.playerAnchorRef)}"]`);
      if (target) {
        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }
    (window as any).XJ_SHELL?.toast?.(
      `已定位课程讲义：《${anchor.materialTitle}》P.${anchor.pageNumber} · ${anchor.sectionHeading}`,
      { variant: 'info' },
    );
  }, []);

  const handleGradingCompleted = useCallback(
    (report: StudentDiagnosticReport) => {
      if (!runningLabItem) return;
      if (report.isDisclosed && report.verifiedFlag) {
        setVerifiedFlags((prev) => ({ ...prev, [runningLabItem.id]: report.verifiedFlag as string }));
      }
      if (
        report.isDisclosed &&
        typeof report.totalScore === 'number' &&
        typeof report.maxScore === 'number' &&
        report.maxScore > 0 &&
        report.totalScore >= report.maxScore * 0.6
      ) {
        void refreshSolveStatuses();
      }
    },
    [refreshSolveStatuses, runningLabItem],
  );

  const tutorElement = (
    <TutorDrawer
      dojoRef={config.dojoRef}
      moduleIndex={config.moduleIndex}
      itemId={activeItem.id}
      itemTitle={activeItem.title}
      attemptId={activeItem.attemptId}
      isHighStakesExam={activeItem.isHighStakesExam}
      labRunning={hasAnyRunningLab}
      activeRuntimeTab={runtimeTab}
      simulationTurn={simulationTurn}
      pendingQuote={pendingQuote}
      pendingLabContext={pendingLabContext}
      pendingDiagnosticContext={pendingDiagnosticContext}
      onClearQuote={() => setPendingQuote(null)}
      onClearLabContext={() => setPendingLabContext(null)}
      onClearDiagnosticContext={() => setPendingDiagnosticContext(null)}
      onRequestLabCapture={
        hasAnyRunningLab
          ? async (mode) => {
              if (runtimeDeckRef.current) {
                return runtimeDeckRef.current.captureLabContext(mode);
              }
              return null;
            }
          : undefined
      }
      onSaveAsNote={(content) => {
        setDraftNote({
          quotedText: content.slice(0, 240),
          anchorRef: `item:${activeItem.id}`,
          isFlashcard: false,
        });
        setDrawerTab('notes');
      }}
    />
  );

  const showCompactLaunchBar =
    activeIsChallenge && (!isAuthenticated || !activeIsRunning);

  const proseContent = (
    <>
      {showCompactLaunchBar && (
        <section className="xj-lab-launch-strip" data-testid="player-lab-panel" aria-label="启动实训环境">
          {!isAuthenticated ? (
            <a
              className={`xj-btn ${hasHeaderPrimary ? 'xj-btn-secondary' : 'xj-btn-primary'} xj-btn-sm`}
              href={`/login?next=${encodeURIComponent(activeItem.href || window.location.pathname)}`}
            >
              <Play size={13} />
              登录以启动实训
            </a>
          ) : (
            <>
              <button
                type="button"
                className={`xj-btn ${hasHeaderPrimary ? 'xj-btn-secondary' : 'xj-btn-primary'} xj-btn-sm`}
                data-testid="player-launch-lab"
                disabled={activeIsLaunching}
                onClick={() => void launchChallengeLab(activeItem, false)}
              >
                {activeIsLaunching ? <Loader2 size={13} className="xj-spin" /> : <Play size={13} />}
                {activeIsLaunching ? launchStatusText || '启动中…' : '启动实训环境'}
              </button>
              {activeItem.allowPractice !== false && (
                <button
                  type="button"
                  className="xj-btn xj-btn-ghost xj-btn-sm"
                  disabled={activeIsLaunching}
                  title="提权调试模式（产出练习 Flag，不计入正式完成）"
                  onClick={() => void launchChallengeLab(activeItem, true)}
                >
                  练习模式
                </button>
              )}
            </>
          )}
        </section>
      )}

      {activeFeedback && (
        <div
          className={`xj-lab-feedback is-${activeFeedback.tone}`}
          role="status"
          data-testid="player-lab-feedback"
          style={{ marginBottom: 12 }}
        >
          <span>{activeFeedback.message}</span>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            {activeFeedback.linkHref && activeFeedback.linkLabel && (
              <a
                className="xj-btn xj-btn-ghost xj-btn-sm"
                href={activeFeedback.linkHref}
                target={activeFeedback.linkHref.startsWith('/workspace') ? '_blank' : undefined}
                rel={activeFeedback.linkHref.startsWith('/workspace') ? 'noopener noreferrer' : undefined}
              >
                {activeFeedback.linkLabel}
                <ExternalLink size={12} />
              </a>
            )}
            <button
              type="button"
              className="xj-icon-btn xj-icon-btn-sm"
              aria-label="关闭提示"
              onClick={() => setLabFeedback((prev) => ({ ...prev, [activeItem.id]: null }))}
            >
              <X size={13} />
            </button>
          </div>
        </div>
      )}

      {(currentSteps.length > 0 || Boolean(verifiedFlags[activeItem.id])) && (
        <LiveStageStepper
          steps={currentSteps}
          telemetryUrl={activeIsRunning ? activeItem.telemetryUrl : null}
          verifiedFlag={verifiedFlags[activeItem.id] || null}
          verifyingStepId={verifyingStepId}
          onTelemetrySteps={(incoming) => {
            setLiveStepsByItem((prev) => {
              const list = prev[activeItem.id] || [];
              const map = new Map(list.map((s) => [s.id, s]));
              for (const item of incoming) {
                const cur = map.get(item.id);
                if (cur && cur.state !== 'verified') {
                  map.set(item.id, { ...cur, state: item.state, evidenceSummary: item.evidenceSummary });
                }
              }
              return { ...prev, [activeItem.id]: Array.from(map.values()) };
            });
          }}
          onRunHostVerify={async (stepId) => {
            setVerifyingStepId(stepId);
            if (runtimeDeckRef.current) {
              await runtimeDeckRef.current.triggerHostVerify(stepId);
            }
            setVerifyingStepId(null);
          }}
          onApplyVerifiedFlag={(flag) => {
            void submitChallengeFlag(activeItem, flag);
          }}
          onAskAiFailure={(summary) => {
            setPendingLabContext({ failedCheckSummary: summary, activeRuntimeTab: 'grader' });
            setDrawerOpen(true);
            setDrawerTab('tutor');
          }}
        />
      )}

      {activeItem.contentHtml && (
        <>
          <article
            ref={proseArticleRef}
            className="xj-prose"
            data-xj-anchor={`item:${activeItem.id}`}
            dangerouslySetInnerHTML={{ __html: activeItem.contentHtml }}
          />
          <ExecutableProseLayer
            containerRef={proseArticleRef}
            contentKey={`${activeItem.id}:${activeItem.contentHtml.length}`}
            isHighStakesExam={activeItem.isHighStakesExam}
            onInject={handleProseInject}
          />
        </>
      )}

      {activeItem.checkpoints?.map((cp) => (
        <CheckpointWidget
          key={cp.id}
          checkpoint={cp}
          onPassed={() => reportResumeHeartbeat(activeItem, 'IN_PROGRESS')}
        />
      ))}

      <InlineAskToolbar
        containerRef={stageRef}
        onAskAi={(quote, anchorRef) => {
          setPendingQuote({ text: quote, anchorRef });
          setDrawerOpen(true);
          setDrawerTab('tutor');
        }}
        onAddNote={(quote, anchorRef) => {
          setDraftNote({ quotedText: quote, anchorRef, isFlashcard: false });
          setDrawerOpen(true);
          setDrawerTab('notes');
        }}
        onCreateFlashcard={(quote, anchorRef) => {
          setDraftNote({ quotedText: quote, anchorRef, isFlashcard: true });
          setDrawerOpen(true);
          setDrawerTab('notes');
        }}
      />
    </>
  );

  const runningStudentRoot = runningLabItem
    ? runningLabItem.gradingSpec?.studentRoot ||
      runningLabItem.studentRoot ||
      runningLabItem.workspaceLayout?.studentRoot
    : undefined;

  const labContent = runningLabItem ? (
    <UnifiedRuntimeDeck
      ref={runtimeDeckRef}
      key={runningLabItem.id}
      itemId={runningLabItem.id}
      title={runningLabItem.title}
      challengeId={runningLabItem.challengeId}
      attemptId={runningLabItem.attemptId}
      labServiceUrl={runningLabItem.labServiceUrl}
      workspaceHref={runningLabItem.workspaceHref}
      containerId={runningLabItem.containerId}
      exerciseMode={runningLabItem.exerciseMode}
      runtimeEnv={runningLabItem.runtimeEnv || config.runtimeEnv || inferRuntimeEnv(runningLabItem)}
      studentRoot={runningStudentRoot}
      gradingSpec={runningLabItem.gradingSpec}
      clipboardPolicy={
        runningLabItem.clipboardPolicy ||
        config.clipboardPolicy ||
        (runningLabItem.isHighStakesExam ? 'locked' : 'bidirectional')
      }
      isHighStakesExam={runningLabItem.isHighStakesExam}
      readOnlyObserver={isReadOnlyObserver}
      activeTab={runtimeTab}
      onTabChange={setRuntimeTab}
      onRuntimeEscape={handleHostFocusEscape}
      onFocusStateChange={setLabFocusState}
      onTelemetryUpdate={(m) => setLabMetrics({ rttMs: m.rttMs, fps: m.fps })}
      onVerifiedFlag={(flag) => setVerifiedFlags((prev) => ({ ...prev, [runningLabItem.id]: flag }))}
      onSubmitFlag={async (flag) => {
        if (isReadOnlyObserver) {
          return { ok: false, message: '只读观测模式不可提交 Flag。' };
        }
        return submitChallengeFlag(runningLabItem, flag);
      }}
      onLocateMaterialAnchor={handleLocateMaterialAnchor}
      onAskAiWithDiagnostic={(ctx) => {
        setPendingDiagnosticContext(ctx);
        setDrawerOpen(true);
        setDrawerTab('tutor');
        if (spatialMode === 'CinemaFocus') setSpatialMode('SplitFocus');
      }}
      onGradingCompleted={handleGradingCompleted}
      onAskAiWithContext={(ctx) => {
        setPendingLabContext(ctx);
        setDrawerOpen(true);
        setDrawerTab('tutor');
        if (spatialMode === 'CinemaFocus') setSpatialMode('SplitFocus');
      }}
      onSimulationSolved={() => {
        markChallengeSolved(runningLabItem.challengeId, runningLabItem.id);
        (window as any).XJ_SHELL?.toast?.(`已通过「${runningLabItem.title}」攻防仿真验证！`, { variant: 'success' });
      }}
      onSimulationSnapshotChange={(snap) => setSimulationTurn(snap.turn)}
      onRestartLab={async (anchorEl) => {
        const confirmed = await confirmPopover.open({
          anchor: anchorEl || hostEscapeFocusRef.current || document.body,
          title: '重启实训环境',
          message: '正在运行的进程会结束，已保存的文件仍会保留。',
          confirmLabel: '重启环境',
          cancelLabel: '取消',
        });
        if (!confirmed) return;
        await launchChallengeLab(runningLabItem, false);
      }}
      onStopLab={stopChallengeLab}
      onResetLab={resetChallengeLab}
    />
  ) : null;

  useEffect(() => {
    const toggleBtn = document.querySelector<HTMLButtonElement>('[data-testid="topbar-tutor-sidebar-toggle"]');
    if (toggleBtn) {
      toggleBtn.setAttribute('aria-pressed', drawerOpen ? 'true' : 'false');
      toggleBtn.classList.toggle('is-active', drawerOpen);
      toggleBtn.title = drawerOpen ? '收起 AI 助教侧边栏' : 'AI 助教侧边栏';
    }
    window.dispatchEvent(new CustomEvent('xj:tutor-state', { detail: { open: drawerOpen } }));
  }, [drawerOpen]);

  return (
    <div
      className="xj-player-viewport"
      data-testid="unified-learning-player"
      data-fullscreen={fullscreen ? 'true' : 'false'}
      data-spatial-mode={spatialMode}
      data-lab-focus={labFocusState}
      style={{
        height: fullscreen ? '100dvh' : '100%',
        position: fullscreen ? 'fixed' : 'relative',
        inset: fullscreen ? 0 : undefined,
        zIndex: fullscreen ? ('var(--cgpt-z-cinema, 55)' as any) : undefined,
      }}
    >
      <div
        role="status"
        aria-live="assertive"
        style={{
          position: 'absolute',
          width: 1,
          height: 1,
          overflow: 'hidden',
          clip: 'rect(0 0 0 0)',
          whiteSpace: 'nowrap',
        }}
      >
        {escapeAnnouncement}
      </div>

      {!fullscreen && !hasExternalModuleSpine && outlineOpen && (
        <aside
          aria-label="本章学习序列"
          className="xj-player-outline"
          data-drawer={isCompactViewport ? 'true' : 'false'}
        >
          <div
            style={{
              padding: '10px 12px',
              borderBottom: '1px solid var(--cgpt-border-subtle)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
            }}
          >
            <div style={{ minWidth: 0 }}>
              <div
                style={{
                  fontSize: 12,
                  color: 'var(--cgpt-text-tertiary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {config.dojoName}
              </div>
              <div
                style={{
                  fontSize: 13.5,
                  fontWeight: 600,
                  marginTop: 2,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {config.moduleTitle}
              </div>
            </div>
            {isCompactViewport && (
              <button
                type="button"
                className="xj-icon-btn xj-icon-btn-sm"
                aria-label="收起章节目录"
                onClick={() => setOutlineOpen(false)}
              >
                <X size={15} />
              </button>
            )}
          </div>
          <div style={{ flex: 1, overflowY: 'auto', padding: 8, display: 'flex', flexDirection: 'column', gap: 2 }}>
            {items.map((item) => {
              const isCurrent = item.id === activeItem.id;
              const isLab = item.itemType === 'challenge' || item.itemType === 'coding' || Boolean(item.labServiceUrl);
              return (
                <button
                  key={item.id}
                  type="button"
                  data-xj-item={item.id}
                  className={`xj-s1-item${isCurrent ? ' is-active' : ''}`}
                  aria-current={isCurrent ? 'page' : undefined}
                  onMouseEnter={() => {
                    if (isLab) {
                      prewarmCancelRef.current?.();
                      prewarmCancelRef.current = triggerPredictivePrewarm(config.dojoRef, config.moduleId, item.id);
                    }
                  }}
                  onMouseLeave={() => {
                    prewarmCancelRef.current?.();
                    prewarmCancelRef.current = null;
                  }}
                  onClick={() => switchItem(item)}
                >
                  {item.status === 'COMPLETED' || item.status === 'MASTERED' ? (
                    <CheckCircle2 size={15} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
                  ) : isLab ? (
                    <Terminal size={15} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                  ) : (
                    <Circle size={14} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
                  )}
                  <span className="xj-s1-item-label">{item.title}</span>
                  {item.estMinutes ? <span className="xj-s1-item-meta">{item.estMinutes}m</span> : null}
                </button>
              );
            })}
          </div>
        </aside>
      )}

      <div className="xj-player-main">
        <div
          ref={hostEscapeFocusRef}
          tabIndex={-1}
          data-testid="player-host-topbar"
          style={{
            height: 38,
            paddingInline: 12,
            borderBottom: '1px solid var(--cgpt-border-subtle)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            flexShrink: 0,
            minWidth: 0,
            outline: 'none',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            {!fullscreen && !hasExternalModuleSpine && isCompactViewport && (
              <button
                type="button"
                className="xj-icon-btn xj-icon-btn-sm"
                aria-label="展开本章目录"
                onClick={() => setOutlineOpen((v) => !v)}
              >
                <List size={15} />
              </button>
            )}
            {activeIsChallenge ? (
              <Terminal size={15} style={{ flexShrink: 0, color: 'var(--cgpt-accent-brand)' }} />
            ) : (
              <BookOpen size={15} style={{ flexShrink: 0 }} />
            )}
            <strong style={{ fontSize: 13.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {activeItem.title}
            </strong>
            {isReadOnlyObserver && (
              <span
                data-testid="player-readonly-observer-badge"
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  height: 22,
                  paddingInline: 8,
                  borderRadius: 'var(--cgpt-radius-pill)',
                  background: 'var(--cgpt-status-warn-soft)',
                  color: 'var(--cgpt-status-warn)',
                  fontSize: 11.5,
                  fontWeight: 600,
                  flexShrink: 0,
                }}
              >
                <Eye size={12} strokeWidth={1.75} />
                只读快照
                {config.readonlySnapshotSha256 ? ` · #${config.readonlySnapshotSha256.slice(0, 8)}` : ''}
              </span>
            )}
            {activeIsChallenge && activeIsSolved && (
              <span
                className="xj-lab-status-badge is-solved"
                data-testid="player-challenge-status"
              >
                <CheckCircle2 size={12} />
                已通过
              </span>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
            {labOpen && !proseCollapsed && (
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                data-testid="player-collapse-prose"
                title="收起左侧题面以最大化实训环境"
                onClick={() => {
                  autoCollapsedProseRef.current = false;
                  setProseCollapsed(true);
                }}
              >
                <PanelLeftClose size={13} />
                <span>收起题面</span>
              </button>
            )}
            {labOpen && proseCollapsed && (
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                data-testid="player-expand-prose"
                title="展开左侧题面与步骤说明"
                onClick={() => {
                  autoCollapsedProseRef.current = false;
                  setProseCollapsed(false);
                }}
              >
                <PanelLeftOpen size={13} />
                <span>查看题面</span>
              </button>
            )}
            {hasAnyRunningLab && spatialMode === 'ReadingOnly' && (
              <button
                type="button"
                className="xj-btn xj-btn-primary xj-btn-sm"
                data-testid="player-expand-lab"
                title="展开正在运行的实训环境"
                onClick={() => setSpatialMode('SplitFocus')}
              >
                <PanelRightOpen size={13} />
                <span>展开实训环境</span>
              </button>
            )}
            {hasAnyRunningLab && spatialMode !== 'ReadingOnly' && spatialMode !== 'DualScreen' && spatialMode !== 'CinemaFocus' && (
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                data-testid="player-collapse-lab"
                title="收起右侧实训环境（后台保持运行）"
                onClick={() => setSpatialMode('ReadingOnly')}
              >
                <PanelRightClose size={13} />
                <span>收起环境</span>
              </button>
            )}
            {hasAnyRunningLab && (
              <div className="xj-segmented" role="group" aria-label="空间编排模式" data-testid="spatial-mode-switcher">
                <button
                  type="button"
                  data-testid="runtime-pip-btn"
                  className={`xj-segmented-item${spatialMode === 'LivePiP' ? ' is-active' : ''}`}
                  title="画中画伴读"
                  onClick={() => setSpatialMode('LivePiP')}
                >
                  <PictureInPicture2 size={13} />
                </button>
                <button
                  type="button"
                  data-testid="runtime-dualscreen-btn"
                  className={`xj-segmented-item${spatialMode === 'DualScreen' ? ' is-active' : ''}`}
                  title="双屏协同"
                  onClick={handlePopOutDualScreen}
                >
                  <ExternalLink size={13} />
                </button>
              </div>
            )}
          </div>
        </div>

        <SpatialLabLayout
          mode={spatialMode}
          courseId={config.dojoRef}
          viewportWidth={viewportWidth}
          drawerOpen={drawerOpen}
          proseCollapsed={proseCollapsed}
          hasRunningLab={hasAnyRunningLab}
          sessionId={sessionId}
          labSync={labSyncRef.current}
          rttMs={labMetrics.rttMs}
          stepProgressLabel={`步骤 ${verifiedStepCount}/${currentSteps.length}`}
          onModeChange={setSpatialMode}
          onCinemaAskAi={async () => {
            const cap = await runtimeDeckRef.current?.captureLabContext('viewport');
            if (cap) setPendingLabContext(cap);
            setSpatialMode('SplitFocus');
            setDrawerOpen(true);
            setDrawerTab('tutor');
          }}
          onCinemaOpenHotkeys={() => runtimeDeckRef.current?.toggleSoftkeys()}
          onCinemaOpenSteps={() => runtimeDeckRef.current?.setTab('grader')}
          onScrollStage={() => reportResumeHeartbeat(activeItem)}
          stageRef={stageRef}
          proseContent={proseContent}
          proseFooter={
            <div className="xj-flow-bar" data-testid="player-flow-bar">
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                disabled={!prevItem}
                onClick={() => prevItem && switchItem(prevItem)}
              >
                <ArrowLeft size={14} />
                上一节
              </button>

              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 12.5, color: 'var(--cgpt-text-tertiary)', fontVariantNumeric: 'tabular-nums' }}>
                  {activeIndex + 1} / {items.length}
                </span>
                {activeIsChallenge && activeIsSolved && (
                  <span
                    className="xj-flow-status is-solved"
                    data-testid="player-solved-badge"
                  >
                    <CheckCircle2 size={14} />
                    已通过
                  </span>
                )}
              </div>

              {activeIsChallenge ? (
                nextItem ? (
                  <button
                    type="button"
                    className="xj-btn xj-btn-secondary xj-btn-sm"
                    data-testid="player-next-item"
                    onClick={() => switchItem(nextItem)}
                  >
                    下一节
                    <ArrowRight size={14} />
                  </button>
                ) : (
                  <a
                    className="xj-btn xj-btn-secondary xj-btn-sm"
                    href={`/dojo/${encodeURIComponent(config.dojoRef)}/learning`}
                    data-testid="player-view-mastery"
                  >
                    成绩掌握度
                    <ArrowRight size={14} />
                  </a>
                )
              ) : (
                <button
                  type="button"
                  className={`xj-btn ${hasHeaderPrimary ? 'xj-btn-secondary' : 'xj-btn-primary'} xj-btn-sm`}
                  data-testid="player-complete-next"
                  onClick={handleCompleteAndNext}
                >
                  <Check size={14} />
                  {nextItem ? '完成并继续' : '标记已读'}
                  {nextItem && <ArrowRight size={14} />}
                </button>
              )}
            </div>
          }
          labContent={labContent}
          dualScreenTutorContent={tutorElement}
        />
      </div>

      {drawerOpen && spatialMode !== 'DualScreen' && (
        <aside
          aria-label="伴学与实训抽屉"
          data-testid="player-s3-drawer"
          className="xj-player-companion"
          data-drawer={isDrawerOverlay ? 'true' : 'false'}
          style={
            isDrawerOverlay
              ? undefined
              : {
                  flex: '0 0 340px',
                  width: 340,
                  height: '100%',
                  borderLeft: '1px solid var(--cgpt-border-subtle)',
                }
          }
        >
          <div className="xj-s3-header" style={{ height: 44, flexBasis: 44, paddingInline: 8 }}>
            <div
              className="xj-segmented"
              role="tablist"
              aria-label="伴学面板切换"
              style={{ flex: 1, minWidth: 0, gap: 2 }}
            >
              <button
                type="button"
                role="tab"
                className={`xj-segmented-item${drawerTab === 'tutor' ? ' is-active' : ''}`}
                aria-selected={drawerTab === 'tutor'}
                style={{ flex: 1, minWidth: 0, padding: '0 6px', fontSize: 12.5 }}
                onClick={() => setDrawerTab('tutor')}
              >
                <Sparkles size={13} />
                AI 助教
              </button>
              <button
                type="button"
                role="tab"
                className={`xj-segmented-item${drawerTab === 'notes' ? ' is-active' : ''}`}
                aria-selected={drawerTab === 'notes'}
                style={{ flex: 1, minWidth: 0, padding: '0 6px', fontSize: 12.5 }}
                onClick={() => setDrawerTab('notes')}
              >
                <BookOpen size={13} />
                笔记
              </button>
              <button
                type="button"
                role="tab"
                className={`xj-segmented-item${drawerTab === 'qa' ? ' is-active' : ''}`}
                aria-selected={drawerTab === 'qa'}
                style={{ flex: 1, minWidth: 0, padding: '0 6px', fontSize: 12.5 }}
                onClick={() => setDrawerTab('qa')}
              >
                <MessageSquare size={13} />
                问答
              </button>
            </div>
            <button
              type="button"
              className="xj-icon-btn xj-icon-btn-sm"
              aria-label="关闭伴学抽屉"
              onClick={() => setDrawerOpen(false)}
            >
              <X size={15} />
            </button>
          </div>

          <div
            style={{
              flex: 1,
              minHeight: 0,
              display: drawerTab === 'tutor' ? 'flex' : 'none',
              flexDirection: 'column',
            }}
          >
            {tutorElement}
          </div>

          {drawerTab === 'notes' && (
            <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
              <NotesFlashcardsPanel
                dojoRef={config.dojoRef}
                moduleIndex={config.moduleIndex}
                itemId={activeItem.id}
                draftNote={draftNote}
                onClearDraft={() => setDraftNote(null)}
              />
            </div>
          )}

          {drawerTab === 'qa' && (
            <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
              <DiscussionsPanel
                dojoRef={config.dojoRef}
                moduleIndex={config.moduleIndex}
                itemId={activeItem.id}
              />
            </div>
          )}
        </aside>
      )}
    </div>
  );
}
