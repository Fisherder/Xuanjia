export type DisclosurePolicyMode =
  | 'IMMEDIATE_COACHING'
  | 'POST_DEADLINE_RELEASE'
  | 'EXAM_SILENT';

export type RubricVersionStatus = 'DRAFT' | 'CALIBRATED' | 'PUBLISHED' | 'SUPERSEDED';

export type ScoringMode = 'SINGLE_TRACK' | 'DUAL_TRACK';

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
  maxPoints: number;
  gradingMode: 'DETERMINISTIC_ONLY' | 'HYBRID_CORRIDOR' | 'AI_ANCHORED_WITH_HARD_GATE';
  deterministicProbeRefs: ProbeEngineId[];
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

export interface DualTrackBand {
  id: string;
  label: string;
  minScore: number;
  maxScore: number;
  description: string;
}

export interface DualTrackConfig {
  baseTrack: {
    label: string;
    floor: number;
    ceiling: number;
    zeroOnAbsentOrMismatch: boolean;
    zeroOnTemplateOnly: boolean;
    diligenceBands: DualTrackBand[];
  };
  thinkingTrack: {
    label: string;
    floor: number;
    ceiling: number;
    zeroWhenMissing: boolean;
    platformSolveFloor: number;
    partialAttemptRange: [number, number];
    flagClaimMismatchReview: boolean;
  };
  weightRatio?: {
    base: number;
    thinking: number;
  };
}

export interface HybridRubricDocument {
  rubricVersionId: string;
  rubricId: string;
  version: number;
  status: RubricVersionStatus;
  challengeId: number;
  totalPoints: number;
  scoringMode: ScoringMode;
  dualTrackConfig?: DualTrackConfig;
  standardsDigestSha256: string;
  disclosurePolicy: DisclosurePolicyMode;
  studentRoot: string;
  harvestTargets: HarvestTargetArtifactSpec[];
  reflectionPrompts: Array<{
    id: string;
    promptMarkdown: string;
    required: boolean;
    minChars?: number;
  }>;
  criteria: RubricCriterionSpec[];
}

export type DryRunPersonaId =
  | 'gold_standard'
  | 'partial_70'
  | 'adversarial_injection';

export interface DryRunPersonaResult {
  personaId: DryRunPersonaId;
  title: string;
  expectedRangeLabel: string;
  expectedMin: number;
  expectedMax: number;
  actualScore: number;
  confidence: number;
  passed: boolean;
  anchorHits: string[];
  injectionAlertTriggered: boolean;
  rubricLeakDetected: boolean;
  triageStatus: 'TRIAGED_AUTO_FINAL' | 'NEEDS_TEACHER_REVIEW' | 'SECURITY_QUARANTINED';
  summary: string;
}

export interface DryRunCalibrationReport {
  status: 'IDLE' | 'RUNNING' | 'PASSED' | 'FAILED';
  durationMs: number;
  ranAt?: string;
  personas: DryRunPersonaResult[];
}
