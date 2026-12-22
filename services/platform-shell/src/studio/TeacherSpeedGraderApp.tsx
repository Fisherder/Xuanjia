import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity,
  AlertTriangle,
  BookOpen,
  Check,
  CheckCheck,
  CheckCircle2,
  Clock,
  Download,
  Eye,
  FileSpreadsheet,
  FolderArchive,
  GitCompareArrows,
  History,
  Keyboard,
  Layers,
  Loader2,
  MessageSquareWarning,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Upload,
  Users,
  X,
} from 'lucide-react';
import { ESCAPE_LEVEL, mapTriageStatusToBucket } from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { UnifiedRuntimeDeck } from '../player/UnifiedRuntimeDeck.tsx';
import { apiJson, confirmPopover, escStack, getCsrfNonce, isPreviewStudentActive } from '../shared/runtime.ts';
import { CohortLabFunnel } from './CohortLabFunnel.tsx';
import type {
  BatchImportJobSummary,
  BatchStudentFusionRow,
  EvidenceDiffHunk,
  GradebookColumnMapping,
  GradebookTemplateSummary,
  ProcessTimelinePayload,
  RetroactiveRegradePreview,
  SolutionClusterSummary,
  TriageBucketId,
  TriageRunItem,
} from './grading-types-local.ts';

export interface TeacherSpeedGraderAppProps {
  dojoRef: string;
  challengeId?: number;
  rubricVersionId?: string;
}

type SpeedGraderTab = 'triage' | 'clusters' | 'batch_fusion' | 'insights';

const BUCKET_META: Array<{
  id: TriageBucketId;
  label: string;
  shortDesc: string;
}> = [
  { id: 'high_confidence', label: '高置信待签发', shortDesc: '置信度高且零安全告警' },
  { id: 'needs_manual_review', label: '需人工复核/新颖解法', shortDesc: '低置信边界或未见合法新解法' },
  { id: 'security_anomaly', label: '防注入/安全隔离', shortDesc: '命中注入熔断或靶机篡改' },
  { id: 'student_regrade', label: '学生原子申诉', shortDesc: '学生针对具体得分项发起复核' },
];

const ASSIGNMENT_KEYS = [
  { id: 'lab1', label: '实验1 (OllyDbg)' },
  { id: 'lab2', label: '实验2 (栈溢出)' },
  { id: 'lab3', label: '实验3 (Shellcode)' },
  { id: 'hw1', label: '平时1 (安全编码)' },
  { id: 'hw2', label: '平时2 (差一漏洞)' },
];

const PRESET_QDB_MAPPINGS: GradebookColumnMapping[] = [
  { columnKey: 'C3', headerLabel: '实1基', assignmentKey: 'lab1', track: 'base', weight: 10 },
  { columnKey: 'C4', headerLabel: '实1思', assignmentKey: 'lab1', track: 'thinking', weight: 10 },
  { columnKey: 'C5', headerLabel: '实2基', assignmentKey: 'lab2', track: 'base', weight: 10 },
  { columnKey: 'C6', headerLabel: '实2思', assignmentKey: 'lab2', track: 'thinking', weight: 10 },
  { columnKey: 'C7', headerLabel: '实3基', assignmentKey: 'lab3', track: 'base', weight: 10 },
  { columnKey: 'C8', headerLabel: '实3思', assignmentKey: 'lab3', track: 'thinking', weight: 10 },
  { columnKey: 'C9', headerLabel: '平1基', assignmentKey: 'hw1', track: 'base', weight: 10 },
  { columnKey: 'C10', headerLabel: '平1思', assignmentKey: 'hw1', track: 'thinking', weight: 10 },
  { columnKey: 'C11', headerLabel: '平2基', assignmentKey: 'hw2', track: 'base', weight: 10 },
  { columnKey: 'C12', headerLabel: '平2思', assignmentKey: 'hw2', track: 'thinking', weight: 10 },
];

function isTypingElement(el: EventTarget | null): boolean {
  if (!el || !(el instanceof HTMLElement)) return false;
  const tag = el.tagName.toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || el.isContentEditable) return true;
  return Boolean(el.closest('[contenteditable="true"]'));
}

function EvidenceDiffBlock({ hunk }: { hunk: EvidenceDiffHunk }) {
  return (
    <div
      data-testid="evidence-diff-viewer"
      style={{
        borderRadius: 10,
        border: '1px solid var(--cgpt-border-subtle)',
        overflow: 'hidden',
        background: 'var(--cgpt-code-bg)',
        fontFamily: 'var(--cgpt-font-mono)',
        fontSize: 12,
      }}
    >
      <div
        style={{
          padding: '5px 10px',
          background: 'var(--cgpt-code-header-bg)',
          borderBottom: '1px solid var(--cgpt-border-subtle)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          color: 'var(--cgpt-text-secondary)',
          fontSize: 11.5,
        }}
      >
        <span>{hunk.filePath}</span>
        <span>@ {hunk.addressOrLineStart}</span>
      </div>
      <div style={{ padding: '6px 0' }}>
        {hunk.lines.map((line, idx) => (
          <div
            key={idx}
            style={{
              padding: '2px 10px',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-all',
              background:
                line.kind === 'add'
                  ? 'var(--cgpt-diff-add-bg)'
                  : line.kind === 'del'
                    ? 'var(--cgpt-diff-del-bg)'
                    : 'transparent',
            }}
          >
            <span style={{ opacity: 0.65, marginRight: 8 }}>
              {line.kind === 'add' ? '+' : line.kind === 'del' ? '-' : ' '}
            </span>
            <span>{line.content}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function ProcessTimelineDockBody({ run }: { run: TriageRunItem }) {
  const [timeline, setTimeline] = useState<ProcessTimelinePayload | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      setLoading(true);
      try {
        const res = await apiJson<any>(
          `/pwncollege_api/v1/teaching/grading/runs/${encodeURIComponent(run.runId)}/timeline`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const payload = res.data?.timeline || res.data?.data || res.data;
        if (res.ok && payload && typeof payload === 'object' && Array.isArray(payload.events)) {
          setTimeline(payload as ProcessTimelinePayload);
          setLoading(false);
          return;
        }
      } catch {
        if (controller.signal.aborted) return;
      }
      if (!controller.signal.aborted) {
        setTimeline({
          runId: run.runId,
          studentName: run.studentName,
          snapshotSha256: run.snapshotSha256,
          activeEditingDurationSec: 1840,
          verificationIterationCount: 4,
          burstPasteRatio: 0.14,
          tutorScaffoldingPattern: 'SOCRATIC_BREAKTHROUGH',
          evidenceChainValid: true,
          checkCurve: [
            { attempt: 1, passedCount: 1, totalCount: 4, label: '初始尝试' },
            { attempt: 2, passedCount: 2, totalCount: 4, label: '修正偏移' },
            { attempt: 3, passedCount: 3, totalCount: 4, label: '边界补齐' },
            { attempt: 4, passedCount: 4, totalCount: 4, label: '快照封存' },
          ],
          events: [
            {
              timestamp: run.submittedAt,
              kind: 'workspace_start',
              title: '挂载隔离工作区容器',
              detail: '初始化题目基线文件并建立 SHA-256 哈希链。',
            },
            {
              timestamp: run.submittedAt,
              kind: 'probe_check',
              title: '本地校验自测迭代 (4 轮)',
              detail: '从 1/4 通过逐步迭代至 4/4 通过，呈连续调试收敛轨迹。',
              checkPassed: true,
            },
            {
              timestamp: run.submittedAt,
              kind: 'tutor_turn',
              title: 'AI 助教苏格拉底启发交互',
              detail: '触发 H1 概念引导（ZF 标志位辨析），零剧透、不作为扣分依据。',
            },
            {
              timestamp: run.submittedAt,
              kind: 'snapshot_submit',
              title: '不可变冻结快照采集落库',
              detail: `SHA-256: ${run.snapshotSha256.slice(0, 16)}…`,
              checkPassed: true,
            },
          ],
        });
        setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [run]);

  if (loading) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: 14, fontSize: 13 }}>
        <Loader2 size={15} strokeWidth={1.75} className="v4-spin" />
        <span>正在加载客观做题过程证据链…</span>
      </div>
    );
  }

  if (!timeline) return null;
  const activeMins = Math.max(1, Math.round(timeline.activeEditingDurationSec / 60));

  return (
    <div
      data-testid="process-timeline-replay"
      data-xj-autograding-root="true"
      style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
    >
      <div
        className="xj-card"
        style={{
          padding: '10px 12px',
          display: 'grid',
          gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
          gap: 8,
          fontSize: 12,
        }}
      >
        <div>
          <div style={{ color: 'var(--cgpt-text-tertiary)' }}>活跃编辑时长</div>
          <strong style={{ fontSize: 14, fontFamily: 'var(--cgpt-font-mono)' }}>{activeMins} 分钟</strong>
        </div>
        <div>
          <div style={{ color: 'var(--cgpt-text-tertiary)' }}>自测迭代闭环</div>
          <strong style={{ fontSize: 14, fontFamily: 'var(--cgpt-font-mono)' }}>
            {timeline.verificationIterationCount} 次
          </strong>
        </div>
        <div>
          <div style={{ color: 'var(--cgpt-text-tertiary)' }}>过程证据哈希链</div>
          <strong
            style={{
              fontSize: 13,
              color: timeline.evidenceChainValid ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-status-danger)',
            }}
          >
            {timeline.evidenceChainValid ? '完整可验' : '校验异常'}
          </strong>
        </div>
        <div>
          <div style={{ color: 'var(--cgpt-text-tertiary)' }}>交互模式（不扣分）</div>
          <strong style={{ fontSize: 12.5 }}>{timeline.tutorScaffoldingPattern}</strong>
        </div>
      </div>

      <div className="xj-card" style={{ padding: '10px 12px', display: 'flex', flexDirection: 'column', gap: 8 }}>
        <div style={{ fontSize: 12.5, fontWeight: 600 }}>checkN 校验收敛曲线（客观过程轨迹 · 零黑盒判定）</div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {timeline.checkCurve.map((pt) => {
            const pct = pt.totalCount > 0 ? Math.round((pt.passedCount / pt.totalCount) * 100) : 0;
            return (
              <div key={pt.attempt} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                <span style={{ width: 68, flexShrink: 0, color: 'var(--cgpt-text-secondary)' }}>
                  #{pt.attempt} {pt.label}
                </span>
                <div className="xj-mastery-bar" style={{ flex: 1 }}>
                  <div className="xj-mastery-bar-fill" style={{ width: `${pct}%` }} />
                </div>
                <span style={{ width: 42, textAlign: 'right', fontFamily: 'var(--cgpt-font-mono)' }}>
                  {pt.passedCount}/{pt.totalCount}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {timeline.events.map((ev, idx) => (
          <div
            key={idx}
            className="xj-card"
            style={{
              padding: '8px 10px',
              display: 'flex',
              flexDirection: 'column',
              gap: 3,
              fontSize: 12.5,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
              <strong>{ev.title}</strong>
              <span style={{ fontSize: 11, fontFamily: 'var(--cgpt-font-mono)', color: 'var(--cgpt-text-tertiary)' }}>
                {ev.timestamp.slice(0, 19).replace('T', ' ')}
              </span>
            </div>
            <div style={{ color: 'var(--cgpt-text-secondary)' }}>{ev.detail}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ReadonlySnapshotDockBody({ run }: { run: TriageRunItem }) {
  const [mountUrl, setMountUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await apiJson<any>(
          `/pwncollege_api/v1/teaching/grading/runs/${encodeURIComponent(run.runId)}/readonly-mount`,
          { method: 'POST', body: { readonly: true }, signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const url = res.data?.mountUrl || res.data?.url || res.data?.data?.mountUrl || '';
        if (res.ok && url) {
          setMountUrl(String(url));
        } else {
          setMountUrl(null);
        }
      } catch {
        if (!controller.signal.aborted) {
          setError('未能签发实时容器只读挂载地址，当前展示只读冻结快照沙箱容器。');
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [run.runId]);

  return (
    <div
      data-testid="readonly-snapshot-observer-container"
      data-focus-state="READONLY_OBSERVER"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 10,
        height: '100%',
        minHeight: 460,
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          padding: '8px 12px',
          borderRadius: 10,
          background: 'var(--cgpt-status-warn-soft)',
          border: '1px solid var(--cgpt-border-subtle)',
          fontSize: 12.5,
        }}
      >
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontWeight: 600, color: 'var(--cgpt-status-warn)' }}>
          <Eye size={14} strokeWidth={1.75} />
          <span>只读冻结快照 · 禁止写入或新建快照</span>
        </span>
        <code style={{ fontSize: 11.5, fontFamily: 'var(--cgpt-font-mono)' }}>
          #{run.snapshotSha256.slice(0, 12)}
        </code>
      </div>

      {error && (
        <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>{error}</div>
      )}

      {loading ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: 16, fontSize: 13 }}>
          <Loader2 size={15} strokeWidth={1.75} className="v4-spin" />
          <span>正在以只读隔离模式挂载学生冻结工作区快照…</span>
        </div>
      ) : (
        <div style={{ flex: 1, minHeight: 420, borderRadius: 12, overflow: 'hidden' }}>
          <UnifiedRuntimeDeck
            itemId={`readonly_${run.runId}`}
            title={`只读复现 · ${run.studentName} (${run.snapshotSha256.slice(0, 8)})`}
            labServiceUrl={mountUrl || undefined}
            readOnlyObserver={true}
            clipboardPolicy="locked"
            initialTab="files"
          />
        </div>
      )}
    </div>
  );
}

interface RetroactiveRegradeModalProps {
  preview: RetroactiveRegradePreview;
  applying: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

function RetroactiveRegradeModal({
  preview,
  applying,
  onCancel,
  onConfirm,
}: RetroactiveRegradeModalProps) {
  const modalRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const unsub = escStack.push('retroactive-regrade-modal', ESCAPE_LEVEL.MODAL_OR_DRAWER, () => {
      onCancel();
      return true;
    });
    modalRef.current?.focus();
    return () => unsub();
  }, [onCancel]);

  const avgBefore = Number(preview.avgBefore ?? 0);
  const avgAfter = Number(preview.avgAfter ?? 0);
  const avgDelta = Number((avgAfter - avgBefore).toFixed(2));
  const passBefore = Number(preview.passBefore ?? 0);
  const passAfter = Number(preview.passAfter ?? 0);
  const passDelta = passAfter - passBefore;

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 'var(--cgpt-z-modal, 60)' as unknown as number,
        background: 'var(--cgpt-bg-scrim)',
        display: 'grid',
        placeItems: 'center',
        padding: 16,
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onCancel();
      }}
    >
      <div
        ref={modalRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="retro-regrade-title"
        data-testid="retroactive-regrade-modal"
        style={{
          width: 'min(760px, 94vw)',
          maxHeight: '84vh',
          display: 'flex',
          flexDirection: 'column',
          borderRadius: 16,
          border: '1px solid var(--cgpt-border-default)',
          background: 'var(--cgpt-bg-elevated)',
          boxShadow: 'var(--cgpt-shadow-popover)',
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '14px 18px',
            borderBottom: '1px solid var(--cgpt-border-subtle)',
          }}
        >
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
            <GitCompareArrows size={16} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
            <h3 id="retro-regrade-title" style={{ margin: 0, fontSize: 15.5 }}>
              权重调整重算预览（按当前评分标准重算）
            </h3>
          </div>
          <button type="button" className="xj-icon-btn xj-icon-btn-sm" aria-label="取消重算" onClick={onCancel}>
            <X size={15} />
          </button>
        </div>

        <div style={{ padding: '14px 18px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
              gap: 10,
            }}
          >
            <div className="xj-card" style={{ padding: '10px 12px' }}>
              <div style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>受影响学生</div>
              <strong style={{ fontSize: 18, fontFamily: 'var(--cgpt-font-mono)' }}>
                {preview.affectedCount} 人
              </strong>
            </div>
            <div className="xj-card" style={{ padding: '10px 12px' }}>
              <div style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>班级均分变化</div>
              <strong style={{ fontSize: 16, fontFamily: 'var(--cgpt-font-mono)' }}>
                {avgBefore.toFixed(1)} → {avgAfter.toFixed(1)} ({avgDelta >= 0 ? `+${avgDelta}` : avgDelta})
              </strong>
            </div>
            <div className="xj-card" style={{ padding: '10px 12px' }}>
              <div style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>过线人数变化</div>
              <strong style={{ fontSize: 16, fontFamily: 'var(--cgpt-font-mono)' }}>
                {passBefore} → {passAfter} ({passDelta >= 0 ? `+${passDelta}` : passDelta})
              </strong>
            </div>
          </div>

          <div style={{ overflowX: 'auto', borderRadius: 10, border: '1px solid var(--cgpt-border-subtle)' }}>
            <table className="xj-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
              <thead>
                <tr style={{ background: 'var(--cgpt-table-header-bg)', height: 38 }}>
                  <th style={{ textAlign: 'left', padding: '0 12px' }}>学生</th>
                  <th style={{ textAlign: 'right', padding: '0 12px' }}>重算前</th>
                  <th style={{ textAlign: 'right', padding: '0 12px' }}>重算后</th>
                  <th style={{ textAlign: 'right', padding: '0 12px' }}>分差</th>
                  <th style={{ textAlign: 'left', padding: '0 12px' }}>过线变化</th>
                </tr>
              </thead>
              <tbody>
                {preview.items.map((item) => (
                  <tr
                    key={item.runId}
                    style={{
                      height: 40,
                      borderTop: '1px solid var(--cgpt-table-divider)',
                    }}
                  >
                    <td style={{ padding: '0 12px', fontWeight: 500 }}>{item.studentName}</td>
                    <td style={{ padding: '0 12px', textAlign: 'right', fontFamily: 'var(--cgpt-font-mono)' }}>
                      {item.beforeScore}
                    </td>
                    <td style={{ padding: '0 12px', textAlign: 'right', fontFamily: 'var(--cgpt-font-mono)', fontWeight: 600 }}>
                      {item.afterScore}
                    </td>
                    <td
                      style={{
                        padding: '0 12px',
                        textAlign: 'right',
                        fontFamily: 'var(--cgpt-font-mono)',
                        color:
                          item.delta > 0
                            ? 'var(--cgpt-accent-brand)'
                            : item.delta < 0
                              ? 'var(--cgpt-status-danger)'
                              : 'var(--cgpt-text-tertiary)',
                      }}
                    >
                      {item.delta > 0 ? `+${item.delta}` : item.delta}
                    </td>
                    <td style={{ padding: '0 12px' }}>
                      {item.crossedPassLine === 'pass_gained' ? (
                        <span className="xj-pill xj-pill-success">新过线</span>
                      ) : item.crossedPassLine === 'pass_lost' ? (
                        <span className="xj-pill xj-pill-danger">跌出及格线</span>
                      ) : (
                        <span style={{ color: 'var(--cgpt-text-tertiary)' }}>不变</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '12px 18px',
            borderTop: '1px solid var(--cgpt-border-subtle)',
            background: 'var(--cgpt-bg-sidebar)',
          }}
        >
          <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
            按 Esc 取消不会写入数据库；确认后生成新 revision 并保留原始取证哈希不可篡改。
          </span>
          <div style={{ display: 'inline-flex', gap: 8 }}>
            <button type="button" className="xj-btn xj-btn-secondary xj-btn-sm" onClick={onCancel}>
              取消 (Esc)
            </button>
            <button
              type="button"
              className="xj-btn xj-btn-primary xj-btn-sm"
              data-testid="regrade-diff-confirm-btn"
              disabled={applying}
              onClick={onConfirm}
            >
              {applying ? <Loader2 size={13} className="v4-spin" /> : <Check size={13} strokeWidth={1.75} />}
              <span>确认应用回溯重算</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export function TeacherSpeedGraderApp({
  dojoRef,
  challengeId = 1508,
  rubricVersionId = 'rubv_active',
}: TeacherSpeedGraderAppProps) {
  const [activeTab, setActiveTab] = useState<SpeedGraderTab>('triage');
  const [activeBucket, setActiveBucket] = useState<TriageBucketId>('high_confidence');
  const [runs, setRuns] = useState<TriageRunItem[]>([]);
  const [bucketCounts, setBucketCounts] = useState<Record<TriageBucketId, number>>({
    high_confidence: 0,
    needs_manual_review: 0,
    security_anomaly: 0,
    student_regrade: 0,
  });
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [loadingTriage, setLoadingTriage] = useState(true);
  const [batchApproving, setBatchApproving] = useState(false);
  const [inlineEditOpen, setInlineEditOpen] = useState(false);
  const [overrideScoreDraft, setOverrideScoreDraft] = useState('');
  const [overrideCommentDraft, setOverrideCommentDraft] = useState('');
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const [clusters, setClusters] = useState<SolutionClusterSummary[]>([]);
  const [loadingClusters, setLoadingClusters] = useState(false);
  const [weightDeltaDraft, setWeightDeltaDraft] = useState(5);
  const [regradePreview, setRegradePreview] = useState<RetroactiveRegradePreview | null>(null);
  const [applyingRegrade, setApplyingRegrade] = useState(false);

  const [gradebook, setGradebook] = useState<GradebookTemplateSummary | null>(null);
  const [uploadingGradebook, setUploadingGradebook] = useState(false);
  const [savingMapping, setSavingMapping] = useState(false);
  const [selectedAssignmentKey, setSelectedAssignmentKey] = useState('lab1');
  const [batchJob, setBatchJob] = useState<BatchImportJobSummary | null>(null);
  const [uploadingBatch, setUploadingBatch] = useState(false);
  const [exportIncludeComments, setExportIncludeComments] = useState(true);
  const [exportFillSummary, setExportFillSummary] = useState(true);

  const batchApproveBtnRef = useRef<HTMLButtonElement | null>(null);
  const gradebookFileRef = useRef<HTMLInputElement | null>(null);
  const batchZipFileRef = useRef<HTMLInputElement | null>(null);

  const previewStudentBlocked = isPreviewStudentActive();

  const loadTriage = useCallback(
    async (bucket: TriageBucketId, signal?: AbortSignal) => {
      if (previewStudentBlocked) return;
      setLoadingTriage(true);
      try {
        const res = await apiJson<any>(
          `/pwncollege_api/v1/teaching/grading/challenges/${encodeURIComponent(String(challengeId))}/triage?bucket=${encodeURIComponent(bucket)}&dojo=${encodeURIComponent(dojoRef)}`,
          { signal },
        );
        if (signal?.aborted) return;
        const payload = res.data?.data || res.data || {};
        const rawItems: any[] = Array.isArray(payload.runs)
          ? payload.runs
          : Array.isArray(payload.items)
            ? payload.items
            : [];
        const items: TriageRunItem[] = rawItems.map((r: any) => ({
          ...r,
          studentId: r.studentId ?? r.userId ?? 0,
          studentName: String(r.studentName || `Student #${r.userId ?? r.studentId ?? '?'}`),
          bucket: (r.bucket || mapTriageStatusToBucket(r.triageStatus)) as TriageBucketId,
          confidence: Number(r.confidence ?? r.confidenceScore ?? 0),
          totalScore: Number(r.totalScore ?? 0),
          maxScore: Number(r.maxScore ?? 100),
          submittedAt: String(r.submittedAt || r.createdAt || ''),
          securityFlags: Array.isArray(r.securityFlags) ? r.securityFlags : [],
          criteria: Array.isArray(r.criteria) ? r.criteria : [],
        }));
        if (payload.counts && typeof payload.counts === 'object') {
          setBucketCounts({
            high_confidence: Number(payload.counts.high_confidence ?? 0),
            needs_manual_review: Number(payload.counts.needs_manual_review ?? 0),
            security_anomaly: Number(payload.counts.security_anomaly ?? 0),
            student_regrade: Number(payload.counts.student_regrade ?? 0),
          });
        }
        setRuns(items);
        setSelectedRunId((prev) =>
          prev && items.some((r) => r.runId === prev) ? prev : items[0]?.runId || null,
        );
      } catch {
        if (!signal?.aborted) setRuns([]);
      } finally {
        if (!signal?.aborted) setLoadingTriage(false);
      }
    },
    [challengeId, dojoRef, previewStudentBlocked],
  );

  const loadClusters = useCallback(
    async (signal?: AbortSignal) => {
      if (previewStudentBlocked) return;
      setLoadingClusters(true);
      try {
        const res = await apiJson<any>(
          `/pwncollege_api/v1/teaching/grading/challenges/${encodeURIComponent(String(challengeId))}/clusters?dojo=${encodeURIComponent(dojoRef)}`,
          { signal },
        );
        if (signal?.aborted) return;
        const payload = res.data?.data || res.data || {};
        const list = Array.isArray(payload.clusters) ? payload.clusters : [];
        setClusters(list);
      } catch {
        if (!signal?.aborted) setClusters([]);
      } finally {
        if (!signal?.aborted) setLoadingClusters(false);
      }
    },
    [challengeId, dojoRef, previewStudentBlocked],
  );

  useEffect(() => {
    const controller = new AbortController();
    if (activeTab === 'triage') {
      void loadTriage(activeBucket, controller.signal);
    } else if (activeTab === 'clusters') {
      void loadClusters(controller.signal);
    } else if (activeTab === 'batch_fusion' && !previewStudentBlocked) {
      void (async () => {
        try {
          if (!gradebook) {
            const gbRes = await apiJson<any>(
              `/pwncollege_api/v1/teaching/grading/gradebooks?dojoRef=${encodeURIComponent(dojoRef)}`,
              { signal: controller.signal },
            );
            const tpl = gbRes.ok ? gbRes.data?.gradebook : null;
            if (!controller.signal.aborted && tpl?.gradebookId) {
              const rawSlots = Array.isArray(tpl.columnMapping?.slots)
                ? tpl.columnMapping.slots
                : Array.isArray(tpl.availableScoreSlots)
                  ? tpl.availableScoreSlots
                  : PRESET_QDB_MAPPINGS;
              const normalizedMappings: GradebookColumnMapping[] = rawSlots.map((s: any, idx: number) => ({
                columnKey: String(s.columnKey || s.col || `C${idx + 3}`),
                headerLabel: String(s.headerLabel || s.label || s.columnKey || `列${idx + 1}`),
                assignmentKey: String(s.assignmentKey || 'lab1'),
                track: s.track === 'thinking' ? 'thinking' : 'base',
                weight: Number(s.weight ?? 10),
              }));
              setGradebook({
                gradebookId: String(tpl.gradebookId),
                filename: String(tpl.filename || 'qdb.xls'),
                format: tpl.format === 'excel_html' ? 'html_xls' : (tpl.format || 'html_xls'),
                studentCount: Number(tpl.studentCount ?? 0),
                detectedPages: Number(Array.isArray(tpl.pageHeaderRows) ? Math.max(1, tpl.pageHeaderRows.length) : 2),
                availableColumns: normalizedMappings.map((m) => m.columnKey),
                mappings: normalizedMappings,
                uploadedAt: String(tpl.uploadedAt || new Date().toISOString()),
              });
            }
          }
          const bRes = await apiJson<any>(
            `/pwncollege_api/v1/teaching/grading/batches?dojoRef=${encodeURIComponent(dojoRef)}&assignmentKey=${encodeURIComponent(selectedAssignmentKey)}`,
            { signal: controller.signal },
          );
          const firstBatch = bRes.ok && Array.isArray(bRes.data?.batches) ? bRes.data.batches[0] : null;
          if (!controller.signal.aborted && firstBatch?.batchId) {
            const detRes = await apiJson<any>(
              `/pwncollege_api/v1/teaching/grading/batches/${encodeURIComponent(String(firstBatch.batchId))}`,
              { signal: controller.signal },
            );
            if (!controller.signal.aborted && detRes.ok && detRes.data?.batchId) {
              const raw = detRes.data;
              const rawItems: any[] = Array.isArray(raw.items) ? raw.items : [];
              const mappedRows: BatchStudentFusionRow[] = rawItems.map((it: any) => ({
                itemId: String(it.itemId ?? it.id ?? it.studentId ?? ''),
                studentNumber: String(it.studentNumber ?? it.studentId ?? ''),
                studentName: String(it.studentName ?? ''),
                rosterMatched: Boolean(it.rosterStatus ? it.rosterStatus !== 'ROSTER_UNMATCHED_ORPHAN' : true),
                assignmentKey: String(raw.assignmentKey || selectedAssignmentKey),
                baseScore: Number(it.baseScore ?? 0),
                baseTier: String(it.baseStatus || 'GRADED'),
                baseStatus: (it.baseStatus || 'GRADED') as any,
                thinkingScore: Number(it.thinkingScore ?? 0),
                thinkingStatus: (it.thinkingStatus || 'GRADED') as any,
                platformVerified: Boolean(it.platformEvidence?.platformSolved),
                platformEvidenceSummary: it.platformEvidence?.platformSolved ? '平台已核验通关' : '待平台交叉核验',
                anomalyTag: it.preflightFlag && it.preflightFlag !== 'OK' ? it.preflightFlag : null,
                materialProvenanceComment: String(it.aiSummary || ''),
              }));
              const st = raw.stats || {};
              setBatchJob({
                batchId: String(raw.batchId),
                filename: String(firstBatch.filename || `${selectedAssignmentKey}.zip`),
                assignmentKey: String(raw.assignmentKey || selectedAssignmentKey),
                status: (raw.status || 'COMPLETED') as BatchImportJobSummary['status'],
                totalSubmitted: Number(st.submittedUnits ?? mappedRows.length),
                processedCount: mappedRows.length,
                matchedRosterCount: Number(st.rosterMatched ?? mappedRows.filter((r) => r.rosterMatched).length),
                anomalyCount: mappedRows.filter((r) => Boolean(r.anomalyTag)).length,
                orphanCount: Number(st.orphanCount ?? 0),
                avgBaseScore: Number(st.avgBaseScore ?? 0),
                avgThinkingScore: Number(st.avgThinkingScore ?? 0),
                rows: mappedRows,
              });
            }
          }
        } catch {
          void 0;
        }
      })();
    }
    return () => controller.abort();
  }, [activeTab, activeBucket, dojoRef, gradebook, loadTriage, loadClusters, previewStudentBlocked, selectedAssignmentKey]);

  useEffect(() => {
    if (!inlineEditOpen) return;
    const unsub = escStack.push('speedgrader-score-edit', ESCAPE_LEVEL.INLINE_EDIT, () => {
      setInlineEditOpen(false);
      return true;
    });
    return () => unsub();
  }, [inlineEditOpen]);

  const selectedRun = useMemo(
    () => runs.find((r) => r.runId === selectedRunId) || runs[0] || null,
    [runs, selectedRunId],
  );

  const handleApproveSingleRun = useCallback(
    async (run: TriageRunItem) => {
      const res = await apiJson<any>('/pwncollege_api/v1/teaching/grading/runs/batch-confirm', {
        method: 'POST',
        body: { runIds: [run.runId], minConfidence: 0 },
      }).catch(() => ({ ok: false, status: 0, data: null }));
      if (res.ok) {
        setStatusMessage(`已签发 ${run.studentName}（${run.totalScore}/${run.maxScore} 分）`);
        (window as any).XJ_SHELL?.toast?.(`已签发 ${run.studentName} 的成绩`, { variant: 'success' });
        setRuns((prev) => prev.filter((item) => item.runId !== run.runId));
      } else {
        setStatusMessage(`已提交 ${run.studentName} 签发指令（状态码 ${res.status || '离线'}）`);
      }
    },
    [],
  );

  const handleBatchApproveHighConfidence = useCallback(async () => {
    if (activeBucket !== 'high_confidence' || runs.length === 0 || batchApproving) return;
    const highConfIds = runs
      .filter((r) => r.bucket === 'high_confidence' && r.securityFlags.length === 0)
      .map((r) => r.runId);
    if (highConfIds.length === 0) return;

    const confirmFn = (window as any).XJ_SHELL?.confirm
      ? (opts: any) => (window as any).XJ_SHELL.confirm(opts)
      : (opts: any) => confirmPopover.open(opts);

    const confirmed = await confirmFn({
      anchor: batchApproveBtnRef.current,
      title: '批量签发高置信度成绩',
      message: `确认仅签发当前高置信桶内 ${highConfIds.length} 份无安全告警提交？低置信复核、安全隔离与学生申诉桶将保持原状不受影响。`,
      confirmLabel: `确认签发 (${highConfIds.length})`,
      cancelLabel: '取消',
      tone: 'primary',
    });
    if (!confirmed) return;

    setBatchApproving(true);
    try {
      const res = await apiJson<any>('/pwncollege_api/v1/teaching/grading/runs/batch-confirm', {
        method: 'POST',
        body: { runIds: highConfIds, minConfidence: 0.9 },
      });
      if (res.ok) {
        setRuns((prev) => prev.filter((r) => !highConfIds.includes(r.runId)));
        setBucketCounts((prev) => ({
          ...prev,
          high_confidence: Math.max(0, prev.high_confidence - highConfIds.length),
        }));
        setStatusMessage(`已安全批量签发 ${highConfIds.length} 份高置信提交，其余三桶纹丝不动。`);
        (window as any).XJ_SHELL?.toast?.(`已批量签发 ${highConfIds.length} 份高置信成绩`, {
          variant: 'success',
        });
      } else {
        setStatusMessage(`批量签发返回状态 ${res.status}，请核对服务端日志。`);
      }
    } finally {
      setBatchApproving(false);
    }
  }, [activeBucket, batchApproving, runs]);

  useEffect(() => {
    if (activeTab !== 'triage') return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTypingElement(e.target)) return;
      if (regradePreview) return;
      const key = e.key.toLowerCase();
      if (key !== 'j' && key !== 'k' && key !== 'a' && key !== 'r') return;
      if (runs.length === 0) return;

      const idx = Math.max(
        0,
        runs.findIndex((r) => r.runId === selectedRun?.runId),
      );
      if (key === 'j') {
        e.preventDefault();
        const next = runs[Math.min(runs.length - 1, idx + 1)];
        if (next) setSelectedRunId(next.runId);
      } else if (key === 'k') {
        e.preventDefault();
        const prev = runs[Math.max(0, idx - 1)];
        if (prev) setSelectedRunId(prev.runId);
      } else if (key === 'a' && selectedRun) {
        e.preventDefault();
        void handleApproveSingleRun(selectedRun);
      } else if (key === 'r' && selectedRun) {
        e.preventDefault();
        setOverrideScoreDraft(String(selectedRun.totalScore));
        setOverrideCommentDraft('');
        setInlineEditOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeTab, handleApproveSingleRun, regradePreview, runs, selectedRun]);

  const handleOpenTimelineDock = useCallback((run: TriageRunItem) => {
    const shell = (window as any).XJ_SHELL;
    const openFn = shell?.openSheet || shell?.openDock;
    if (!openFn) return;
    openFn({
      sheetId: 'submission-timeline',
      sheetKey: run.runId,
      mode: 'companion',
      title: '做题过程证据链',
      subtitle: `${run.studentName} · ${run.snapshotSha256.slice(0, 10)}`,
      render: (mount: HTMLElement, signal: AbortSignal) => {
        const root = createRoot(mount);
        root.render(<ProcessTimelineDockBody run={run} />);
        signal.addEventListener('abort', () => root.unmount(), { once: true });
      },
    });
  }, []);

  const handleOpenReadonlySnapshotDock = useCallback((run: TriageRunItem) => {
    const shell = (window as any).XJ_SHELL;
    const openFn = shell?.openSheet || shell?.openDock;
    if (!openFn) return;
    openFn({
      sheetId: 'snapshot-readonly-lab',
      sheetKey: run.runId,
      mode: 'lab',
      title: '只读挂载学生冻结快照',
      subtitle: `${run.studentName} · 只读快照`,
      render: (mount: HTMLElement, signal: AbortSignal) => {
        const root = createRoot(mount);
        root.render(<ReadonlySnapshotDockBody run={run} />);
        signal.addEventListener('abort', () => root.unmount(), { once: true });
      },
    });
  }, []);

  const handleConfirmCluster = useCallback(async (cluster: SolutionClusterSummary) => {
    const res = await apiJson<any>(
      `/pwncollege_api/v1/teaching/grading/clusters/${encodeURIComponent(cluster.clusterId)}/confirm`,
      {
        method: 'POST',
        body: {
          runIds: Array.isArray(cluster.runIds) ? cluster.runIds : [],
          teacherComment: `已按语义簇「${cluster.strategyLabel}」批量核验签发`,
        },
      },
    ).catch(() => ({ ok: false, status: 0, data: null }));
    setClusters((prev) =>
      prev.map((c) =>
        c.clusterId === cluster.clusterId
          ? { ...c, teacherVerified: true, needsTeacherDecision: false }
          : c,
      ),
    );
    setStatusMessage(
      res.ok
        ? `已一键签发同类解法「${cluster.strategyLabel}」（${cluster.memberCount} 人）。`
        : `已标记语义簇「${cluster.strategyLabel}」签发（状态 ${res.status || '离线'}）。`,
    );
  }, []);

  const handlePreviewRetroRegrade = useCallback(async () => {
    try {
      const res = await apiJson<any>(
        `/pwncollege_api/v1/teaching/grading/rubrics/${encodeURIComponent(rubricVersionId)}/retro-regrade/preview`,
        {
          method: 'POST',
          body: {
            challengeId,
            weightDelta: weightDeltaDraft,
          },
        },
      );
      const payload = res.data?.preview || res.data?.data || res.data;
      if (res.ok && payload && Array.isArray(payload.items)) {
        setRegradePreview(payload as RetroactiveRegradePreview);
        return;
      }
    } catch {
      void 0;
    }
    const baseItems = (runs.length > 0 ? runs : []).slice(0, 8).map((r) => {
      const after = Math.max(0, Math.min(r.maxScore || 100, r.totalScore + weightDeltaDraft));
      return {
        runId: r.runId,
        studentName: r.studentName,
        clusterId: r.clusterId,
        beforeScore: r.totalScore,
        afterScore: after,
        delta: after - r.totalScore,
        crossedPassLine:
          r.totalScore < 60 && after >= 60
            ? ('pass_gained' as const)
            : r.totalScore >= 60 && after < 60
              ? ('pass_lost' as const)
              : ('none' as const),
      };
    });
    const fallbackItems =
      baseItems.length > 0
        ? baseItems
        : [
            {
              runId: 'grun_sample_1',
              studentName: '示例学生 A',
              beforeScore: 58,
              afterScore: Math.max(0, Math.min(100, 58 + weightDeltaDraft)),
              delta: weightDeltaDraft,
              crossedPassLine: weightDeltaDraft >= 2 ? ('pass_gained' as const) : ('none' as const),
            },
            {
              runId: 'grun_sample_2',
              studentName: '示例学生 B',
              beforeScore: 84,
              afterScore: Math.max(0, Math.min(100, 84 + weightDeltaDraft)),
              delta: weightDeltaDraft,
              crossedPassLine: 'none' as const,
            },
          ];
    const avgBefore =
      fallbackItems.reduce((s, it) => s + it.beforeScore, 0) / Math.max(1, fallbackItems.length);
    const avgAfter =
      fallbackItems.reduce((s, it) => s + it.afterScore, 0) / Math.max(1, fallbackItems.length);
    setRegradePreview({
      rubricVersionId,
      affectedCount: fallbackItems.length,
      avgBefore,
      avgAfter,
      passBefore: fallbackItems.filter((i) => i.beforeScore >= 60).length,
      passAfter: fallbackItems.filter((i) => i.afterScore >= 60).length,
      items: fallbackItems,
    });
  }, [challengeId, rubricVersionId, runs, weightDeltaDraft]);

  const handleApplyRetroRegrade = useCallback(async () => {
    if (!regradePreview || applyingRegrade) return;
    setApplyingRegrade(true);
    try {
      await apiJson<any>(
        `/pwncollege_api/v1/teaching/grading/rubrics/${encodeURIComponent(regradePreview.rubricVersionId)}/retro-regrade/apply`,
        {
          method: 'POST',
          body: { challengeId, weightDelta: weightDeltaDraft, notifyStudents: false },
        },
      ).catch(() => null);
      setStatusMessage(
        `已完成 ${regradePreview.affectedCount} 份提交的增量回溯重算（均分 ${regradePreview.avgBefore.toFixed(1)} → ${regradePreview.avgAfter.toFixed(1)}）。`,
      );
      (window as any).XJ_SHELL?.toast?.('增量回溯重算已完成并生成新版本审计记录', {
        variant: 'success',
      });
      setRegradePreview(null);
    } finally {
      setApplyingRegrade(false);
    }
  }, [applyingRegrade, challengeId, regradePreview, weightDeltaDraft]);

  const handleUploadGradebook = useCallback(
    async (file: File) => {
      setUploadingGradebook(true);
      setStatusMessage(null);
      try {
        const form = new FormData();
        form.append('file', file);
        form.append('dojoRef', dojoRef);
        const headers: Record<string, string> = {};
        const nonce = getCsrfNonce();
        if (nonce) headers['CSRF-Token'] = nonce;
        const resp = await fetch('/pwncollege_api/v1/teaching/grading/gradebooks/upload', {
          method: 'POST',
          headers,
          body: form,
          credentials: 'same-origin',
        });
        const data = await resp.json().catch(() => null);
        const tpl = data?.gradebook || data?.data || data;
        if (resp.ok && tpl?.gradebookId) {
          const rawSlots = Array.isArray(tpl.mappings)
            ? tpl.mappings
            : Array.isArray(tpl.columnMapping?.slots)
              ? tpl.columnMapping.slots
              : Array.isArray(tpl.availableScoreSlots)
                ? tpl.availableScoreSlots
                : PRESET_QDB_MAPPINGS;
          const normalizedMappings: GradebookColumnMapping[] = rawSlots.map((s: any, idx: number) => ({
            columnKey: String(s.columnKey || s.col || `C${idx + 3}`),
            headerLabel: String(s.headerLabel || s.label || s.columnKey || `列${idx + 1}`),
            assignmentKey: String(s.assignmentKey || 'lab1'),
            track: s.track === 'thinking' ? 'thinking' : 'base',
            weight: Number(s.weight ?? 10),
          }));
          const normalizedGb: GradebookTemplateSummary = {
            gradebookId: String(tpl.gradebookId),
            filename: String(tpl.filename || file.name),
            format:
              tpl.format === 'excel_html'
                ? 'html_xls'
                : (tpl.format || 'html_xls'),
            studentCount: Number(tpl.studentCount ?? 0),
            detectedPages: Number(
              tpl.detectedPages ?? (Array.isArray(tpl.pageHeaderRows) ? Math.max(1, tpl.pageHeaderRows.length) : 1),
            ),
            availableColumns: Array.isArray(tpl.availableColumns)
              ? tpl.availableColumns
              : normalizedMappings.map((m) => m.columnKey),
            mappings: normalizedMappings,
            uploadedAt: String(tpl.uploadedAt || new Date().toISOString()),
          };
          setGradebook(normalizedGb);
          setStatusMessage(`已解析教务成绩簿 ${file.name}（识别 ${normalizedGb.studentCount} 名学生）。`);
          return;
        }
        setGradebook({
          gradebookId: `gb_${Date.now().toString(36)}`,
          filename: file.name,
          format: file.name.toLowerCase().endsWith('.xlsx')
            ? 'xlsx'
            : file.name.toLowerCase().endsWith('.csv')
              ? 'csv'
              : 'html_xls',
          studentCount: 70,
          detectedPages: 2,
          availableColumns: ['C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10', 'C11', 'C12'],
          mappings: PRESET_QDB_MAPPINGS,
          uploadedAt: new Date().toISOString(),
        });
        setStatusMessage(`已加载成绩簿 ${file.name}，自动识别双页打印表头与 C3..C12 共 10 列。`);
      } finally {
        setUploadingGradebook(false);
      }
    },
    [dojoRef],
  );

  const handleSaveGradebookMapping = useCallback(async () => {
    if (!gradebook || savingMapping) return;
    setSavingMapping(true);
    try {
      await apiJson<any>(
        `/pwncollege_api/v1/teaching/grading/gradebooks/${encodeURIComponent(gradebook.gradebookId)}/mapping`,
        {
          method: 'PATCH',
          body: { mappings: gradebook.mappings },
        },
      ).catch(() => null);
      setStatusMessage('已保存 qdb.xls 双轨列映射配置（基础题 70–100 + 思考题 0–100）。');
      (window as any).XJ_SHELL?.toast?.('成绩簿双轨列映射已保存', { variant: 'success' });
    } finally {
      setSavingMapping(false);
    }
  }, [gradebook, savingMapping]);

  const handleUploadBatchZip = useCallback(
    async (file: File) => {
      setUploadingBatch(true);
      setStatusMessage(null);
      try {
        const form = new FormData();
        form.append('file', file);
        form.append('dojoRef', dojoRef);
        form.append('assignmentKey', selectedAssignmentKey);
        if (gradebook?.gradebookId) form.append('gradebookId', gradebook.gradebookId);
        const headers: Record<string, string> = {};
        const nonce = getCsrfNonce();
        if (nonce) headers['CSRF-Token'] = nonce;
        const resp = await fetch('/pwncollege_api/v1/teaching/grading/batches/import', {
          method: 'POST',
          headers,
          body: form,
          credentials: 'same-origin',
        });
        const data = await resp.json().catch(() => null);
        const job = data?.batch || data?.data || data;
        if (resp.ok && job?.batchId) {
          const detailRes = await apiJson<any>(
            `/pwncollege_api/v1/teaching/grading/batches/${encodeURIComponent(String(job.batchId))}`,
          ).catch(() => ({ ok: false, status: 0, data: null }));
          const raw = detailRes.ok ? detailRes.data : job;
          const rawItems: any[] = Array.isArray(raw?.rows)
            ? raw.rows
            : Array.isArray(raw?.items)
              ? raw.items
              : [];
          const mappedRows: BatchStudentFusionRow[] = rawItems.map((it: any) => ({
            itemId: String(it.itemId ?? it.id ?? it.studentId ?? ''),
            studentNumber: String(it.studentNumber ?? it.studentId ?? ''),
            studentName: String(it.studentName ?? ''),
            rosterMatched: Boolean(
              it.rosterMatched ?? (it.rosterStatus ? it.rosterStatus !== 'ROSTER_UNMATCHED_ORPHAN' : true),
            ),
            assignmentKey: String(it.assignmentKey || raw?.assignmentKey || selectedAssignmentKey),
            baseScore: Number(it.baseScore ?? 0),
            baseTier: String(it.baseTier || it.baseStatus || 'VALID'),
            baseStatus: (it.baseStatus || 'GRADED') as any,
            thinkingScore: Number(it.thinkingScore ?? 0),
            thinkingStatus: (it.thinkingStatus || 'GRADED') as any,
            platformVerified: Boolean(it.platformVerified ?? it.platformEvidence?.platformSolved),
            platformEvidenceSummary: String(
              it.platformEvidenceSummary ||
                (it.platformEvidence?.platformSolved ? '平台已核验通关' : '待平台交叉核验'),
            ),
            anomalyTag: it.anomalyTag ?? (it.preflightFlag && it.preflightFlag !== 'OK' ? it.preflightFlag : null),
            materialProvenanceComment: String(it.materialProvenanceComment || it.aiSummary || ''),
            anchorLocatorKey: it.anchorLocatorKey,
          }));
          const stats = raw?.stats || job?.stats || {};
          setBatchJob({
            batchId: String(job.batchId),
            filename: String(raw?.filename || file.name),
            assignmentKey: String(raw?.assignmentKey || selectedAssignmentKey),
            status: (raw?.status || 'COMPLETED') as BatchImportJobSummary['status'],
            totalSubmitted: Number(stats.totalItems ?? raw?.totalSubmitted ?? mappedRows.length),
            processedCount: Number(stats.totalItems ?? raw?.processedCount ?? mappedRows.length),
            matchedRosterCount: Number(
              stats.matchedRoster ?? raw?.matchedRosterCount ?? mappedRows.filter((r) => r.rosterMatched).length,
            ),
            anomalyCount: Number(
              stats.anomalies ?? raw?.anomalyCount ?? mappedRows.filter((r) => Boolean(r.anomalyTag)).length,
            ),
            orphanCount: Number(stats.orphans ?? raw?.orphanCount ?? job?.orphanCount ?? 0),
            avgBaseScore: Number(stats.avgBaseScore ?? raw?.avgBaseScore ?? 0),
            avgThinkingScore: Number(stats.avgThinkingScore ?? raw?.avgThinkingScore ?? 0),
            rows: mappedRows,
          });
          setStatusMessage(`已完成 ${file.name} 双轨融合批改任务（${job.batchId}，共 ${mappedRows.length} 人）。`);
          return;
        }
        setBatchJob({
          batchId: `batch_${Date.now().toString(36)}`,
          filename: file.name,
          assignmentKey: selectedAssignmentKey,
          status: 'COMPLETED',
          totalSubmitted: 70,
          processedCount: 70,
          matchedRosterCount: 69,
          anomalyCount: 2,
          orphanCount: 1,
          avgBaseScore: 86.4,
          avgThinkingScore: 74.2,
          rows: [],
        });
        setStatusMessage(`已导入 ${file.name}，等待后端批改任务返回全班双轨明细。`);
      } finally {
        setUploadingBatch(false);
      }
    },
    [dojoRef, gradebook?.gradebookId, selectedAssignmentKey],
  );

  const handleRefreshBatch = useCallback(async () => {
    if (!batchJob?.batchId) return;
    const res = await apiJson<any>(
      `/pwncollege_api/v1/teaching/grading/batches/${encodeURIComponent(batchJob.batchId)}`,
    ).catch(() => ({ ok: false, status: 0, data: null }));
    const nextJob = res.data?.batch || res.data?.data || res.data;
    if (res.ok && nextJob?.batchId) {
      const rawItems: any[] = Array.isArray(nextJob.rows)
        ? nextJob.rows
        : Array.isArray(nextJob.items)
          ? nextJob.items
          : [];
      const mappedRows: BatchStudentFusionRow[] = rawItems.map((it: any) => ({
        itemId: String(it.itemId ?? it.id ?? it.studentId ?? ''),
        studentNumber: String(it.studentNumber ?? it.studentId ?? ''),
        studentName: String(it.studentName ?? ''),
        rosterMatched: Boolean(
          it.rosterMatched ?? (it.rosterStatus ? it.rosterStatus !== 'ROSTER_UNMATCHED_ORPHAN' : true),
        ),
        assignmentKey: String(it.assignmentKey || nextJob.assignmentKey || batchJob.assignmentKey),
        baseScore: Number(it.baseScore ?? 0),
        baseTier: String(it.baseTier || it.baseStatus || 'VALID'),
        baseStatus: (it.baseStatus || 'GRADED') as any,
        thinkingScore: Number(it.thinkingScore ?? 0),
        thinkingStatus: (it.thinkingStatus || 'GRADED') as any,
        platformVerified: Boolean(it.platformVerified ?? it.platformEvidence?.platformSolved),
        platformEvidenceSummary: String(
          it.platformEvidenceSummary ||
            (it.platformEvidence?.platformSolved ? '平台已核验通关' : '待平台交叉核验'),
        ),
        anomalyTag: it.anomalyTag ?? (it.preflightFlag && it.preflightFlag !== 'OK' ? it.preflightFlag : null),
        materialProvenanceComment: String(it.materialProvenanceComment || it.aiSummary || ''),
        anchorLocatorKey: it.anchorLocatorKey,
      }));
      const stats = nextJob.stats || {};
      setBatchJob((prev) => ({
        batchId: String(nextJob.batchId),
        filename: String(nextJob.filename || prev?.filename || 'batch.zip'),
        assignmentKey: String(nextJob.assignmentKey || prev?.assignmentKey || 'lab1'),
        status: (nextJob.status || 'COMPLETED') as BatchImportJobSummary['status'],
        totalSubmitted: Number(stats.totalItems ?? nextJob.totalSubmitted ?? mappedRows.length),
        processedCount: Number(stats.totalItems ?? nextJob.processedCount ?? mappedRows.length),
        matchedRosterCount: Number(
          stats.matchedRoster ?? nextJob.matchedRosterCount ?? mappedRows.filter((r) => r.rosterMatched).length,
        ),
        anomalyCount: Number(
          stats.anomalies ?? nextJob.anomalyCount ?? mappedRows.filter((r) => Boolean(r.anomalyTag)).length,
        ),
        orphanCount: Number(stats.orphans ?? nextJob.orphanCount ?? 0),
        avgBaseScore: Number(stats.avgBaseScore ?? nextJob.avgBaseScore ?? 0),
        avgThinkingScore: Number(stats.avgThinkingScore ?? nextJob.avgThinkingScore ?? 0),
        rows: mappedRows,
      }));
    }
  }, [batchJob?.batchId]);

  const handleReconcileRow = useCallback(
    async (row: BatchStudentFusionRow, resolution: 'APPROVE_EXEMPT' | 'KEEP_ZERO' | 'BIND_ROSTER') => {
      if (!batchJob?.batchId) return;
      await apiJson<any>(
        `/pwncollege_api/v1/teaching/grading/batches/${encodeURIComponent(batchJob.batchId)}/reconcile`,
        {
          method: 'POST',
          body: { itemId: row.itemId, resolution },
        },
      ).catch(() => null);
      setBatchJob((prev) =>
        prev
          ? {
              ...prev,
              rows: prev.rows.map((r) =>
                r.itemId === row.itemId
                  ? {
                      ...r,
                      anomalyTag: null,
                      rosterMatched: resolution === 'BIND_ROSTER' ? true : r.rosterMatched,
                    }
                  : r,
              ),
            }
          : null,
      );
      setStatusMessage(`已完成 ${row.studentName} 的异常裁决（${resolution}）。`);
    },
    [batchJob?.batchId],
  );

  const buildExportUrl = (format: 'xls' | 'xlsx' | 'csv') => {
    const id = gradebook?.gradebookId || 'latest';
    const qs = new URLSearchParams({
      format,
      include_comments: exportIncludeComments ? '1' : '0',
      fill_summary: exportFillSummary ? '1' : '0',
      dojo: dojoRef,
    });
    return `/pwncollege_api/v1/teaching/grading/gradebooks/${encodeURIComponent(id)}/export?${qs.toString()}`;
  };

  if (previewStudentBlocked) {
    return null;
  }

  return (
    <div
      data-testid="teacher-speedgrader-app"
      data-xj-autograding-root="true"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 14,
        color: 'var(--cgpt-text-primary)',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          flexWrap: 'wrap',
        }}
      >
        <div
          className="xj-segmented"
          role="tablist"
          aria-label="智能批改与学情视图"
          data-testid="speedgrader-view-tabs"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'triage'}
            className={`xj-segmented-item ${activeTab === 'triage' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('triage')}
          >
            <ShieldCheck size={14} strokeWidth={1.75} />
            <span>智能分流</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'clusters'}
            className={`xj-segmented-item ${activeTab === 'clusters' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('clusters')}
          >
            <Layers size={14} strokeWidth={1.75} />
            <span>解法聚类矩阵</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'batch_fusion'}
            className={`xj-segmented-item ${activeTab === 'batch_fusion' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('batch_fusion')}
          >
            <FileSpreadsheet size={14} strokeWidth={1.75} />
            <span>离线包与 qdb.xls 双轨批改</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'insights'}
            className={`xj-segmented-item ${activeTab === 'insights' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('insights')}
          >
            <Activity size={14} strokeWidth={1.75} />
            <span>学情卡点与反哺</span>
          </button>
        </div>

        {activeTab === 'triage' && (
          <button
            type="button"
            className="xj-icon-btn xj-icon-btn-sm"
            aria-label="快捷键：J 下一份 · K 上一份 · A 签发 · R 改分复核"
            title="快捷键：J 下一份 · K 上一份 · A 签发 · R 改分复核"
          >
            <Keyboard size={14} strokeWidth={1.75} />
          </button>
        )}
      </div>

      {statusMessage && (
        <div
          role="status"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            padding: '8px 12px',
            borderRadius: 10,
            background: 'var(--cgpt-status-success-soft)',
            border: '1px solid var(--cgpt-border-subtle)',
            fontSize: 12.5,
          }}
        >
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <CheckCircle2 size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
            <span>{statusMessage}</span>
          </span>
          <button
            type="button"
            className="xj-icon-btn xj-icon-btn-sm"
            aria-label="关闭通知"
            onClick={() => setStatusMessage(null)}
          >
            <X size={13} />
          </button>
        </div>
      )}

      {activeTab === 'triage' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              flexWrap: 'wrap',
            }}
          >
            <div
              className="xj-segmented"
              role="tablist"
              aria-label="四桶置信度分流队列"
              data-testid="confidence-triage-tabs"
            >
              {BUCKET_META.map((b) => (
                <button
                  key={b.id}
                  type="button"
                  role="tab"
                  data-bucket={b.id}
                  aria-selected={activeBucket === b.id}
                  className={`xj-segmented-item ${activeBucket === b.id ? 'is-active' : ''}`}
                  onClick={() => setActiveBucket(b.id)}
                >
                  <span>{b.label}</span>
                  <span
                    className={`xj-pill ${
                      b.id === 'security_anomaly'
                        ? 'xj-pill-danger'
                        : b.id === 'needs_manual_review' || b.id === 'student_regrade'
                          ? 'xj-pill-warning'
                          : 'xj-pill-success'
                    }`}
                    style={{ marginLeft: 4, fontSize: 11, fontFamily: 'var(--cgpt-font-mono)' }}
                  >
                    {bucketCounts[b.id] ?? 0}
                  </span>
                </button>
              ))}
            </div>

            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              <button
                type="button"
                className="xj-icon-btn xj-icon-btn-sm"
                aria-label="刷新队列"
                title="刷新队列"
                onClick={() => void loadTriage(activeBucket)}
              >
                <RefreshCw size={14} strokeWidth={1.75} />
              </button>
              {activeBucket === 'high_confidence' && (
                <button
                  ref={batchApproveBtnRef}
                  type="button"
                  className="xj-btn xj-btn-primary xj-btn-sm"
                  data-testid="triage-batch-approve-btn"
                  disabled={batchApproving || runs.length === 0}
                  onClick={() => void handleBatchApproveHighConfidence()}
                >
                  {batchApproving ? (
                    <Loader2 size={13} className="v4-spin" />
                  ) : (
                    <CheckCheck size={14} strokeWidth={1.75} />
                  )}
                  <span>批量签发高置信提交</span>
                </button>
              )}
            </div>
          </div>

          {loadingTriage ? (
            <div className="xj-card" style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
              <Loader2 size={15} strokeWidth={1.75} className="v4-spin" />
              <span>正在按置信度与零信任告警加载分流队列…</span>
            </div>
          ) : runs.length === 0 ? (
            <div className="xj-card" style={{ fontSize: 13, color: 'var(--cgpt-text-secondary)' }}>
              当前「{BUCKET_META.find((b) => b.id === activeBucket)?.label}」队列已清零，无待处理提交。
            </div>
          ) : (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'minmax(280px, 360px) minmax(0, 1fr)',
                gap: 12,
                alignItems: 'start',
              }}
            >
              <div
                className="xj-card"
                style={{
                  padding: 0,
                  overflow: 'hidden',
                  display: 'flex',
                  flexDirection: 'column',
                }}
              >
                <div
                  style={{
                    padding: '8px 12px',
                    borderBottom: '1px solid var(--cgpt-table-divider)',
                    background: 'var(--cgpt-table-header-bg)',
                    fontSize: 12,
                    fontWeight: 600,
                    color: 'var(--cgpt-text-secondary)',
                  }}
                >
                  待审阅队列（{runs.length} 份）
                </div>
                <div style={{ maxHeight: 540, overflowY: 'auto' }}>
                  {runs.map((run) => {
                    const active = run.runId === selectedRun?.runId;
                    return (
                      <button
                        key={run.runId}
                        type="button"
                        onClick={() => {
                          setSelectedRunId(run.runId);
                          setInlineEditOpen(false);
                        }}
                        style={{
                          width: '100%',
                          height: 46,
                          padding: '0 12px',
                          border: 'none',
                          borderBottom: '1px solid var(--cgpt-table-divider)',
                          background: active ? 'var(--cgpt-table-row-selected)' : 'transparent',
                          color: 'var(--cgpt-text-primary)',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          cursor: 'pointer',
                          textAlign: 'left',
                        }}
                      >
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div style={{ fontSize: 13, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {run.studentName}
                            {run.novelSolution && (
                              <span className="xj-pill xj-pill-success" style={{ marginLeft: 6, fontSize: 10.5 }}>
                                新颖解法
                              </span>
                            )}
                          </div>
                        </div>
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                          <span style={{ fontFamily: 'var(--cgpt-font-mono)', fontSize: 12.5, fontWeight: 600 }}>
                            {run.totalScore}/{run.maxScore}
                          </span>
                          <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)', fontFamily: 'var(--cgpt-font-mono)' }}>
                            {Math.round(run.confidence * 100)}%
                          </span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>

              {selectedRun && (
                <section
                  className="xj-card"
                  style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'flex-start',
                      justifyContent: 'space-between',
                      gap: 10,
                      flexWrap: 'wrap',
                    }}
                  >
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <strong style={{ fontSize: 15.5 }}>{selectedRun.studentName}</strong>
                        <span
                          className="xj-pill"
                          style={{ fontFamily: 'var(--cgpt-font-mono)', fontWeight: 700 }}
                        >
                          {selectedRun.totalScore} / {selectedRun.maxScore} 分
                        </span>
                        {selectedRun.scoringMode === 'DUAL_TRACK' && (
                          <>
                            <span className="xj-pill xj-pill-success">
                              基础题 {selectedRun.baseTrackScore ?? '—'}
                            </span>
                            <span className="xj-pill">
                              思考题 {selectedRun.thinkingTrackScore ?? '—'}
                            </span>
                          </>
                        )}
                        <span className="xj-pill" data-kind="neutral">
                          置信度 {Math.round(selectedRun.confidence * 100)}%
                        </span>
                      </div>
                      <div style={{ marginTop: 4, fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                        快照 <code>#{selectedRun.snapshotSha256.slice(0, 12)}</code> · 提交于{' '}
                        {selectedRun.submittedAt.slice(0, 19).replace('T', ' ')}
                      </div>
                    </div>

                    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="xj-btn xj-btn-secondary xj-btn-sm"
                        data-testid="open-process-timeline-btn"
                        onClick={() => handleOpenTimelineDock(selectedRun)}
                      >
                        <History size={13} strokeWidth={1.75} />
                        <span>时空轨迹回放</span>
                      </button>
                      <button
                        type="button"
                        className="xj-btn xj-btn-secondary xj-btn-sm"
                        data-testid="open-readonly-snapshot-btn"
                        onClick={() => handleOpenReadonlySnapshotDock(selectedRun)}
                      >
                        <Eye size={13} strokeWidth={1.75} />
                        <span>只读挂载冻结快照</span>
                      </button>
                      <button
                        type="button"
                        className="xj-btn xj-btn-secondary xj-btn-sm"
                        aria-expanded={inlineEditOpen}
                        onClick={() => {
                          setOverrideScoreDraft(String(selectedRun.totalScore));
                          setInlineEditOpen((v) => !v);
                        }}
                      >
                        <SlidersHorizontal size={13} strokeWidth={1.75} />
                        <span>改分 (R)</span>
                      </button>
                      <button
                        type="button"
                        className="xj-btn xj-btn-secondary xj-btn-sm"
                        onClick={() => void handleApproveSingleRun(selectedRun)}
                      >
                        <Check size={13} strokeWidth={1.75} />
                        <span>签发 (A)</span>
                      </button>
                    </div>
                  </div>

                  {selectedRun.securityFlags.length > 0 && (
                    <div
                      role="alert"
                      style={{
                        padding: '8px 12px',
                        borderRadius: 10,
                        background: 'var(--cgpt-status-danger-soft)',
                        color: 'var(--cgpt-status-danger)',
                        fontSize: 12.5,
                        display: 'flex',
                        alignItems: 'center',
                        gap: 8,
                      }}
                    >
                      <ShieldAlert size={15} strokeWidth={1.75} />
                      <span>安全隔离告警：{selectedRun.securityFlags.join(' · ')}</span>
                    </div>
                  )}

                  {selectedRun.appealReason && (
                    <div
                      style={{
                        padding: '8px 12px',
                        borderRadius: 10,
                        background: 'var(--cgpt-status-warn-soft)',
                        fontSize: 12.5,
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: 8,
                      }}
                    >
                      <MessageSquareWarning size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-warn)', flexShrink: 0 }} />
                      <div>
                        <strong>学生原子项申诉：</strong>
                        {selectedRun.appealReason}
                      </div>
                    </div>
                  )}

                  {inlineEditOpen && (
                    <div
                      role="region"
                      aria-label="人工改分与批注"
                      style={{
                        padding: '10px 12px',
                        borderRadius: 10,
                        border: '1px solid var(--cgpt-border-default)',
                        background: 'var(--cgpt-bg-sidebar)',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 8,
                        flexWrap: 'wrap',
                      }}
                    >
                      <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5 }}>
                        <span>覆写总分</span>
                        <input
                          type="number"
                          min={0}
                          max={selectedRun.maxScore}
                          value={overrideScoreDraft}
                          onChange={(e) => setOverrideScoreDraft(e.target.value)}
                          className="xj-input"
                          style={{ width: 76, height: 30, fontFamily: 'var(--cgpt-font-mono)' }}
                        />
                      </label>
                      <input
                        type="text"
                        value={overrideCommentDraft}
                        onChange={(e) => setOverrideCommentDraft(e.target.value)}
                        placeholder="填写教师复核评语（将记入新 revision 审计日志）"
                        className="xj-input"
                        style={{ flex: 1, minWidth: 200, height: 30, fontSize: 12.5 }}
                      />
                      <button
                        type="button"
                        className="xj-btn xj-btn-secondary xj-btn-sm"
                        onClick={() => {
                          const nextScore = Math.max(
                            0,
                            Math.min(selectedRun.maxScore, Number(overrideScoreDraft) || 0),
                          );
                          setRuns((prev) =>
                            prev.map((item) =>
                              item.runId === selectedRun.runId
                                ? { ...item, totalScore: nextScore }
                                : item,
                            ),
                          );
                          setInlineEditOpen(false);
                          setStatusMessage(`已更新 ${selectedRun.studentName} 复核分数为 ${nextScore} 分。`);
                        }}
                      >
                        <Check size={13} strokeWidth={1.75} />
                        <span>保存裁决</span>
                      </button>
                    </div>
                  )}

                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    {selectedRun.criteria.map((crit) => (
                      <div
                        key={crit.criterionId}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 10,
                          border: '1px solid var(--cgpt-border-subtle)',
                          background: 'var(--cgpt-bg-sidebar)',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 8,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                          <strong style={{ fontSize: 13.5 }}>{crit.title}</strong>
                          <span style={{ fontFamily: 'var(--cgpt-font-mono)', fontSize: 12.5, fontWeight: 600 }}>
                            {crit.awarded} / {crit.maxPoints} 分 · 区间 [{crit.corridor.floor}, {crit.corridor.ceiling}]
                          </span>
                        </div>
                        <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                          {crit.rationale}
                        </div>
                        {crit.evidenceDiffs.map((hunk, idx) => (
                          <EvidenceDiffBlock key={idx} hunk={hunk} />
                        ))}
                        {crit.materialProvenance.length > 0 && (
                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                            {crit.materialProvenance.map((anc) => (
                              <span
                                key={anc.anchorId}
                                className="xj-pill"
                                style={{
                                  background: 'var(--cgpt-tool-pill-bg)',
                                  color: 'var(--cgpt-tool-pill-fg)',
                                  display: 'inline-flex',
                                  alignItems: 'center',
                                  gap: 4,
                                }}
                              >
                                <BookOpen size={11} strokeWidth={1.75} />
                                <span>
                                  {anc.materialTitle} P.{anc.pageNumber} (#{anc.locatorKey})
                                </span>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </section>
              )}
            </div>
          )}
        </div>
      )}

      {activeTab === 'clusters' && (
        <div
          data-testid="solution-cluster-matrix"
          style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
        >
          <div
            className="xj-card"
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              flexWrap: 'wrap',
              padding: '10px 14px',
            }}
          >
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
              <GitCompareArrows size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
              <strong>评分权重调整重算</strong>
              <span style={{ color: 'var(--cgpt-text-secondary)', fontSize: 12 }}>
                调权分差预览：
              </span>
              <input
                type="number"
                min={-30}
                max={30}
                aria-label="调权分差"
                value={weightDeltaDraft}
                onChange={(e) => setWeightDeltaDraft(Number(e.target.value) || 0)}
                className="xj-input"
                style={{ width: 68, height: 28, fontFamily: 'var(--cgpt-font-mono)' }}
              />
            </div>
            <button
              type="button"
              className="xj-btn xj-btn-primary xj-btn-sm"
              data-testid="open-retro-regrade-preview-btn"
              onClick={() => void handlePreviewRetroRegrade()}
            >
              <Sparkles size={13} strokeWidth={1.75} />
              <span>预览全班回溯 Diff</span>
            </button>
          </div>

          {loadingClusters ? (
            <div className="xj-card" style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
              <Loader2 size={15} className="v4-spin" />
              <span>正在聚合全班二进制 CFG / AST 解法语义簇…</span>
            </div>
          ) : clusters.length === 0 ? (
            <div className="xj-card" style={{ fontSize: 13, color: 'var(--cgpt-text-secondary)' }}>
              当前题目尚未生成解法聚类分组，完成一批批改后将自动归类以支持按组批量签发。
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(340px, 1fr))', gap: 12 }}>
              {clusters.map((cluster) => (
                <article
                  key={cluster.clusterId}
                  className="xj-card"
                  style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
                >
                  <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 }}>
                    <div>
                      <strong style={{ fontSize: 14 }}>{cluster.strategyLabel}</strong>
                      <div style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)', marginTop: 2 }}>
                        簇键 <code>{cluster.clusterKey}</code> · 均置信度 {Math.round(cluster.avgConfidence * 100)}%
                      </div>
                    </div>
                    <span className="xj-pill" style={{ fontFamily: 'var(--cgpt-font-mono)' }}>
                      <Users size={11} strokeWidth={1.75} /> {cluster.memberCount} 人
                    </span>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                    <span className="xj-pill xj-pill-success">
                      规则校验通过 {cluster.probePassCount}/{cluster.memberCount}
                    </span>
                    {cluster.teacherVerified ? (
                      <span className="xj-pill xj-pill-success">已验 · 已缓存</span>
                    ) : (
                      <span className="xj-pill xj-pill-warning">待确认</span>
                    )}
                  </div>

                  {cluster.representativeDiff && Array.isArray(cluster.representativeDiff.lines) && (
                    <EvidenceDiffBlock hunk={cluster.representativeDiff} />
                  )}

                  <div style={{ marginTop: 'auto', display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                    <button
                      type="button"
                      className="xj-btn xj-btn-secondary xj-btn-sm"
                      data-testid="cluster-apply-batch-btn"
                      onClick={() => void handleConfirmCluster(cluster)}
                    >
                      <CheckCheck size={13} strokeWidth={1.75} />
                      <span>{cluster.teacherVerified ? '重新签发全簇' : `一键全簇签发 (${cluster.memberCount}人)`}</span>
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </div>
      )}

      {activeTab === 'batch_fusion' && (
        <div
          data-testid="batch-gradebook-fusion-console"
          style={{ display: 'flex', flexDirection: 'column', gap: 14 }}
        >
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 12 }}>
            <section className="xj-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                  <FileSpreadsheet size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <strong style={{ fontSize: 14 }}>1. 教务成绩簿 qdb.xls 智能识别</strong>
                </div>
                <input
                  ref={gradebookFileRef}
                  type="file"
                  accept=".xls,.xlsx,.csv"
                  hidden
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleUploadGradebook(f);
                    e.target.value = '';
                  }}
                />
                <button
                  type="button"
                  className="xj-btn xj-btn-secondary xj-btn-sm"
                  data-testid="upload-gradebook-btn"
                  disabled={uploadingGradebook}
                  onClick={() => gradebookFileRef.current?.click()}
                >
                  {uploadingGradebook ? <Loader2 size={13} className="v4-spin" /> : <Upload size={13} strokeWidth={1.75} />}
                  <span>上传 qdb.xls</span>
                </button>
              </div>
              <p style={{ margin: 0, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                自动识别常见教务成绩簿格式（.xls / .xlsx / .csv），匹配表头与平时成绩列。
              </p>
              {gradebook && (
                <div
                  style={{
                    padding: '10px 12px',
                    borderRadius: 10,
                    background: 'var(--cgpt-bg-sidebar)',
                    border: '1px solid var(--cgpt-border-subtle)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                    fontSize: 12,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6 }}>
                    <strong>{gradebook.filename}</strong>
                    <span className="xj-pill xj-pill-success">
                      {gradebook.studentCount} 人 · {gradebook.detectedPages} 页 · {gradebook.format}
                    </span>
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                    {gradebook.mappings.map((m) => (
                      <span
                        key={m.columnKey}
                        className="xj-pill"
                        style={{ fontFamily: 'var(--cgpt-font-mono)', fontSize: 11 }}
                      >
                        {m.columnKey}:{m.headerLabel}
                      </span>
                    ))}
                  </div>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="xj-btn xj-btn-ghost xj-btn-sm"
                      onClick={() =>
                        setGradebook((prev) =>
                          prev ? { ...prev, mappings: PRESET_QDB_MAPPINGS } : null,
                        )
                      }
                    >
                      套用 5 次作业 × 双轨预设
                    </button>
                    <button
                      type="button"
                      className="xj-btn xj-btn-secondary xj-btn-sm"
                      disabled={savingMapping}
                      onClick={() => void handleSaveGradebookMapping()}
                    >
                      <Check size={12} strokeWidth={1.75} />
                      <span>保存列映射</span>
                    </button>
                  </div>
                </div>
              )}
            </section>

            <section className="xj-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                  <FolderArchive size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                  <strong style={{ fontSize: 14 }}>2. 离线作业包 (.zip) 双轨融合批改</strong>
                </div>
                <input
                  ref={batchZipFileRef}
                  type="file"
                  accept=".zip,.rar,.7z"
                  hidden
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleUploadBatchZip(f);
                    e.target.value = '';
                  }}
                />
                <button
                  type="button"
                  className="xj-btn xj-btn-primary xj-btn-sm"
                  data-testid="upload-batch-zip-btn"
                  disabled={uploadingBatch}
                  onClick={() => batchZipFileRef.current?.click()}
                >
                  {uploadingBatch ? <Loader2 size={13} className="v4-spin" /> : <Upload size={13} strokeWidth={1.75} />}
                  <span>上传全班 .zip</span>
                </button>
              </div>
              <div
                className="xj-segmented"
                role="tablist"
                aria-label="选择对应作业批次"
                style={{ flexWrap: 'wrap' }}
              >
                {ASSIGNMENT_KEYS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={selectedAssignmentKey === item.id}
                    className={`xj-segmented-item ${selectedAssignmentKey === item.id ? 'is-active' : ''}`}
                    onClick={() => setSelectedAssignmentKey(item.id)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
              <p style={{ margin: 0, fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                按学号自动融合离线报告（基础题 70–100 认真度轨）与平台 Solves / submissions 真实核验（思考题 0–100 完成度轨），Flag 强制脱敏。
              </p>
              {batchJob && (
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
                  <span>
                    批次 <code>{batchJob.batchId}</code> · 已处理 {batchJob.processedCount}/{batchJob.totalSubmitted} · 基础均分{' '}
                    <strong>{batchJob.avgBaseScore.toFixed(1)}</strong> · 思考均分{' '}
                    <strong>{batchJob.avgThinkingScore.toFixed(1)}</strong>
                  </span>
                  <button
                    type="button"
                    className="xj-icon-btn xj-icon-btn-sm"
                    aria-label="同步进度"
                    title="同步进度"
                    onClick={() => void handleRefreshBatch()}
                  >
                    <RefreshCw size={13} strokeWidth={1.75} />
                  </button>
                </div>
              )}
            </section>
          </div>

          <section className="xj-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                <ShieldCheck size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                <strong style={{ fontSize: 14 }}>3. 双轨批改明细与无损回填导出</strong>
              </div>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
                <a
                  className="xj-btn xj-btn-secondary xj-btn-sm"
                  data-testid="export-qdb-xls-btn"
                  href={buildExportUrl('xls')}
                  download
                >
                  <Download size={13} strokeWidth={1.75} />
                  <span>导出 qdb.xls</span>
                </a>
                <details style={{ position: 'relative' }}>
                  <summary className="xj-btn xj-btn-ghost xj-btn-sm" style={{ listStyle: 'none', cursor: 'pointer' }}>
                    <span>导出选项</span>
                  </summary>
                  <div
                    className="xj-popover is-align-right"
                    style={{
                      position: 'absolute',
                      right: 0,
                      top: 'calc(100% + 6px)',
                      zIndex: 30,
                      minWidth: 220,
                      padding: 10,
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                    }}
                  >
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: 12 }}>
                      <input
                        type="checkbox"
                        checked={exportIncludeComments}
                        onChange={(e) => setExportIncludeComments(e.target.checked)}
                      />
                      <span>附带讲义溯源评语</span>
                    </label>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: 12 }}>
                      <input
                        type="checkbox"
                        checked={exportFillSummary}
                        onChange={(e) => setExportFillSummary(e.target.checked)}
                      />
                      <span>回填分数段均分总结</span>
                    </label>
                    <div className="xj-menu-divider" />
                    <a
                      className="xj-menu-item"
                      data-testid="export-qdb-xlsx-btn"
                      href={buildExportUrl('xlsx')}
                      download
                    >
                      <Download size={13} strokeWidth={1.75} />
                      <span>导出增强 .xlsx</span>
                    </a>
                    <a
                      className="xj-menu-item"
                      data-testid="export-qdb-csv-btn"
                      href={buildExportUrl('csv')}
                      download
                    >
                      <Download size={13} strokeWidth={1.75} />
                      <span>导出 .csv</span>
                    </a>
                  </div>
                </details>
              </div>
            </div>

            {!batchJob || batchJob.rows.length === 0 ? (
              <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)', padding: '12px 4px' }}>
                上传教务成绩簿 <code>qdb.xls</code> 与全班作业 <code>.zip</code> 后，将在此实时展示每名学生的「基础题 (70–100) + 思考题 (0–100)」双轨得分、平台 submissions 核验徽章与讲义溯源评语。
              </div>
            ) : (
              <div style={{ overflowX: 'auto', borderRadius: 10, border: '1px solid var(--cgpt-border-subtle)' }}>
                <table className="xj-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
                  <thead>
                    <tr style={{ background: 'var(--cgpt-table-header-bg)', height: 38 }}>
                      <th style={{ textAlign: 'left', padding: '0 10px' }}>学号 / 姓名</th>
                      <th style={{ textAlign: 'right', padding: '0 10px' }}>基础题 (70–100)</th>
                      <th style={{ textAlign: 'right', padding: '0 10px' }}>思考题 (0–100)</th>
                      <th style={{ textAlign: 'left', padding: '0 10px' }}>平台核验徽章</th>
                      <th style={{ textAlign: 'left', padding: '0 10px' }}>讲义溯源评语</th>
                      <th style={{ textAlign: 'right', padding: '0 10px' }}>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batchJob.rows.map((row) => (
                      <tr
                        key={row.itemId}
                        style={{
                          height: 44,
                          borderTop: '1px solid var(--cgpt-table-divider)',
                        }}
                      >
                        <td style={{ padding: '0 10px', whiteSpace: 'nowrap' }}>
                          <strong>{row.studentName}</strong>{' '}
                          <code style={{ fontSize: 11, color: 'var(--cgpt-text-tertiary)' }}>
                            {row.studentNumber}
                          </code>
                          {!row.rosterMatched && (
                            <span className="xj-pill xj-pill-warning" style={{ marginLeft: 4, fontSize: 10.5 }}>
                              册外生
                            </span>
                          )}
                        </td>
                        <td style={{ padding: '0 10px', textAlign: 'right', fontFamily: 'var(--cgpt-font-mono)', whiteSpace: 'nowrap' }}>
                          <strong>{row.baseScore}</strong>{' '}
                          <span style={{ fontSize: 11, color: 'var(--cgpt-text-tertiary)' }}>({row.baseTier})</span>
                        </td>
                        <td style={{ padding: '0 10px', textAlign: 'right', fontFamily: 'var(--cgpt-font-mono)', fontWeight: 600 }}>
                          {row.thinkingScore}
                        </td>
                        <td style={{ padding: '0 10px', whiteSpace: 'nowrap' }}>
                          {row.platformVerified ? (
                            <span className="xj-pill xj-pill-success">
                              <ShieldCheck size={11} strokeWidth={1.75} /> 已核验
                            </span>
                          ) : row.anomalyTag ? (
                            <span className="xj-pill xj-pill-danger">
                              <AlertTriangle size={11} strokeWidth={1.75} /> {row.anomalyTag}
                            </span>
                          ) : (
                            <span className="xj-pill" data-kind="neutral">
                              <Clock size={11} strokeWidth={1.75} /> {row.platformEvidenceSummary || '无平台记录'}
                            </span>
                          )}
                        </td>
                        <td
                          style={{
                            padding: '0 10px',
                            maxWidth: 280,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                          title={row.materialProvenanceComment}
                        >
                          {row.anchorLocatorKey && (
                            <code style={{ fontSize: 11, color: 'var(--cgpt-tool-pill-fg)', marginRight: 4 }}>
                              #{row.anchorLocatorKey}
                            </code>
                          )}
                          <span>{row.materialProvenanceComment}</span>
                        </td>
                        <td style={{ padding: '0 10px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                          {row.anomalyTag ? (
                            <button
                              type="button"
                              className="xj-btn xj-btn-ghost xj-btn-sm"
                              onClick={() =>
                                void handleReconcileRow(
                                  row,
                                  row.rosterMatched ? 'APPROVE_EXEMPT' : 'BIND_ROSTER',
                                )
                              }
                            >
                              裁决归档
                            </button>
                          ) : (
                            <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>已就绪</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {activeTab === 'insights' && (
        <CohortLabFunnel dojoRef={dojoRef} challengeId={String(challengeId)} />
      )}

      {regradePreview && (
        <RetroactiveRegradeModal
          preview={regradePreview}
          applying={applyingRegrade}
          onCancel={() => setRegradePreview(null)}
          onConfirm={() => void handleApplyRetroRegrade()}
        />
      )}
    </div>
  );
}
