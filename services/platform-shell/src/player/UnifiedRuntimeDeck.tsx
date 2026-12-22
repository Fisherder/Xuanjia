import React, {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  ArrowLeft,
  Check,
  ChevronDown,
  Clipboard,
  Code2,
  Command,
  Download,
  Eye,
  FolderOpen,
  History,
  Keyboard,
  Languages,
  Loader2,
  Lock,
  Monitor,
  MoreHorizontal,
  Network,
  Plus,
  Power,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Terminal,
  Trash2,
  Upload,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';
import {
  ClipboardEchoGuard,
  computeAnchorZoom,
  computeFullJitterBackoffMs,
  computeGuestResolution,
  DesktopErgonomicsBridge,
  ESCAPE_LEVEL,
  isClipboardActionAllowed,
  mapHostToGuestPoint,
  observePhysicalBox,
  QualityHysteresisController,
  SOFTKEY_PRESETS,
  type ClipboardPolicy,
  type DesktopFocusState,
  type DiagnosticTutorAttachment,
  type DisplayScaleMode,
  type KeymapMode,
  type MaterialChunkAnchor,
  type QualityTier,
  type RuntimeEnv,
  type StudentDiagnosticReport,
  type ViewportZoomState,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson, escStack, getCsrfNonce } from '../shared/runtime.ts';
import { CyberCanvasStage, type SimulationDrillDownContext } from '../simulation/CyberCanvasStage.tsx';
import type { ProseInjectAction } from './ExecutableProseLayer.tsx';
import {
  GraderConsole,
  type GraderConsoleHandle,
  type GraderConsoleSpec,
} from './GraderConsole.tsx';

export type RuntimeDeckTab = 'desktop' | 'terminal' | 'editor' | 'simulation' | 'files' | 'grader';

export interface WorkspaceCheckpointItem {
  id: string;
  label: string;
  createdAt: string;
  sizeBytes?: number;
  runtime?: string;
}

export interface GraderCaseResult {
  id: string;
  name: string;
  passed: boolean;
  expected?: string;
  actual?: string;
  message?: string;
}

export interface UnifiedRuntimeDeckHandle {
  injectProse: (action: ProseInjectAction, payload: string) => Promise<boolean>;
  sendChord: (chord: string) => boolean;
  captureLabContext: (
    mode: 'viewport' | 'region' | 'terminal-tail',
  ) => Promise<{ screenshotDataUrl?: string; terminalTail?: string; activeRuntimeTab: RuntimeDeckTab } | null>;
  setTab: (tab: RuntimeDeckTab) => void;
  toggleSoftkeys: () => void;
  openImePod: () => void;
  triggerHostVerify: (stepId?: string) => Promise<void>;
}

export interface UnifiedRuntimeDeckProps {
  itemId: string;
  title: string;
  challengeId?: string | number;
  attemptId?: string | number | null;
  labServiceUrl?: string;
  workspaceHref?: string;
  containerId?: string | null;
  exerciseMode?: string;
  runtimeEnv?: RuntimeEnv;
  studentRoot?: string;
  gradingSpec?: GraderConsoleSpec;
  clipboardPolicy?: ClipboardPolicy;
  isHighStakesExam?: boolean;
  readOnlyObserver?: boolean;
  initialTab?: RuntimeDeckTab;
  activeTab?: RuntimeDeckTab;
  onTabChange?: (tab: RuntimeDeckTab) => void;
  onRuntimeEscape?: () => void;
  onFocusStateChange?: (state: DesktopFocusState) => void;
  onTelemetryUpdate?: (metrics: { rttMs: number; fps: number; qualityTier: QualityTier }) => void;
  onVerifiedFlag?: (flag: string) => void;
  onSubmitFlag?: (flag: string) => Promise<{ ok: boolean; message?: string }> | void;
  onLocateMaterialAnchor?: (anchor: MaterialChunkAnchor) => void;
  onAskAiWithDiagnostic?: (ctx: DiagnosticTutorAttachment) => void;
  onGradingCompleted?: (report: StudentDiagnosticReport) => void;
  onAskAiWithContext?: (ctx: {
    screenshotDataUrl?: string;
    terminalTail?: string;
    failedCheckSummary?: string;
    activeRuntimeTab?: string;
  }) => void;
  onSimulationSolved?: (run: any) => void;
  onSimulationSnapshotChange?: (summary: { runId: string; turn: number; publicState: Record<string, any> }) => void;
  onEnterPiP?: () => void;
  onEnterCinema?: () => void;
  onPopOutDualScreen?: () => void;
  onRestartLab?: (anchorEl?: HTMLElement | null) => Promise<void> | void;
  onStopLab?: (anchorEl?: HTMLElement | null) => Promise<void> | void;
  onResetLab?: (anchorEl?: HTMLElement | null) => Promise<void> | void;
}

interface RemoteFileEntry {
  name: string;
  path: string;
  isDir: boolean;
  size?: number;
}

const QUALITY_LABELS: Record<QualityTier, string> = {
  Q3: 'Q3 极致无损',
  Q2: 'Q2 清晰文本',
  Q1: 'Q1 均衡流化',
  Q0: 'Q0 弱网极速',
};

const QUALITY_TITLES: Record<QualityTier, string> = {
  Q3: 'Q3 ULTRA_CRISP — 无损文字优先',
  Q2: 'Q2 CRISP_TEXT — 清晰文本模式',
  Q1: 'Q1 BALANCED — 动态均衡 + 400ms 静止无损补帧',
  Q0: 'Q0 LOW_BW_TURBO — 弱网极速抗抖动',
};

const DISPLAY_MODE_LABELS: Record<DisplayScaleMode, string> = {
  'crisp-integer': '整数锐利 2×',
  'native-hidpi': '视网膜原生',
  'dynamic-fit': '自适应填充',
  'pixel-1to1': '原始像素 1:1',
};

const DISPLAY_MODE_TITLES: Record<DisplayScaleMode, string> = {
  'crisp-integer': 'crisp-integer — Retina 2× 整数倍锐利渲染（适合 Win2000/OllyDbg）',
  'native-hidpi': 'native-hidpi — 1:1 物理像素原生高分渲染',
  'dynamic-fit': 'dynamic-fit — 自适应容器等比缩放',
  'pixel-1to1': 'pixel-1to1 — 原始帧缓冲 1:1 零重采样',
};

const CLIPBOARD_POLICY_LABELS: Record<ClipboardPolicy, string> = {
  bidirectional: '剪贴板双向',
  guest_to_host_only: '仅允许复制出',
  flag_only: '仅核验 Flag',
  locked: '考场剪贴板锁定',
};

function buildTabIframeUrl(baseUrl: string | undefined, tab: 'desktop' | 'terminal' | 'editor'): string {
  const serviceParam = tab === 'editor' ? 'code' : tab;
  const fallback = `/workspace?embed=1&service=${serviceParam}`;
  if (!baseUrl) return fallback;
  try {
    const u = new URL(baseUrl, typeof window !== 'undefined' ? window.location.origin : 'http://localhost');
    u.searchParams.set('embed', '1');
    u.searchParams.set('service', serviceParam);
    return `${u.pathname}${u.search}`;
  } catch {
    return fallback;
  }
}

export const UnifiedRuntimeDeck = forwardRef<UnifiedRuntimeDeckHandle, UnifiedRuntimeDeckProps>(
  function UnifiedRuntimeDeck(
    {
      itemId,
      title,
      challengeId,
      attemptId,
      labServiceUrl,
      workspaceHref,
      containerId,
      exerciseMode,
      runtimeEnv = 'linux',
      studentRoot,
      gradingSpec,
      clipboardPolicy = 'bidirectional',
      isHighStakesExam = false,
      readOnlyObserver = false,
      initialTab,
      activeTab: controlledTab,
      onTabChange,
      onRuntimeEscape,
      onFocusStateChange,
      onTelemetryUpdate,
      onVerifiedFlag,
      onSubmitFlag,
      onLocateMaterialAnchor,
      onAskAiWithDiagnostic,
      onGradingCompleted,
      onAskAiWithContext,
      onSimulationSolved,
      onSimulationSnapshotChange,
      onRestartLab,
      onStopLab,
      onResetLab,
    },
    ref,
  ) {
    const isSimulationOnly = String(exerciseMode || '').toUpperCase() === 'SIMULATION';
    const [internalTab, setInternalTab] = useState<RuntimeDeckTab>(
      () => initialTab || (isSimulationOnly ? 'simulation' : 'desktop'),
    );
    const activeTab = controlledTab ?? internalTab;
    const setTab = useCallback(
      (next: RuntimeDeckTab) => {
        setInternalTab(next);
        onTabChange?.(next);
      },
      [onTabChange],
    );

    const [visitedTabs, setVisitedTabs] = useState<Set<RuntimeDeckTab>>(() => new Set([activeTab]));
    useEffect(() => {
      setVisitedTabs((prev) => {
        if (prev.has(activeTab)) return prev;
        const next = new Set(prev);
        next.add(activeTab);
        return next;
      });
    }, [activeTab]);

    const [focusState, setFocusState] = useState<DesktopFocusState>(
      readOnlyObserver ? 'READONLY_OBSERVER' : 'HOST_PAGE',
    );
    const [displayMode, setDisplayMode] = useState<DisplayScaleMode>(() => {
      const dpr = typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1;
      if (runtimeEnv === 'windows2000' && dpr >= 1.75) return 'crisp-integer';
      if (runtimeEnv === 'linux' || runtimeEnv === 'windows11') return 'native-hidpi';
      return 'dynamic-fit';
    });
    const [keymapMode, setKeymapMode] = useState<KeymapMode>('smart');
    const [qualityTier, setQualityTier] = useState<QualityTier>('Q3');
    const [rttMs, setRttMs] = useState<number | null>(null);
    const [fps, setFps] = useState<number | null>(null);
    const [softkeysVisible, setSoftkeysVisible] = useState<boolean>(false);
    const [toolsMenuOpen, setToolsMenuOpen] = useState(false);
    const [shortcutsOpen, setShortcutsOpen] = useState(false);
    const [networkMenuOpen, setNetworkMenuOpen] = useState(false);
    const [checkpointsOpen, setCheckpointsOpen] = useState(false);
    const [imePodOpen, setImePodOpen] = useState(false);
    const [imeText, setImeText] = useState('');
    const [imeChannel, setImeChannel] = useState<'clipboard' | 'type-text'>('clipboard');
    const [imeAutoEnter, setImeAutoEnter] = useState(false);
    const [imeSending, setImeSending] = useState(false);
    const [zoomState, setZoomState] = useState<ViewportZoomState>({ zoom: 1, tx: 0, ty: 0 });
    const [loupeActive, setLoupeActive] = useState(false);
    const [loupePos, setLoupePos] = useState<{ x: number; y: number; gx: number; gy: number }>({
      x: 160,
      y: 120,
      gx: 0,
      gy: 0,
    });
    const [guestSize, setGuestSize] = useState<{ w: number; h: number }>({ w: 1280, h: 800 });

    const [reconnecting, setReconnecting] = useState(false);
    const [reconnectAttempt, setReconnectAttempt] = useState(0);
    const [reconnectWaitMs, setReconnectWaitMs] = useState(0);
    const [lastSnapshotUrl, setLastSnapshotUrl] = useState<string | null>(null);
    const [sweepFlash, setSweepFlash] = useState(false);

    const [checkpoints, setCheckpoints] = useState<WorkspaceCheckpointItem[]>([]);
    const [cpLoading, setCpLoading] = useState(false);
    const [cpQuota, setCpQuota] = useState<{ used: number; limit: number }>({ used: 0, limit: 3 });
    const [renamingCpId, setRenamingCpId] = useState<string | null>(null);
    const [renamingCpDraft, setRenamingCpDraft] = useState('');

    const resolvedStudentRoot =
      gradingSpec?.studentRoot || studentRoot || (runtimeEnv === 'linux' ? '/home/hacker' : '');
    const [filesPath, setFilesPath] = useState<string>(resolvedStudentRoot);
    const [filesList, setFilesList] = useState<RemoteFileEntry[]>([]);
    const [filesLoading, setFilesLoading] = useState(false);
    const [filesError, setFilesError] = useState<string | null>(null);
    const [filesDragOver, setFilesDragOver] = useState(false);

    const [drillDownCtx, setDrillDownCtx] = useState<SimulationDrillDownContext | null>(null);
    const graderConsoleRef = useRef<GraderConsoleHandle | null>(null);
    const pendingVerifyStepRef = useRef<string | undefined>(undefined);

    useEffect(() => {
      if (resolvedStudentRoot) {
        setFilesPath(resolvedStudentRoot);
      }
    }, [resolvedStudentRoot]);

    const viewportWrapRef = useRef<HTMLDivElement | null>(null);
    const desktopIframeRef = useRef<HTMLIFrameElement | null>(null);
    const terminalBufferRef = useRef<string>('');
    const bridgeRef = useRef<DesktopErgonomicsBridge | null>(null);
    const hysteresisRef = useRef<QualityHysteresisController>(new QualityHysteresisController({ initialTier: 'Q3' }));
    const echoGuardRef = useRef<ClipboardEchoGuard>(new ClipboardEchoGuard(2000));
    const pendingRepliesRef = useRef<Map<string, (val: any) => void>>(new Map());
    const reconnectTimerRef = useRef<number | null>(null);

    const effectivePolicy: ClipboardPolicy = isHighStakesExam && clipboardPolicy === 'bidirectional'
      ? 'locked'
      : clipboardPolicy;

    const triggerSweep = useCallback(() => {
      setSweepFlash(true);
      window.setTimeout(() => setSweepFlash(false), 320);
    }, []);

    useEffect(() => {
      if (readOnlyObserver) {
        setFocusState('READONLY_OBSERVER');
        onFocusStateChange?.('READONLY_OBSERVER');
      }
    }, [onFocusStateChange, readOnlyObserver]);

    useEffect(() => {
      if (typeof window === 'undefined') return;
      const origin = window.location.origin;
      const bridge = new DesktopErgonomicsBridge({ allowedOrigins: [origin] });
      bridgeRef.current = bridge;

      const unsubWindow = bridge.attachWindow(window);
      const unsubMsg = bridge.subscribe((msg) => {
        if (msg.type === 'hello') {
          if (desktopIframeRef.current?.contentWindow) {
            bridge.setTarget(desktopIframeRef.current.contentWindow, origin);
            bridge.send({
              type: 'init',
              runtimeEnv,
              clipboardPolicy: effectivePolicy,
              keymapMode,
              displayMode,
              readonly: readOnlyObserver,
              workspaceId: containerId || itemId,
            });
          }
          return;
        }
        if (msg.type === 'focus-state') {
          const nextState: DesktopFocusState = readOnlyObserver ? 'READONLY_OBSERVER' : msg.state;
          setFocusState(nextState);
          onFocusStateChange?.(nextState);
          return;
        }
        if (msg.type === 'runtime-escape') {
          setFocusState(readOnlyObserver ? 'READONLY_OBSERVER' : 'HOST_PAGE');
          onFocusStateChange?.(readOnlyObserver ? 'READONLY_OBSERVER' : 'HOST_PAGE');
          onRuntimeEscape?.();
          return;
        }
        if (msg.type === 'ime-composition-start') {
          setImePodOpen(true);
          if (msg.initialText) setImeText((prev) => prev || msg.initialText || '');
          return;
        }
        if (msg.type === 'telemetry') {
          const nextRtt = typeof msg.rttMs === 'number' ? Math.round(msg.rttMs) : rttMs;
          const nextFps = typeof msg.fps === 'number' ? Math.round(msg.fps) : fps;
          if (nextRtt !== null) setRttMs(nextRtt);
          if (nextFps !== null) setFps(nextFps);
          if (nextRtt !== null) {
            const decision = hysteresisRef.current.update({
              rttMs: nextRtt,
              lossPct: msg.lossPct,
              fps: nextFps ?? 30,
            });
            if (decision.changed) {
              setQualityTier(decision.tier);
              bridge.send({
                type: 'display-configure',
                displayMode,
                qualityTier: decision.tier,
                width: guestSize.w,
                height: guestSize.h,
              });
            }
            onTelemetryUpdate?.({ rttMs: nextRtt, fps: nextFps ?? 0, qualityTier: decision.tier });
          }
          return;
        }
        if (msg.type === 'connection-state') {
          if (msg.snapshotDataUrl) setLastSnapshotUrl(msg.snapshotDataUrl);
          if (!msg.connected || msg.reconnecting) {
            setReconnecting(true);
            setReconnectAttempt((prev) => {
              const nextAttempt = prev + 1;
              const wait = computeFullJitterBackoffMs(nextAttempt);
              setReconnectWaitMs(wait);
              if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
              reconnectTimerRef.current = window.setTimeout(() => {
                bridge.send({ type: 'reconnect' });
              }, wait);
              return nextAttempt;
            });
          } else {
            setReconnecting(false);
            setReconnectAttempt(0);
            setReconnectWaitMs(0);
          }
          return;
        }
        if (msg.type === 'clipboard-pull') {
          if (!isClipboardActionAllowed(effectivePolicy, 'guest-to-host')) return;
          void (async () => {
            if (await echoGuardRef.current.isEcho(msg.text, 'guest-to-host')) return;
            await echoGuardRef.current.record(msg.text, 'guest-to-host');
            if (navigator.clipboard?.writeText) {
              await navigator.clipboard.writeText(msg.text).catch(() => void 0);
            }
          })();
          return;
        }
        if (msg.type === 'reply' && msg.requestId) {
          const resolver = pendingRepliesRef.current.get(msg.requestId);
          if (resolver) {
            pendingRepliesRef.current.delete(msg.requestId);
            resolver(msg);
          }
        }
      });

      const onOnline = () => {
        if (reconnecting) {
          setReconnectWaitMs(50);
          bridge.send({ type: 'reconnect' });
        }
      };
      window.addEventListener('online', onOnline);

      return () => {
        window.removeEventListener('online', onOnline);
        if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
        unsubMsg();
        unsubWindow();
        bridge.destroy();
      };
    }, [
      containerId,
      displayMode,
      effectivePolicy,
      fps,
      guestSize.h,
      guestSize.w,
      itemId,
      keymapMode,
      onFocusStateChange,
      onRuntimeEscape,
      onTelemetryUpdate,
      readOnlyObserver,
      reconnecting,
      rttMs,
      runtimeEnv,
    ]);

    useEffect(() => {
      const wrap = viewportWrapRef.current;
      if (!wrap) return;
      return observePhysicalBox(wrap, ({ width, height, dpr }) => {
        const res = computeGuestResolution(width, height, dpr, displayMode);
        setGuestSize({ w: res.guestWidth, h: res.guestHeight });
        bridgeRef.current?.send({
          type: 'display-configure',
          displayMode,
          qualityTier,
          width: res.guestWidth,
          height: res.guestHeight,
        });
      });
    }, [displayMode, qualityTier]);

    useEffect(() => {
      if (!toolsMenuOpen) return;
      return escStack.push('runtime-tools-menu', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
        setToolsMenuOpen(false);
        return true;
      });
    }, [toolsMenuOpen]);

    useEffect(() => {
      if (!networkMenuOpen) return;
      return escStack.push('runtime-network-menu', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
        setNetworkMenuOpen(false);
        return true;
      });
    }, [networkMenuOpen]);

    useEffect(() => {
      if (!checkpointsOpen) return;
      return escStack.push('runtime-checkpoints-drawer', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
        setCheckpointsOpen(false);
        return true;
      });
    }, [checkpointsOpen]);

    useEffect(() => {
      if (!imePodOpen) return;
      return escStack.push('runtime-ime-pod', ESCAPE_LEVEL.INLINE_TOOLBAR, () => {
        if (imeSending) {
          bridgeRef.current?.send({ type: 'cancel-type-text' });
          setImeSending(false);
        }
        setImePodOpen(false);
        return true;
      });
    }, [imePodOpen, imeSending]);

    useEffect(() => {
      if (!loupeActive) return;
      return escStack.push('runtime-precision-loupe', ESCAPE_LEVEL.INLINE_TOOLBAR, () => {
        setLoupeActive(false);
        return true;
      });
    }, [loupeActive]);

    useEffect(() => {
      if (!renamingCpId) return;
      return escStack.push('runtime-checkpoint-rename', ESCAPE_LEVEL.INLINE_EDIT, () => {
        setRenamingCpId(null);
        setRenamingCpDraft('');
        return true;
      });
    }, [renamingCpId]);

    useEffect(() => {
      const onKeyDown = (e: KeyboardEvent) => {
        if (e.altKey && (e.key === 'z' || e.key === 'Z') && !e.ctrlKey && !e.metaKey) {
          e.preventDefault();
          setLoupeActive((v) => !v);
          return;
        }
        if (e.ctrlKey && e.shiftKey && e.code === 'Space') {
          e.preventDefault();
          setImePodOpen((v) => !v);
        }
      };
      window.addEventListener('keydown', onKeyDown);
      return () => window.removeEventListener('keydown', onKeyDown);
    }, []);

    const loadCheckpoints = useCallback(async () => {
      setCpLoading(true);
      const res = await apiJson<any>('/pwncollege_api/v1/workspace/checkpoints');
      setCpLoading(false);
      if (res.ok && res.data) {
        const list = Array.isArray(res.data.checkpoints)
          ? res.data.checkpoints
          : Array.isArray(res.data.data)
            ? res.data.data
            : [];
        setCheckpoints(list);
        setCpQuota({
          used: Number(res.data.quotaUsed ?? list.length),
          limit: Number(res.data.quotaLimit ?? 3),
        });
      }
    }, []);

    const createCheckpoint = useCallback(async () => {
      if (isHighStakesExam || readOnlyObserver) return;
      setCpLoading(true);
      const label = `检查点 ${new Date().toLocaleTimeString('zh-CN', { hour12: false })}`;
      const res = await apiJson<any>('/pwncollege_api/v1/workspace/checkpoints', {
        method: 'POST',
        body: { label },
      });
      setCpLoading(false);
      if (res.ok && res.data) {
        const created: WorkspaceCheckpointItem = {
          id: String(res.data.id || `cp-${Date.now()}`),
          label: String(res.data.label || label),
          createdAt: String(res.data.createdAt || new Date().toISOString()),
          sizeBytes: res.data.sizeBytes,
          runtime: res.data.runtime || runtimeEnv,
        };
        setCheckpoints((prev) => [created, ...prev].slice(0, cpQuota.limit));
        setCpQuota({
          used: Number(res.data.quotaUsed ?? Math.min(cpQuota.limit, checkpoints.length + 1)),
          limit: Number(res.data.quotaLimit ?? cpQuota.limit),
        });
        triggerSweep();
      }
    }, [checkpoints.length, cpQuota.limit, isHighStakesExam, runtimeEnv, triggerSweep]);

    const restoreCheckpoint = useCallback(
      async (cpId: string) => {
        if (isHighStakesExam || readOnlyObserver) return;
        setCpLoading(true);
        const res = await apiJson<any>(
          `/pwncollege_api/v1/workspace/checkpoints/${encodeURIComponent(cpId)}/restore`,
          { method: 'POST', body: {} },
        );
        setCpLoading(false);
        if (res.ok) {
          triggerSweep();
          setCheckpointsOpen(false);
          (window as any).XJ_SHELL?.toast?.('检查点已回滚，时钟已同步权威 UTC。', { variant: 'success' });
        } else {
          (window as any).XJ_SHELL?.toast?.(res.data?.error || '检查点回滚失败。', { variant: 'error' });
        }
      },
      [isHighStakesExam, triggerSweep],
    );

    const loadFilesTree = useCallback(
      async (targetPath: string) => {
        if (!containerId) {
          setFilesError('等待工作区容器就绪后自动挂载 :6085 文件直传网关。');
          return;
        }
        setFilesLoading(true);
        setFilesError(null);
        const res = await apiJson<any>(
          `/w/${encodeURIComponent(containerId)}/6085/files/tree?path=${encodeURIComponent(targetPath)}`,
        );
        setFilesLoading(false);
        if (res.status === 403) {
          setFilesError('考场防作弊策略 (DLP) 已在外层网关阻断双向文件传输。');
          return;
        }
        if (!res.ok || !res.data) {
          setFilesError('文件桥接服务暂未响应，请确认实验环境已完全就绪。');
          return;
        }
        const entries = Array.isArray(res.data.entries) ? res.data.entries : [];
        setFilesList(entries);
      },
      [containerId],
    );

    useEffect(() => {
      if (activeTab === 'files') {
        void loadFilesTree(filesPath);
      }
    }, [activeTab, filesPath, loadFilesTree]);

    const handleUploadFiles = useCallback(
      async (fileList: FileList | null) => {
        if (!fileList || fileList.length === 0 || !containerId) return;
        if (readOnlyObserver) {
          setFilesError('只读快照观测模式禁止向实验环境上传文件。');
          return;
        }
        if (effectivePolicy === 'locked' || isHighStakesExam) {
          setFilesError('考场模式禁止向实验环境上传文件。');
          return;
        }
        setFilesLoading(true);
        setFilesError(null);
        for (const file of Array.from(fileList)) {
          const dest = `${filesPath.replace(/[\\/]+$/, '')}/${file.name}`;
          const res = await fetch(
            `/w/${encodeURIComponent(containerId)}/6085/files/upload?path=${encodeURIComponent(dest)}`,
            {
              method: 'PUT',
              credentials: 'same-origin',
              headers: { 'CSRF-Token': getCsrfNonce() },
              body: file,
            },
          );
          if (res.status === 403) {
            setFilesError('上传已被考场外层网关 DLP 拦截 (403)。');
            break;
          }
        }
        setFilesLoading(false);
        void loadFilesTree(filesPath);
      },
      [containerId, effectivePolicy, filesPath, isHighStakesExam, loadFilesTree],
    );

    const runHostGrader = useCallback(
      async (stepId?: string) => {
        if (graderConsoleRef.current) {
          await graderConsoleRef.current.triggerQuickAssess(stepId);
          return;
        }
        pendingVerifyStepRef.current = stepId ?? '';
      },
      [],
    );

    useEffect(() => {
      if (activeTab === 'grader' && pendingVerifyStepRef.current !== undefined && graderConsoleRef.current) {
        const stepId = pendingVerifyStepRef.current || undefined;
        pendingVerifyStepRef.current = undefined;
        void graderConsoleRef.current.triggerQuickAssess(stepId);
      }
    }, [activeTab]);

    const sendChord = useCallback(
      (chord: string): boolean => {
        const sent = bridgeRef.current?.send({ type: 'send-chord', chord }) ?? false;
        triggerSweep();
        return sent;
      },
      [triggerSweep],
    );

    const submitImeText = useCallback(async () => {
      const payload = imeText;
      if (!payload) return;
      if (imeChannel === 'clipboard') {
        if (!isClipboardActionAllowed(effectivePolicy, 'host-to-guest')) {
          (window as any).XJ_SHELL?.toast?.('当前考场策略禁止宿主到远端粘贴。', { variant: 'error' });
          return;
        }
        await echoGuardRef.current.record(payload, 'host-to-guest');
        bridgeRef.current?.send({ type: 'clipboard-push', text: payload });
        await apiJson('/pwncollege_api/v1/workspace/clipboard', {
          method: 'POST',
          body: { text: payload },
        }).catch(() => null);
        setImeText('');
        setImePodOpen(false);
        triggerSweep();
        return;
      }

      if (!isClipboardActionAllowed(effectivePolicy, 'type-text')) {
        (window as any).XJ_SHELL?.toast?.('当前考场策略禁止逐键注入 (Type-Text)。', { variant: 'error' });
        return;
      }
      const trimmed = payload.replace(/\0/g, '').slice(0, 4096);
      setImeSending(true);
      bridgeRef.current?.send({ type: 'type-text', text: trimmed, autoEnter: imeAutoEnter });
      await apiJson('/pwncollege_api/v1/workspace/type-text', {
        method: 'POST',
        body: { text: trimmed, autoEnter: imeAutoEnter },
      }).catch(() => null);
      setImeSending(false);
      setImeText('');
      setImePodOpen(false);
      triggerSweep();
    }, [effectivePolicy, imeAutoEnter, imeChannel, imeText, triggerSweep]);

    const injectProse = useCallback(
      async (action: ProseInjectAction, payload: string): Promise<boolean> => {
        if (action === 'clipboard') {
          if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(payload).catch(() => void 0);
          }
          if (isClipboardActionAllowed(effectivePolicy, 'host-to-guest')) {
            await echoGuardRef.current.record(payload, 'host-to-guest');
            bridgeRef.current?.send({ type: 'clipboard-push', text: payload });
          }
          triggerSweep();
          return true;
        }
        if (action === 'open-dir') {
          if (runtimeEnv === 'linux') {
            setFilesPath(payload);
            setTab('files');
          } else {
            bridgeRef.current?.send({ type: 'type-text', text: `explorer.exe "${payload}"`, autoEnter: true });
          }
          triggerSweep();
          return true;
        }
        if (action === 'debugger-goto') {
          bridgeRef.current?.send({ type: 'send-chord', chord: 'ctrl-g' });
          window.setTimeout(() => {
            bridgeRef.current?.send({ type: 'type-text', text: payload, autoEnter: true });
          }, 90);
          triggerSweep();
          return true;
        }
        if (action === 'type-text') {
          if (!isClipboardActionAllowed(effectivePolicy, 'type-text')) return false;
          bridgeRef.current?.send({ type: 'type-text', text: payload.slice(0, 4096), autoEnter: false });
          triggerSweep();
          return true;
        }
        if (action === 'exec' || action === 'exec-interrupt') {
          if (action === 'exec-interrupt') {
            bridgeRef.current?.send({ type: 'send-chord', chord: 'ctrl-c' });
          }
          terminalBufferRef.current = `${terminalBufferRef.current}\n$ ${payload}`.slice(-8000);
          bridgeRef.current?.send({ type: 'type-text', text: payload, autoEnter: true });
          triggerSweep();
          return true;
        }
        if (action === 'open-url') {
          window.open(payload, '_blank', 'noopener,noreferrer');
          return true;
        }
        return false;
      },
      [effectivePolicy, runtimeEnv, setTab, triggerSweep],
    );

    const captureLabContext = useCallback(
      async (mode: 'viewport' | 'region' | 'terminal-tail') => {
        if (mode === 'terminal-tail') {
          return {
            terminalTail: terminalBufferRef.current || `$ pwd\n${filesPath}\n(已连接至 ${title})`,
            activeRuntimeTab: activeTab,
          };
        }
        const requestId = `cap-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
        const sent = bridgeRef.current?.send({
          type: 'capture-snapshot',
          mode,
          requestId,
        });
        if (sent) {
          const reply = await new Promise<any>((resolve) => {
            pendingRepliesRef.current.set(requestId, resolve);
            window.setTimeout(() => {
              pendingRepliesRef.current.delete(requestId);
              resolve(null);
            }, 1200);
          });
          if (reply?.ok && typeof reply.result?.dataUrl === 'string') {
            return {
              screenshotDataUrl: reply.result.dataUrl,
              activeRuntimeTab: activeTab,
            };
          }
        }
        if (lastSnapshotUrl) {
          return {
            screenshotDataUrl: lastSnapshotUrl,
            activeRuntimeTab: activeTab,
          };
        }
        return {
          terminalTail: terminalBufferRef.current || `[当前处于 ${activeTab} 视图 · 分辨率 ${guestSize.w}x${guestSize.h}]`,
          activeRuntimeTab: activeTab,
        };
      },
      [activeTab, filesPath, guestSize.h, guestSize.w, lastSnapshotUrl, title],
    );

    useImperativeHandle(
      ref,
      () => ({
        injectProse,
        sendChord,
        captureLabContext,
        setTab,
        toggleSoftkeys: () => {
          setTab('desktop');
          setSoftkeysVisible((v) => !v);
        },
        openImePod: () => setImePodOpen(true),
        triggerHostVerify: async (stepId?: string) => {
          setTab('grader');
          await runHostGrader(stepId);
        },
      }),
      [captureLabContext, injectProse, runHostGrader, sendChord, setTab],
    );

    const softkeyPreset = useMemo(
      () => (runtimeEnv === 'linux' ? SOFTKEY_PRESETS['linux-gui'] : SOFTKEY_PRESETS['reverse-win']),
      [runtimeEnv],
    );

    const tabSpecs: Array<{
      id: RuntimeDeckTab;
      label: string;
      title: string;
      icon: React.ComponentType<{ size?: number; strokeWidth?: number }>;
    }> = [
      { id: 'desktop', label: '桌面', title: '远程桌面', icon: Monitor },
      { id: 'terminal', label: '终端', title: 'Web 终端', icon: Terminal },
      { id: 'editor', label: '代码', title: '代码编辑器', icon: Code2 },
      { id: 'simulation', label: '沙盘', title: '仿真沙盘', icon: Network },
      { id: 'files', label: '文件', title: '文件与产物', icon: FolderOpen },
      { id: 'grader', label: '提交', title: '提交与判题', icon: ShieldCheck },
    ];

    const hasWeakNetwork = reconnecting || (rttMs !== null && rttMs > 200);

    const handleReconnectViewport = useCallback(() => {
      bridgeRef.current?.send({ type: 'reconnect' });
      const frame = desktopIframeRef.current;
      if (frame) {
        const nextUrl = buildTabIframeUrl(labServiceUrl, 'desktop');
        try {
          const u = new URL(nextUrl, window.location.origin);
          u.searchParams.set('reconnect', String(Date.now()));
          frame.src = `${u.pathname}${u.search}`;
        } catch {
          frame.src = nextUrl;
        }
      }
      setToolsMenuOpen(false);
    }, [labServiceUrl]);

    const borderStyle =
      focusState === 'GUEST_ACTIVE' || focusState === 'GUEST_LOCKED_FULLSCREEN'
        ? '1px solid color-mix(in srgb, var(--cgpt-accent-brand) 38%, transparent)'
        : '1px solid var(--cgpt-obsidian-border)';
    const topAccentBorder =
      focusState === 'READONLY_OBSERVER'
        ? '2px solid var(--cgpt-status-warn)'
        : focusState === 'GUEST_ACTIVE' || focusState === 'GUEST_LOCKED_FULLSCREEN'
          ? '2px solid var(--cgpt-accent-brand)'
          : '2px solid transparent';

    return (
      <div
        className="xj-viewport-obsidian"
        data-xj-deck="runtime"
        data-testid={`persistent-lab-${itemId}`}
        data-focus-state={focusState}
        data-display-mode={displayMode}
        style={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minHeight: 0,
          height: '100%',
          background: 'var(--cgpt-obsidian-bg)',
          color: 'var(--cgpt-obsidian-text)',
          border: borderStyle,
          borderTop: topAccentBorder,
          borderRadius: 10,
          overflow: 'hidden',
          position: 'relative',
          boxShadow: 'none',
        }}
      >
        <div
          data-testid="runtime-deck-topbar"
          style={{
            height: 36,
            flexShrink: 0,
            paddingInline: 8,
            background: sweepFlash ? 'var(--cgpt-canvas-sweep), var(--cgpt-obsidian-bar)' : 'var(--cgpt-obsidian-bar)',
            borderBottom: '1px solid var(--cgpt-obsidian-border)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 6,
            overflow: 'hidden',
          }}
        >
          <div
            role="tablist"
            aria-label="实训 6 模态保活工作台"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 2,
              flexShrink: 0,
              minWidth: 0,
            }}
          >
            {tabSpecs.map((t) => {
              const Icon = t.icon;
              const isActive = activeTab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  title={t.title}
                  aria-label={t.title}
                  aria-selected={isActive}
                  data-tab={t.id}
                  data-testid={`runtime-tab-${t.id}`}
                  onClick={() => setTab(t.id)}
                  style={{
                    height: 26,
                    paddingInline: 6,
                    borderRadius: 6,
                    border: 0,
                    background: isActive ? 'rgba(255,255,255,0.14)' : 'transparent',
                    color: isActive ? 'var(--cgpt-obsidian-text)' : 'rgba(236,236,236,0.72)',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    fontSize: 11.5,
                    fontWeight: isActive ? 600 : 500,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                    flexShrink: 0,
                  }}
                >
                  <Icon size={12.5} strokeWidth={1.75} />
                  <span>{t.label}</span>
                </button>
              );
            })}
          </div>

          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
            {focusState !== 'HOST_PAGE' && (
              <span
                data-testid="runtime-focus-capsule"
                title="按 Shift+Esc 立即将键盘焦点返回网页"
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  height: 22,
                  paddingInline: 6,
                  borderRadius: 'var(--cgpt-radius-pill)',
                  background: 'rgba(255,255,255,0.06)',
                  fontSize: 11,
                  color: 'rgba(236,236,236,0.88)',
                  whiteSpace: 'nowrap',
                }}
              >
                {focusState === 'GUEST_LOCKED_FULLSCREEN' ? (
                  <>
                    <Lock size={11} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                    <span>热键独占</span>
                  </>
                ) : focusState === 'READONLY_OBSERVER' ? (
                  <>
                    <Eye size={11} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-warn)' }} />
                    <span>只读</span>
                  </>
                ) : (
                  <>
                    <span
                      style={{
                        width: 6,
                        height: 6,
                        borderRadius: 'var(--cgpt-radius-pill)',
                        background: 'var(--cgpt-accent-brand)',
                      }}
                    />
                    <span>远端 · Shift+Esc</span>
                  </>
                )}
              </span>
            )}

            {effectivePolicy !== 'bidirectional' && (
              <span
                data-testid="runtime-clipboard-policy-badge"
                title={`剪贴板安全策略：${CLIPBOARD_POLICY_LABELS[effectivePolicy]}`}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  height: 22,
                  paddingInline: 7,
                  borderRadius: 'var(--cgpt-radius-pill)',
                  background: 'var(--cgpt-status-warn-soft)',
                  color: 'var(--cgpt-status-warn)',
                  fontSize: 11,
                  fontWeight: 600,
                }}
              >
                <ShieldAlert size={11} strokeWidth={1.75} />
                <span>{CLIPBOARD_POLICY_LABELS[effectivePolicy]}</span>
              </span>
            )}

            <button
              type="button"
              data-testid="runtime-tools-menu-btn"
              className={`xj-runtime-tools-trigger${toolsMenuOpen ? ' is-open' : ''}`}
              aria-label="工作台工具"
              aria-haspopup="dialog"
              aria-expanded={toolsMenuOpen}
              title="工作台工具"
              onClick={() => {
                setToolsMenuOpen((v) => !v);
                setNetworkMenuOpen(false);
                setCheckpointsOpen(false);
              }}
            >
              <MoreHorizontal size={15} strokeWidth={1.75} />
              {hasWeakNetwork && (
                <span
                  className="xj-runtime-tools-dot"
                  data-testid="runtime-tools-alert-dot"
                  title={reconnecting ? '正在重新连接' : `网络延迟较高 (${rttMs}ms)`}
                />
              )}
            </button>
          </div>
        </div>

        {drillDownCtx && activeTab !== 'simulation' && (
          <div
            data-testid="drilldown-context-capsule"
            style={{
              height: 30,
              flexShrink: 0,
              paddingInline: 10,
              background: 'var(--cgpt-status-info-soft)',
              borderBottom: '1px solid var(--cgpt-obsidian-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              fontSize: 12,
            }}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Network size={12} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
              已从沙盘节点「{drillDownCtx.nodeLabel}」(T{drillDownCtx.turn}) 下钻实机
              {drillDownCtx.targetPath ? ` · ${drillDownCtx.targetPath}` : ''}
            </span>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                onClick={() => setTab('simulation')}
                style={{
                  height: 22,
                  paddingInline: 8,
                  borderRadius: 6,
                  border: '1px solid var(--cgpt-obsidian-border)',
                  background: 'transparent',
                  color: 'var(--cgpt-obsidian-text)',
                  fontSize: 11.5,
                  cursor: 'pointer',
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                }}
              >
                <ArrowLeft size={11} />
                返回沙盘
              </button>
              <button
                type="button"
                aria-label="关闭下钻上下文"
                onClick={() => setDrillDownCtx(null)}
                style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer' }}
              >
                <X size={12} />
              </button>
            </div>
          </div>
        )}

        <div
          ref={viewportWrapRef}
          data-xj-isolate="runtime"
          style={{
            flex: 1,
            minHeight: 0,
            position: 'relative',
            display: 'flex',
            flexDirection: 'column',
            overflow: 'hidden',
          }}
          onPointerMove={(e) => {
            if (!loupeActive || !viewportWrapRef.current) return;
            const rect = viewportWrapRef.current.getBoundingClientRect();
            const pt = mapHostToGuestPoint(
              e.clientX,
              e.clientY,
              rect,
              0,
              0,
              rect.width / Math.max(1, guestSize.w),
              zoomState.zoom,
              guestSize.w,
              guestSize.h,
              zoomState.tx,
              zoomState.ty,
            );
            setLoupePos({
              x: e.clientX - rect.left,
              y: e.clientY - rect.top,
              gx: pt.x,
              gy: pt.y,
            });
          }}
          onWheel={(e) => {
            if (activeTab !== 'desktop' || !e.ctrlKey || e.deltaMode !== 0) return;
            e.preventDefault();
            const rect = e.currentTarget.getBoundingClientRect();
            const next = computeAnchorZoom(
              zoomState,
              e.deltaY,
              e.clientX - rect.left,
              e.clientY - rect.top,
            );
            setZoomState(next);
            bridgeRef.current?.send({
              type: 'viewport-zoom',
              zoom: next.zoom,
              tx: next.tx,
              ty: next.ty,
            });
          }}
        >
          {visitedTabs.has('desktop') && (
            <div
              style={{
                display: activeTab === 'desktop' ? 'flex' : 'none',
                flex: 1,
                minHeight: 0,
                position: 'relative',
                flexDirection: 'column',
              }}
            >
              <iframe
                ref={desktopIframeRef}
                title={`实训舱 - ${title}`}
                src={buildTabIframeUrl(labServiceUrl, 'desktop')}
                allow="clipboard-read *; clipboard-write *; fullscreen *"
                allowFullScreen
                onLoad={() => {
                  if (desktopIframeRef.current?.contentWindow && typeof window !== 'undefined') {
                    bridgeRef.current?.setTarget(desktopIframeRef.current.contentWindow, window.location.origin);
                  }
                }}
                style={{
                  border: 0,
                  width: '100%',
                  flex: 1,
                  minHeight: 0,
                  display: 'block',
                  imageRendering: displayMode === 'crisp-integer' || displayMode === 'pixel-1to1' ? 'pixelated' : 'auto',
                  transform:
                    zoomState.zoom > 1.001
                      ? `translate3d(${zoomState.tx}px, ${zoomState.ty}px, 0) scale(${zoomState.zoom})`
                      : undefined,
                  transformOrigin: '0 0',
                }}
              />

              {reconnecting && (
                <div
                  data-testid="runtime-reconnect-overlay"
                  role="status"
                  style={{
                    position: 'absolute',
                    inset: 0,
                    zIndex: 'var(--cgpt-z-dock, 30)' as any,
                    backgroundColor: 'rgba(13, 13, 13, 0.46)',
                    backgroundImage: lastSnapshotUrl ? `url(${lastSnapshotUrl})` : undefined,
                    backgroundSize: 'cover',
                    backgroundPosition: 'center',
                    backdropFilter: 'blur(8px)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                  }}
                >
                  <div
                    style={{
                      padding: '16px 20px',
                      borderRadius: 'var(--cgpt-radius-card)',
                      background: 'rgba(23, 23, 23, 0.9)',
                      border: '1px solid var(--cgpt-obsidian-border)',
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      gap: 8,
                      maxWidth: 340,
                      textAlign: 'center',
                    }}
                  >
                    <Loader2 size={18} className="xj-spin" style={{ color: 'var(--cgpt-accent-brand)' }} />
                    <strong style={{ fontSize: 13.5 }}>正在无感恢复连接（第 {reconnectAttempt} 次）</strong>
                    <span style={{ fontSize: 12, opacity: 0.78 }}>
                      你的实验进程与文件仍在后台安全运行
                      {reconnectWaitMs > 0 ? ` · ${Math.ceil(reconnectWaitMs / 1000)}s 后重试` : ''}
                    </span>
                    <button
                      type="button"
                      className="xj-btn xj-btn-secondary xj-btn-sm"
                      onClick={() => bridgeRef.current?.send({ type: 'reconnect' })}
                    >
                      <RefreshCw size={12} />
                      立即重连
                    </button>
                  </div>
                </div>
              )}

              {loupeActive && (
                <div
                  data-testid="runtime-loupe-overlay"
                  style={{
                    position: 'absolute',
                    left: Math.min(Math.max(12, loupePos.x + 18), 480),
                    top: Math.max(12, loupePos.y - 110),
                    width: 180,
                    height: 100,
                    pointerEvents: 'none',
                    borderRadius: 10,
                    border: '1.5px solid var(--cgpt-accent-brand)',
                    background: 'rgba(13, 13, 13, 0.92)',
                    boxShadow: 'var(--cgpt-shadow-popover)',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 4,
                    zIndex: 'var(--cgpt-z-popover, 70)' as any,
                  }}
                >
                  <Search size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span style={{ fontSize: 11, fontWeight: 600 }}>3× 汇编微距镜 (Alt+Z)</span>
                  <span style={{ fontSize: 11, fontFamily: 'var(--cgpt-font-mono)', opacity: 0.82 }}>
                    ({loupePos.gx}, {loupePos.gy})
                  </span>
                </div>
              )}
            </div>
          )}

          {visitedTabs.has('terminal') && (
            <div style={{ display: activeTab === 'terminal' ? 'flex' : 'none', flex: 1, minHeight: 0 }}>
              <iframe
                title={`Web 终端 - ${title}`}
                src={buildTabIframeUrl(labServiceUrl, 'terminal')}
                allow="clipboard-read *; clipboard-write *; fullscreen *"
                allowFullScreen
                style={{ border: 0, width: '100%', flex: 1, minHeight: 0 }}
              />
            </div>
          )}

          {visitedTabs.has('editor') && (
            <div style={{ display: activeTab === 'editor' ? 'flex' : 'none', flex: 1, minHeight: 0 }}>
              <iframe
                title={`代码编辑器 - ${title}`}
                src={buildTabIframeUrl(labServiceUrl, 'editor')}
                allow="clipboard-read *; clipboard-write *; fullscreen *"
                allowFullScreen
                style={{ border: 0, width: '100%', flex: 1, minHeight: 0 }}
              />
            </div>
          )}

          {visitedTabs.has('simulation') && (
            <div style={{ display: activeTab === 'simulation' ? 'flex' : 'none', flex: 1, minHeight: 0 }}>
              <CyberCanvasStage
                exerciseMode={exerciseMode}
                isHighStakesExam={isHighStakesExam}
                onSimulationSolved={onSimulationSolved}
                onStateSnapshotChange={onSimulationSnapshotChange}
                onDrillDownToDesktop={(ctx) => {
                  setDrillDownCtx(ctx);
                  setTab('desktop');
                  if (ctx.targetPath) {
                    void injectProse('open-dir', ctx.targetPath);
                  }
                }}
              />
            </div>
          )}

          {visitedTabs.has('files') && (
            <div
              data-testid="runtime-files-pane"
              onDragOver={(e) => {
                e.preventDefault();
                setFilesDragOver(true);
              }}
              onDragLeave={() => setFilesDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setFilesDragOver(false);
                void handleUploadFiles(e.dataTransfer.files);
              }}
              style={{
                display: activeTab === 'files' ? 'flex' : 'none',
                flex: 1,
                minHeight: 0,
                flexDirection: 'column',
                padding: 12,
                gap: 10,
                overflowY: 'auto',
                outline: filesDragOver ? '2px dashed var(--cgpt-accent-brand)' : 'none',
                outlineOffset: -6,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, fontFamily: 'var(--cgpt-font-mono)' }}>
                  <FolderOpen size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span>{filesPath}</span>
                </div>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <label
                    className="xj-btn xj-btn-secondary xj-btn-sm"
                    style={{ height: 26, fontSize: 12, cursor: 'pointer' }}
                  >
                    <Upload size={12} />
                    上传文件 (:6085)
                    <input
                      type="file"
                      multiple
                      hidden
                      disabled={isHighStakesExam || readOnlyObserver || effectivePolicy === 'locked'}
                      onChange={(e) => void handleUploadFiles(e.target.files)}
                    />
                  </label>
                  <button
                    type="button"
                    className="xj-btn xj-btn-ghost xj-btn-sm"
                    style={{ height: 26, color: 'var(--cgpt-obsidian-text)' }}
                    onClick={() => void loadFilesTree(filesPath)}
                  >
                    <RefreshCw size={12} />
                  </button>
                </div>
              </div>

              {filesError && (
                <div style={{ padding: 10, borderRadius: 8, background: 'var(--cgpt-status-warn-soft)', fontSize: 12.5 }}>
                  {filesError}
                </div>
              )}

              {filesLoading ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, opacity: 0.78 }}>
                  <Loader2 size={14} className="xj-spin" />
                  <span>正在读取实验目录…</span>
                </div>
              ) : filesList.length === 0 ? (
                <div
                  style={{
                    flex: 1,
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 8,
                    borderRadius: 10,
                    border: '1px dashed var(--cgpt-obsidian-border)',
                    padding: 24,
                    opacity: 0.78,
                    fontSize: 12.5,
                  }}
                >
                  <Upload size={18} />
                  <span>拖拽二进制样本、脚本或压缩包至此即可直传至实验环境（单文件 ≤ 50MB）</span>
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {filesList.map((entry) => (
                    <div
                      key={entry.path}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        padding: '6px 10px',
                        borderRadius: 8,
                        background: 'var(--cgpt-obsidian-bar)',
                        border: '1px solid var(--cgpt-obsidian-border)',
                        fontSize: 12.5,
                      }}
                    >
                      <button
                        type="button"
                        onClick={() => entry.isDir && setFilesPath(entry.path)}
                        style={{
                          background: 'transparent',
                          border: 0,
                          color: 'inherit',
                          cursor: entry.isDir ? 'pointer' : 'default',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 6,
                        }}
                      >
                        <FolderOpen size={13} style={{ opacity: entry.isDir ? 1 : 0.45 }} />
                        <span>{entry.name}</span>
                      </button>
                      {!entry.isDir && containerId && (
                        <a
                          href={`/w/${encodeURIComponent(containerId)}/6085/files/download?path=${encodeURIComponent(entry.path)}`}
                          download
                          style={{ color: 'var(--cgpt-accent-brand)', display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, textDecoration: 'none' }}
                        >
                          <Download size={12} />
                          导出
                        </a>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {visitedTabs.has('grader') && (
            <div
              data-testid="runtime-grader-pane"
              style={{
                display: activeTab === 'grader' ? 'flex' : 'none',
                flex: 1,
                minHeight: 0,
                flexDirection: 'column',
              }}
            >
              <GraderConsole
                ref={graderConsoleRef}
                itemId={itemId}
                challengeId={challengeId}
                attemptId={attemptId}
                containerId={containerId}
                runtimeEnv={runtimeEnv}
                isHighStakesExam={isHighStakesExam}
                readOnlyObserver={readOnlyObserver}
                studentRoot={filesPath || resolvedStudentRoot}
                gradingSpec={gradingSpec}
                onOpenDir={(targetPath) => {
                  void injectProse('open-dir', targetPath);
                }}
                onStudentRootResolved={(root) => {
                  if (root) setFilesPath(root);
                }}
                onVerifiedFlag={onVerifiedFlag}
                onSubmitFlag={onSubmitFlag}
                onLocateMaterialAnchor={onLocateMaterialAnchor}
                onAskAiWithDiagnostic={onAskAiWithDiagnostic}
                onGradingCompleted={onGradingCompleted}
              />
            </div>
          )}

          {toolsMenuOpen && (
            <div
              data-testid="runtime-tools-popover"
              role="dialog"
              aria-label="工作台工具"
              className="xj-runtime-tools-popover"
            >
              <div className="xj-runtime-tools-status" data-testid="runtime-tools-network-status">
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  {reconnecting ? (
                    <WifiOff size={13} style={{ color: 'var(--cgpt-status-warn)' }} />
                  ) : rttMs !== null ? (
                    <Wifi size={13} style={{ color: rttMs > 200 ? 'var(--cgpt-status-warn)' : 'var(--cgpt-accent-brand)' }} />
                  ) : (
                    <Wifi size={13} style={{ opacity: 0.5 }} />
                  )}
                  <span>
                    {reconnecting
                      ? '连接中断，正在重连'
                      : rttMs !== null
                        ? `${rttMs}ms${fps !== null ? ` · ${fps}fps` : ''}`
                        : '连接状态同步中'}
                  </span>
                </span>
                <span style={{ fontFamily: 'var(--cgpt-font-mono)', opacity: 0.65, fontSize: 11 }}>
                  {guestSize.w}×{guestSize.h}
                </span>
              </div>

              <div className="xj-runtime-tools-divider" />

              <button
                type="button"
                className="xj-runtime-tools-item"
                data-testid="runtime-network-capsule"
                aria-expanded={networkMenuOpen}
                onClick={() => {
                  setToolsMenuOpen(false);
                  setCheckpointsOpen(false);
                  setNetworkMenuOpen(true);
                }}
              >
                <Sliders size={13} strokeWidth={1.75} />
                <span>显示与画质策略</span>
                <span className="xj-runtime-tools-hint">{DISPLAY_MODE_LABELS[displayMode]}</span>
              </button>

              <button
                type="button"
                className="xj-runtime-tools-item"
                data-testid="runtime-ime-btn"
                onClick={() => {
                  setToolsMenuOpen(false);
                  setImePodOpen((v) => !v);
                }}
              >
                <Languages size={13} strokeWidth={1.75} />
                <span>剪贴板与输入法 (IME)</span>
                <span className="xj-runtime-tools-hint">Ctrl+Shift+Space</span>
              </button>

              <button
                type="button"
                className="xj-runtime-tools-item"
                data-testid="runtime-checkpoints-btn"
                onClick={() => {
                  setToolsMenuOpen(false);
                  setNetworkMenuOpen(false);
                  setCheckpointsOpen(true);
                  void loadCheckpoints();
                }}
              >
                <History size={13} strokeWidth={1.75} />
                <span>环境快照与恢复</span>
                <span className="xj-runtime-tools-hint">
                  {cpQuota.used}/{cpQuota.limit}
                </span>
              </button>

              <button
                type="button"
                role="switch"
                aria-checked={softkeysVisible}
                className="xj-runtime-tools-item"
                data-testid="runtime-softkeys-toggle-btn"
                onClick={() => {
                  setSoftkeysVisible((prev) => {
                    const next = !prev;
                    if (next && activeTab !== 'desktop') setTab('desktop');
                    return next;
                  });
                }}
              >
                <Keyboard size={13} strokeWidth={1.75} />
                <span>显示调试软键条</span>
                <span className={`xj-runtime-tools-switch${softkeysVisible ? ' is-on' : ''}`}>
                  {softkeysVisible ? '已开启' : '已收起'}
                </span>
              </button>

              <button
                type="button"
                className="xj-runtime-tools-item"
                data-testid="runtime-shortcuts-btn"
                aria-expanded={shortcutsOpen}
                onClick={() => setShortcutsOpen((v) => !v)}
              >
                <Command size={13} strokeWidth={1.75} />
                <span>快捷键一览</span>
                <ChevronDown
                  size={12}
                  style={{
                    marginLeft: 'auto',
                    transform: shortcutsOpen ? 'rotate(180deg)' : undefined,
                    transition: 'transform 140ms ease',
                  }}
                />
              </button>

              {shortcutsOpen && (
                <div className="xj-runtime-shortcuts-list" data-testid="runtime-shortcuts-list">
                  <div>
                    <span>焦点返回网页</span>
                    <kbd>Shift+Esc</kbd>
                  </div>
                  <div>
                    <span>中文输入法舱</span>
                    <kbd>Ctrl+Shift+Space</kbd>
                  </div>
                  <div>
                    <span>3× 放大镜</span>
                    <kbd>Alt+Z</kbd>
                  </div>
                  <div>
                    <span>切换全屏</span>
                    <kbd>F</kbd>
                  </div>
                </div>
              )}

              {!readOnlyObserver && !isSimulationOnly && (
                <>
                  <div className="xj-runtime-tools-divider" />
                  <button
                    type="button"
                    className="xj-runtime-tools-item"
                    data-testid="runtime-env-reconnect-btn"
                    onClick={handleReconnectViewport}
                  >
                    <RefreshCw size={13} strokeWidth={1.75} />
                    <span>重新连接画面</span>
                  </button>
                  {onRestartLab && (
                    <button
                      type="button"
                      className="xj-runtime-tools-item"
                      data-testid="runtime-env-restart-btn"
                      onClick={(e) => {
                        setToolsMenuOpen(false);
                        void onRestartLab(e.currentTarget);
                      }}
                    >
                      <RotateCcw size={13} strokeWidth={1.75} />
                      <span>重启环境</span>
                    </button>
                  )}
                  {onStopLab && (
                    <button
                      type="button"
                      className="xj-runtime-tools-item"
                      data-testid="runtime-env-stop-btn"
                      onClick={(e) => {
                        setToolsMenuOpen(false);
                        void onStopLab(e.currentTarget);
                      }}
                    >
                      <Power size={13} strokeWidth={1.75} />
                      <span>停止环境</span>
                    </button>
                  )}
                  {onResetLab && (
                    <button
                      type="button"
                      className="xj-runtime-tools-item is-danger"
                      data-testid="runtime-env-reset-btn"
                      onClick={(e) => {
                        setToolsMenuOpen(false);
                        void onResetLab(e.currentTarget);
                      }}
                    >
                      <Trash2 size={13} strokeWidth={1.75} />
                      <span>重置当前题目</span>
                    </button>
                  )}
                </>
              )}
            </div>
          )}

          {networkMenuOpen && (
            <div
              data-testid="runtime-network-popover"
              role="dialog"
              aria-label="显示缩放与画质控制"
              style={{
                position: 'absolute',
                top: 6,
                right: 8,
                width: 276,
                padding: 12,
                borderRadius: 'var(--cgpt-radius-menu)',
                background: 'var(--cgpt-obsidian-bar)',
                border: '1px solid var(--cgpt-obsidian-border)',
                boxShadow: 'var(--cgpt-shadow-popover)',
                zIndex: 'var(--cgpt-z-popover, 70)' as any,
                display: 'flex',
                flexDirection: 'column',
                gap: 10,
                fontSize: 12,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                  <Sliders size={13} />
                  显示与画质策略
                </strong>
                <span style={{ opacity: 0.72, fontFamily: 'var(--cgpt-font-mono)' }}>
                  {guestSize.w}×{guestSize.h}
                </span>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ opacity: 0.78 }}>渲染缩放模式</span>
                <div
                  data-testid="runtime-display-mode-select"
                  data-value={displayMode}
                  role="radiogroup"
                  aria-label="渲染缩放模式"
                  style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 4 }}
                >
                  {(Object.keys(DISPLAY_MODE_LABELS) as DisplayScaleMode[]).map((m) => {
                    const active = displayMode === m;
                    return (
                      <button
                        key={m}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        data-option={m}
                        title={DISPLAY_MODE_TITLES[m]}
                        onClick={() => setDisplayMode(m)}
                        style={{
                          minHeight: 26,
                          padding: '3px 6px',
                          borderRadius: 6,
                          border: active
                            ? '1px solid var(--cgpt-accent-brand)'
                            : '1px solid var(--cgpt-obsidian-border)',
                          background: active
                            ? 'color-mix(in srgb, var(--cgpt-accent-brand) 18%, var(--cgpt-obsidian-bg))'
                            : 'var(--cgpt-obsidian-bg)',
                          color: 'var(--cgpt-obsidian-text)',
                          fontSize: 11,
                          textAlign: 'left',
                          cursor: 'pointer',
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                        }}
                      >
                        {DISPLAY_MODE_LABELS[m]}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ opacity: 0.78 }}>滞回画质档位</span>
                <div
                  data-testid="runtime-quality-select"
                  data-value={qualityTier}
                  role="radiogroup"
                  aria-label="滞回画质档位"
                  style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 4 }}
                >
                  {(Object.keys(QUALITY_LABELS) as QualityTier[]).map((tier) => {
                    const active = qualityTier === tier;
                    return (
                      <button
                        key={tier}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        data-option={tier}
                        title={QUALITY_TITLES[tier]}
                        onClick={() => {
                          setQualityTier(tier);
                          hysteresisRef.current.setTier(tier);
                          bridgeRef.current?.send({
                            type: 'display-configure',
                            displayMode,
                            qualityTier: tier,
                            width: guestSize.w,
                            height: guestSize.h,
                          });
                        }}
                        style={{
                          minHeight: 26,
                          padding: '3px 6px',
                          borderRadius: 6,
                          border: active
                            ? '1px solid var(--cgpt-accent-brand)'
                            : '1px solid var(--cgpt-obsidian-border)',
                          background: active
                            ? 'color-mix(in srgb, var(--cgpt-accent-brand) 18%, var(--cgpt-obsidian-bg))'
                            : 'var(--cgpt-obsidian-bg)',
                          color: 'var(--cgpt-obsidian-text)',
                          fontSize: 11,
                          textAlign: 'left',
                          cursor: 'pointer',
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                        }}
                      >
                        {QUALITY_LABELS[tier]}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ opacity: 0.78 }}>快捷键映射模式</span>
                <div
                  data-testid="runtime-keymap-mode-select"
                  data-value={keymapMode}
                  role="radiogroup"
                  aria-label="快捷键映射模式"
                  style={{ display: 'flex', flexDirection: 'column', gap: 4 }}
                >
                  {(
                    [
                      ['smart', 'Smart 智能映射（保护 Ctrl+C SIGINT）'],
                      ['raw', 'Raw 原生直通'],
                      ['win-on-mac', 'Win-on-Mac 映射'],
                    ] as Array<[KeymapMode, string]>
                  ).map(([modeKey, label]) => {
                    const active = keymapMode === modeKey;
                    return (
                      <button
                        key={modeKey}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        data-option={modeKey}
                        onClick={() => setKeymapMode(modeKey)}
                        style={{
                          minHeight: 26,
                          padding: '3px 8px',
                          borderRadius: 6,
                          border: active
                            ? '1px solid var(--cgpt-accent-brand)'
                            : '1px solid var(--cgpt-obsidian-border)',
                          background: active
                            ? 'color-mix(in srgb, var(--cgpt-accent-brand) 18%, var(--cgpt-obsidian-bg))'
                            : 'var(--cgpt-obsidian-bg)',
                          color: 'var(--cgpt-obsidian-text)',
                          fontSize: 11,
                          textAlign: 'left',
                          cursor: 'pointer',
                        }}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div style={{ display: 'flex', gap: 6, justifyContent: 'space-between' }}>
                <button
                  type="button"
                  style={{
                    flex: 1,
                    height: 26,
                    fontSize: 11.5,
                    borderRadius: 6,
                    border: loupeActive
                      ? '1px solid var(--cgpt-accent-brand)'
                      : '1px solid var(--cgpt-obsidian-border)',
                    background: loupeActive
                      ? 'color-mix(in srgb, var(--cgpt-accent-brand) 18%, var(--cgpt-obsidian-bg))'
                      : 'var(--cgpt-obsidian-bg)',
                    color: 'var(--cgpt-obsidian-text)',
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 5,
                    cursor: 'pointer',
                  }}
                  onClick={() => setLoupeActive((v) => !v)}
                >
                  <Search size={12} />
                  {loupeActive ? '关闭放大镜' : '3× 放大镜 (Alt+Z)'}
                </button>
                <button
                  type="button"
                  style={{
                    height: 26,
                    paddingInline: 8,
                    fontSize: 11.5,
                    borderRadius: 6,
                    border: '1px solid var(--cgpt-obsidian-border)',
                    background: 'transparent',
                    color: 'var(--cgpt-obsidian-text)',
                    cursor: 'pointer',
                  }}
                  onClick={() => {
                    setZoomState({ zoom: 1, tx: 0, ty: 0 });
                    bridgeRef.current?.send({ type: 'viewport-zoom', zoom: 1, tx: 0, ty: 0 });
                  }}
                >
                  复位缩放
                </button>
              </div>
            </div>
          )}

          {checkpointsOpen && (
            <div
              data-testid="runtime-checkpoints-popover"
              role="dialog"
              aria-label="时光机检查点"
              style={{
                position: 'absolute',
                top: 6,
                right: 64,
                width: 296,
                padding: 12,
                borderRadius: 'var(--cgpt-radius-menu)',
                background: 'var(--cgpt-obsidian-bar)',
                border: '1px solid var(--cgpt-obsidian-border)',
                boxShadow: 'var(--cgpt-shadow-popover)',
                zIndex: 'var(--cgpt-z-popover, 70)' as any,
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
                fontSize: 12,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                  <History size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  时光机检查点 ({cpQuota.used}/{cpQuota.limit})
                </strong>
                <button
                  type="button"
                  className="xj-btn xj-btn-primary xj-btn-sm"
                  data-testid="checkpoint-create-btn"
                  disabled={cpLoading || isHighStakesExam || readOnlyObserver}
                  style={{ height: 24, fontSize: 11.5 }}
                  onClick={() => void createCheckpoint()}
                >
                  <Plus size={11} />
                  新建快照
                </button>
              </div>
              {(isHighStakesExam || readOnlyObserver) && (
                <div style={{ fontSize: 11.5, color: 'var(--cgpt-status-warn)' }}>
                  {readOnlyObserver ? '只读快照观测模式禁止新建或回滚检查点。' : '高利害考试模式已禁用时光机回滚。'}
                </div>
              )}
              {checkpoints.length === 0 ? (
                <div style={{ fontSize: 11.5, opacity: 0.72, paddingBlock: 6 }}>
                  暂无保存的检查点，点击「新建快照」即可在 1 秒内无损回滚实验状态（永不触碰 /flag）。
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {checkpoints.map((cp) => (
                    <div
                      key={cp.id}
                      style={{
                        padding: '6px 8px',
                        borderRadius: 8,
                        border: '1px solid var(--cgpt-obsidian-border)',
                        background: 'rgba(255,255,255,0.03)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 6,
                      }}
                    >
                      <div style={{ flex: 1, minWidth: 0 }}>
                        {renamingCpId === cp.id ? (
                          <input
                            type="text"
                            autoFocus
                            value={renamingCpDraft}
                            onChange={(e) => setRenamingCpDraft(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') {
                                setCheckpoints((prev) =>
                                  prev.map((item) =>
                                    item.id === cp.id ? { ...item, label: renamingCpDraft.trim() || item.label } : item,
                                  ),
                                );
                                setRenamingCpId(null);
                              }
                            }}
                            style={{
                              width: '100%',
                              height: 22,
                              borderRadius: 4,
                              border: '1px solid var(--cgpt-accent-brand)',
                              background: 'var(--cgpt-obsidian-bg)',
                              color: 'var(--cgpt-obsidian-text)',
                              fontSize: 11.5,
                              paddingInline: 4,
                            }}
                          />
                        ) : (
                          <button
                            type="button"
                            title="点击行内重命名 (Esc 取消)"
                            onClick={() => {
                              setRenamingCpId(cp.id);
                              setRenamingCpDraft(cp.label);
                            }}
                            style={{
                              background: 'transparent',
                              border: 0,
                              color: 'inherit',
                              padding: 0,
                              fontSize: 12,
                              fontWeight: 600,
                              textAlign: 'left',
                              cursor: 'text',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              whiteSpace: 'nowrap',
                              maxWidth: '100%',
                            }}
                          >
                            {cp.label}
                          </button>
                        )}
                      </div>
                      <button
                        type="button"
                        className="xj-btn xj-btn-secondary xj-btn-sm"
                        disabled={cpLoading || isHighStakesExam || readOnlyObserver}
                        style={{ height: 22, fontSize: 11 }}
                        onClick={() => void restoreCheckpoint(cp.id)}
                      >
                        <RotateCcw size={11} />
                        回滚
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {imePodOpen && (
            <div
              data-testid="runtime-ime-pod"
              role="dialog"
              aria-label="CJK 中文 IME 与逐键注入舱"
              style={{
                position: 'absolute',
                left: '50%',
                bottom: softkeysVisible && activeTab === 'desktop' ? 40 : 12,
                transform: 'translateX(-50%)',
                width: 'min(480px, calc(100% - 24px))',
                padding: 10,
                borderRadius: 'var(--cgpt-radius-card)',
                background: 'var(--cgpt-bg-composer)',
                color: 'var(--cgpt-text-primary)',
                border: '1px solid var(--cgpt-border-default)',
                boxShadow: 'var(--cgpt-shadow-popover)',
                zIndex: 'var(--cgpt-z-popover, 70)' as any,
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600 }}>
                  <Keyboard size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span>CJK 输入与双通道注入舱</span>
                </div>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <button
                    type="button"
                    className={`xj-btn ${imeChannel === 'clipboard' ? 'xj-btn-primary' : 'xj-btn-ghost'} xj-btn-sm`}
                    style={{ height: 22, fontSize: 11 }}
                    onClick={() => setImeChannel('clipboard')}
                  >
                    <Clipboard size={11} />
                    通道 A 剪贴板
                  </button>
                  <button
                    type="button"
                    className={`xj-btn ${imeChannel === 'type-text' ? 'xj-btn-primary' : 'xj-btn-ghost'} xj-btn-sm`}
                    style={{ height: 22, fontSize: 11 }}
                    onClick={() => setImeChannel('type-text')}
                  >
                    <Keyboard size={11} />
                    通道 B 逐键注入
                  </button>
                  <button
                    type="button"
                    className="xj-icon-btn xj-icon-btn-sm"
                    aria-label="关闭输入舱"
                    onClick={() => setImePodOpen(false)}
                  >
                    <X size={13} />
                  </button>
                </div>
              </div>
              <div style={{ display: 'flex', gap: 6 }}>
                <input
                  type="text"
                  autoFocus
                  className="xj-input"
                  data-testid="runtime-ime-input"
                  value={imeText}
                  onChange={(e) => setImeText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      void submitImeText();
                    }
                  }}
                  placeholder="输入中文、标点或代码片段（≤4096 字符，免拼音穿透）…"
                  style={{ flex: 1, height: 32, fontSize: 13 }}
                />
                <button
                  type="button"
                  className="xj-btn xj-btn-primary xj-btn-sm"
                  data-testid="runtime-ime-send-btn"
                  disabled={!imeText || imeSending}
                  onClick={() => void submitImeText()}
                >
                  <Check size={13} />
                  送达
                </button>
              </div>
              {imeChannel === 'type-text' && (
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11.5, color: 'var(--cgpt-text-secondary)' }}>
                  <input
                    type="checkbox"
                    checked={imeAutoEnter}
                    onChange={(e) => setImeAutoEnter(e.target.checked)}
                  />
                  注入末尾自动回车（默认关闭防误执行）
                </label>
              )}
            </div>
          )}
        </div>

        {activeTab === 'desktop' && softkeysVisible && (
          <div
            data-testid="runtime-softkey-bar"
            data-collapsed="false"
            style={{
              height: 32,
              flexShrink: 0,
              paddingInline: 8,
              background: 'var(--cgpt-obsidian-bar)',
              borderTop: '1px solid var(--cgpt-obsidian-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 6,
              overflow: 'hidden',
            }}
          >
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, overflowX: 'auto', minWidth: 0 }}>
              {softkeyPreset.map((sk) => (
                <button
                  key={sk.id}
                  type="button"
                  tabIndex={-1}
                  data-testid={`softkey-${sk.id}`}
                  title={sk.hostAlias ? `${sk.label}（宿主别名 ${sk.hostAlias}）` : sk.label}
                  onPointerDown={(e) => e.preventDefault()}
                  onClick={() => sendChord(sk.chord)}
                  style={{
                    height: 22,
                    paddingInline: 7,
                    borderRadius: 5,
                    border: '1px solid var(--cgpt-obsidian-border)',
                    background: 'rgba(255,255,255,0.06)',
                    color: 'var(--cgpt-obsidian-text)',
                    fontSize: 11,
                    fontFamily: 'var(--cgpt-font-mono)',
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                    flexShrink: 0,
                  }}
                >
                  {sk.shortLabel || sk.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              tabIndex={-1}
              aria-label="收起调试软键条"
              title="收起调试软键条"
              onPointerDown={(e) => e.preventDefault()}
              onClick={() => setSoftkeysVisible(false)}
              style={{
                width: 22,
                height: 22,
                borderRadius: 4,
                border: 0,
                background: 'transparent',
                color: 'rgba(236,236,236,0.72)',
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                cursor: 'pointer',
                flexShrink: 0,
              }}
            >
              <X size={12} />
            </button>
          </div>
        )}
      </div>
    );
  },
);
