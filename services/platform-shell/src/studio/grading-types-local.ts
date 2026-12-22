import type {
  AssessmentStreamStageId,
  DiagnosticCriterionResult,
  DisclosurePolicyMode,
  EvidenceDiffHunk,
  MaterialChunkAnchor as KernelMaterialChunkAnchor,
  ProbeEngineId,
  RetroactiveRegradeDiffItem,
  RubricVersionStatus,
  ScoringTrackMode,
  SolutionClusterSummary as KernelSolutionClusterSummary,
  TriageBucketId,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';

export type {
  AssessmentStreamStageId,
  DiagnosticCriterionResult,
  DisclosurePolicyMode,
  EvidenceDiffHunk,
  ProbeEngineId,
  RetroactiveRegradeDiffItem,
  RubricVersionStatus,
  TriageBucketId,
};

export type ScoringMode = ScoringTrackMode;

export interface MaterialChunkAnchor extends KernelMaterialChunkAnchor {
  conceptTags?: string[];
  misconceptionTags?: string[];
}

export interface TrackScoreDetail {
  track: 'base' | 'thinking';
  score: number;
  maxScore: number;
  status: 'GRADED' | 'ABSENT' | 'MISMATCH' | 'TEMPLATE_ONLY' | 'PLATFORM_CLAIM_MISMATCH' | 'EXEMPT';
  tierLabel?: string;
  rationale: string;
}

export interface TriageRunItem {
  runId: string;
  attemptId?: string;
  studentId: number | string;
  studentName: string;
  studentNumber?: string;
  challengeId: number;
  challengeTitle?: string;
  bucket: TriageBucketId;
  triageStatus: 'TRIAGED_AUTO_FINAL' | 'NEEDS_TEACHER_REVIEW' | 'SECURITY_QUARANTINED' | 'APPEAL_OPEN' | 'FINAL_PUBLISHED';
  scoringMode?: ScoringMode;
  totalScore: number;
  maxScore: number;
  baseTrackScore?: number;
  thinkingTrackScore?: number;
  confidence: number;
  maxDivergence?: number;
  snapshotSha256: string;
  submittedAt: string;
  clusterId?: string;
  clusterLabel?: string;
  novelSolution?: boolean;
  securityFlags: string[];
  appealReason?: string;
  appealCriterionId?: string;
  criteria: DiagnosticCriterionResult[];
  materialAnchors?: MaterialChunkAnchor[];
}

export interface SolutionClusterSummary extends KernelSolutionClusterSummary {
  suggestedScore?: number;
  maxScore?: number;
}

export interface RetroactiveRegradePreview {
  rubricVersionId: string;
  affectedCount: number;
  avgBefore: number;
  avgAfter: number;
  passBefore: number;
  passAfter: number;
  items: RetroactiveRegradeDiffItem[];
}

export interface ProcessTimelineEvent {
  timestamp: string;
  kind: 'workspace_start' | 'file_save' | 'probe_check' | 'tutor_turn' | 'snapshot_submit';
  title: string;
  detail: string;
  checkPassed?: boolean;
  fileDeltaLines?: number;
}

export interface ProcessTimelinePayload {
  runId: string;
  studentName: string;
  snapshotSha256: string;
  activeEditingDurationSec: number;
  verificationIterationCount: number;
  burstPasteRatio: number;
  tutorScaffoldingPattern:
    | 'INDEPENDENT_DEBUG'
    | 'SOCRATIC_BREAKTHROUGH'
    | 'ZERO_TELEMETRY_DIRECT_DROP';
  evidenceChainValid: boolean;
  checkCurve: Array<{ attempt: number; passedCount: number; totalCount: number; label: string }>;
  events: ProcessTimelineEvent[];
}

export interface GradebookColumnMapping {
  columnKey: string;
  headerLabel: string;
  assignmentKey: string;
  track: 'base' | 'thinking';
  weight?: number;
}

export interface GradebookTemplateSummary {
  gradebookId: string;
  filename: string;
  format: 'html_xls' | 'biff8_xls' | 'xlsx' | 'csv';
  studentCount: number;
  detectedPages: number;
  availableColumns: string[];
  mappings: GradebookColumnMapping[];
  uploadedAt: string;
}

export interface BatchStudentFusionRow {
  itemId: string;
  studentNumber: string;
  studentName: string;
  rosterMatched: boolean;
  assignmentKey: string;
  baseScore: number;
  baseTier: string;
  baseStatus: TrackScoreDetail['status'];
  thinkingScore: number;
  thinkingStatus: TrackScoreDetail['status'];
  platformVerified: boolean;
  platformEvidenceSummary: string;
  anomalyTag?:
    | 'ASSIGNMENT_MISMATCH'
    | 'RAW_TEMPLATE_ONLY'
    | 'PLATFORM_CLAIM_MISMATCH'
    | 'ROSTER_UNMATCHED_ORPHANS'
    | 'EXEMPT_ALTERNATIVE_PROJECT'
    | null;
  materialProvenanceComment: string;
  anchorLocatorKey?: string;
}

export interface BatchImportJobSummary {
  batchId: string;
  filename: string;
  assignmentKey: string;
  status: 'IDLE' | 'PROCESSING' | 'COMPLETED' | 'FAILED';
  totalSubmitted: number;
  processedCount: number;
  matchedRosterCount: number;
  anomalyCount: number;
  orphanCount: number;
  avgBaseScore: number;
  avgThinkingScore: number;
  rows: BatchStudentFusionRow[];
}

export interface RubricMaterialHeatmapCell {
  criterionId: string;
  criterionTitle: string;
  anchorId: string;
  locatorKey: string;
  materialTitle: string;
  pageNumber: number;
  missCount: number;
  totalCount: number;
  missRate: number;
  topMisconception: string;
}
