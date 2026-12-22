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
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Eye,
  FileCode2,
  Flag,
  FolderOpen,
  HelpCircle,
  Loader2,
  Lock,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  X,
} from 'lucide-react';
import {
  clampDualTrackScore,
  ESCAPE_LEVEL,
  mapFsmStateToStage,
  normalizeDisclosurePolicy,
  redactDiagnosticForTutor,
  redactGradingFlags,
  sanitizeExamSilentReport,
  XuanjiaSseClient,
  type AppealCategory,
  type AssessmentStreamStageId,
  type AssessmentStreamStageState,
  type DiagnosticCriterionResult,
  type DiagnosticTutorAttachment,
  type DisclosurePolicyMode,
  type DualTrackScoreSummary,
  type HarvestTargetArtifactSpec,
  type HybridRubricDocument,
  type MaterialChunkAnchor,
  type PreflightArtifactStatus,
  type ReflectionPromptSpec,
  type RuntimeEnv,
  type ScoringTrackMode,
  type StudentDiagnosticReport,
  type WorkspacePreflightResponse,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson, escStack, getCsrfNonce, shellBus } from '../shared/runtime.ts';

export interface GraderConsoleSpec {
  rubricVersionId?: string;
  disclosurePolicy: DisclosurePolicyMode;
  studentRoot: string;
  scoringMode?: ScoringTrackMode;
  supportsWorkspaceHarvest: boolean;
  supportsFlagFastTrack: boolean;
  harvestTargets: HarvestTargetArtifactSpec[];
  reflectionPrompts: HybridRubricDocument['reflectionPrompts'];
}

export interface GraderConsoleHandle {
  refreshPreflight: () => Promise<void>;
  triggerQuickAssess: (stepId?: string) => Promise<void>;
}

export interface GraderConsoleProps {
  itemId: string;
  challengeId?: string | number;
  attemptId?: string | number | null;
  containerId?: string | null;
  runtimeEnv: RuntimeEnv;
  isHighStakesExam?: boolean;
  readOnlyObserver?: boolean;
  studentRoot?: string;
  gradingSpec?: GraderConsoleSpec;
  onOpenDir?: (path: string) => void;
  onStudentRootResolved?: (root: string) => void;
  onVerifiedFlag?: (flag: string) => void;
  onSubmitFlag?: (flag: string) => Promise<{ ok: boolean; message?: string }> | void;
  onLocateMaterialAnchor?: (anchor: MaterialChunkAnchor) => void;
  onAskAiWithDiagnostic?: (ctx: DiagnosticTutorAttachment) => void;
  onGradingCompleted?: (report: StudentDiagnosticReport) => void;
}

interface StreamStageView {
  id: AssessmentStreamStageId;
  index: number;
  label: string;
  state: AssessmentStreamStageState;
}

const DEFAULT_STAGES: StreamStageView[] = [
  { id: 'snapshot_forensics', index: 1, label: '1. 采集作业文件', state: 'pending' },
  { id: 'deterministic_probe', index: 2, label: '2. 自动规则检测', state: 'pending' },
  { id: 'structural_diff', index: 3, label: '3. 结构比对', state: 'pending' },
  { id: 'pedagogical_ai', index: 4, label: '4. 智能诊断', state: 'pending' },
];

const ARTIFACT_STATUS_META: Record<
  PreflightArtifactStatus['state'],
  { label: string; tone: 'ready' | 'warn' | 'danger' | 'neutral' }
> = {
  ready_modified: { label: '已修改就绪', tone: 'ready' },
  unmodified_baseline: { label: '未修改基线', tone: 'warn' },
  missing: { label: '缺失', tone: 'danger' },
  compile_error: { label: '编译错误', tone: 'danger' },
  too_large: { label: '超出体积上限', tone: 'danger' },
};

const APPEAL_CATEGORIES: Array<{ id: AppealCategory; label: string }> = [
  { id: 'equivalent_solution', label: '等价解法未识别' },
  { id: 'environment_diff', label: '环境/工具差异' },
  { id: 'criterion_question', label: '得分细则疑问' },
];

const BASE_TIER_LABELS: Record<string, string> = {
  EXCELLENT: '卓越认真 (93–100)',
  GOOD: '良好扎实 (85–92)',
  SATISFACTORY: '合格完成 (78–84)',
  MINIMAL: '敷衍及格 (70–77)',
  NONE: '待核实',
};

function formatBytes(bytes?: number): string {
  if (!bytes || !Number.isFinite(bytes)) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export type ChallengeSubmissionMode = 'flag' | 'workspace_coding';

interface NormalizedPreflight extends WorkspacePreflightResponse {
  challengeSubmissionMode: ChallengeSubmissionMode;
}

function normalizePreflightPayload(
  raw: any,
  fallbackRoot: string,
  fallbackSpec?: GraderConsoleSpec,
  isHighStakesExam?: boolean,
): NormalizedPreflight {
  const src = raw?.data && typeof raw.data === 'object' ? raw.data : raw || {};
  const rawArtifacts = Array.isArray(src.artifacts)
    ? src.artifacts
    : Array.isArray(src.files)
      ? src.files
      : [];
  const artifacts: PreflightArtifactStatus[] =
    rawArtifacts.length > 0
      ? rawArtifacts.map((item: any, idx: number) => ({
          targetId: String(item.targetId || item.id || `art-${idx + 1}`),
          relativePath: String(item.relativePath || item.path || ''),
          state: (item.state || (item.exists ? 'ready_modified' : 'missing')) as PreflightArtifactStatus['state'],
          required: item.required !== undefined ? Boolean(item.required) : true,
          sizeBytes: typeof item.sizeBytes === 'number' ? item.sizeBytes : undefined,
          sha256Short: item.sha256Short ? String(item.sha256Short) : undefined,
          diffSummary: item.diffSummary ? String(item.diffSummary) : undefined,
          compileDiagnostic: item.compileDiagnostic ? String(item.compileDiagnostic) : undefined,
        }))
      : (fallbackSpec?.harvestTargets || []).map((t) => ({
          targetId: t.id,
          relativePath: t.relativePath,
          state: 'missing' as const,
          required: t.required,
        }));

  const rawPrompts = Array.isArray(src.reflectionPrompts)
    ? src.reflectionPrompts
    : fallbackSpec?.reflectionPrompts || [];
  const reflectionPrompts: ReflectionPromptSpec[] = rawPrompts.map((p: any, idx: number) => ({
    id: String(p.id || `prompt-${idx + 1}`),
    promptMarkdown: String(p.promptMarkdown || p.prompt_markdown || p.prompt || ''),
    required: Boolean(p.required),
    minChars: typeof p.minChars === 'number' ? p.minChars : typeof p.min_chars === 'number' ? p.min_chars : undefined,
  }));

  const disclosurePolicy = isHighStakesExam
    ? 'EXAM_SILENT'
    : normalizeDisclosurePolicy(src.disclosurePolicy || src.disclosure_policy || fallbackSpec?.disclosurePolicy);

  const rawSubMode = String(src.challengeSubmissionMode || src.challenge_submission_mode || '').toLowerCase();
  const supportsWorkspaceHarvest =
    rawSubMode === 'flag'
      ? false
      : rawSubMode === 'workspace_coding'
        ? true
        : src.supportsWorkspaceHarvest !== undefined
          ? Boolean(src.supportsWorkspaceHarvest)
          : Boolean(fallbackSpec?.supportsWorkspaceHarvest);
  const challengeSubmissionMode: ChallengeSubmissionMode = supportsWorkspaceHarvest ? 'workspace_coding' : 'flag';

  return {
    challengeId: src.challengeId ?? src.challenge_id,
    rubricVersionId: src.rubricVersionId || src.rubric_version_id || fallbackSpec?.rubricVersionId,
    studentRoot: String(src.studentRoot || src.student_root || fallbackSpec?.studentRoot || fallbackRoot || ''),
    disclosurePolicy,
    scoringMode: (src.scoringMode || src.scoring_mode || fallbackSpec?.scoringMode) as ScoringTrackMode | undefined,
    challengeSubmissionMode,
    supportsWorkspaceHarvest,
    supportsFlagFastTrack:
      src.supportsFlagFastTrack !== undefined
        ? Boolean(src.supportsFlagFastTrack)
        : fallbackSpec?.supportsFlagFastTrack !== false,
    artifacts,
    reflectionPrompts,
    latestRunId: src.latestRunId || src.latest_run_id || null,
  };
}

function normalizeReportPayload(raw: any, fallbackPolicy: DisclosurePolicyMode): StudentDiagnosticReport | null {
  const src = raw?.report || raw?.data || raw;
  if (!src || typeof src !== 'object' || (!src.runId && !src.run_id && !src.snapshotSha256 && !src.snapshot_sha256)) {
    return null;
  }
  const disclosurePolicy = normalizeDisclosurePolicy(
    src.disclosurePolicy || src.disclosure_policy || fallbackPolicy,
  );
  const isDisclosed =
    disclosurePolicy === 'EXAM_SILENT'
      ? false
      : src.isDisclosed !== undefined
        ? Boolean(src.isDisclosed)
        : src.is_disclosed !== undefined
          ? Boolean(src.is_disclosed)
          : true;

  const rawCriteria = Array.isArray(src.criteria) ? src.criteria : [];
  const criteria: DiagnosticCriterionResult[] = rawCriteria.map((c: any, idx: number) => ({
    criterionId: String(c.criterionId || c.criterion_id || `crit-${idx + 1}`),
    title: String(c.title || `评分维度 ${idx + 1}`),
    stage: c.stage,
    trackId: c.trackId || c.track_id,
    awarded: Number(c.awarded ?? c.score ?? 0),
    maxPoints: Number(c.maxPoints ?? c.max_points ?? c.maxScore ?? 0),
    corridor: {
      floor: Number(c.corridor?.floor ?? 0),
      sym: Number(c.corridor?.sym ?? c.awarded ?? 0),
      ceiling: Number(c.corridor?.ceiling ?? c.maxPoints ?? 0),
    },
    probeStatus: c.probeStatus || c.probe_status,
    aiConfidence: Number(c.aiConfidence ?? c.ai_confidence ?? 1),
    rationale: String(c.rationale || ''),
    evidenceDiffs: Array.isArray(c.evidenceDiffs || c.evidence_diffs) ? (c.evidenceDiffs || c.evidence_diffs) : [],
    materialProvenance: Array.isArray(c.materialProvenance || c.material_provenance)
      ? (c.materialProvenance || c.material_provenance).filter((a: any) => a && a.studentDisclosable !== false)
      : [],
    regradeStatus: c.regradeStatus || c.regrade_status || 'none',
    regradeDelta: typeof c.regradeDelta === 'number' ? c.regradeDelta : undefined,
    teacherComment: c.teacherComment ? String(c.teacherComment) : undefined,
  }));

  const rawDual = src.dualTrack || src.dual_track || src.trackScores || src.track_scores;
  let dualTrack: DualTrackScoreSummary | undefined;
  if (rawDual && typeof rawDual === 'object') {
    const baseStatus = rawDual.baseStatus || rawDual.base_status || 'VALID';
    const thinkingStatus = rawDual.thinkingStatus || rawDual.thinking_status;
    const rawBase = rawDual.baseScore ?? rawDual.base_score ?? rawDual.base?.score;
    const rawThinking = rawDual.thinkingScore ?? rawDual.thinking_score ?? rawDual.thinking?.score;
    dualTrack = {
      scoringMode: 'DUAL_TRACK',
      baseScore:
        rawBase !== undefined ? clampDualTrackScore('base', Number(rawBase), baseStatus) : undefined,
      baseMin: Number(rawDual.baseMin ?? 70),
      baseMax: Number(rawDual.baseMax ?? 100),
      baseStatus,
      baseTier: rawDual.baseTier || rawDual.base_tier,
      baseRationale: rawDual.baseRationale || rawDual.base_rationale || rawDual.base?.rationale,
      thinkingScore:
        rawThinking !== undefined
          ? clampDualTrackScore('thinking', Number(rawThinking), thinkingStatus)
          : undefined,
      thinkingMin: Number(rawDual.thinkingMin ?? 0),
      thinkingMax: Number(rawDual.thinkingMax ?? 100),
      thinkingStatus,
      thinkingRationale: rawDual.thinkingRationale || rawDual.thinking_rationale || rawDual.thinking?.rationale,
      platformVerified: Boolean(rawDual.platformVerified ?? rawDual.platform_verified),
      platformClaimMismatch: Boolean(rawDual.platformClaimMismatch ?? rawDual.platform_claim_mismatch),
      weightedTotal: typeof rawDual.weightedTotal === 'number' ? rawDual.weightedTotal : undefined,
    };
  }

  const report: StudentDiagnosticReport = {
    runId: String(src.runId || src.run_id || `grun_${Date.now()}`),
    attemptNumber: Number(src.attemptNumber ?? src.attempt_number ?? 1),
    snapshotSha256: String(src.snapshotSha256 || src.snapshot_sha256 || ''),
    submittedAt: String(src.submittedAt || src.submitted_at || new Date().toISOString()),
    disclosurePolicy,
    isDisclosed,
    degradedSymOnly: Boolean(src.degradedSymOnly ?? src.degraded_sym_only),
    scoringMode: (src.scoringMode || src.scoring_mode || (dualTrack ? 'DUAL_TRACK' : 'SINGLE_TRACK')) as ScoringTrackMode,
    dualTrack,
    totalScore: typeof src.totalScore === 'number' ? src.totalScore : typeof src.total_score === 'number' ? src.total_score : undefined,
    maxScore: typeof src.maxScore === 'number' ? src.maxScore : typeof src.max_score === 'number' ? src.max_score : undefined,
    criteria,
    verifiedFlag: typeof src.verifiedFlag === 'string' ? src.verifiedFlag : typeof src.flag === 'string' ? src.flag : undefined,
    collectedArtifacts: Array.isArray(src.collectedArtifacts || src.collected_artifacts)
      ? (src.collectedArtifacts || src.collected_artifacts)
      : undefined,
    triageStatus: src.triageStatus || src.triage_status,
    securityFlags: Array.isArray(src.securityFlags || src.security_flags) ? (src.securityFlags || src.security_flags) : undefined,
  };

  return disclosurePolicy === 'EXAM_SILENT' || !isDisclosed ? sanitizeExamSilentReport(report) : report;
}

export const GraderConsole = forwardRef<GraderConsoleHandle, GraderConsoleProps>(function GraderConsole(
  {
    itemId,
    challengeId,
    attemptId,
    containerId,
    runtimeEnv,
    isHighStakesExam = false,
    readOnlyObserver = false,
    studentRoot: initialStudentRoot,
    gradingSpec,
    onOpenDir,
    onStudentRootResolved,
    onVerifiedFlag,
    onSubmitFlag,
    onLocateMaterialAnchor,
    onAskAiWithDiagnostic,
    onGradingCompleted,
  },
  ref,
) {
  const defaultRoot = gradingSpec?.studentRoot || initialStudentRoot || (runtimeEnv === 'linux' ? '/home/hacker' : '');
  const [engineMode, setEngineMode] = useState<'workspace_ai' | 'flag_fast_track'>(() =>
    gradingSpec?.supportsWorkspaceHarvest ? 'workspace_ai' : 'flag_fast_track',
  );
  const [preflightLoading, setPreflightLoading] = useState(false);
  const [preflightError, setPreflightError] = useState<string | null>(null);
  const [preflight, setPreflight] = useState<NormalizedPreflight>(() =>
    normalizePreflightPayload({}, defaultRoot, gradingSpec, isHighStakesExam),
  );
  const [reflectionAnswers, setReflectionAnswers] = useState<Record<string, string>>({});
  const [flagHistory, setFlagHistory] = useState<Array<{ id: string; preview: string; ok: boolean; message: string; at: string }>>([]);

  const [streaming, setStreaming] = useState(false);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [streamProgress, setStreamProgress] = useState(0);
  const [streamLabel, setStreamLabel] = useState('');
  const [streamSnapshotSha, setStreamSnapshotSha] = useState('');
  const [stages, setStages] = useState<StreamStageView[]>(DEFAULT_STAGES);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const [report, setReport] = useState<StudentDiagnosticReport | null>(null);
  const [expandedAnchors, setExpandedAnchors] = useState<Record<string, boolean>>({});

  const [appealCriterionId, setAppealCriterionId] = useState<string | null>(null);
  const [appealCategory, setAppealCategory] = useState<AppealCategory>('equivalent_solution');
  const [appealReason, setAppealReason] = useState('');
  const [appealAttachDiff, setAppealAttachDiff] = useState(true);
  const [appealSubmitting, setAppealSubmitting] = useState(false);
  const [appealFeedback, setAppealFeedback] = useState<string | null>(null);

  const [flagDraft, setFlagDraft] = useState('');
  const [flagSubmitting, setFlagSubmitting] = useState(false);
  const [flagFeedback, setFlagFeedback] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);

  const sseRef = useRef<XuanjiaSseClient | null>(null);

  useEffect(() => {
    if (!sseRef.current) sseRef.current = new XuanjiaSseClient();
    return () => {
      sseRef.current?.cancelLocal();
    };
  }, []);

  const resolvedPolicy: DisclosurePolicyMode = isHighStakesExam
    ? 'EXAM_SILENT'
    : preflight.disclosurePolicy || gradingSpec?.disclosurePolicy || 'IMMEDIATE_COACHING';

  const loadPreflight = useCallback(async () => {
    setPreflightLoading(true);
    setPreflightError(null);
    const params = new URLSearchParams();
    if (challengeId !== undefined && String(challengeId).trim() !== '') {
      params.set('challengeId', String(challengeId));
    }
    params.set('itemId', itemId);
    if (containerId) params.set('containerId', containerId);

    let res = await apiJson<any>(`/pwncollege_api/v1/grading/workspace/preflight?${params.toString()}`);
    if (!res.ok && challengeId !== undefined && String(challengeId).trim() !== '') {
      res = await apiJson<any>(
        `/pwncollege_api/v1/grading/challenges/${encodeURIComponent(String(challengeId))}/preflight`,
      );
    }
    setPreflightLoading(false);

    if (res.ok && res.data) {
      const normalized = normalizePreflightPayload(res.data, defaultRoot, gradingSpec, isHighStakesExam);
      setPreflight(normalized);
      setEngineMode(normalized.supportsWorkspaceHarvest ? 'workspace_ai' : 'flag_fast_track');
      if (normalized.studentRoot) {
        onStudentRootResolved?.(normalized.studentRoot);
      }
      return;
    }

    const fallback = normalizePreflightPayload({}, defaultRoot, gradingSpec, isHighStakesExam);
    setPreflight(fallback);
    setEngineMode(fallback.supportsWorkspaceHarvest ? 'workspace_ai' : 'flag_fast_track');
    if (res.status !== 404 && fallback.supportsWorkspaceHarvest) {
      setPreflightError(res.data?.error || '目录检查暂未响应，可直接提交代码检查或提交 Flag。');
    }
  }, [challengeId, containerId, defaultRoot, gradingSpec, isHighStakesExam, itemId, onStudentRootResolved]);

  useEffect(() => {
    void loadPreflight();
  }, [loadPreflight]);

  const stopStream = useCallback(async () => {
    await sseRef.current?.fastStop({ runId: activeRunId });
    setStreaming(false);
    setStreamLabel('已取消本次检查。');
  }, [activeRunId]);

  useEffect(() => {
    if (!streaming) return;
    return escStack.push('grader-sse-stream', ESCAPE_LEVEL.ACTIVE_STREAM, () => {
      void stopStream();
      return true;
    });
  }, [stopStream, streaming]);

  useEffect(() => {
    if (!appealCriterionId) return;
    return escStack.push('grader-regrade-form', ESCAPE_LEVEL.INLINE_EDIT, () => {
      setAppealCriterionId(null);
      setAppealFeedback(null);
      return true;
    });
  }, [appealCriterionId]);

  const fetchRunReport = useCallback(
    async (runId: string) => {
      const res = await apiJson<any>(`/pwncollege_api/v1/grading/runs/${encodeURIComponent(runId)}`);
      if (!res.ok || !res.data) return null;
      const parsed = normalizeReportPayload(res.data, resolvedPolicy);
      if (parsed) {
        setReport(parsed);
        if (parsed.verifiedFlag && parsed.isDisclosed) {
          onVerifiedFlag?.(parsed.verifiedFlag);
        }
        onGradingCompleted?.(parsed);
      }
      return parsed;
    },
    [onGradingCompleted, onVerifiedFlag, resolvedPolicy],
  );

  const requiredArtifacts = useMemo(
    () => preflight.artifacts.filter((a) => a.required !== false),
    [preflight.artifacts],
  );

  const isBlankSubmissionBlocked = useMemo(() => {
    if (requiredArtifacts.length === 0) return false;
    return requiredArtifacts.every((a) => a.state === 'unmodified_baseline' || a.state === 'missing');
  }, [requiredArtifacts]);

  const missingRequiredReflection = useMemo(
    () =>
      preflight.reflectionPrompts.some((prompt) => {
        if (!prompt.required) return false;
        const val = (reflectionAnswers[prompt.id] || '').trim();
        return val.length < (prompt.minChars ?? 1);
      }),
    [preflight.reflectionPrompts, reflectionAnswers],
  );

  const applyStageProgress = useCallback(
    (stageId: AssessmentStreamStageId, state: AssessmentStreamStageState, progress: number, label: string) => {
      setStreamProgress(Math.max(0, Math.min(100, Math.round(progress))));
      if (label) setStreamLabel(label);
      setStages((prev) => {
        const targetIdx = prev.findIndex((s) => s.id === stageId);
        return prev.map((step, idx) => {
          if (idx < targetIdx) return { ...step, state: 'completed' };
          if (idx === targetIdx) return { ...step, state };
          return step;
        });
      });
    },
    [],
  );

  const handleStartWorkspaceGrading = useCallback(
    async (stepId?: string) => {
      if (readOnlyObserver || streaming) return;
      setSubmitError(null);
      setStreaming(true);
      setStages(
        DEFAULT_STAGES.map((s, idx) => ({
          ...s,
          state: idx === 0 ? 'running' : 'pending',
        })),
      );
      setStreamProgress(12);
      setStreamLabel('正在读取工作区代码文件…');
      setStreamSnapshotSha('');

      const targetAttempt = attemptId ?? itemId;
      const idempotencyKey = `grade-${itemId}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const res = await apiJson<any>(
        `/pwncollege_api/v1/grading/attempts/${encodeURIComponent(String(targetAttempt))}/submit`,
        {
          method: 'POST',
          body: {
            challengeId: challengeId !== undefined ? Number(challengeId) || challengeId : undefined,
            itemId,
            stepId,
            containerId: containerId || undefined,
            studentRoot: preflight.studentRoot || undefined,
            reflectionAnswers,
            idempotencyKey,
          },
        },
      );

      if (!res.ok || !res.data) {
        setStreaming(false);
        setStages((prev) => prev.map((s, idx) => (idx === 0 ? { ...s, state: 'failed' } : s)));
        setSubmitError(res.data?.error || '未能启动代码检查，请确认实训环境已就绪后重试。');
        return;
      }

      const payload = res.data?.data && typeof res.data.data === 'object' ? res.data.data : res.data;
      const runId = String(payload.runId || payload.run_id || `grun_${Date.now()}`);
      setActiveRunId(runId);

      shellBus.publish({
        type: 'grading.run.started',
        grading: {
          runId,
          challengeId,
          attemptId: targetAttempt,
          disclosurePolicy: resolvedPolicy,
        },
      });

      const immediateReport = normalizeReportPayload(payload, resolvedPolicy);
      if (immediateReport && !payload.sseUrl && !payload.sse_url) {
        setStages(DEFAULT_STAGES.map((s) => ({ ...s, state: 'completed' })));
        setStreamProgress(100);
        setStreamSnapshotSha(immediateReport.snapshotSha256);
        setStreamLabel('检查已完成');
        setStreaming(false);
        setReport(immediateReport);
        if (immediateReport.verifiedFlag && immediateReport.isDisclosed) {
          onVerifiedFlag?.(immediateReport.verifiedFlag);
        }
        onGradingCompleted?.(immediateReport);
        shellBus.publish({
          type: 'grading.run.completed',
          grading: {
            runId,
            challengeId,
            totalScore: immediateReport.totalScore,
            maxScore: immediateReport.maxScore,
            baseScore: immediateReport.dualTrack?.baseScore,
            thinkingScore: immediateReport.dualTrack?.thinkingScore,
            snapshotSha256: immediateReport.snapshotSha256,
            disclosurePolicy: immediateReport.disclosurePolicy,
          },
        });
        return;
      }

      const sseUrl = String(
        payload.sseUrl || payload.sse_url || `/pwncollege_api/v1/grading/runs/${encodeURIComponent(runId)}/stream`,
      );
      const client = sseRef.current || new XuanjiaSseClient();
      sseRef.current = client;

      let settledReport: StudentDiagnosticReport | null = null;
      await client.start({
        url: sseUrl,
        method: 'GET',
        csrfNonce: getCsrfNonce(),
        callbacks: {
          onEvent: (frame, parsed) => {
            if (!parsed) return;
            const evName = String(parsed.event || frame.event || '');
            const snap = String(parsed.snapshotSha256 || parsed.snapshot_sha256 || '');
            if (snap) setStreamSnapshotSha(snap);

            if (evName === 'grading.stage.updated' || parsed.stageId || parsed.fsmState) {
              const mapped = parsed.stageId
                ? { stageId: parsed.stageId as AssessmentStreamStageId, stageIndex: Number(parsed.stageIndex || 1) }
                : mapFsmStateToStage(String(parsed.fsmState || 'HARVESTING_L2_L3'));
              const st = (parsed.state || 'running') as AssessmentStreamStageState;
              const prog = Number(parsed.progress ?? mapped.stageIndex * 25);
              applyStageProgress(mapped.stageId, st, prog, String(parsed.label || '正在执行核验…'));
              shellBus.publish({
                type: 'grading.run.stage_changed',
                grading: {
                  runId,
                  challengeId,
                  stageId: mapped.stageId,
                  stageIndex: mapped.stageIndex,
                  progress: prog,
                  fsmState: parsed.fsmState,
                  snapshotSha256: snap || undefined,
                },
              });
            }

            if (
              evName === 'grading.run.completed' ||
              evName === 'grading.run.degraded' ||
              evName === 'grading.run.quarantined'
            ) {
              const parsedReport = normalizeReportPayload(parsed, resolvedPolicy);
              if (parsedReport) {
                settledReport = parsedReport;
                setReport(parsedReport);
                if (parsedReport.verifiedFlag && parsedReport.isDisclosed) {
                  onVerifiedFlag?.(parsedReport.verifiedFlag);
                }
                onGradingCompleted?.(parsedReport);
              }
              const terminalStageState: AssessmentStreamStageState =
                evName === 'grading.run.degraded'
                  ? 'degraded'
                  : evName === 'grading.run.quarantined'
                    ? 'failed'
                    : 'completed';
              setStages((prev) =>
                prev.map((s, idx) => ({
                  ...s,
                  state: idx === prev.length - 1 ? terminalStageState : 'completed',
                })),
              );
              setStreamProgress(100);
              setStreamLabel(
                evName === 'grading.run.degraded'
                  ? 'AI 评阅暂缓：已返回基础测试结果，后台将自动补评'
                  : evName === 'grading.run.quarantined'
                    ? '触发安全校验，已转教师复核'
                    : '代码检查与评分已完成',
              );
              shellBus.publish({
                type: evName as 'grading.run.completed' | 'grading.run.degraded' | 'grading.run.quarantined',
                grading: {
                  runId,
                  challengeId,
                  totalScore: settledReport?.totalScore,
                  maxScore: settledReport?.maxScore,
                  baseScore: settledReport?.dualTrack?.baseScore,
                  thinkingScore: settledReport?.dualTrack?.thinkingScore,
                  snapshotSha256: settledReport?.snapshotSha256 || snap || undefined,
                  disclosurePolicy: resolvedPolicy,
                },
              });
            }
          },
          onError: async () => {
            const fallbackReport = await fetchRunReport(runId);
            if (!fallbackReport) {
              setSubmitError('检查连接中断，请点击「刷新检查」或稍后重试。');
            }
          },
        },
      });

      if (!settledReport) {
        await fetchRunReport(runId);
      }
      setStreaming(false);
    },
    [
      applyStageProgress,
      attemptId,
      challengeId,
      containerId,
      fetchRunReport,
      itemId,
      onGradingCompleted,
      onVerifiedFlag,
      preflight.studentRoot,
      readOnlyObserver,
      reflectionAnswers,
      resolvedPolicy,
      streaming,
    ],
  );

  useImperativeHandle(
    ref,
    () => ({
      refreshPreflight: loadPreflight,
      triggerQuickAssess: async (stepId?: string) => {
        setEngineMode('workspace_ai');
        await handleStartWorkspaceGrading(stepId);
      },
    }),
    [handleStartWorkspaceGrading, loadPreflight],
  );

  const handleFlagSubmit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    const cleaned = flagDraft.trim();
    if (!cleaned || flagSubmitting || readOnlyObserver) return;
    const masked =
      cleaned.length > 18 ? `${cleaned.slice(0, 12)}…${cleaned.slice(-4)}` : cleaned;
    const nowLabel = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    const recordAttempt = (ok: boolean, message: string) => {
      setFlagHistory((prev) => [{ id: `${Date.now()}`, preview: masked, ok, message, at: nowLabel }, ...prev].slice(0, 5));
    };
    if (cleaned === 'pwn.college{practice}') {
      const msg = '这是练习模式 Flag，无法计入正式完成，请切换普通模式获取正式 Flag。';
      setFlagFeedback({ tone: 'error', text: msg });
      recordAttempt(false, msg);
      return;
    }
    setFlagSubmitting(true);
    setFlagFeedback(null);
    try {
      if (onSubmitFlag) {
        const result = await onSubmitFlag(cleaned);
        if (result && !result.ok) {
          const msg = result.message || 'Flag 不正确，请核对后重试。';
          setFlagFeedback({ tone: 'error', text: msg });
          recordAttempt(false, msg);
        } else {
          const msg = result?.message || 'Flag 验证通过，本题已标记完成。';
          setFlagFeedback({ tone: 'success', text: msg });
          recordAttempt(true, msg);
          setFlagDraft('');
        }
        return;
      }
      const isStageFlag = /^pwn\.college\{hw01\.(basic|thinking)\./.test(cleaned);
      const url = isStageFlag ? '/pwncollege_api/v1/workspace/environment/flags' : '/api/v1/challenges/attempt';
      const cid = Number(challengeId);
      const body = isStageFlag ? { challengeId: cid, submission: cleaned } : { challenge_id: cid, submission: cleaned };
      const res = await apiJson<any>(url, { method: 'POST', body });
      const data = res.data?.data || res.data;
      if (data?.status === 'correct' || data?.status === 'already_solved' || data?.status === 'stage_correct') {
        const msg = String(data.message || 'Flag 验证通过！');
        onVerifiedFlag?.(cleaned);
        setFlagFeedback({ tone: 'success', text: msg });
        recordAttempt(true, msg);
        setFlagDraft('');
      } else {
        const msg = String(data?.message || data?.error || 'Flag 不正确，请核对后重试。');
        setFlagFeedback({ tone: 'error', text: msg });
        recordAttempt(false, msg);
      }
    } finally {
      setFlagSubmitting(false);
    }
  };

  const handleSubmitAppeal = async (criterion: DiagnosticCriterionResult) => {
    if (!report || !appealReason.trim() || appealSubmitting || readOnlyObserver) return;
    setAppealSubmitting(true);
    setAppealFeedback(null);
    const res = await apiJson<any>(`/pwncollege_api/v1/grading/runs/${encodeURIComponent(report.runId)}/appeals`, {
      method: 'POST',
      body: {
        criterionId: criterion.criterionId,
        category: appealCategory,
        reason: appealReason.trim(),
        attachDiff: appealAttachDiff,
        snapshotSha256: report.snapshotSha256,
      },
    });
    setAppealSubmitting(false);
    if (!res.ok) {
      setAppealFeedback(res.data?.error || '申诉提交失败，请稍后重试。');
      return;
    }
    setReport((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        criteria: (prev.criteria || []).map((c) =>
          c.criterionId === criterion.criterionId ? { ...c, regradeStatus: 'pending' } : c,
        ),
      };
    });
    shellBus.publish({
      type: 'grading.appeal.submitted',
      grading: {
        runId: report.runId,
        challengeId,
        criterionId: criterion.criterionId,
        appealId: res.data?.appealId || res.data?.data?.appealId,
        snapshotSha256: report.snapshotSha256,
      },
    });
    setAppealCriterionId(null);
    setAppealReason('');
    setAppealFeedback(null);
  };

  const derivedDualTrack = useMemo<DualTrackScoreSummary | null>(() => {
    if (!report || !report.isDisclosed || report.disclosurePolicy === 'EXAM_SILENT') return null;
    if (report.dualTrack) return report.dualTrack;
    if (report.scoringMode !== 'DUAL_TRACK') return null;
    const criteria = report.criteria || [];
    const basicCriteria = criteria.filter((c) => c.trackId === 'base' || c.stage === 'basic');
    const thinkingCriteria = criteria.filter((c) => c.trackId === 'thinking' || c.stage === 'thinking');
    const baseMax = basicCriteria.reduce((acc, c) => acc + c.maxPoints, 0);
    const baseAwarded = basicCriteria.reduce((acc, c) => acc + c.awarded, 0);
    const thinkingMax = thinkingCriteria.reduce((acc, c) => acc + c.maxPoints, 0);
    const thinkingAwarded = thinkingCriteria.reduce((acc, c) => acc + c.awarded, 0);
    return {
      scoringMode: 'DUAL_TRACK',
      baseScore: baseMax > 0 ? clampDualTrackScore('base', (baseAwarded / baseMax) * 100, 'VALID') : 0,
      baseMin: 70,
      baseMax: 100,
      baseStatus: baseMax > 0 ? 'VALID' : 'ABSENT',
      thinkingScore:
        thinkingMax > 0
          ? clampDualTrackScore('thinking', (thinkingAwarded / thinkingMax) * 100, 'PARTIAL')
          : 0,
      thinkingMin: 0,
      thinkingMax: 100,
      thinkingStatus: thinkingAwarded > 0 ? 'PARTIAL' : 'NOT_SUBMITTED',
    };
  }, [report]);

  const totalScorePct =
    report && report.isDisclosed && typeof report.totalScore === 'number' && typeof report.maxScore === 'number' && report.maxScore > 0
      ? Math.max(0, Math.min(100, Math.round((report.totalScore / report.maxScore) * 100)))
      : 0;

  const isFlagOnly = !preflight.supportsWorkspaceHarvest;
  const effectiveEngineMode = isFlagOnly ? 'flag_fast_track' : engineMode;

  return (
    <div className="xj-grader-console" data-xj-autograding-root="student-grader" data-submission-mode={preflight.challengeSubmissionMode}>
      <div className="xj-grader-header">
        <div className="xj-grader-title">
          {isFlagOnly ? (
            <Flag size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
          ) : (
            <ShieldCheck size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
          )}
          <span>{isFlagOnly ? '提交 Flag' : '提交代码检查'}</span>
          {resolvedPolicy === 'EXAM_SILENT' && (
            <span className="xj-grader-status-pill is-warn" data-testid="grader-exam-silent-badge">
              <Lock size={11} strokeWidth={1.75} />
              考场静默
            </span>
          )}
          {readOnlyObserver && (
            <span className="xj-grader-status-pill is-warn" data-testid="grader-readonly-badge">
              <Eye size={11} strokeWidth={1.75} />
              只读快照
            </span>
          )}
        </div>

        {preflight.supportsWorkspaceHarvest && preflight.supportsFlagFastTrack && (
          <div className="xj-grader-engine-tabs" role="tablist" aria-label="提交方式切换">
            <button
              type="button"
              role="tab"
              aria-selected={effectiveEngineMode === 'workspace_ai'}
              data-testid="grader-engine-workspace"
              className="xj-grader-engine-tab"
              onClick={() => setEngineMode('workspace_ai')}
            >
              <FileCode2 size={12} strokeWidth={1.75} />
              <span>提交代码检查</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={effectiveEngineMode === 'flag_fast_track'}
              data-testid="grader-engine-flag"
              className="xj-grader-engine-tab"
              onClick={() => setEngineMode('flag_fast_track')}
            >
              <Flag size={12} strokeWidth={1.75} />
              <span>提交 Flag</span>
            </button>
          </div>
        )}
      </div>

      {effectiveEngineMode === 'flag_fast_track' ? (
        <div className="xj-grader-card" data-testid="grader-flag-fasttrack-panel">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <strong style={{ fontSize: 13 }}>提交 Flag</strong>
            <span style={{ fontSize: 12, color: 'rgba(236,236,236,0.72)' }}>
              完成实验任务后，将获得的 Flag 粘贴到下方即可验证通过。
            </span>
          </div>
          <form onSubmit={(ev) => void handleFlagSubmit(ev)} style={{ display: 'flex', gap: 6 }}>
            <input
              type="text"
              className="xj-input"
              data-testid="grader-flag-input"
              value={flagDraft}
              disabled={flagSubmitting || readOnlyObserver}
              onChange={(ev) => setFlagDraft(ev.target.value)}
              placeholder="输入实验获得的 Flag（如 pwn.college{...}）"
              aria-label="输入 Flag"
              style={{
                flex: 1,
                height: 34,
                background: 'var(--cgpt-obsidian-bg)',
                color: 'var(--cgpt-obsidian-text)',
                borderColor: 'var(--cgpt-obsidian-border)',
                fontFamily: 'var(--cgpt-font-mono)',
                fontSize: 12,
              }}
            />
            <button
              type="submit"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              data-testid="grader-flag-submit-btn"
              disabled={!flagDraft.trim() || flagSubmitting || readOnlyObserver}
              style={{
                height: 34,
                background:
                  !flagDraft.trim() || flagSubmitting || readOnlyObserver ? undefined : 'var(--cgpt-accent-brand)',
                color: !flagDraft.trim() || flagSubmitting || readOnlyObserver ? undefined : '#0d0d0d',
                borderColor: 'transparent',
                fontWeight: 600,
              }}
            >
              {flagSubmitting ? <Loader2 size={12} className="xj-spin" /> : <Flag size={12} strokeWidth={1.75} />}
              <span>{flagSubmitting ? '提交中…' : '提交 Flag'}</span>
            </button>
          </form>
          {flagFeedback && (
            <div
              role="status"
              data-testid="grader-flag-feedback"
              style={{
                fontSize: 12,
                color: flagFeedback.tone === 'success' ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-status-danger)',
              }}
            >
              {flagFeedback.text}
            </div>
          )}
          {flagHistory.length > 0 && (
            <div
              data-testid="grader-flag-history"
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
                marginTop: 4,
                paddingTop: 8,
                borderTop: '1px solid var(--cgpt-obsidian-border)',
              }}
            >
              <span style={{ fontSize: 11.5, color: 'rgba(236,236,236,0.68)' }}>最近提交记录</span>
              {flagHistory.map((entry) => (
                <div
                  key={entry.id}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    fontSize: 11.5,
                    color: 'rgba(236,236,236,0.84)',
                  }}
                >
                  <span style={{ fontFamily: 'var(--cgpt-font-mono)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {entry.preview}
                  </span>
                  <span
                    className={`xj-grader-status-pill ${entry.ok ? 'is-ready' : 'is-danger'}`}
                    style={{ flexShrink: 0 }}
                  >
                    {entry.ok ? '已通过' : '未通过'} · {entry.at}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : (
        <>
          <div className="xj-grader-card" data-testid="artifact-harvest-manifest">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <strong style={{ fontSize: 12.5, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <FileCode2 size={13} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                <span>待提交文件</span>
              </strong>
              <button
                type="button"
                className="xj-btn xj-btn-ghost xj-btn-sm"
                data-testid="grader-refresh-preflight-btn"
                disabled={preflightLoading || streaming}
                onClick={() => void loadPreflight()}
                style={{ height: 24, fontSize: 11.5, color: 'var(--cgpt-obsidian-text)' }}
              >
                <RefreshCw size={12} strokeWidth={1.75} className={preflightLoading ? 'xj-spin' : undefined} />
                <span>刷新检查</span>
              </button>
            </div>

            <div className="xj-grader-root-bar">
              <span className="xj-grader-root-path" title={preflight.studentRoot || '自动识别工作区目录'}>
                工作目录：{preflight.studentRoot || '自动识别'}
              </span>
              {preflight.studentRoot && onOpenDir && !readOnlyObserver && (
                <button
                  type="button"
                  className="xj-btn xj-btn-ghost xj-btn-sm"
                  data-testid="grader-open-dir-btn"
                  onClick={() => onOpenDir(preflight.studentRoot)}
                  style={{ height: 22, fontSize: 11, color: 'var(--cgpt-accent-brand)', paddingInline: 6 }}
                >
                  <FolderOpen size={11.5} strokeWidth={1.75} />
                  <span>打开目录</span>
                </button>
              )}
            </div>

            {preflightError && (
              <div style={{ fontSize: 11.5, color: 'var(--cgpt-status-warn)' }}>{preflightError}</div>
            )}

            {preflight.artifacts.length > 0 ? (
              <div className="xj-grader-artifact-list">
                {preflight.artifacts.map((art) => {
                  const meta = ARTIFACT_STATUS_META[art.state] || ARTIFACT_STATUS_META.missing;
                  return (
                    <div key={art.targetId} className="xj-grader-artifact-row">
                      <div className="xj-grader-artifact-meta">
                        <span className="xj-grader-artifact-name">{art.relativePath}</span>
                        <span className="xj-grader-artifact-sub">
                          {art.sizeBytes !== undefined ? formatBytes(art.sizeBytes) : '未检测到文件'}
                          {art.sha256Short ? ` · #${art.sha256Short}` : ''}
                          {art.diffSummary ? ` · ${art.diffSummary}` : ''}
                        </span>
                        {art.compileDiagnostic && (
                          <span style={{ fontSize: 11, color: 'var(--cgpt-status-danger)' }}>
                            {art.compileDiagnostic}
                          </span>
                        )}
                      </div>
                      <span className={`xj-grader-status-pill is-${meta.tone}`}>{meta.label}</span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div style={{ fontSize: 11.5, color: 'rgba(236,236,236,0.7)' }}>
                点击下方按钮将自动检查工作区中的作业文件并评分。
              </div>
            )}

            {isBlankSubmissionBlocked && (
              <div className="xj-grader-blank-guard" role="alert" data-testid="grader-blank-guard-alert">
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600 }}>
                  <AlertTriangle size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-warn)' }} />
                  <span>必需的作业文件尚未修改或缺失</span>
                </div>
                <div style={{ fontSize: 11.5, color: 'rgba(236,236,236,0.82)' }}>
                  请先在工作目录 <code>{preflight.studentRoot || '题目工作目录'}</code> 完成作答并保存，再点击「刷新检查」。
                </div>
                {preflight.studentRoot && onOpenDir && !readOnlyObserver && (
                  <div>
                    <button
                      type="button"
                      className="xj-btn xj-btn-secondary xj-btn-sm"
                      style={{ height: 24, fontSize: 11.5 }}
                      onClick={() => onOpenDir(preflight.studentRoot)}
                    >
                      <FolderOpen size={12} strokeWidth={1.75} />
                      <span>打开所在目录</span>
                    </button>
                  </div>
                )}
              </div>
            )}

            {preflight.reflectionPrompts.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {preflight.reflectionPrompts.map((prompt) => {
                  const val = reflectionAnswers[prompt.id] || '';
                  return (
                    <div key={prompt.id} className="xj-grader-reflection-box">
                      <label
                        htmlFor={`grader-reflection-${prompt.id}`}
                        style={{
                          fontSize: 12,
                          fontWeight: 600,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 6,
                        }}
                      >
                        <span>
                          思考题作答{prompt.required ? '（必答）' : '（选答）'}：{prompt.promptMarkdown}
                        </span>
                        {prompt.minChars ? (
                          <span style={{ fontSize: 11, fontWeight: 400, color: 'rgba(236,236,236,0.62)' }}>
                            {val.trim().length}/{prompt.minChars} 字
                          </span>
                        ) : null}
                      </label>
                      <textarea
                        id={`grader-reflection-${prompt.id}`}
                        data-testid={`grader-reflection-input-${prompt.id}`}
                        className="xj-grader-textarea"
                        disabled={readOnlyObserver || streaming}
                        value={val}
                        onChange={(ev) =>
                          setReflectionAnswers((prev) => ({ ...prev, [prompt.id]: ev.target.value }))
                        }
                        placeholder="请基于真实调试/编译结果阐述核心机理（无需额外上传 Word 报告）…"
                      />
                    </div>
                  );
                })}
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <span style={{ fontSize: 11, color: 'rgba(236,236,236,0.64)' }}>
                {resolvedPolicy === 'EXAM_SILENT'
                  ? '考场提交仅封存提交凭证，不展示分数与解析'
                  : resolvedPolicy === 'POST_DEADLINE_RELEASE'
                    ? '截止前仅校验基础编译，发布后解锁完整诊断'
                    : '自动检查工作区文件并评分'}
              </span>
              {streaming ? (
                <button
                  type="button"
                  className="xj-btn xj-btn-danger xj-btn-sm"
                  data-testid="grader-stop-stream-btn"
                  onClick={() => void stopStream()}
                >
                  <Square size={12} strokeWidth={1.75} />
                  <span>取消检查 (Esc)</span>
                </button>
              ) : (
                <button
                  type="button"
                  className="xj-btn xj-btn-secondary xj-btn-sm"
                  data-testid="grader-submit-snapshot-btn"
                  disabled={readOnlyObserver || isBlankSubmissionBlocked || missingRequiredReflection}
                  onClick={() => void handleStartWorkspaceGrading()}
                  style={{
                    background:
                      readOnlyObserver || isBlankSubmissionBlocked || missingRequiredReflection
                        ? undefined
                        : 'var(--cgpt-accent-brand)',
                    color:
                      readOnlyObserver || isBlankSubmissionBlocked || missingRequiredReflection
                        ? undefined
                        : '#0d0d0d',
                    borderColor: 'transparent',
                    fontWeight: 600,
                  }}
                >
                  <Play size={12} strokeWidth={1.75} />
                  <span>{report ? '重新检查并提交' : '检查并提交'}</span>
                </button>
              )}
            </div>

            {submitError && (
              <div role="alert" style={{ fontSize: 12, color: 'var(--cgpt-status-danger)' }}>
                {submitError}
              </div>
            )}
          </div>

          {(streaming || activeRunId) && (
            <div
              className="xj-grader-stepper"
              data-testid="streaming-assessment-stepper"
              role="status"
              aria-live="polite"
              aria-busy={streaming}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <span style={{ fontSize: 12, fontWeight: 600 }}>
                  {streamLabel || '正在检查代码…'}
                </span>
                <span
                  style={{
                    fontSize: 11,
                    fontFamily: 'var(--cgpt-font-mono)',
                    color: 'rgba(236,236,236,0.72)',
                    fontVariantNumeric: 'tabular-nums',
                  }}
                >
                  {streamProgress}%{streamSnapshotSha ? ` · #${streamSnapshotSha.slice(0, 10)}` : ''}
                </span>
              </div>
              <div className="xj-grader-progress-track">
                <div className="xj-grader-progress-fill" style={{ width: `${streamProgress}%` }} />
              </div>
              <div className="xj-grader-step-list">
                {stages.map((st) => (
                  <div
                    key={st.id}
                    className="xj-grader-step"
                    data-stage-id={st.id}
                    data-stage-state={st.state}
                  >
                    {st.state === 'running' ? (
                      <Loader2 size={12.5} strokeWidth={1.75} className="xj-spin" style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                    ) : st.state === 'completed' ? (
                      <CheckCircle2 size={12.5} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                    ) : st.state === 'failed' ? (
                      <ShieldAlert size={12.5} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-danger)' }} />
                    ) : st.state === 'degraded' ? (
                      <AlertTriangle size={12.5} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-warn)' }} />
                    ) : (
                      <span
                        style={{
                          width: 8,
                          height: 8,
                          borderRadius: 'var(--cgpt-radius-pill)',
                          background: 'rgba(255,255,255,0.22)',
                          flexShrink: 0,
                        }}
                      />
                    )}
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {st.label}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {report && (report.disclosurePolicy === 'EXAM_SILENT' || !report.isDisclosed) && (
            <div className="xj-exam-silent-card" data-testid="exam-silent-receipt-card" role="region" aria-label="考场静默封存凭证">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <Lock size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-warn)' }} />
                  <span>
                    {report.disclosurePolicy === 'EXAM_SILENT'
                      ? '考场提交已封存'
                      : '作业快照已封存（截止签发后解锁成绩与诊断）'}
                  </span>
                </strong>
                <span className="xj-grader-status-pill is-warn">第 {report.attemptNumber} 次封存</span>
              </div>
              <div style={{ fontSize: 12, fontFamily: 'var(--cgpt-font-mono)', color: 'rgba(236,236,236,0.86)' }}>
                <div>快照 SHA-256：{report.snapshotSha256 || '待生成'}</div>
                <div>封存时间：{report.submittedAt}</div>
              </div>
              {report.collectedArtifacts && report.collectedArtifacts.length > 0 && (
                <div className="xj-grader-artifact-list">
                  {report.collectedArtifacts.map((item, idx) => (
                    <div key={`${item.relativePath}-${idx}`} className="xj-grader-artifact-row">
                      <span className="xj-grader-artifact-name">{item.relativePath}</span>
                      <span className="xj-grader-artifact-sub">
                        {formatBytes(item.sizeBytes)}
                        {item.sha256Short ? ` · #${item.sha256Short}` : ''}
                      </span>
                    </div>
                  ))}
                </div>
              )}
              <div style={{ fontSize: 11.5, color: 'rgba(236,236,236,0.72)' }}>
                依据当前披露策略，本界面不展示任何分数、探针明细或讲义定位，成绩将在教师统一复核后发布。
              </div>
            </div>
          )}

          {report && report.isDisclosed && report.disclosurePolicy !== 'EXAM_SILENT' && (
            <div className="xj-grader-card" data-testid="diagnostic-assessment-card">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                <div style={{ display: 'inline-flex', alignItems: 'baseline', gap: 8 }}>
                  <span style={{ fontSize: 12, color: 'rgba(236,236,236,0.72)' }}>综合得分</span>
                  <strong style={{ fontSize: 22, fontVariantNumeric: 'tabular-nums' }}>
                    {report.totalScore ?? 0}
                    <span style={{ fontSize: 13, fontWeight: 500, color: 'rgba(236,236,236,0.64)' }}>
                      {' '}
                      / {report.maxScore ?? 100}
                    </span>
                  </strong>
                </div>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  {report.degradedSymOnly && (
                    <span className="xj-grader-status-pill is-warn">确定性保底分 · 后台补评中</span>
                  )}
                  <span
                    className="xj-grader-status-pill is-neutral"
                    style={{ fontFamily: 'var(--cgpt-font-mono)' }}
                  >
                    #{report.snapshotSha256 ? report.snapshotSha256.slice(0, 10) : report.runId.slice(0, 10)} · v
                    {report.attemptNumber}
                  </span>
                </div>
              </div>

              <div className="xj-grader-progress-track">
                <div className="xj-grader-progress-fill" style={{ width: `${totalScorePct}%` }} />
              </div>

              {derivedDualTrack && (
                <div className="xj-dual-track-grid" data-testid="dual-track-score-card">
                  <div className="xj-dual-track-card">
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                      <span className="xj-track-badge-base">基础题 (70–100)</span>
                      <span style={{ fontSize: 11, color: 'rgba(236,236,236,0.68)' }}>
                        {derivedDualTrack.baseTier
                          ? BASE_TIER_LABELS[derivedDualTrack.baseTier] || derivedDualTrack.baseTier
                          : derivedDualTrack.baseStatus === 'ABSENT'
                            ? '缺交 (0)'
                            : '认真度评分'}
                      </span>
                    </div>
                    <div className="xj-dual-track-score" data-testid="dual-track-base-score">
                      {derivedDualTrack.baseScore ?? 0}
                      <span style={{ fontSize: 11.5, fontWeight: 400, color: 'rgba(236,236,236,0.6)' }}>
                        {' '}
                        / {derivedDualTrack.baseMax ?? 100}
                      </span>
                    </div>
                    {derivedDualTrack.baseRationale && (
                      <div style={{ fontSize: 11.5, color: 'rgba(236,236,236,0.78)' }}>
                        {derivedDualTrack.baseRationale}
                      </div>
                    )}
                  </div>

                  <div className="xj-dual-track-card">
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                      <span className="xj-track-badge-thinking">思考题 (0–100)</span>
                      <span style={{ fontSize: 11, color: 'rgba(236,236,236,0.68)' }}>
                        {derivedDualTrack.platformClaimMismatch
                          ? '平台核验不符'
                          : derivedDualTrack.platformVerified
                            ? '系统已核验'
                            : derivedDualTrack.thinkingStatus === 'NOT_SUBMITTED'
                              ? '未提交 (0)'
                              : '完成度评分'}
                      </span>
                    </div>
                    <div className="xj-dual-track-score" data-testid="dual-track-thinking-score">
                      {derivedDualTrack.thinkingScore ?? 0}
                      <span style={{ fontSize: 11.5, fontWeight: 400, color: 'rgba(236,236,236,0.6)' }}>
                        {' '}
                        / {derivedDualTrack.thinkingMax ?? 100}
                      </span>
                    </div>
                    {derivedDualTrack.thinkingRationale && (
                      <div style={{ fontSize: 11.5, color: 'rgba(236,236,236,0.78)' }}>
                        {derivedDualTrack.thinkingRationale}
                      </div>
                    )}
                  </div>
                </div>
              )}

              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {(report.criteria || []).map((criterion) => {
                  const isFull = criterion.awarded >= criterion.maxPoints;
                  const probeTone =
                    criterion.probeStatus === 'pass'
                      ? 'ready'
                      : criterion.probeStatus === 'fail'
                        ? 'danger'
                        : criterion.probeStatus === 'partial'
                          ? 'warn'
                          : 'neutral';
                  const probeLabel =
                    criterion.probeStatus === 'pass'
                      ? '通过'
                      : criterion.probeStatus === 'fail'
                        ? '未通过'
                        : criterion.probeStatus === 'partial'
                          ? '部分通过'
                          : '智能评判';
                  const disclosableAnchors = (criterion.materialProvenance || []).filter(
                    (a) => a.studentDisclosable !== false,
                  );
                  const appealOpen = appealCriterionId === criterion.criterionId;

                  return (
                    <div key={criterion.criterionId} className="xj-criterion-row">
                      <div className="xj-criterion-head">
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                          {isFull ? (
                            <CheckCircle2 size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                          ) : (
                            <AlertTriangle size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-warn)' }} />
                          )}
                          <strong style={{ fontSize: 12.5 }}>{criterion.title}</strong>
                          <span className={`xj-grader-status-pill is-${probeTone}`}>{probeLabel}</span>
                          {criterion.regradeStatus === 'pending' && (
                            <span className="xj-grader-status-pill is-warn" data-testid="regrade-status-pending">
                              复核中
                            </span>
                          )}
                        </div>

                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                          <span
                            style={{
                              fontFamily: 'var(--cgpt-font-mono)',
                              fontWeight: 600,
                              fontVariantNumeric: 'tabular-nums',
                            }}
                          >
                            {criterion.awarded} / {criterion.maxPoints}
                          </span>
                          {!readOnlyObserver && (
                            <button
                              type="button"
                              className="xj-btn xj-btn-ghost xj-btn-sm"
                              aria-expanded={appealOpen}
                              data-testid={`criterion-appeal-btn-${criterion.criterionId}`}
                              onClick={() => {
                                setAppealCriterionId(appealOpen ? null : criterion.criterionId);
                                setAppealFeedback(null);
                              }}
                              style={{ height: 22, paddingInline: 6, fontSize: 11, color: 'rgba(236,236,236,0.82)' }}
                            >
                              <HelpCircle size={11.5} strokeWidth={1.75} />
                              <span>有疑问?</span>
                            </button>
                          )}
                        </div>
                      </div>

                      {criterion.rationale && (
                        <div style={{ fontSize: 12, color: 'rgba(236,236,236,0.86)' }}>
                          {redactGradingFlags(criterion.rationale)}
                        </div>
                      )}

                      {criterion.evidenceDiffs.length > 0 && (
                        <div data-testid="evidence-diff-viewer" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                          {criterion.evidenceDiffs.map((hunk, hIdx) => (
                            <div key={`${hunk.filePath}-${hIdx}`} className="xj-evidence-diff">
                              <div className="xj-evidence-diff-head">
                                <span>
                                  {hunk.filePath} @ {hunk.addressOrLineStart}
                                </span>
                                <span>{hunk.language.toUpperCase()}</span>
                              </div>
                              <div>
                                {hunk.lines.map((line, lIdx) => (
                                  <div
                                    key={lIdx}
                                    className={`xj-diff-line is-${line.kind}`}
                                  >
                                    {line.kind === 'add' ? '+ ' : line.kind === 'del' ? '- ' : '  '}
                                    {redactGradingFlags(line.content)}
                                  </div>
                                ))}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}

                      {disclosableAnchors.length > 0 && (
                        <div className="xj-material-provenance" data-testid="material-provenance-card">
                          <div
                            style={{
                              fontSize: 11,
                              fontWeight: 600,
                              color: 'var(--cgpt-tool-pill-fg)',
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 5,
                            }}
                          >
                            <BookOpen size={12} strokeWidth={1.75} />
                            <span>关联课程讲义</span>
                          </div>
                          {disclosableAnchors.map((anchor) => {
                            const key = `${criterion.criterionId}:${anchor.anchorId}`;
                            const isExpanded = Boolean(expandedAnchors[key]);
                            return (
                              <div key={anchor.anchorId} style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                                <div
                                  style={{
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'space-between',
                                    gap: 6,
                                    flexWrap: 'wrap',
                                  }}
                                >
                                  <span style={{ fontSize: 12, fontWeight: 500 }}>
                                    《{anchor.materialTitle}》P.{anchor.pageNumber} · {anchor.sectionHeading}
                                  </span>
                                  <span
                                    style={{
                                      fontSize: 10.5,
                                      fontFamily: 'var(--cgpt-font-mono)',
                                      color: 'rgba(236,236,236,0.62)',
                                    }}
                                  >
                                    #{anchor.locatorKey}
                                  </span>
                                </div>
                                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                                  <button
                                    type="button"
                                    className="xj-btn xj-btn-ghost xj-btn-sm"
                                    aria-expanded={isExpanded}
                                    data-testid={`material-excerpt-toggle-${anchor.anchorId}`}
                                    onClick={() =>
                                      setExpandedAnchors((prev) => ({ ...prev, [key]: !prev[key] }))
                                    }
                                    style={{ height: 22, paddingInline: 6, fontSize: 11.5, color: 'var(--cgpt-obsidian-text)' }}
                                  >
                                    {isExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                                    <span>{isExpanded ? '收起讲义原文' : '展开讲义原文切片'}</span>
                                  </button>
                                  {onLocateMaterialAnchor && (
                                    <button
                                      type="button"
                                      className="xj-btn xj-btn-ghost xj-btn-sm"
                                      onClick={() => onLocateMaterialAnchor(anchor)}
                                      style={{ height: 22, paddingInline: 6, fontSize: 11.5, color: 'var(--cgpt-tool-pill-fg)' }}
                                    >
                                      <span>左侧阅读区定位</span>
                                    </button>
                                  )}
                                  {onAskAiWithDiagnostic && !readOnlyObserver && (
                                    <button
                                      type="button"
                                      className="xj-btn xj-btn-secondary xj-btn-sm"
                                      data-testid={`ask-tutor-diagnostic-${criterion.criterionId}`}
                                      onClick={() =>
                                        onAskAiWithDiagnostic(
                                          redactDiagnosticForTutor(report, {
                                            ...criterion,
                                            materialProvenance: [anchor],
                                          }),
                                        )
                                      }
                                      style={{ height: 24, fontSize: 11.5 }}
                                    >
                                      <Sparkles size={11.5} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                                      <span>带着诊断问 AI 助教</span>
                                    </button>
                                  )}
                                </div>
                                {isExpanded && (
                                  <div className="xj-material-provenance-excerpt">
                                    {anchor.excerptMarkdown || '该页讲义切片已绑定至本评分项。'}
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}

                      {disclosableAnchors.length === 0 && !isFull && onAskAiWithDiagnostic && !readOnlyObserver && (
                        <div>
                          <button
                            type="button"
                            className="xj-btn xj-btn-secondary xj-btn-sm"
                            data-testid={`ask-tutor-diagnostic-${criterion.criterionId}`}
                            onClick={() => onAskAiWithDiagnostic(redactDiagnosticForTutor(report, criterion))}
                            style={{ height: 24, fontSize: 11.5 }}
                          >
                            <Sparkles size={11.5} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                            <span>带着诊断问 AI 助教</span>
                          </button>
                        </div>
                      )}

                      {appealOpen && (
                        <div
                          className="xj-regrade-form"
                          role="region"
                          aria-label={`针对 ${criterion.title} 发起精准申诉`}
                          data-testid="pinpointed-regrade-form"
                        >
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                            <strong style={{ fontSize: 12 }}>提交评分复核</strong>
                            <button
                              type="button"
                              className="xj-icon-btn xj-icon-btn-sm"
                              aria-label="关闭申诉表单"
                              onClick={() => setAppealCriterionId(null)}
                              style={{ color: 'var(--cgpt-obsidian-text)' }}
                            >
                              <X size={13} strokeWidth={1.75} />
                            </button>
                          </div>

                          <div
                            className="xj-regrade-radios"
                            role="radiogroup"
                            aria-label="申诉类型"
                          >
                            {APPEAL_CATEGORIES.map((cat) => (
                              <button
                                key={cat.id}
                                type="button"
                                role="radio"
                                aria-checked={appealCategory === cat.id}
                                className="xj-regrade-radio"
                                onClick={() => setAppealCategory(cat.id)}
                              >
                                {cat.label}
                              </button>
                            ))}
                          </div>

                          <textarea
                            className="xj-grader-textarea"
                            data-testid="regrade-reason-input"
                            value={appealReason}
                            onChange={(ev) => setAppealReason(ev.target.value)}
                            placeholder="请简要说明你的解法依据或环境差异，教师将对照本次提交记录复核…"
                          />

                          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11.5 }}>
                            <input
                              type="checkbox"
                              checked={appealAttachDiff}
                              onChange={(ev) => setAppealAttachDiff(ev.target.checked)}
                            />
                            <span>随复核附带当前代码差异对比</span>
                          </label>

                          {appealFeedback && (
                            <div style={{ fontSize: 11.5, color: 'var(--cgpt-status-danger)' }}>{appealFeedback}</div>
                          )}

                          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
                            <button
                              type="button"
                              className="xj-btn xj-btn-ghost xj-btn-sm"
                              onClick={() => setAppealCriterionId(null)}
                              style={{ color: 'var(--cgpt-obsidian-text)' }}
                            >
                              取消 (Esc)
                            </button>
                            <button
                              type="button"
                              className="xj-btn xj-btn-secondary xj-btn-sm"
                              data-testid="regrade-submit-btn"
                              disabled={!appealReason.trim() || appealSubmitting}
                              onClick={() => void handleSubmitAppeal(criterion)}
                            >
                              {appealSubmitting ? <Loader2 size={12} className="xj-spin" /> : null}
                              <span>提交复核申请</span>
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
});
