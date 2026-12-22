export type DisclosurePolicyMode =
  | 'IMMEDIATE_COACHING'
  | 'POST_DEADLINE_RELEASE'
  | 'EXAM_SILENT';

export type RubricVersionStatus = 'DRAFT' | 'CALIBRATED' | 'PUBLISHED' | 'SUPERSEDED';

export type AssessmentStreamStageId =
  | 'snapshot_forensics'
  | 'deterministic_probe'
  | 'structural_diff'
  | 'pedagogical_ai';

export type AssessmentStreamStageState =
  | 'pending'
  | 'running'
  | 'completed'
  | 'degraded'
  | 'failed';

export type TriageBucketId =
  | 'high_confidence'
  | 'needs_manual_review'
  | 'security_anomaly'
  | 'student_regrade';

export type TriageBackendStatus =
  | 'TRIAGED_AUTO_FINAL'
  | 'NEEDS_TEACHER_REVIEW'
  | 'SECURITY_QUARANTINED'
  | 'APPEAL_OPEN'
  | 'FINAL_PUBLISHED'
  | 'DEGRADED_SYM_ONLY';

export type ProbeEngineId =
  | 'binary_cfg_diff'
  | 'binary_dynamic_runner'
  | 'signed_receipt_verifier'
  | 'fmtstr_error_vectorizer'
  | 'c_sandbox_pytest_asan'
  | 'c_valgrind_memcheck'
  | 'ast_security_linter'
  | 'web_sqli_forensics'
  | 'legacy_coding_adapter';

export type ScoringTrackMode = 'SINGLE_TRACK' | 'DUAL_TRACK';
export type DualTrackId = 'base' | 'thinking';
export type BaseTrackStatus =
  | 'VALID'
  | 'ABSENT'
  | 'MISMATCH'
  | 'TEMPLATE_ONLY'
  | 'EXEMPT_ALTERNATIVE_PROJECT';
export type BaseTrackDiligenceTier =
  | 'EXCELLENT'
  | 'GOOD'
  | 'SATISFACTORY'
  | 'MINIMAL'
  | 'NONE';
export type ThinkingTrackStatus =
  | 'VERIFIED_PASS'
  | 'PARTIAL'
  | 'NOT_SUBMITTED'
  | 'PLATFORM_CLAIM_MISMATCH';

export type AppealCategory =
  | 'equivalent_solution'
  | 'environment_diff'
  | 'criterion_question';

export type GradebookFormat = 'xls' | 'xlsx' | 'csv';

export type BatchPreflightAnomalyCode =
  | 'ASSIGNMENT_MISMATCH'
  | 'RAW_TEMPLATE_ONLY'
  | 'EXEMPT_ALTERNATIVE_PROJECT'
  | 'ROSTER_UNMATCHED_ORPHAN'
  | 'PLATFORM_CLAIM_MISMATCH'
  | 'ARCHIVE_CORRUPT'
  | 'MISSING_THINKING';

export const DUAL_TRACK_BOUNDS: Record<DualTrackId, { min: number; max: number }> = {
  base: { min: 70, max: 100 },
  thinking: { min: 0, max: 100 },
};

export interface MaterialChunkAnchor {
  anchorId: string;
  locatorKey: string;
  materialId: string;
  materialTitle: string;
  pageNumber: number;
  sectionHeading: string;
  blockType: string;
  studentDisclosable: boolean;
  excerptMarkdown: string;
  previewImageUrl?: string;
  playerAnchorRef?: string;
  referencedByChallengesCount?: number;
}

export interface AtomicBinaryCriterionSpec {
  abcId: string;
  statement: string;
  weight: number;
  requireEvidenceCitation: boolean;
  targetArtifactIds: string[];
  anchorIds: string[];
  misconceptionTagIfNotMet?: string | null;
}

export interface RubricCriterionSpec {
  criterionId: string;
  order: number;
  title: string;
  stage: 'basic' | 'advanced' | 'thinking' | 'process_audit';
  trackId?: DualTrackId;
  maxPoints: number;
  gradingMode: 'DETERMINISTIC_ONLY' | 'HYBRID_CORRIDOR' | 'AI_ANCHORED_WITH_HARD_GATE';
  deterministicProbeRefs: string[];
  scoreCorridor: {
    hardGateExpr: string;
    baseSymExpr: string;
    floorExpr: string;
    ceilingExpr: string;
    onHardGateFail: {
      floor: number;
      ceiling: number;
      quarantine: boolean;
      reasonCode?: string;
    };
  };
  atomicBinaryCriteria: AtomicBinaryCriterionSpec[];
  materialAnchors: MaterialChunkAnchor[];
  promptInjectionGuard: true;
}

export interface HarvestTargetArtifactSpec {
  id: string;
  relativePath: string;
  kind:
    | 'c_source'
    | 'python_source'
    | 'php_source'
    | 'pe_binary'
    | 'elf_binary'
    | 'payload_bytes'
    | 'inline_answer';
  required: boolean;
  mustDifferFromBaseline: boolean;
  maxBytes?: number;
}

export interface ReflectionPromptSpec {
  id: string;
  promptMarkdown: string;
  required: boolean;
  minChars?: number;
}

export interface DualTrackRubricSpec {
  trackId: DualTrackId;
  label: string;
  minScore: number;
  maxScore: number;
  weight: number;
  zeroWhenAbsent: boolean;
}

export interface HybridRubricDocument {
  rubricVersionId: string;
  rubricId: string;
  version: number;
  status: RubricVersionStatus;
  challengeId: number;
  totalPoints: number;
  scoringMode?: ScoringTrackMode;
  tracks?: DualTrackRubricSpec[];
  standardsDigestSha256: string;
  disclosurePolicy: DisclosurePolicyMode;
  studentRoot: string;
  harvestTargets: HarvestTargetArtifactSpec[];
  reflectionPrompts: ReflectionPromptSpec[];
  criteria: RubricCriterionSpec[];
}

export interface PreflightArtifactStatus {
  targetId: string;
  relativePath: string;
  state: 'ready_modified' | 'unmodified_baseline' | 'missing' | 'compile_error' | 'too_large';
  required?: boolean;
  sizeBytes?: number;
  sha256Short?: string;
  diffSummary?: string;
  compileDiagnostic?: string;
}

export interface WorkspacePreflightResponse {
  challengeId?: number | string;
  rubricVersionId?: string;
  studentRoot: string;
  disclosurePolicy: DisclosurePolicyMode;
  scoringMode?: ScoringTrackMode;
  supportsWorkspaceHarvest: boolean;
  supportsFlagFastTrack: boolean;
  artifacts: PreflightArtifactStatus[];
  reflectionPrompts: ReflectionPromptSpec[];
  latestRunId?: string | null;
}

export interface EvidenceDiffHunk {
  filePath: string;
  language: 'asm' | 'c' | 'python' | 'php' | 'text';
  addressOrLineStart: string;
  lines: Array<{ kind: 'context' | 'del' | 'add'; content: string }>;
}

export interface DiagnosticCriterionResult {
  criterionId: string;
  title: string;
  stage?: 'basic' | 'advanced' | 'thinking' | 'process_audit';
  trackId?: DualTrackId;
  awarded: number;
  maxPoints: number;
  corridor: { floor: number; sym: number; ceiling: number };
  probeStatus?: 'pass' | 'partial' | 'fail' | 'skipped';
  aiConfidence: number;
  rationale: string;
  evidenceDiffs: EvidenceDiffHunk[];
  materialProvenance: MaterialChunkAnchor[];
  regradeStatus?: 'none' | 'pending' | 'upheld' | 'adjusted';
  regradeDelta?: number;
  teacherComment?: string;
}

export interface DualTrackScoreEntry {
  trackId: DualTrackId;
  label: string;
  score: number;
  minScore: number;
  maxScore: number;
  status: BaseTrackStatus | ThinkingTrackStatus;
  tier?: BaseTrackDiligenceTier;
  platformVerified?: boolean;
  claimMismatch?: boolean;
  rationale: string;
}

export interface DualTrackScoreSummary {
  scoringMode: ScoringTrackMode;
  baseScore?: number;
  baseMin?: number;
  baseMax?: number;
  baseStatus?: BaseTrackStatus;
  baseTier?: BaseTrackDiligenceTier;
  baseRationale?: string;
  thinkingScore?: number;
  thinkingMin?: number;
  thinkingMax?: number;
  thinkingStatus?: ThinkingTrackStatus;
  thinkingRationale?: string;
  platformVerified?: boolean;
  platformClaimMismatch?: boolean;
  weightedTotal?: number;
  tracks?: DualTrackScoreEntry[];
}

export interface StudentDiagnosticReport {
  runId: string;
  attemptNumber: number;
  snapshotSha256: string;
  submittedAt: string;
  disclosurePolicy: DisclosurePolicyMode;
  isDisclosed: boolean;
  degradedSymOnly?: boolean;
  scoringMode?: ScoringTrackMode;
  dualTrack?: DualTrackScoreSummary;
  totalScore?: number;
  maxScore?: number;
  criteria?: DiagnosticCriterionResult[];
  verifiedFlag?: string;
  collectedArtifacts?: Array<{
    relativePath: string;
    sizeBytes?: number;
    sha256Short?: string;
  }>;
  triageStatus?: TriageBackendStatus;
  securityFlags?: string[];
}

export interface DiagnosticTutorAttachment {
  runId: string;
  criterionId: string;
  criterionTitle: string;
  awarded: number;
  maxPoints: number;
  redactedRationale: string;
  redactedDiffSnippet?: string;
  materialAnchor?: Pick<
    MaterialChunkAnchor,
    'anchorId' | 'locatorKey' | 'materialTitle' | 'pageNumber' | 'sectionHeading'
  >;
}

export interface GradingStageEventPayload {
  event:
    | 'grading.stage.updated'
    | 'grading.run.completed'
    | 'grading.run.degraded'
    | 'grading.run.quarantined';
  runId: string;
  attemptId?: string | number;
  fsmState: string;
  stageId: AssessmentStreamStageId;
  stageIndex: number;
  totalStages: number;
  state: AssessmentStreamStageState;
  label: string;
  progress: number;
  snapshotSha256?: string;
  partialMetrics?: {
    collectedFiles?: string[];
    probesCompleted?: number;
    probesTotal?: number;
  };
  report?: StudentDiagnosticReport;
  timestamp?: string;
}

export interface RegradeAppealRequest {
  criterionId: string;
  abcId?: string;
  category: AppealCategory;
  reason: string;
  attachDiff: boolean;
  snapshotSha256?: string;
}

export interface RegradeAppealResponse {
  appealId: string;
  runId: string;
  criterionId: string;
  status: 'OPEN' | 'UPHELD' | 'ADJUSTED';
  createdAt: string;
}

export interface SolutionClusterSummary {
  clusterId: string;
  clusterKey: string;
  strategyLabel: string;
  memberCount: number;
  probePassCount: number;
  avgConfidence: number;
  teacherVerified: boolean;
  representativeRunId: string;
  representativeDiff: EvidenceDiffHunk;
  needsTeacherDecision: boolean;
  runIds: string[];
}

export interface RetroactiveRegradeDiffItem {
  runId: string;
  studentName: string;
  clusterId?: string;
  beforeScore: number;
  afterScore: number;
  delta: number;
  crossedPassLine: 'none' | 'pass_gained' | 'pass_lost';
}

export interface ProcessTimelineEventItem {
  timestamp: string;
  kind: 'edit' | 'check' | 'snapshot' | 'tutor' | 'submit';
  label: string;
  detail?: string;
  passed?: boolean;
}

export interface ProcessTimelineSummary {
  runId: string;
  activeEditingDurationSec: number;
  verificationIterationCount: number;
  burstPasteRatio: number;
  tutorScaffoldingPattern:
    | 'INDEPENDENT_DEBUG'
    | 'SOCRATIC_BREAKTHROUGH'
    | 'ZERO_TELEMETRY_DIRECT_DROP';
  evidenceChainValid: boolean;
  events: ProcessTimelineEventItem[];
}

export interface DryRunPersonaResult {
  personaId: 'gold_standard' | 'partial_70' | 'adversarial_injection' | string;
  label: string;
  expectedMin: number;
  expectedMax: number;
  actualScore: number;
  confidence: number;
  passed: boolean;
  injectionAlertTriggered: boolean;
  rubricLeakDetected: boolean;
  matchedAnchorKeys: string[];
  securityAlerts: string[];
}

export interface MisconceptionHeatmapCell {
  criterionId: string;
  criterionTitle: string;
  anchorId: string;
  locatorKey: string;
  materialTitle: string;
  pageNumber: number;
  affectedStudents: number;
  totalStudents: number;
  missRate: number;
  misconceptionTag?: string;
}

export interface GradebookColumnSlot {
  colIndex: number;
  colLetter: string;
  headerLabel: string;
  assignmentKey?: string;
  trackId?: DualTrackId;
  weight?: number;
}

export interface GradebookRosterStudent {
  rowIndex: number;
  seqNo: number;
  studentId: string;
  studentName: string;
  className?: string;
  matchedUserId?: number | null;
  scores?: Record<string, number | null>;
}

export interface GradebookTemplateDocument {
  gradebookId: string;
  fileName: string;
  detectedFormat: GradebookFormat;
  rowCount: number;
  studentCount: number;
  hasRepeatedPageHeader: boolean;
  slots: GradebookColumnSlot[];
  students: GradebookRosterStudent[];
  uploadedAt: string;
}

export interface GradebookMappingPayload {
  gradebookId: string;
  slotBindings: Array<{
    colIndex: number;
    assignmentKey: string;
    trackId: DualTrackId;
    headerLabel?: string;
    weight?: number;
  }>;
  fillSummary?: boolean;
}

export interface GradebookExportOptions {
  format: GradebookFormat;
  includeComments?: boolean;
  fillSummary?: boolean;
}

export interface BatchImportItemSummary {
  batchItemId: string;
  studentId: string;
  studentName: string;
  rosterMatched: boolean;
  archiveName: string;
  extractedFileCount: number;
  platformSolved: boolean;
  dualTrack: DualTrackScoreSummary;
  anomalies: BatchPreflightAnomalyCode[];
  reconcileStatus: 'pending' | 'confirmed' | 'exempted' | 'reassigned';
  materialAnchors?: MaterialChunkAnchor[];
  runId?: string;
}

export interface OfflineGradingBatchSummary {
  batchId: string;
  dojoRef: string;
  assignmentKey: string;
  gradebookId?: string;
  archiveFileName: string;
  status: 'QUEUED' | 'EXTRACTING' | 'GRADING' | 'READY_FOR_REVIEW' | 'COMPLETED' | 'FAILED';
  totalStudents: number;
  processedCount: number;
  orphanCount: number;
  anomalyCount: number;
  avgBaseScore?: number;
  avgThinkingScore?: number;
  items: BatchImportItemSummary[];
  createdAt: string;
  updatedAt: string;
}

const FLAG_REDACTION_PATTERN = /(?:pwn\.college|aisecedu|flag|ctf)\{[^}\r\n]{1,256}\}/gi;

export function redactGradingFlags(raw: string): string {
  return String(raw || '').replace(FLAG_REDACTION_PATTERN, '[REDACTED_FLAG]');
}

export function normalizeDisclosurePolicy(raw?: string | null): DisclosurePolicyMode {
  const normalized = String(raw || '').trim().toUpperCase();
  if (normalized === 'EXAM_SILENT' || normalized === 'EXAM_SILENT_REDACTED') {
    return 'EXAM_SILENT';
  }
  if (normalized === 'POST_DEADLINE_RELEASE' || normalized === 'HOMEWORK_DEFERRED') {
    return 'POST_DEADLINE_RELEASE';
  }
  return 'IMMEDIATE_COACHING';
}

export function clampDualTrackScore(
  track: DualTrackId,
  rawScore: number,
  status?: BaseTrackStatus | ThinkingTrackStatus,
): number {
  const safe = Number.isFinite(rawScore) ? rawScore : 0;
  if (track === 'base') {
    if (status === 'ABSENT' || status === 'MISMATCH' || status === 'TEMPLATE_ONLY') {
      return 0;
    }
    const { min, max } = DUAL_TRACK_BOUNDS.base;
    return Math.round(Math.min(max, Math.max(min, safe)) * 10) / 10;
  }
  if (status === 'NOT_SUBMITTED') {
    return 0;
  }
  const { min, max } = DUAL_TRACK_BOUNDS.thinking;
  return Math.round(Math.min(max, Math.max(min, safe)) * 10) / 10;
}

export function mapFsmStateToStage(fsmState: string): {
  stageId: AssessmentStreamStageId;
  stageIndex: number;
} {
  const upper = String(fsmState || '').trim().toUpperCase();
  if (upper === 'QUEUED' || upper === 'HARVESTING_L2_L3') {
    return { stageId: 'snapshot_forensics', stageIndex: 1 };
  }
  if (upper === 'SANDBOX_VERIFYING' || upper === 'HARD_GATE_ONLY') {
    return { stageId: 'deterministic_probe', stageIndex: 2 };
  }
  if (upper === 'CANONICALIZING') {
    return { stageId: 'structural_diff', stageIndex: 3 };
  }
  return { stageId: 'pedagogical_ai', stageIndex: 4 };
}

export function mapTriageStatusToBucket(
  triageStatus: string,
  hasOpenAppeal = false,
): TriageBucketId {
  const upper = String(triageStatus || '').trim().toUpperCase();
  if (hasOpenAppeal || upper === 'APPEAL_OPEN' || upper === 'STUDENT_REGRADE') {
    return 'student_regrade';
  }
  if (upper === 'SECURITY_QUARANTINED' || upper === 'SECURITY_ANOMALY') {
    return 'security_anomaly';
  }
  if (upper === 'TRIAGED_AUTO_FINAL' || upper === 'HIGH_CONFIDENCE') {
    return 'high_confidence';
  }
  return 'needs_manual_review';
}

export function sanitizeExamSilentReport(report: StudentDiagnosticReport): StudentDiagnosticReport {
  if (report.disclosurePolicy !== 'EXAM_SILENT' && report.isDisclosed) {
    return report;
  }
  return {
    runId: report.runId,
    attemptNumber: report.attemptNumber,
    snapshotSha256: report.snapshotSha256,
    submittedAt: report.submittedAt,
    disclosurePolicy: report.disclosurePolicy,
    isDisclosed: false,
    collectedArtifacts: report.collectedArtifacts ? [...report.collectedArtifacts] : [],
  };
}

export function redactDiagnosticForTutor(
  report: StudentDiagnosticReport,
  criterion: DiagnosticCriterionResult,
  redactFn: (text: string) => string = redactGradingFlags,
): DiagnosticTutorAttachment {
  const firstDisclosableAnchor = (criterion.materialProvenance || []).find(
    (anchor) => anchor.studentDisclosable !== false,
  );
  const firstDiff = criterion.evidenceDiffs?.[0];
  const rawDiff = firstDiff
    ? `${firstDiff.filePath} @ ${firstDiff.addressOrLineStart}\n${firstDiff.lines
        .slice(0, 8)
        .map((line) => `${line.kind === 'add' ? '+' : line.kind === 'del' ? '-' : ' '} ${line.content}`)
        .join('\n')}`
    : undefined;

  return {
    runId: report.runId,
    criterionId: criterion.criterionId,
    criterionTitle: criterion.title,
    awarded: criterion.awarded,
    maxPoints: criterion.maxPoints,
    redactedRationale: redactFn(criterion.rationale || '').slice(0, 600),
    redactedDiffSnippet: rawDiff ? redactFn(rawDiff).slice(0, 600) : undefined,
    materialAnchor: firstDisclosableAnchor
      ? {
          anchorId: firstDisclosableAnchor.anchorId,
          locatorKey: firstDisclosableAnchor.locatorKey,
          materialTitle: firstDisclosableAnchor.materialTitle,
          pageNumber: firstDisclosableAnchor.pageNumber,
          sectionHeading: firstDisclosableAnchor.sectionHeading,
        }
      : undefined,
  };
}
