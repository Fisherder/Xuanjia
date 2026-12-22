import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeftRight,
  BookOpen,
  Camera,
  ChevronDown,
  CornerDownLeft,
  ExternalLink,
  Keyboard,
  Maximize2,
  Minimize2,
  Monitor,
  PictureInPicture2,
  X,
} from 'lucide-react';
import {
  ESCAPE_LEVEL,
  type LabSyncChannel,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { escStack } from '../shared/runtime.ts';

export type SpatialLabMode = 'ReadingOnly' | 'SplitFocus' | 'LivePiP' | 'CinemaFocus' | 'DualScreen';
export type PiPCorner = 'bottom-right' | 'bottom-left' | 'top-right' | 'top-left';

const SNAP_POINTS = [30, 42, 55] as const;
const SNAP_THRESHOLD = 1.5;
const DEFAULT_SPLIT_PCT = 42;
const MIN_SPLIT_PCT = 24;
const MAX_SPLIT_PCT = 64;
const CINEMA_IDLE_MS = 4000;

export function snapSplitRatio(rawPct: number): number {
  const clamped = Math.max(MIN_SPLIT_PCT, Math.min(MAX_SPLIT_PCT, rawPct));
  for (const snap of SNAP_POINTS) {
    if (Math.abs(clamped - snap) <= SNAP_THRESHOLD) return snap;
  }
  return Number(clamped.toFixed(1));
}

function getViewportBucket(width: number): string {
  if (width >= 1480) return 'wide';
  if (width >= 1120) return 'medium';
  return 'compact';
}

export interface SpatialLabLayoutProps {
  mode: SpatialLabMode;
  courseId: string;
  viewportWidth: number;
  drawerOpen: boolean;
  proseCollapsed?: boolean;
  hasRunningLab: boolean;
  sessionId: string;
  labSync?: LabSyncChannel | null;
  rttMs?: number | null;
  stepProgressLabel?: string;
  onModeChange: (next: SpatialLabMode) => void;
  onCinemaAskAi?: () => void;
  onCinemaOpenHotkeys?: () => void;
  onCinemaOpenSteps?: () => void;
  onScrollStage?: () => void;
  stageRef?: React.RefObject<HTMLDivElement | null>;
  proseContent: React.ReactNode;
  proseFooter?: React.ReactNode;
  labContent: React.ReactNode;
  dualScreenTutorContent?: React.ReactNode;
}

export function SpatialLabLayout({
  mode,
  courseId,
  viewportWidth,
  drawerOpen,
  proseCollapsed = false,
  hasRunningLab,
  sessionId,
  labSync,
  rttMs = null,
  stepProgressLabel = '步骤 0/0',
  onModeChange,
  onCinemaAskAi,
  onCinemaOpenHotkeys,
  onCinemaOpenSteps,
  onScrollStage,
  stageRef,
  proseContent,
  proseFooter,
  labContent,
  dualScreenTutorContent,
}: SpatialLabLayoutProps) {
  const bucket = getViewportBucket(viewportWidth);
  const storageKey = `xj:spatial-split:${courseId}:${bucket}`;

  const [splitPct, setSplitPct] = useState<number>(() => {
    if (typeof window === 'undefined') return DEFAULT_SPLIT_PCT;
    try {
      const saved = Number(window.localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved >= MIN_SPLIT_PCT && saved <= MAX_SPLIT_PCT) {
        return saved;
      }
    } catch {
      void 0;
    }
    return DEFAULT_SPLIT_PCT;
  });

  const [dragging, setDragging] = useState(false);
  const [compactTab, setCompactTab] = useState<'prose' | 'lab'>('lab');
  const [pipCorner, setPipCorner] = useState<PiPCorner>('bottom-right');
  const [pipLarge, setPipLarge] = useState(false);
  const [docPipActive, setDocPipActive] = useState(false);
  const [cinemaHudCollapsed, setCinemaHudCollapsed] = useState(false);
  const [cinemaHotkeysOpen, setCinemaHotkeysOpen] = useState(false);
  const [detachedRtt, setDetachedRtt] = useState<number | null>(null);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const labHostRef = useRef<HTMLDivElement | null>(null);
  const labInnerRef = useRef<HTMLDivElement | null>(null);
  const cinemaIdleTimerRef = useRef<number | null>(null);

  const supportsDocPiP =
    typeof window !== 'undefined' &&
    typeof (window as any).documentPictureInPicture?.requestWindow === 'function';

  useEffect(() => {
    if (typeof window === 'undefined') return;
    try {
      window.localStorage.setItem(storageKey, String(splitPct));
    } catch {
      void 0;
    }
  }, [splitPct, storageKey]);

  useEffect(() => {
    if (mode !== 'CinemaFocus') {
      setCinemaHudCollapsed(false);
      if (cinemaIdleTimerRef.current !== null) {
        window.clearTimeout(cinemaIdleTimerRef.current);
        cinemaIdleTimerRef.current = null;
      }
      return;
    }
    const scheduleCollapse = () => {
      if (cinemaIdleTimerRef.current !== null) window.clearTimeout(cinemaIdleTimerRef.current);
      cinemaIdleTimerRef.current = window.setTimeout(() => {
        setCinemaHudCollapsed(true);
      }, CINEMA_IDLE_MS);
    };
    scheduleCollapse();

    const unsubEsc = escStack.push('spatial-cinema-focus', ESCAPE_LEVEL.SPLIT_DOCK, () => {
      onModeChange('SplitFocus');
      return true;
    });

    const onRevealHud = () => {
      setCinemaHudCollapsed(false);
      scheduleCollapse();
    };
    window.addEventListener('xj:runtime-escape', onRevealHud);

    return () => {
      if (cinemaIdleTimerRef.current !== null) window.clearTimeout(cinemaIdleTimerRef.current);
      window.removeEventListener('xj:runtime-escape', onRevealHud);
      unsubEsc();
    };
  }, [mode, onModeChange]);

  useEffect(() => {
    if (mode !== 'DualScreen' || !labSync) return;
    const unsubBeat = labSync.subscribe((msg) => {
      if (msg.sessionId !== sessionId) return;
      if (msg.type === 'lab.detached.heartbeat' || msg.type === 'lab.detached.ready') {
        if (typeof msg.rttMs === 'number') setDetachedRtt(Math.round(msg.rttMs));
      }
    });
    const stopWatch = labSync.watchDetached(
      sessionId,
      () => {
        onModeChange('SplitFocus');
        (window as any).XJ_SHELL?.toast?.('副屏连接已断开，实验舱已自动召回内嵌分屏。', { variant: 'info' });
      },
      6000,
    );
    return () => {
      unsubBeat();
      stopWatch();
    };
  }, [labSync, mode, onModeChange, sessionId]);

  const handleDividerPointerDown = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(true);
    const onMove = (moveEvent: PointerEvent) => {
      const box = containerRef.current?.getBoundingClientRect();
      if (!box || box.width <= 0) return;
      const pct = ((moveEvent.clientX - box.left) / box.width) * 100;
      setSplitPct(snapSplitRatio(pct));
    };
    const onUp = () => {
      setDragging(false);
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  }, []);

  const openNativeDocPiP = useCallback(async () => {
    if (!supportsDocPiP || !labInnerRef.current || !labHostRef.current) return;
    try {
      const pipWin: Window = await (window as any).documentPictureInPicture.requestWindow({
        width: 520,
        height: 340,
      });
      pipWin.document.body.style.margin = '0';
      pipWin.document.body.style.height = '100vh';
      pipWin.document.body.style.display = 'flex';
      pipWin.document.body.style.background = '#0d0d0d';
      pipWin.document.body.appendChild(labInnerRef.current);
      setDocPipActive(true);

      const restoreNode = () => {
        if (labHostRef.current && labInnerRef.current && !labHostRef.current.contains(labInnerRef.current)) {
          labHostRef.current.appendChild(labInnerRef.current);
        }
        setDocPipActive(false);
      };
      pipWin.addEventListener('pagehide', restoreNode, { once: true });
    } catch {
      setDocPipActive(false);
    }
  }, [supportsDocPiP]);

  const cyclePipCorner = useCallback(() => {
    const order: PiPCorner[] = ['bottom-right', 'bottom-left', 'top-left', 'top-right'];
    setPipCorner((prev) => order[(order.indexOf(prev) + 1) % order.length]);
  }, []);

  const isCompactSplit = viewportWidth < 900 && mode === 'SplitFocus';
  const mountEmbeddedLab = hasRunningLab && mode !== 'DualScreen';
  const hideProseForLab = proseCollapsed && mode === 'SplitFocus' && hasRunningLab && !isCompactSplit;

  const effectiveLeftStyle = useMemo<React.CSSProperties>(() => {
    if (hideProseForLab) {
      return { display: 'none' };
    }
    if (mode === 'ReadingOnly' || mode === 'LivePiP') {
      return { flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' };
    }
    if (mode === 'DualScreen') {
      return { flex: '0 0 62%', width: '62%', minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' };
    }
    if (mode === 'CinemaFocus') {
      return { display: 'none' };
    }
    if (isCompactSplit) {
      return {
        display: compactTab === 'prose' ? 'flex' : 'none',
        flexDirection: 'column',
        flex: 1,
        minWidth: 0,
        minHeight: 0,
        overflow: 'hidden',
      };
    }
    if (drawerOpen && viewportWidth >= 1280) {
      return {
        flex: '0 0 340px',
        width: 340,
        minWidth: 280,
        minHeight: 0,
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
      };
    }
    return {
      flex: `0 0 ${splitPct}%`,
      width: `${splitPct}%`,
      minWidth: 260,
      minHeight: 0,
      display: 'flex',
      flexDirection: 'column',
      overflow: 'hidden',
    };
  }, [compactTab, drawerOpen, hideProseForLab, isCompactSplit, mode, splitPct, viewportWidth]);

  const pipPositionStyle = useMemo<React.CSSProperties>(() => {
    const w = pipLarge ? 480 : 320;
    const h = pipLarge ? 300 : 200;
    const base: React.CSSProperties = {
      position: 'absolute',
      width: w,
      height: h,
      zIndex: 'var(--cgpt-z-pip, 35)' as any,
      borderRadius: 'var(--cgpt-radius-card)',
      boxShadow: 'var(--cgpt-shadow-popover)',
      display: 'flex',
      flexDirection: 'column',
      overflow: 'hidden',
      background: 'var(--cgpt-obsidian-bg)',
      border: '1px solid var(--cgpt-obsidian-border)',
    };
    if (pipCorner === 'bottom-right') return { ...base, right: 16, bottom: 58 };
    if (pipCorner === 'bottom-left') return { ...base, left: 16, bottom: 58 };
    if (pipCorner === 'top-left') return { ...base, left: 16, top: 12 };
    return { ...base, right: 16, top: 12 };
  }, [pipCorner, pipLarge]);

  const labContainerStyle = useMemo<React.CSSProperties>(() => {
    if (mode === 'ReadingOnly') {
      return { display: 'none' };
    }
    if (mode === 'CinemaFocus') {
      return {
        position: 'fixed',
        inset: 0,
        height: '100dvh',
        width: '100vw',
        zIndex: 'var(--cgpt-z-cinema, 55)' as any,
        background: 'var(--cgpt-obsidian-bg)',
        display: 'flex',
        flexDirection: 'column',
        padding: 0,
      };
    }
    if (mode === 'LivePiP') {
      return pipPositionStyle;
    }
    if (isCompactSplit) {
      return {
        display: compactTab === 'lab' ? 'flex' : 'none',
        flex: 1,
        minWidth: 0,
        minHeight: 0,
        flexDirection: 'column',
        padding: '2px 4px',
        position: 'relative',
      };
    }
    return {
      flex: 1,
      minWidth: 0,
      minHeight: 0,
      display: 'flex',
      flexDirection: 'column',
      padding: '2px 4px',
      position: 'relative',
    };
  }, [compactTab, isCompactSplit, mode, pipPositionStyle]);

  return (
    <div
      ref={containerRef}
      data-testid="spatial-lab-layout"
      data-spatial-mode={mode}
      style={{
        flex: 1,
        minHeight: 0,
        display: 'flex',
        flexDirection: isCompactSplit ? 'column' : 'row',
        position: 'relative',
        overflow: 'hidden',
      }}
    >
      {isCompactSplit && (
        <div
          data-testid="spatial-compact-toggle"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: '6px 12px',
            borderBottom: '1px solid var(--cgpt-border-subtle)',
            background: 'var(--cgpt-bg-sidebar)',
            flexShrink: 0,
          }}
        >
          <div className="xj-segmented" role="tablist" aria-label="窄屏任务书与实验舱切换">
            <button
              type="button"
              role="tab"
              aria-selected={compactTab === 'prose'}
              className={`xj-segmented-item${compactTab === 'prose' ? ' is-active' : ''}`}
              onClick={() => setCompactTab('prose')}
            >
              <BookOpen size={13} />
              任务书
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={compactTab === 'lab'}
              className={`xj-segmented-item${compactTab === 'lab' ? ' is-active' : ''}`}
              onClick={() => setCompactTab('lab')}
            >
              <Monitor size={13} />
              实验舱
            </button>
          </div>
        </div>
      )}

      <div
        data-testid="spatial-reading-pane"
        hidden={hideProseForLab}
        style={{
          ...effectiveLeftStyle,
          background: 'var(--cgpt-bg-primary)',
        }}
      >
        <div
          ref={stageRef}
          onScroll={onScrollStage}
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            padding: mode === 'SplitFocus' && !isCompactSplit ? '16px 18px 28px' : '20px 20px 32px',
          }}
        >
          {mode === 'DualScreen' && (
            <div
              data-testid="dualscreen-status-banner"
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 10,
                padding: '8px 12px',
                marginBottom: 14,
                borderRadius: 10,
                background: 'var(--cgpt-status-info-soft)',
                border: '1px solid var(--cgpt-border-default)',
                fontSize: 12.5,
              }}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <ExternalLink size={14} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                双屏协同中{detachedRtt !== null ? ` · ${detachedRtt}ms` : ''}
              </span>
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                data-testid="dualscreen-recall-btn"
                onClick={() => onModeChange('SplitFocus')}
              >
                <CornerDownLeft size={13} />
                召回分屏
              </button>
            </div>
          )}
          <div
            style={{
              maxWidth: mode === 'ReadingOnly' || mode === 'LivePiP' ? 'var(--cgpt-thread-max-width, 768px)' : '100%',
              marginInline: 'auto',
            }}
          >
            {proseContent}
          </div>
        </div>
        {proseFooter}
      </div>

      {mode === 'SplitFocus' && !isCompactSplit && hasRunningLab && !hideProseForLab && (
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="拖拽调节任务书与实验舱分屏比例（双击复位 42%）"
          aria-valuenow={Math.round(splitPct)}
          aria-valuemin={MIN_SPLIT_PCT}
          aria-valuemax={MAX_SPLIT_PCT}
          tabIndex={0}
          data-testid="spatial-split-divider"
          onPointerDown={handleDividerPointerDown}
          onDoubleClick={() => setSplitPct(DEFAULT_SPLIT_PCT)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft') setSplitPct((p) => snapSplitRatio(p - 3));
            if (e.key === 'ArrowRight') setSplitPct((p) => snapSplitRatio(p + 3));
            if (e.key === 'Home') setSplitPct(DEFAULT_SPLIT_PCT);
          }}
          style={{
            width: 4,
            flexShrink: 0,
            cursor: 'col-resize',
            background: dragging ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-border-subtle)',
            zIndex: 'var(--cgpt-z-sticky, 20)' as any,
            transition: 'background-color 140ms ease',
          }}
        />
      )}

      {mode === 'DualScreen' && dualScreenTutorContent && (
        <div
          data-testid="dualscreen-tutor-pane"
          style={{
            flex: '0 0 38%',
            width: '38%',
            minWidth: 320,
            borderLeft: '1px solid var(--cgpt-border-subtle)',
            background: 'var(--cgpt-bg-primary)',
            display: 'flex',
            flexDirection: 'column',
            minHeight: 0,
          }}
        >
          {dualScreenTutorContent}
        </div>
      )}

      {mountEmbeddedLab && (
        <div
          ref={labHostRef}
          style={labContainerStyle}
          hidden={mode === 'ReadingOnly'}
          data-testid="spatial-lab-cabin"
        >
          {mode === 'LivePiP' && (
            <div
              data-testid="live-pip-header"
              onDoubleClick={() => onModeChange('SplitFocus')}
              style={{
                height: 28,
                flexShrink: 0,
                paddingInline: 8,
                background: 'var(--cgpt-obsidian-bar)',
                borderBottom: '1px solid var(--cgpt-obsidian-border)',
                color: 'var(--cgpt-obsidian-text)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                fontSize: 11.5,
                cursor: 'pointer',
              }}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <span className="xj-live-dot" />
                Live-PiP · 双击还原分屏
              </span>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <button
                  type="button"
                  title="磁吸四角切换"
                  aria-label="切换画中画四角位置"
                  onClick={cyclePipCorner}
                  style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer', display: 'inline-flex' }}
                >
                  <ArrowLeftRight size={12} />
                </button>
                <button
                  type="button"
                  title={pipLarge ? '切换 320×200' : '切换 480×300'}
                  aria-label="切换画中画尺寸"
                  onClick={() => setPipLarge((v) => !v)}
                  style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer', display: 'inline-flex' }}
                >
                  {pipLarge ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
                </button>
                {supportsDocPiP && !docPipActive && (
                  <button
                    type="button"
                    title="弹出系统置顶 Document PiP"
                    aria-label="弹出独立画中画窗口"
                    onClick={() => void openNativeDocPiP()}
                    style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer', display: 'inline-flex' }}
                  >
                    <PictureInPicture2 size={12} />
                  </button>
                )}
                <button
                  type="button"
                  title="还原分屏"
                  aria-label="还原沉浸分屏"
                  data-testid="live-pip-restore-btn"
                  onClick={() => onModeChange('SplitFocus')}
                  style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer', display: 'inline-flex' }}
                >
                  <X size={12} />
                </button>
              </div>
            </div>
          )}

          {mode === 'CinemaFocus' && (
            <div
              data-testid="cinema-magnetic-hud"
              data-collapsed={cinemaHudCollapsed ? 'true' : 'false'}
              onPointerEnter={() => {
                setCinemaHudCollapsed(false);
                if (cinemaIdleTimerRef.current !== null) window.clearTimeout(cinemaIdleTimerRef.current);
              }}
              onPointerLeave={() => {
                if (cinemaIdleTimerRef.current !== null) window.clearTimeout(cinemaIdleTimerRef.current);
                cinemaIdleTimerRef.current = window.setTimeout(() => setCinemaHudCollapsed(true), CINEMA_IDLE_MS);
              }}
              style={{
                position: 'fixed',
                top: cinemaHudCollapsed ? 0 : 8,
                left: '50%',
                transform: 'translateX(-50%)',
                zIndex: 'var(--cgpt-z-cinema-hud, 65)' as any,
                height: cinemaHudCollapsed ? 4 : 32,
                width: cinemaHudCollapsed ? 64 : 'auto',
                paddingInline: cinemaHudCollapsed ? 0 : 10,
                borderRadius: 'var(--cgpt-radius-pill)',
                background: 'rgba(23, 23, 23, 0.86)',
                backdropFilter: 'blur(12px)',
                border: '1px solid var(--cgpt-obsidian-border)',
                color: 'var(--cgpt-obsidian-text)',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 8,
                overflow: 'hidden',
                transition: 'height 180ms ease, top 180ms ease, width 180ms ease',
              }}
            >
              {!cinemaHudCollapsed && (
                <>
                  <span
                    data-testid="cinema-hud-latency"
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11.5, fontVariantNumeric: 'tabular-nums' }}
                  >
                    <span
                      style={{
                        width: 7,
                        height: 7,
                        borderRadius: 'var(--cgpt-radius-pill)',
                        background:
                          rttMs === null
                            ? 'rgba(236, 236, 236, 0.45)'
                            : rttMs < 80
                              ? 'var(--cgpt-accent-brand)'
                              : 'var(--cgpt-status-warn)',
                      }}
                    />
                    {rttMs !== null ? `${rttMs}ms` : '实训中'}
                  </span>
                  <button
                    type="button"
                    data-testid="cinema-hud-steps"
                    onClick={onCinemaOpenSteps}
                    style={{
                      background: 'transparent',
                      border: 0,
                      color: 'inherit',
                      fontSize: 11.5,
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 3,
                      cursor: 'pointer',
                    }}
                  >
                    <span>{stepProgressLabel}</span>
                    <ChevronDown size={12} strokeWidth={1.75} />
                  </button>
                  <button
                    id="xj-cinema-hud-hotkeys"
                    type="button"
                    data-testid="cinema-hud-hotkeys"
                    aria-expanded={cinemaHotkeysOpen}
                    onClick={() => {
                      setCinemaHotkeysOpen((v) => !v);
                      onCinemaOpenHotkeys?.();
                    }}
                    style={{
                      background: 'transparent',
                      border: 0,
                      color: 'inherit',
                      fontSize: 11.5,
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      cursor: 'pointer',
                    }}
                  >
                    <Keyboard size={12} strokeWidth={1.75} />
                    <span>调试热键</span>
                    <ChevronDown size={12} strokeWidth={1.75} />
                  </button>
                  <button
                    type="button"
                    data-testid="cinema-hud-ask-ai"
                    onClick={onCinemaAskAi}
                    style={{
                      background: 'transparent',
                      border: 0,
                      color: 'inherit',
                      fontSize: 11.5,
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      cursor: 'pointer',
                    }}
                  >
                    <Camera size={12} strokeWidth={1.75} />
                    <span>问AI</span>
                  </button>
                  <button
                    type="button"
                    data-testid="cinema-hud-exit"
                    aria-label="退出影院全屏"
                    onClick={() => onModeChange('SplitFocus')}
                    style={{
                      background: 'rgba(255,255,255,0.12)',
                      border: 0,
                      borderRadius: 'var(--cgpt-radius-pill)',
                      height: 22,
                      paddingInline: 8,
                      color: 'inherit',
                      fontSize: 11.5,
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 3,
                      cursor: 'pointer',
                    }}
                  >
                    <X size={12} strokeWidth={1.75} />
                    <span>退出</span>
                  </button>
                </>
              )}
            </div>
          )}

          <div
            ref={labInnerRef}
            style={{
              flex: 1,
              minHeight: 0,
              display: 'flex',
              flexDirection: 'column',
              position: 'relative',
            }}
          >
            {labContent}
          </div>

          {dragging && (
            <div
              data-testid="spatial-drag-mask"
              style={{
                position: 'absolute',
                inset: 0,
                zIndex: 'var(--cgpt-z-popover, 70)' as any,
                cursor: 'col-resize',
                background: 'transparent',
              }}
            />
          )}
        </div>
      )}
    </div>
  );
}
