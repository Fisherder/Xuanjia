import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Circle,
  History,
  Loader2,
  Monitor,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  X,
} from 'lucide-react';
import { ESCAPE_LEVEL } from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson, confirmPopover, escStack } from '../shared/runtime.ts';

export interface SimulationDrillDownContext {
  nodeId: string;
  nodeLabel: string;
  nodeKind?: string;
  targetPath?: string;
  runtimeHint?: string;
  runId: string;
  turn: number;
}

export interface CyberCanvasStageProps {
  runId?: string | null;
  exerciseMode?: string;
  isHighStakesExam?: boolean;
  onDrillDownToDesktop?: (ctx: SimulationDrillDownContext) => void;
  onSimulationSolved?: (run: any) => void;
  onStateSnapshotChange?: (summary: { runId: string; turn: number; publicState: Record<string, any> }) => void;
}

interface ReplayTurnEntry {
  turn: number;
  sequence: number;
  actionId: string;
  hash: string;
  observation?: string;
  publicState?: Record<string, any>;
}

function jsonPointer(doc: any, path?: string, fallback: any = undefined): any {
  if (typeof path !== 'string' || !path.startsWith('/')) return fallback;
  let cur = doc;
  for (const raw of path.slice(1).split('/')) {
    const part = raw.replace(/~1/g, '/').replace(/~0/g, '~');
    if (Array.isArray(cur)) {
      const idx = Number(part);
      if (!Number.isInteger(idx) || idx < 0 || idx >= cur.length) return fallback;
      cur = cur[idx];
    } else if (cur && typeof cur === 'object' && Object.prototype.hasOwnProperty.call(cur, part)) {
      cur = cur[part];
    } else {
      return fallback;
    }
  }
  return cur;
}

function statusToneColor(status?: string): string {
  const s = String(status || '').toLowerCase();
  if (s === 'compromised' || s === 'infected' || s === 'critical' || s === 'failed' || s === 'attacked') {
    return 'var(--cgpt-status-danger)';
  }
  if (s === 'warning' || s === 'degraded' || s === 'suspicious' || s === 'vulnerable' || s === 'active') {
    return 'var(--cgpt-status-warn)';
  }
  if (s === 'mitigated' || s === 'secured' || s === 'healthy' || s === 'clean' || s === 'completed') {
    return 'var(--cgpt-accent-brand)';
  }
  return 'var(--cgpt-tool-pill-fg)';
}

function statusDisplayLabel(status?: string): string {
  const map: Record<string, string> = {
    ACTIVE: '运行中',
    OBJECTIVES_COMPLETE: '目标已达成，等待联合验证',
    COMPLETED: '已通关',
    FAILED: '本轮未通过',
    STOPPED: '已停止',
    INTERRUPTED: '已中断',
  };
  return map[String(status || '')] || String(status || '运行中');
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return (
    window.matchMedia('(prefers-reduced-motion: reduce)').matches ||
    document.documentElement.dataset.aiseceduMotion === 'reduced'
  );
}

export function CyberCanvasStage({
  runId,
  exerciseMode,
  isHighStakesExam = false,
  onDrillDownToDesktop,
  onSimulationSolved,
  onStateSnapshotChange,
}: CyberCanvasStageProps) {
  const [run, setRun] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeViewId, setActiveViewId] = useState<string>('');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [actionParams, setActionParams] = useState<Record<string, Record<string, any>>>({});
  const [submitting, setSubmitting] = useState(false);
  const [observation, setObservation] = useState<{ text: string; level: string } | null>(null);
  const [pulsingIds, setPulsingIds] = useState<Set<string>>(new Set());
  const [pulseDeltaText, setPulseDeltaText] = useState<Record<string, string>>({});
  const [replayEntries, setReplayEntries] = useState<ReplayTurnEntry[]>([]);
  const [replayTurn, setReplayTurn] = useState<number | null>(null);
  const [replayPublicState, setReplayPublicState] = useState<Record<string, any> | null>(null);
  const [rollingBack, setRollingBack] = useState(false);

  const pulseTimerRef = useRef<number | null>(null);
  const isHybrid =
    String(exerciseMode || run?.exerciseMode || run?.challenge?.exerciseMode || '').toUpperCase() === 'HYBRID';

  const loadReplay = useCallback(async (targetRunId: string) => {
    const res = await apiJson<any>(`/pwncollege_api/v1/simulations/${encodeURIComponent(targetRunId)}/replay`);
    if (!res.ok || !res.data?.replay) return;
    const rawEvents = Array.isArray(res.data.replay.events)
      ? res.data.replay.events
      : Array.isArray(res.data.replay)
        ? res.data.replay
        : [];
    const mapped: ReplayTurnEntry[] = rawEvents.map((ev: any, idx: number) => ({
      turn: Number(ev.turn ?? idx + 1),
      sequence: Number(ev.sequence ?? idx + 1),
      actionId: String(ev.actionId || ev.action_id || ev.type || 'step'),
      hash: String(ev.eventHash || ev.hash || ev.sha256 || '').slice(0, 12),
      observation: ev.observation?.message || ev.message || '',
      publicState: ev.publicState || ev.public_state,
    }));
    setReplayEntries(mapped);
  }, []);

  const loadRun = useCallback(async () => {
    setLoading(true);
    setError(null);
    const url = runId
      ? `/pwncollege_api/v1/simulations/${encodeURIComponent(runId)}`
      : '/pwncollege_api/v1/simulations/current';
    const res = await apiJson<any>(url);
    setLoading(false);
    if (!res.ok || !res.data?.run) {
      setError(res.data?.error || '当前暂无运行中的攻防仿真会话，请点击启动实训环境。');
      return;
    }
    const loaded = res.data.run;
    setRun(loaded);
    setReplayTurn(null);
    setReplayPublicState(null);
    const views = Array.isArray(loaded.scenario?.views) ? loaded.scenario.views : [];
    setActiveViewId((prev) => (views.some((v: any) => v.id === prev) ? prev : views[0]?.id || ''));
    onStateSnapshotChange?.({
      runId: String(loaded.id),
      turn: Number(loaded.turn || 0),
      publicState: loaded.publicState || {},
    });
    void loadReplay(String(loaded.id));
  }, [loadReplay, onStateSnapshotChange, runId]);

  useEffect(() => {
    void loadRun();
    return () => {
      if (pulseTimerRef.current !== null) window.clearTimeout(pulseTimerRef.current);
    };
  }, [loadRun]);

  useEffect(() => {
    if (!selectedNodeId) return;
    return escStack.push('cyber-canvas-node-popover', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
      setSelectedNodeId(null);
      return true;
    });
  }, [selectedNodeId]);

  const effectivePublicState = replayTurn !== null && replayPublicState ? replayPublicState : run?.publicState || {};
  const stateDoc = useMemo(() => ({ public: effectivePublicState }), [effectivePublicState]);
  const views: any[] = Array.isArray(run?.scenario?.views) ? run.scenario.views : [];
  const activeView = views.find((v) => v.id === activeViewId) || views[0] || null;

  const topologyData = useMemo(() => {
    const topoView = views.find((v) => v.type === 'topology') || activeView;
    if (!topoView) return { entities: {} as Record<string, any>, relations: [] as any[] };
    const rawEntities = jsonPointer(stateDoc, topoView.entitiesPath || topoView.path, {});
    const rawRelations = jsonPointer(stateDoc, topoView.relationsPath, []);
    const entities: Record<string, any> = Array.isArray(rawEntities)
      ? Object.fromEntries(rawEntities.map((item: any) => [String(item.id), item]))
      : rawEntities && typeof rawEntities === 'object'
        ? rawEntities
        : {};
    return {
      entities,
      relations: Array.isArray(rawRelations) ? rawRelations : [],
    };
  }, [activeView, stateDoc, views]);

  const triggerCausalPulse = useCallback(
    (changedPaths: string[], objectiveChanges: any[], entityMap: Record<string, any>) => {
      const nextPulse = new Set<string>();
      const nextDelta: Record<string, string> = {};
      for (const path of changedPaths) {
        for (const id of Object.keys(entityMap)) {
          if (path.includes(id)) {
            nextPulse.add(id);
            const parts = path.split('/').filter(Boolean);
            nextDelta[id] = parts[parts.length - 1] || 'updated';
          }
        }
      }
      if (nextPulse.size === 0 && (changedPaths.length > 0 || objectiveChanges.length > 0)) {
        for (const id of Object.keys(entityMap).slice(0, 3)) {
          nextPulse.add(id);
        }
      }
      if (nextPulse.size === 0) return;
      setPulsingIds(nextPulse);
      setPulseDeltaText(nextDelta);
      if (pulseTimerRef.current !== null) window.clearTimeout(pulseTimerRef.current);
      pulseTimerRef.current = window.setTimeout(() => {
        setPulsingIds(new Set());
        setPulseDeltaText({});
      }, prefersReducedMotion() ? 200 : 600);
    },
    [],
  );

  const executeAction = useCallback(
    async (action: any, implicitTargetId?: string) => {
      if (!run || submitting || !action?.available) return;
      setSubmitting(true);
      const customParams = { ...(actionParams[action.id] || {}) };
      if (implicitTargetId && Array.isArray(action.parameters)) {
        for (const param of action.parameters) {
          if ((param.type === 'entity' || param.id === 'target' || param.id === 'nodeId') && customParams[param.id] === undefined) {
            customParams[param.id] = implicitTargetId;
          }
        }
      }
      try {
        const res = await apiJson<any>(`/pwncollege_api/v1/simulations/${encodeURIComponent(run.id)}/actions`, {
          method: 'POST',
          body: {
            actionId: action.id,
            parameters: customParams,
            expectedTurn: run.turn,
          },
        });
        if (!res.ok || !res.data?.success) {
          setObservation({ text: res.data?.error || '操作提交失败，请检查前置条件。', level: 'error' });
          if (res.data?.code === 'STALE_TURN') void loadRun();
          return;
        }
        const updatedRun = res.data.run;
        setRun(updatedRun);
        setReplayTurn(null);
        setReplayPublicState(null);
        setObservation({
          text: res.data.observation?.message || (res.data.accepted ? '状态迁移已提交。' : '当前不满足操作条件。'),
          level: res.data.accepted ? res.data.observation?.level || 'success' : 'warning',
        });

        const changedPaths: string[] = Array.isArray(res.data.changedPaths)
          ? res.data.changedPaths
          : Array.isArray(res.data.transition?.changedPaths)
            ? res.data.transition.changedPaths
            : [];
        const objectiveChanges: any[] = Array.isArray(res.data.objectiveChanges) ? res.data.objectiveChanges : [];
        triggerCausalPulse(changedPaths, objectiveChanges, topologyData.entities);

        onStateSnapshotChange?.({
          runId: String(updatedRun.id),
          turn: Number(updatedRun.turn || 0),
          publicState: updatedRun.publicState || {},
        });
        void loadReplay(String(updatedRun.id));
        if (res.data.completed || updatedRun.status === 'COMPLETED') {
          onSimulationSolved?.(updatedRun);
        }
      } finally {
        setSubmitting(false);
      }
    },
    [actionParams, loadReplay, loadRun, onSimulationSolved, onStateSnapshotChange, run, submitting, topologyData.entities, triggerCausalPulse],
  );

  const handleScrubTurn = useCallback(
    async (targetTurn: number) => {
      if (!run) return;
      if (targetTurn >= Number(run.turn || 0)) {
        setReplayTurn(null);
        setReplayPublicState(null);
        return;
      }
      setReplayTurn(targetTurn);
      const cached = replayEntries.find((e) => e.turn === targetTurn);
      if (cached?.publicState) {
        setReplayPublicState(cached.publicState);
        return;
      }
      const res = await apiJson<any>(
        `/pwncollege_api/v1/simulations/${encodeURIComponent(run.id)}/snapshots/${targetTurn}`,
      );
      if (res.ok && (res.data?.snapshot?.publicState || res.data?.publicState)) {
        setReplayPublicState(res.data.snapshot?.publicState || res.data.publicState);
      }
    },
    [replayEntries, run],
  );

  const handleRollbackToTurn = useCallback(
    async (targetTurn: number, anchorEl: HTMLElement) => {
      if (!run || isHighStakesExam || rollingBack) return;
      const confirmed = await confirmPopover.open({
        anchor: anchorEl,
        title: '回溯仿真回合',
        message: `将仿真状态回滚至第 ${targetTurn} 回合（写入审计日志），后续决策分支可重新推演。`,
        confirmLabel: '确认回滚',
        cancelLabel: '取消',
        tone: 'primary',
      });
      if (!confirmed) return;
      setRollingBack(true);
      const res = await apiJson<any>(
        `/pwncollege_api/v1/simulations/${encodeURIComponent(run.id)}/rollback`,
        { method: 'POST', body: { targetTurn } },
      );
      setRollingBack(false);
      if (res.ok && res.data?.run) {
        setRun(res.data.run);
        setReplayTurn(null);
        setReplayPublicState(null);
        setObservation({ text: `已回溯至第 ${targetTurn} 回合。`, level: 'info' });
        void loadReplay(String(run.id));
      } else {
        setObservation({ text: res.data?.error || '当前场景未开启回合回滚。', level: 'warning' });
      }
    },
    [isHighStakesExam, loadReplay, rollingBack, run],
  );

  const selectedEntity = selectedNodeId ? topologyData.entities[selectedNodeId] : null;
  const nodeActions = useMemo(() => {
    const allActions: any[] = Array.isArray(run?.actions) ? run.actions : [];
    if (!selectedNodeId) return allActions;
    const filtered = allActions.filter((act) => {
      if (!Array.isArray(act.parameters) || act.parameters.length === 0) return true;
      return act.parameters.some((p: any) => {
        if (p.type !== 'entity' && p.id !== 'target' && p.id !== 'nodeId') return false;
        if (!Array.isArray(p.options) || p.options.length === 0) return true;
        return p.options.some((opt: any) => (typeof opt === 'object' ? opt.value : opt) === selectedNodeId);
      });
    });
    return filtered.length > 0 ? filtered : allActions;
  }, [run?.actions, selectedNodeId]);

  const reduced = prefersReducedMotion();

  if (loading) {
    return (
      <div
        data-testid="cyber-canvas-stage"
        style={{
          flex: 1,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 8,
          color: 'var(--cgpt-obsidian-text)',
          fontSize: 13.5,
        }}
      >
        <Loader2 size={16} className="xj-spin" />
        <span>正在加载交互攻防沙盘…</span>
      </div>
    );
  }

  if (error || !run) {
    return (
      <div
        data-testid="cyber-canvas-stage"
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 10,
          padding: 24,
          color: 'var(--cgpt-obsidian-text)',
          textAlign: 'center',
        }}
      >
        <AlertTriangle size={22} style={{ color: 'var(--cgpt-status-warn)' }} />
        <div style={{ fontSize: 13.5, opacity: 0.86 }}>{error || '暂未加载模拟场景'}</div>
        <button type="button" className="xj-btn xj-btn-secondary xj-btn-sm" onClick={() => void loadRun()}>
          <RefreshCw size={13} />
          重新载入沙盘
        </button>
      </div>
    );
  }

  const maxTurn = Number(run.turn || 0);
  const currentScrubTurn = replayTurn === null ? maxTurn : replayTurn;
  const activeReplayEntry = replayEntries.find((e) => e.turn === currentScrubTurn);
  const integrityValid = Boolean(run.integrity?.eventChain?.valid);
  const progressPct = Number(run.objectiveSummary?.progress || 0);
  const objectives: any[] = Array.isArray(run.objectives) ? run.objectives : [];

  return (
    <div
      data-testid="cyber-canvas-stage"
      style={{
        flex: 1,
        minHeight: 0,
        display: 'flex',
        flexDirection: 'column',
        background: 'var(--cgpt-obsidian-bg)',
        color: 'var(--cgpt-obsidian-text)',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          padding: '8px 12px',
          borderBottom: '1px solid var(--cgpt-obsidian-border)',
          background: 'var(--cgpt-obsidian-bar)',
          flexShrink: 0,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <Activity size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
          <strong style={{ fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {run.scenario?.title || run.challenge?.name || '攻防仿真沙盘'}
          </strong>
          <span
            style={{
              fontSize: 11.5,
              padding: '2px 8px',
              borderRadius: 'var(--cgpt-radius-pill)',
              background: 'rgba(255,255,255,0.08)',
              color: 'var(--cgpt-obsidian-text)',
            }}
          >
            {statusDisplayLabel(run.status)}
          </span>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              fontSize: 11.5,
              color: integrityValid ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-status-warn)',
            }}
          >
            <ShieldCheck size={12} />
            SHA-256 链 ({run.integrity?.eventChain?.events ?? replayEntries.length})
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 12, opacity: 0.8, fontVariantNumeric: 'tabular-nums' }}>
            回合 {currentScrubTurn} / {run.maxTurns ?? '—'} · 进度 {progressPct}%
          </span>
          {views.length > 1 && (
            <div style={{ display: 'inline-flex', gap: 4 }} role="tablist" aria-label="仿真视图">
              {views.map((view) => (
                <button
                  key={view.id}
                  type="button"
                  role="tab"
                  aria-selected={view.id === activeView?.id}
                  onClick={() => setActiveViewId(view.id)}
                  style={{
                    height: 24,
                    paddingInline: 8,
                    borderRadius: 6,
                    border: '1px solid var(--cgpt-obsidian-border)',
                    background: view.id === activeView?.id ? 'var(--cgpt-accent-brand)' : 'transparent',
                    color: view.id === activeView?.id ? 'var(--cgpt-text-on-invert)' : 'var(--cgpt-obsidian-text)',
                    fontSize: 11.5,
                    cursor: 'pointer',
                  }}
                >
                  {view.title || view.id}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {observation && (
        <div
          role="status"
          style={{
            padding: '6px 12px',
            fontSize: 12,
            borderBottom: '1px solid var(--cgpt-obsidian-border)',
            background:
              observation.level === 'error'
                ? 'var(--cgpt-status-danger-soft)'
                : observation.level === 'warning'
                  ? 'var(--cgpt-status-warn-soft)'
                  : 'var(--cgpt-status-success-soft)',
            color: 'var(--cgpt-obsidian-text)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
          }}
        >
          <span>{observation.text}</span>
          <button
            type="button"
            aria-label="关闭观察提示"
            onClick={() => setObservation(null)}
            style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer', display: 'inline-flex' }}
          >
            <X size={13} />
          </button>
        </div>
      )}

      <div style={{ flex: 1, minHeight: 0, display: 'flex', position: 'relative', overflow: 'hidden' }}>
        <div style={{ flex: 1, minWidth: 0, overflow: 'auto', position: 'relative', padding: 12 }}>
          {activeView?.type === 'topology' ? (
            <div style={{ position: 'relative', width: '100%', height: '100%', minHeight: 300 }}>
              <svg
                viewBox="0 0 800 440"
                role="img"
                aria-label={`${activeView.title || '攻防拓扑'}，点击节点可执行操作`}
                style={{
                  width: '100%',
                  height: '100%',
                  minHeight: 300,
                  borderRadius: 10,
                  border: '1px solid var(--cgpt-obsidian-border)',
                  background: 'var(--cgpt-obsidian-bg)',
                }}
              >
                <defs>
                  <pattern id="xj-sim-grid" width="40" height="40" patternUnits="userSpaceOnUse">
                    <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(255,255,255,0.05)" strokeWidth="1" />
                  </pattern>
                </defs>
                <rect width="800" height="440" fill="url(#xj-sim-grid)" />

                {topologyData.relations.map((rel: any, idx: number) => {
                  const src = topologyData.entities[rel.source];
                  const dst = topologyData.entities[rel.target];
                  if (!src || !dst) return null;
                  const x1 = 60 + (Math.max(4, Math.min(96, Number(src.position?.x ?? 50))) / 100) * 680;
                  const y1 = 44 + (Math.max(6, Math.min(92, Number(src.position?.y ?? 50))) / 100) * 340;
                  const x2 = 60 + (Math.max(4, Math.min(96, Number(dst.position?.x ?? 50))) / 100) * 680;
                  const y2 = 44 + (Math.max(6, Math.min(92, Number(dst.position?.y ?? 50))) / 100) * 340;
                  const edgePulsing = pulsingIds.has(String(rel.source)) || pulsingIds.has(String(rel.target));
                  return (
                    <line
                      key={`${rel.source}-${rel.target}-${idx}`}
                      x1={x1}
                      y1={y1}
                      x2={x2}
                      y2={y2}
                      stroke={edgePulsing ? 'var(--cgpt-accent-brand)' : statusToneColor(rel.status)}
                      strokeOpacity={edgePulsing ? 0.95 : 0.48}
                      strokeWidth={edgePulsing ? 2.5 : 1.75}
                      strokeDasharray={edgePulsing && reduced ? '6 4' : undefined}
                    />
                  );
                })}

                {Object.entries(topologyData.entities).map(([id, entity]) => {
                  const x = 60 + (Math.max(4, Math.min(96, Number(entity.position?.x ?? 50))) / 100) * 680;
                  const y = 44 + (Math.max(6, Math.min(92, Number(entity.position?.y ?? 50))) / 100) * 340;
                  const color = statusToneColor(entity.status);
                  const isSelected = selectedNodeId === id;
                  const isPulsing = pulsingIds.has(id);
                  const delta = pulseDeltaText[id];
                  return (
                    <g
                      key={id}
                      transform={`translate(${x}, ${y})`}
                      role="button"
                      tabIndex={0}
                      data-testid={`sim-node-${id}`}
                      aria-label={`${entity.label || id} (${entity.status || 'normal'})`}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setSelectedNodeId((prev) => (prev === id ? null : id))}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setSelectedNodeId((prev) => (prev === id ? null : id));
                        }
                      }}
                    >
                      {isPulsing && (
                        <circle
                          r={32}
                          fill="none"
                          stroke="var(--cgpt-accent-brand)"
                          strokeWidth={2}
                          strokeDasharray={reduced ? '4 4' : undefined}
                          opacity={0.85}
                        />
                      )}
                      <circle
                        r={22}
                        fill="var(--cgpt-obsidian-bar)"
                        stroke={isSelected ? 'var(--cgpt-accent-brand)' : color}
                        strokeWidth={isSelected ? 2.6 : 1.8}
                      />
                      <circle r={5} cx={0} cy={0} fill={color} />
                      <text
                        x={0}
                        y={36}
                        textAnchor="middle"
                        fill="var(--cgpt-obsidian-text)"
                        fontSize={12}
                        fontWeight={600}
                      >
                        {entity.label || id}
                      </text>
                      <text
                        x={0}
                        y={50}
                        textAnchor="middle"
                        fill="rgba(236,236,236,0.68)"
                        fontSize={10.5}
                      >
                        {entity.kind || 'node'} · {entity.status || 'normal'}
                      </text>
                      {delta && (
                        <text
                          x={0}
                          y={-28}
                          textAnchor="middle"
                          fill="var(--cgpt-accent-brand)"
                          fontSize={10.5}
                          fontWeight={600}
                        >
                          Δ {delta}
                        </text>
                      )}
                    </g>
                  );
                })}
              </svg>

              {selectedEntity && selectedNodeId && (
                <div
                  data-testid="sim-node-popover"
                  role="dialog"
                  aria-label={`节点操作：${selectedEntity.label || selectedNodeId}`}
                  style={{
                    position: 'absolute',
                    right: 12,
                    top: 12,
                    width: 300,
                    maxHeight: 'calc(100% - 24px)',
                    overflowY: 'auto',
                    padding: 12,
                    borderRadius: 'var(--cgpt-radius-menu)',
                    background: 'var(--cgpt-obsidian-bar)',
                    border: '1px solid var(--cgpt-obsidian-border)',
                    boxShadow: 'var(--cgpt-shadow-popover)',
                    zIndex: 'var(--cgpt-z-popover, 70)' as any,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 10,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <div style={{ minWidth: 0 }}>
                      <strong style={{ fontSize: 13.5, display: 'block' }}>
                        {selectedEntity.label || selectedNodeId}
                      </strong>
                      <span style={{ fontSize: 11.5, opacity: 0.72 }}>
                        {selectedEntity.kind || 'entity'} · {selectedEntity.status || 'normal'}
                      </span>
                    </div>
                    <button
                      type="button"
                      aria-label="关闭节点操作气泡"
                      onClick={() => setSelectedNodeId(null)}
                      style={{ background: 'transparent', border: 0, color: 'inherit', cursor: 'pointer' }}
                    >
                      <X size={14} />
                    </button>
                  </div>

                  {(isHybrid || selectedEntity.drillDown || selectedEntity.vmTarget || onDrillDownToDesktop) && (
                    <button
                      type="button"
                      className="xj-btn xj-btn-primary xj-btn-sm"
                      data-testid="sim-drilldown-desktop"
                      style={{ justifyContent: 'center' }}
                      onClick={() =>
                        onDrillDownToDesktop?.({
                          nodeId: selectedNodeId,
                          nodeLabel: String(selectedEntity.label || selectedNodeId),
                          nodeKind: selectedEntity.kind,
                          targetPath: selectedEntity.targetPath || selectedEntity.drillDown?.path,
                          runtimeHint: selectedEntity.runtimeHint || selectedEntity.drillDown?.runtime,
                          runId: String(run.id),
                          turn: Number(run.turn || 0),
                        })
                      }
                    >
                      <Monitor size={13} strokeWidth={1.75} />
                      <span>下钻进入真实桌面</span>
                      <ArrowUpRight size={13} strokeWidth={1.75} />
                    </button>
                  )}

                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {nodeActions.map((act: any) => (
                      <div
                        key={act.id}
                        style={{
                          padding: 8,
                          borderRadius: 8,
                          border: '1px solid var(--cgpt-obsidian-border)',
                          background: 'rgba(255,255,255,0.03)',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                          <strong style={{ fontSize: 12.5 }}>{act.label}</strong>
                          <button
                            type="button"
                            className="xj-btn xj-btn-secondary xj-btn-sm"
                            disabled={submitting || !act.available || replayTurn !== null}
                            style={{ height: 24, fontSize: 11.5 }}
                            onClick={() => void executeAction(act, selectedNodeId)}
                          >
                            <Play size={11} />
                            执行
                          </button>
                        </div>
                        {act.description && (
                          <div style={{ fontSize: 11.5, opacity: 0.75 }}>{act.description}</div>
                        )}
                        {!act.available && act.unavailableReason && (
                          <div style={{ fontSize: 11.5, color: 'var(--cgpt-status-warn)' }}>
                            前置条件未满足：{act.unavailableReason}
                          </div>
                        )}
                        {Array.isArray(act.parameters) &&
                          act.parameters
                            .filter((p: any) => p.type !== 'entity' && p.id !== 'target' && p.id !== 'nodeId')
                            .map((param: any) => (
                              <label key={param.id} style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 11.5 }}>
                                <span style={{ opacity: 0.8 }}>{param.label || param.id}</span>
                                {param.type === 'choice' || param.type === 'boolean' ? (
                                  <div
                                    role="radiogroup"
                                    aria-label={param.label || param.id}
                                    style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}
                                  >
                                    {(param.type === 'boolean'
                                      ? [
                                          { value: true, label: '是' },
                                          { value: false, label: '否' },
                                        ]
                                      : param.options || []
                                    ).map((opt: any) => {
                                      const item = typeof opt === 'object' ? opt : { value: opt, label: String(opt) };
                                      const active = actionParams[act.id]?.[param.id] === item.value;
                                      return (
                                        <button
                                          key={String(item.value)}
                                          type="button"
                                          role="radio"
                                          aria-checked={active}
                                          onClick={() => {
                                            setActionParams((prev) => ({
                                              ...prev,
                                              [act.id]: { ...(prev[act.id] || {}), [param.id]: item.value },
                                            }));
                                          }}
                                          style={{
                                            height: 26,
                                            paddingInline: 8,
                                            borderRadius: 6,
                                            border: active
                                              ? '1px solid var(--cgpt-accent-brand)'
                                              : '1px solid var(--cgpt-obsidian-border)',
                                            background: active
                                              ? 'color-mix(in srgb, var(--cgpt-accent-brand) 18%, var(--cgpt-obsidian-bg))'
                                              : 'var(--cgpt-obsidian-bg)',
                                            color: 'var(--cgpt-obsidian-text)',
                                            fontSize: 11.5,
                                            cursor: 'pointer',
                                          }}
                                        >
                                          {item.label}
                                        </button>
                                      );
                                    })}
                                  </div>
                                ) : (
                                  <input
                                    type={param.type === 'number' ? 'number' : 'text'}
                                    value={actionParams[act.id]?.[param.id] ?? param.default ?? ''}
                                    placeholder={param.placeholder || ''}
                                    onChange={(e) => {
                                      const val = param.type === 'number' ? Number(e.target.value) : e.target.value;
                                      setActionParams((prev) => ({
                                        ...prev,
                                        [act.id]: { ...(prev[act.id] || {}), [param.id]: val },
                                      }));
                                    }}
                                    style={{
                                      height: 26,
                                      borderRadius: 6,
                                      border: '1px solid var(--cgpt-obsidian-border)',
                                      background: 'var(--cgpt-obsidian-bg)',
                                      color: 'var(--cgpt-obsidian-text)',
                                      fontSize: 11.5,
                                      paddingInline: 6,
                                    }}
                                  />
                                )}
                              </label>
                            ))}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : activeView?.type === 'metrics' ? (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(160px, 1fr))', gap: 10 }}>
              {(activeView.metrics || []).map((metric: any) => {
                const rawVal = jsonPointer(stateDoc, metric.path);
                const labelVal =
                  metric.format === 'boolean'
                    ? rawVal
                      ? '已通过'
                      : '未通过'
                    : rawVal === undefined || rawVal === null
                      ? '—'
                      : `${rawVal}${metric.unit || ''}`;
                return (
                  <div
                    key={metric.path}
                    style={{
                      padding: 12,
                      borderRadius: 10,
                      border: '1px solid var(--cgpt-obsidian-border)',
                      background: 'var(--cgpt-obsidian-bar)',
                    }}
                  >
                    <div style={{ fontSize: 11.5, opacity: 0.72 }}>{metric.label || metric.path}</div>
                    <strong style={{ fontSize: 18, display: 'block', marginTop: 4 }}>{labelVal}</strong>
                  </div>
                );
              })}
            </div>
          ) : (
            <pre
              style={{
                margin: 0,
                padding: 12,
                borderRadius: 10,
                border: '1px solid var(--cgpt-obsidian-border)',
                background: 'var(--cgpt-obsidian-bar)',
                fontSize: 12,
                fontFamily: 'var(--cgpt-font-mono)',
                overflow: 'auto',
              }}
            >
              {JSON.stringify(
                activeView?.path ? jsonPointer(stateDoc, activeView.path, effectivePublicState) : effectivePublicState,
                null,
                2,
              )}
            </pre>
          )}
        </div>

        <aside
          aria-label="仿真目标与动作列表"
          style={{
            width: 240,
            flexShrink: 0,
            borderLeft: '1px solid var(--cgpt-obsidian-border)',
            background: 'var(--cgpt-obsidian-bar)',
            overflowY: 'auto',
            padding: 10,
            display: 'flex',
            flexDirection: 'column',
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontSize: 11.5, fontWeight: 600, opacity: 0.76, marginBottom: 6 }}>
              场景目标 ({objectives.filter((o) => o.status === 'COMPLETED').length}/{objectives.length})
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {objectives.map((obj) => (
                <div
                  key={obj.id || obj.label}
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 6,
                    fontSize: 12,
                    padding: '6px 8px',
                    borderRadius: 8,
                    background: 'rgba(255,255,255,0.03)',
                  }}
                >
                  {obj.status === 'COMPLETED' ? (
                    <CheckCircle2 size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0, marginTop: 1 }} />
                  ) : (
                    <Circle size={14} style={{ opacity: 0.45, flexShrink: 0, marginTop: 1 }} />
                  )}
                  <span style={{ flex: 1 }}>{obj.label}</span>
                </div>
              ))}
            </div>
          </div>

          <div>
            <div style={{ fontSize: 11.5, fontWeight: 600, opacity: 0.76, marginBottom: 6 }}>快速行动</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {(Array.isArray(run.actions) ? run.actions : []).slice(0, 8).map((act: any) => (
                <button
                  key={act.id}
                  type="button"
                  disabled={submitting || !act.available || replayTurn !== null}
                  onClick={() => void executeAction(act)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 6,
                    padding: '6px 8px',
                    borderRadius: 8,
                    border: '1px solid var(--cgpt-obsidian-border)',
                    background: 'transparent',
                    color: 'var(--cgpt-obsidian-text)',
                    opacity: act.available ? 1 : 0.45,
                    fontSize: 12,
                    cursor: act.available ? 'pointer' : 'not-allowed',
                    textAlign: 'left',
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{act.label}</span>
                  <Play size={11} style={{ flexShrink: 0 }} />
                </button>
              ))}
            </div>
          </div>
        </aside>
      </div>

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          padding: '8px 12px',
          borderTop: '1px solid var(--cgpt-obsidian-border)',
          background: 'var(--cgpt-obsidian-bar)',
          flexShrink: 0,
        }}
      >
        <History size={14} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
        <span style={{ fontSize: 12, whiteSpace: 'nowrap' }}>哈希链回放</span>
        <input
          type="range"
          min={0}
          max={Math.max(0, maxTurn)}
          value={currentScrubTurn}
          data-testid="sim-replay-slider"
          aria-label="仿真回合时光回放滑块"
          onChange={(e) => void handleScrubTurn(Number(e.target.value))}
          style={{ flex: 1, accentColor: 'var(--cgpt-accent-brand)' }}
        />
        <span
          style={{
            fontSize: 11.5,
            fontFamily: 'var(--cgpt-font-mono)',
            opacity: 0.8,
            whiteSpace: 'nowrap',
          }}
        >
          T{currentScrubTurn}
          {activeReplayEntry?.hash ? ` · #${activeReplayEntry.hash}` : ''}
        </span>
        {replayTurn !== null && (
          <>
            <button
              type="button"
              className="xj-btn xj-btn-ghost xj-btn-sm"
              style={{ height: 24, fontSize: 11.5, color: 'var(--cgpt-obsidian-text)' }}
              onClick={() => {
                setReplayTurn(null);
                setReplayPublicState(null);
              }}
            >
              回到最新
            </button>
            {!isHighStakesExam && (
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                disabled={rollingBack}
                style={{ height: 24, fontSize: 11.5 }}
                onClick={(e) => void handleRollbackToTurn(replayTurn, e.currentTarget)}
              >
                <RotateCcw size={11} />
                回滚至此回合
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
