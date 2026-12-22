import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Copy, ExternalLink, RefreshCw, Square, Terminal } from 'lucide-react';
import {
  ESCAPE_LEVEL,
  type LiveActivitySnapshot,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson, escStack, getCsrfNonce, shellBus } from '../shared/runtime.ts';

export interface LiveActivityPillProps {
  authed: boolean;
  compact: boolean;
  initialSnapshot?: LiveActivitySnapshot;
  onNotify?: (message: string) => void;
}

interface PopoverCoords {
  top?: number;
  bottom?: number;
  left?: number;
  right?: number;
}

function formatDuration(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const m = Math.floor(safe / 60);
  const s = safe % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function clearCachedRuntimeSnapshot(): void {
  try {
    const raw = sessionStorage.getItem('xj:nav:snapshot');
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && parsed.activeCapsuleState) {
      parsed.activeCapsuleState = { ...parsed.activeCapsuleState, runtime: null };
      sessionStorage.setItem('xj:nav:snapshot', JSON.stringify(parsed));
    }
  } catch {
    void 0;
  }
}

export function LiveActivityPill({
  authed,
  compact,
  initialSnapshot,
  onNotify,
}: LiveActivityPillProps) {
  const [snapshot, setSnapshot] = useState<LiveActivitySnapshot>(() => {
    if (initialSnapshot && (initialSnapshot.runtime?.running || (initialSnapshot.aiJobs?.length ?? 0) > 0)) {
      return initialSnapshot;
    }
    try {
      const raw = sessionStorage.getItem('xj:nav:snapshot');
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed?.activeCapsuleState) return parsed.activeCapsuleState as LiveActivitySnapshot;
      }
    } catch {
      void 0;
    }
    return initialSnapshot || {};
  });
  const [popoverOpen, setPopoverOpen] = useState(false);
  const [popoverCoords, setPopoverCoords] = useState<PopoverCoords>({});
  const [remainingSec, setRemainingSec] = useState<number>(() => {
    const r = snapshot.runtime;
    if (r?.remainingSeconds) return r.remainingSeconds;
    if (r?.expiresAt) {
      return Math.max(0, Math.floor((Date.parse(r.expiresAt) - Date.now()) / 1000));
    }
    return 0;
  });
  const [confirmStop, setConfirmStop] = useState(false);
  const [stopping, setStopping] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerBtnRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const POPOVER_WIDTH = 296;

  const updatePopoverCoords = useCallback(() => {
    const btn = triggerBtnRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    const margin = 8;
    if (compact) {
      const right = Math.max(margin, window.innerWidth - rect.right);
      const top = Math.min(window.innerHeight - 180, rect.bottom + 8);
      setPopoverCoords({ top, right });
    } else {
      const left = Math.max(margin, Math.min(window.innerWidth - POPOVER_WIDTH - margin, rect.left));
      const bottom = Math.max(margin, window.innerHeight - rect.top + 8);
      setPopoverCoords({ bottom, left });
    }
  }, [compact]);

  useEffect(() => {
    if (!authed) return;
    const onWorkspaceEvent = (ev: Event) => {
      const detail = (ev as CustomEvent)?.detail;
      if (!detail || typeof detail !== 'object') return;
      const running = Boolean(detail.running || detail.status === 'running' || detail.active);
      setSnapshot((prev) => {
        const next: LiveActivitySnapshot = {
          ...prev,
          runtime: running
            ? {
                running: true,
                dojoName: detail.dojoName || detail.dojo,
                challengeName: detail.challengeName || detail.challenge,
                challengeId: detail.challengeId,
                serviceName: detail.service || 'terminal',
                endpoint: detail.endpoint || detail.address || '',
                expiresAt: detail.expiresAt,
                remainingSeconds: detail.remainingSeconds ?? detail.ttlSeconds,
                href: detail.href || '/workspace',
              }
            : null,
          updatedAt: Date.now(),
        };
        shellBus.publish({ type: 'runtime.container.changed', liveActivity: next });
        return next;
      });
      if (!running) {
        clearCachedRuntimeSnapshot();
      }
    };
    window.addEventListener('aisecedu:workspace-status', onWorkspaceEvent);
    const unsub = shellBus.subscribe((msg) => {
      if ((msg.type === 'runtime.container.changed' || msg.type === 'ai.job.progress') && msg.liveActivity) {
        setSnapshot((prev) => ({ ...prev, ...msg.liveActivity }));
      }
    });
    return () => {
      window.removeEventListener('aisecedu:workspace-status', onWorkspaceEvent);
      unsub();
    };
  }, [authed]);

  useEffect(() => {
    const r = snapshot.runtime;
    if (!r?.running) {
      setRemainingSec(0);
      return;
    }
    if (r.expiresAt) {
      setRemainingSec(Math.max(0, Math.floor((Date.parse(r.expiresAt) - Date.now()) / 1000)));
    } else if (typeof r.remainingSeconds === 'number') {
      setRemainingSec(r.remainingSeconds);
    }
    const timer = window.setInterval(() => {
      setRemainingSec((prev) => Math.max(0, prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [snapshot.runtime?.running, snapshot.runtime?.expiresAt, snapshot.runtime?.remainingSeconds]);

  useEffect(() => {
    if (!popoverOpen) return;
    updatePopoverCoords();
    const unsubEsc = escStack.push('live-pill-popover', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
      setPopoverOpen(false);
      setConfirmStop(false);
      return true;
    });
    const onOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        rootRef.current &&
        !rootRef.current.contains(target) &&
        (!popoverRef.current || !popoverRef.current.contains(target))
      ) {
        setPopoverOpen(false);
        setConfirmStop(false);
      }
    };
    const onViewportChange = () => updatePopoverCoords();
    document.addEventListener('pointerdown', onOutside, true);
    window.addEventListener('resize', onViewportChange, { passive: true });
    window.addEventListener('scroll', onViewportChange, { passive: true, capture: true });
    return () => {
      unsubEsc();
      document.removeEventListener('pointerdown', onOutside, true);
      window.removeEventListener('resize', onViewportChange);
      window.removeEventListener('scroll', onViewportChange, true);
    };
  }, [popoverOpen, updatePopoverCoords]);

  const hasRuntime = Boolean(snapshot.runtime?.running);
  const jobs = Array.isArray(snapshot.aiJobs) ? snapshot.aiJobs : [];
  const hasJobs = jobs.length > 0;
  const pendingApprovals = Number(snapshot.pendingApprovals || 0);
  const totalActive = (hasRuntime ? 1 : 0) + jobs.length + (pendingApprovals > 0 ? 1 : 0);

  if (!authed || totalActive === 0) return null;

  let label = '';
  let primaryHref = '/workspace';
  if (hasRuntime && (hasJobs || pendingApprovals > 0)) {
    label = `${totalActive} 项进行中`;
    primaryHref = snapshot.runtime?.href || '/workspace';
  } else if (hasRuntime) {
    const timerStr = remainingSec > 0 ? ` · ${formatDuration(remainingSec)}` : '';
    label = compact ? `靶机${timerStr}` : `靶机运行中${timerStr}`;
    primaryHref = snapshot.runtime?.href || '/workspace';
  } else if (hasJobs) {
    label = compact ? `共创 ${jobs.length}` : `共创构建中 · ${jobs.length}`;
    primaryHref = jobs[0]?.href || '/teacher?view=conversation&tasks=1';
  } else {
    label = `${pendingApprovals} 项待审批`;
    primaryHref = '/teacher?view=conversation&tasks=1';
  }

  const handleExtend = async () => {
    const res = await apiJson('/pwncollege_api/v1/workspace/extend', { method: 'POST', body: {} });
    if (res.ok) {
      setRemainingSec((s) => s + 1800);
      onNotify?.('已为当前实训容器续期 +30 分钟');
    } else {
      onNotify?.('续期请求未成功，请前往实训页检查容器状态');
    }
  };

  const handleStop = async () => {
    if (stopping) return;
    if (!confirmStop) {
      setConfirmStop(true);
      return;
    }
    setStopping(true);
    try {
      const res = await fetch('/pwncollege_api/v1/docker', {
        method: 'DELETE',
        credentials: 'same-origin',
        headers: {
          Accept: 'application/json',
          'Content-Type': 'application/json',
          'CSRF-Token': getCsrfNonce(),
        },
        body: '{}',
      });
      const payload = await res.json().catch(() => null);
      if (payload?.accepted && payload?.operationId) {
        const deadline = Date.now() + 90_000;
        while (Date.now() < deadline) {
          const opRes = await fetch(
            `/pwncollege_api/v1/docker/operations/${encodeURIComponent(String(payload.operationId))}`,
            { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } },
          );
          const opData = await opRes.json().catch(() => null);
          const job = opData?.operation;
          if (job && (job.status === 'succeeded' || job.status === 'failed')) {
            if (job.status === 'failed') {
              throw new Error(job.error || job.result?.error || '停止实训环境失败');
            }
            break;
          }
          await new Promise((r) => window.setTimeout(r, 1000));
        }
      } else if (!res.ok || (payload && payload.success === false && !payload.alreadyStopped)) {
        throw new Error(payload?.error || `停止实训环境失败 (HTTP ${res.status})`);
      }

      setConfirmStop(false);
      setPopoverOpen(false);
      clearCachedRuntimeSnapshot();
      const next: LiveActivitySnapshot = { ...snapshot, runtime: null, updatedAt: Date.now() };
      setSnapshot(next);
      shellBus.publish({ type: 'runtime.container.changed', liveActivity: next });
      window.dispatchEvent(new CustomEvent('aisecedu:workspace-status', { detail: { running: false } }));
      onNotify?.('实训环境已停止');
    } catch (err: any) {
      setConfirmStop(false);
      onNotify?.(err?.message || '停止实训环境失败，请重试');
    } finally {
      setStopping(false);
    }
  };

  const handleCopyEndpoint = () => {
    const text = snapshot.runtime?.endpoint;
    if (!text) return;
    navigator.clipboard?.writeText(text).then(() => onNotify?.('已复制连接地址')).catch(() => {});
  };

  const popoverNode = popoverOpen ? (
    <div
      ref={popoverRef}
      className="xj-popover"
      data-testid="live-activity-popover"
      role="dialog"
      aria-label="活跃任务与实训容器"
      style={{
        position: 'fixed',
        width: POPOVER_WIDTH,
        maxWidth: 'calc(100vw - 16px)',
        padding: 12,
        zIndex: 1200,
        boxSizing: 'border-box',
        ...popoverCoords,
      }}
    >
      {hasRuntime && snapshot.runtime && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, minWidth: 0 }}>
            <span
              style={{
                fontWeight: 600,
                fontSize: 13.5,
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                minWidth: 0,
                flex: 1,
                overflow: 'hidden',
              }}
            >
              <Terminal size={14} style={{ flexShrink: 0 }} />
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {snapshot.runtime.challengeName || '实训靶机'}
              </span>
            </span>
            {remainingSec > 0 && (
              <span
                data-testid="live-pill-countdown"
                style={{
                  fontSize: 12.5,
                  color: 'var(--cgpt-accent-brand)',
                  fontFamily: 'var(--cgpt-font-mono)',
                  flexShrink: 0,
                  whiteSpace: 'nowrap',
                }}
              >
                {formatDuration(remainingSec)}
              </span>
            )}
          </div>
          {snapshot.runtime.dojoName && (
            <div
              style={{
                fontSize: 12.5,
                color: 'var(--cgpt-text-secondary)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {snapshot.runtime.dojoName}
            </div>
          )}
          {snapshot.runtime.endpoint && (
            <button
              type="button"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              style={{ justifyContent: 'space-between', width: '100%', fontFamily: 'var(--cgpt-font-mono)' }}
              onClick={handleCopyEndpoint}
            >
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{snapshot.runtime.endpoint}</span>
              <Copy size={13} style={{ flexShrink: 0 }} />
            </button>
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
            <a
              className="xj-btn xj-btn-primary xj-btn-sm"
              style={{ flex: 1, minWidth: 0, whiteSpace: 'nowrap', paddingInline: 10 }}
              href={primaryHref}
            >
              进入实训舱
            </a>
            <button
              type="button"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              style={{ flexShrink: 0, whiteSpace: 'nowrap', paddingInline: 8 }}
              onClick={handleExtend}
              title="续期 30 分钟"
            >
              <RefreshCw size={12.5} />
              +30m
            </button>
            <button
              type="button"
              data-testid="live-pill-stop-btn"
              className={confirmStop ? 'xj-btn xj-btn-danger xj-btn-sm' : 'xj-btn xj-btn-secondary xj-btn-sm'}
              style={{ flexShrink: 0, whiteSpace: 'nowrap', paddingInline: 8 }}
              disabled={stopping}
              onClick={() => void handleStop()}
              title={confirmStop ? '点击确认停止实训环境' : '停止实训环境'}
            >
              <Square size={11.5} />
              <span>{stopping ? '停止中…' : confirmStop ? '确认停止' : '停止'}</span>
            </button>
          </div>
        </div>
      )}

      {hasRuntime && hasJobs && <div className="xj-menu-divider" style={{ marginBlock: 10 }} />}

      {hasJobs && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-tertiary)', fontWeight: 500 }}>
            后台 AI 共创任务
          </div>
          {jobs.map((job) => (
            <a key={job.id} className="xj-menu-item" href={job.href}>
              <span className="xj-live-dot" />
              <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {job.title}
              </span>
              <ExternalLink size={13} />
            </a>
          ))}
        </div>
      )}
    </div>
  ) : null;

  return (
    <div ref={rootRef} className="xj-live-pill" style={{ position: 'relative' }}>
      <button
        ref={triggerBtnRef}
        type="button"
        className="xj-live-capsule"
        data-compact={compact ? 'true' : 'false'}
        data-testid="live-activity-pill"
        aria-expanded={popoverOpen}
        aria-haspopup="dialog"
        onClick={() => {
          setConfirmStop(false);
          setPopoverOpen((v) => {
            const next = !v;
            if (next) updatePopoverCoords();
            return next;
          });
        }}
      >
        <span className="xj-live-dot" aria-hidden="true" />
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }}>
          {label}
        </span>
      </button>

      {popoverNode && typeof document !== 'undefined' ? createPortal(popoverNode, document.body) : null}
    </div>
  );
}
