import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  GripVertical,
  Sparkles,
  Stethoscope,
} from 'lucide-react';
import { buildTeacherDeepLink } from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson } from '../shared/runtime.ts';

export interface SyllabusModuleNode {
  id: string;
  moduleIndex: number;
  title: string;
  itemCount?: number;
  estMinutes?: number;
}

export interface BottleneckCluster {
  clusterId: string;
  moduleIndex: number;
  title: string;
  stuckStudentCount: number;
  avgRubricWeakDimension?: string;
  sampleMisconceptions?: string[];
  deepLinkToTeacher?: string;
}

export interface CourseHealthCheckItem {
  key: string;
  label: string;
  status: 'pass' | 'warn' | 'fail';
  detail: string;
  fixHref?: string;
}

export function buildL13TeacherHref(params: {
  dojoRef: string;
  moduleIndex?: number;
  intent: 'create_lab' | 'remediate_cluster' | 'refine_slide' | 'audit_health_fix';
  targetId: string;
  bottleneck?: string;
  prompt?: string;
}): string {
  return buildTeacherDeepLink({
    dojoRef: params.dojoRef,
    moduleIndex: params.moduleIndex,
    intent: params.intent,
    targetId: params.targetId,
    bottleneckId: params.bottleneck,
    prompt: params.prompt,
  });
}

export function SyllabusDragComposer({
  dojoRef,
  initialModules,
  orderEndpoint,
}: {
  dojoRef: string;
  initialModules: SyllabusModuleNode[];
  orderEndpoint?: string;
}) {
  const [modules, setModules] = useState<SyllabusModuleNode[]>(initialModules);
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);

  const persistOrder = async (next: SyllabusModuleNode[], previous: SyllabusModuleNode[]) => {
    setSaving(true);
    const endpoint = orderEndpoint || `/pwncollege_api/v1/teaching/courses/${encodeURIComponent(dojoRef)}/catalog/order`;
    try {
      const res = await apiJson<any>(endpoint, {
        method: 'POST',
        body: { moduleOrder: next.map((m) => m.id) },
      });
      if (!res.ok || res.data?.success === false) {
        setModules(previous);
        const reason = res.data?.message || res.data?.error || `排序同步失败 (${res.status})`;
        (window as any).XJ_SHELL?.toast?.(reason, { variant: 'error' });
        return;
      }
      if (res.data?.previewMode || res.data?.preview) {
        (window as any).XJ_SHELL?.toast?.('镜像预览：排序已仿真，未写入真实课程', { variant: 'preview' });
      } else {
        (window as any).XJ_SHELL?.toast?.('课程大纲排序已同步保存', { variant: 'success' });
      }
    } catch {
      setModules(previous);
      (window as any).XJ_SHELL?.toast?.('网络异常，已自动恢复原章节顺序', { variant: 'error' });
    } finally {
      setSaving(false);
    }
  };

  const handleDrop = (targetIndex: number) => {
    if (dragIndex === null || dragIndex === targetIndex) return;
    const previous = [...modules];
    const next = [...modules];
    const [moved] = next.splice(dragIndex, 1);
    next.splice(targetIndex, 0, moved);
    setModules(next);
    setDragIndex(null);
    void persistOrder(next, previous);
  };

  return (
    <div className="xj-card" data-testid="teacher-syllabus-composer" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <strong style={{ fontSize: 15 }}>所见即所得大纲拖拽编排</strong>
        <span style={{ fontSize: 12.5, color: 'var(--cgpt-text-tertiary)' }}>
          {saving ? '正在同步排序…' : '拖拽调整章节顺序'}
        </span>
      </div>
      {modules.map((mod, idx) => (
        <div
          key={mod.id}
          draggable
          onDragStart={() => setDragIndex(idx)}
          onDragOver={(e) => e.preventDefault()}
          onDrop={() => handleDrop(idx)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '10px 12px',
            borderRadius: 10,
            border: '1px solid var(--cgpt-border-subtle)',
            background: dragIndex === idx ? 'var(--cgpt-table-row-selected)' : 'var(--cgpt-bg-primary)',
            cursor: 'grab',
          }}
        >
          <GripVertical size={16} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 14, fontWeight: 600 }}>
              第 {idx + 1} 章 · {mod.title}
            </div>
            <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-tertiary)' }}>
              {mod.itemCount ?? 0} 项内容{mod.estMinutes ? ` · 约 ${mod.estMinutes} 分钟` : ''}
            </div>
          </div>
          <a
            className="xj-btn xj-btn-secondary xj-btn-sm"
            href={buildL13TeacherHref({
              dojoRef,
              moduleIndex: mod.moduleIndex,
              intent: 'refine_slide',
              targetId: mod.id,
              prompt: `优化第 ${idx + 1} 章「${mod.title}」的教学内容与实训题`,
            })}
          >
            <Sparkles size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />
            AI 共创
          </a>
        </div>
      ))}
    </div>
  );
}

export function CohortBottleneckCards({ dojoRef }: { dojoRef: string }) {
  const [clusters, setClusters] = useState<BottleneckCluster[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await apiJson<any>(`/pwncollege_api/v1/teaching/cohort-bottlenecks/${encodeURIComponent(dojoRef)}`, {
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (res.ok && res.data) {
          const list = res.data.data?.clusters || res.data.clusters || [];
          if (Array.isArray(list)) setClusters(list);
        } else {
          setError('学情漏斗数据暂不可用');
        }
      } catch {
        if (!controller.signal.aborted) setError('加载班级掌握度画像失败');
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [dojoRef]);

  return (
    <div data-testid="cohort-bottlenecks-widget" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <Activity size={16} style={{ color: 'var(--cgpt-accent-brand)' }} />
        <strong style={{ fontSize: 15 }}>Top-5 高失分 / 卡顿知识簇（脱敏学情漏斗）</strong>
      </div>
      {loading && <div style={{ fontSize: 13.5, color: 'var(--cgpt-text-tertiary)' }}>正在聚合班级掌握度画像…</div>}
      {!loading && error && (
        <div className="xj-card" style={{ fontSize: 13.5, color: 'var(--cgpt-status-danger)' }}>
          {error}
        </div>
      )}
      {!loading && !error && clusters.length === 0 && (
        <div className="xj-card" style={{ fontSize: 13.5, color: 'var(--cgpt-text-secondary)' }}>
          当前课程暂无明显卡点失分簇，班级整体推进平稳。
        </div>
      )}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12 }}>
        {clusters.map((cluster) => {
          const href =
            cluster.deepLinkToTeacher ||
            buildL13TeacherHref({
              dojoRef,
              moduleIndex: cluster.moduleIndex,
              intent: 'remediate_cluster',
              targetId: cluster.clusterId,
              bottleneck: cluster.clusterId,
              prompt: `针对失分簇「${cluster.title}」（${cluster.stuckStudentCount} 名学生卡顿）生成靶向补救课件与微测验`,
            });
          return (
            <div key={cluster.clusterId} className="xj-card" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                <strong style={{ fontSize: 14.5 }}>{cluster.title}</strong>
                <span className="xj-pill xj-pill-warning">
                  {cluster.stuckStudentCount} 人卡顿
                </span>
              </div>
              {cluster.avgRubricWeakDimension && (
                <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                  薄弱维度：{cluster.avgRubricWeakDimension}
                </div>
              )}
              {cluster.sampleMisconceptions && cluster.sampleMisconceptions.length > 0 && (
                <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-tertiary)' }}>
                  典型误区：{cluster.sampleMisconceptions.slice(0, 2).join('；')}
                </div>
              )}
              <div style={{ marginTop: 'auto', paddingTop: 6 }}>
                <a className="xj-btn xj-btn-secondary xj-btn-sm" href={href} data-testid={`l13-remediate-${cluster.clusterId}`}>
                  <Sparkles size={13} />
                  AI 共创补救包
                </a>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function escapeHtml(raw: string): string {
  return String(raw || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

export function openCourseHealthDrawer(dojoRef: string, dojoName = ''): void {
  const shell = (window as any).XJ_SHELL;
  const openFn = shell?.openSheet || shell?.openDock;
  if (!openFn) return;

  openFn({
    sheetId: 'course-health',
    sheetKey: dojoRef,
    mode: 'companion',
    title: '课程体检',
    subtitle: dojoName || dojoRef,
    render: async (mount: HTMLElement, signal: AbortSignal) => {
      mount.innerHTML = '<div style="padding:12px;color:var(--cgpt-text-secondary)">正在执行 6 项课程健康体检…</div>';
      try {
        const res = await apiJson<any>(`/pwncollege_api/v1/teaching/course-health/${encodeURIComponent(dojoRef)}`, { signal });
        if (signal.aborted) return;
        if (!res.ok) {
          mount.innerHTML = `<div class="xj-card" style="color:var(--cgpt-status-danger)">课程体检加载失败 (${res.status})</div>`;
          return;
        }
        const payload = res.data?.data || res.data || {};
        const checks: Array<Record<string, any>> = Array.isArray(payload.checks) ? payload.checks : [];
        const score = payload.overallScore ?? payload.score ?? 100;
        const rowsHtml = checks.length
          ? checks
              .map((c) => {
                const normStatus = String(c.status || 'pass').toLowerCase();
                const pillClass =
                  normStatus === 'pass'
                    ? 'xj-pill-success'
                    : normStatus === 'warn'
                      ? 'xj-pill-warning'
                      : 'xj-pill-danger';
                const title = escapeHtml(String(c.label || c.title || c.key || '体检项'));
                const detail = escapeHtml(String(c.detail || c.summary || c.message || ''));
                const fixHref =
                  normStatus !== 'pass'
                    ? escapeHtml(
                        c.fixHref ||
                          buildL13TeacherHref({
                            dojoRef,
                            intent: 'audit_health_fix',
                            targetId: String(c.key || 'health'),
                            prompt: `请修复课程「${dojoName || dojoRef}」的体检项「${c.label || c.key}」：${c.detail || ''}`,
                          }),
                      )
                    : '';
                return `<div class="xj-card" style="margin-bottom:10px;padding:12px">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px">
                    <strong>${title}</strong>
                    <span class="xj-pill ${pillClass}">${normStatus.toUpperCase()}</span>
                  </div>
                  <div style="font-size:13px;color:var(--cgpt-text-secondary)">${detail}</div>
                  ${fixHref ? `<div style="margin-top:8px"><a class="xj-btn xj-btn-secondary xj-btn-sm" href="${fixHref}">AI 共创修复</a></div>` : ''}
                </div>`;
              })
              .join('')
          : '<div class="xj-card">暂无体检项数据，请确认课程已包含章节与学习资源。</div>';
        mount.innerHTML = `<div style="margin-bottom:10px;font-size:13.5px;font-weight:600">综合健康分：${escapeHtml(String(score))} 分</div>${rowsHtml}`;
      } catch {
        if (!signal.aborted) {
          mount.innerHTML = '<div class="xj-card" style="color:var(--cgpt-status-danger)">课程体检请求中断，请重试。</div>';
        }
      }
    },
  });
}

export function CourseHealthButton({ dojoRef, dojoName }: { dojoRef: string; dojoName?: string }) {
  return (
    <button
      type="button"
      className="xj-btn xj-btn-ghost xj-btn-sm"
      data-testid="course-health-check-btn"
      onClick={() => openCourseHealthDrawer(dojoRef, dojoName)}
    >
      <Stethoscope size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
      课程体检
    </button>
  );
}

export function HealthBadgeSummary({ status }: { status: 'pass' | 'warn' }) {
  return status === 'pass' ? (
    <CheckCircle2 size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
  ) : (
    <AlertTriangle size={14} style={{ color: 'var(--cgpt-status-warn)' }} />
  );
}
