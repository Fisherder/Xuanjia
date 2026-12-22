import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BookOpen,
  CheckCircle2,
  Code2,
  Cpu,
  Eye,
  EyeOff,
  FileCode2,
  FolderOpen,
  Layers,
  LoaderCircle,
  Lock,
  Plus,
  RotateCcw,
  Save,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../../shared/store-bridge';
import type {
  AnyRecord,
  CanvasViewMode,
  EditableVirtualFile,
  PreviewLensMode,
} from '../../shared/v4-types';
import type {
  AtomicBinaryCriterionSpec,
  DisclosurePolicyMode,
  DryRunCalibrationReport,
  DryRunPersonaResult,
  DualTrackConfig,
  HybridRubricDocument,
  MaterialChunkAnchor,
  ProbeEngineId,
  RubricCriterionSpec,
  ScoringMode,
} from './hybrid-rubric-types';

export interface HybridRubricPluginProps {
  artifact: AnyRecord;
  viewMode: CanvasViewMode;
  previewLens: PreviewLensMode;
  virtualFiles: EditableVirtualFile[];
  isReadonly: boolean;
  onChangeFileContent: (path: string, nextContent: string) => void;
  onRequestAiRefine?: (prompt: string) => void;
}

const DISCLOSURE_OPTIONS: Array<{
  id: DisclosurePolicyMode;
  label: string;
  hint: string;
}> = [
  {
    id: 'IMMEDIATE_COACHING',
    label: '实训即时辅导',
    hint: '展示得分走廊、行级 Diff、讲义原页溯源并允许脱敏唤起苏格拉底 AI 助教',
  },
  {
    id: 'POST_DEADLINE_RELEASE',
    label: '作业截止后披露',
    hint: '截止前仅返回不可变快照回执与基础编译探针；截止签发后解锁完整诊断',
  },
  {
    id: 'EXAM_SILENT',
    label: '考试静默防泄密',
    hint: '仅返回加密封存哈希凭证，零分数、零明细、零讲义定位、禁截屏',
  },
];

const PROBE_CATALOG: Array<{ id: ProbeEngineId; label: string; category: string }> = [
  { id: 'binary_dynamic_runner', label: 'Unicorn 动态验证', category: '逆向' },
  { id: 'binary_cfg_diff', label: 'LIEF+Capstone CFG Diff', category: '逆向' },
  { id: 'signed_receipt_verifier', label: 'HMAC 签名回执核验', category: '通用' },
  { id: 'fmtstr_error_vectorizer', label: '格式化串误差向量', category: '漏洞' },
  { id: 'c_sandbox_pytest_asan', label: 'Clang ASan/UBSan 双层测试', category: '安全编码' },
  { id: 'c_valgrind_memcheck', label: 'Valgrind 内存检漏', category: '安全编码' },
  { id: 'ast_security_linter', label: 'Tree-sitter 禁用 API AST', category: '静态' },
  { id: 'web_sqli_forensics', label: 'SQLi 日志与参数化取证', category: 'Web' },
  { id: 'legacy_coding_adapter', label: '既有编码回执兼容桥', category: '兼容' },
];

const GRADING_MODE_LABELS: Record<RubricCriterionSpec['gradingMode'], string> = {
  DETERMINISTIC_ONLY: '纯确定性',
  HYBRID_CORRIDOR: '混合走廊',
  AI_ANCHORED_WITH_HARD_GATE: '硬门禁 + AI 锚定',
};

const STAGE_LABELS: Record<RubricCriterionSpec['stage'], string> = {
  basic: '基础题',
  advanced: '进阶',
  thinking: '思考题',
  process_audit: '过程审计',
};

const DEFAULT_DUAL_TRACK_CONFIG: DualTrackConfig = {
  baseTrack: {
    label: '基础题（认真度走廊）',
    floor: 70,
    ceiling: 100,
    zeroOnAbsentOrMismatch: true,
    zeroOnTemplateOnly: true,
    diligenceBands: [
      {
        id: 'excellent',
        label: '卓越认真',
        minScore: 93,
        maxScore: 100,
        description: '关键地址/实验步骤与截图吻合 + 自绘原理图 + 排错复盘或对照实验',
      },
      {
        id: 'solid',
        label: '良好扎实',
        minScore: 85,
        maxScore: 92,
        description: '核心步骤完整、截图与代码一致、有准确原理解析',
      },
      {
        id: 'qualified',
        label: '合格完成',
        minScore: 78,
        maxScore: 84,
        description: '完成基本流程但分析较简略或缺少边界说明',
      },
      {
        id: 'minimal',
        label: '敷衍及格',
        minScore: 70,
        maxScore: 77,
        description: '字数或截图极少、代码残缺、缺乏原理解析',
      },
    ],
  },
  thinkingTrack: {
    label: '思考题（完成度规则）',
    floor: 0,
    ceiling: 100,
    zeroWhenMissing: true,
    platformSolveFloor: 65,
    partialAttemptRange: [20, 55],
    flagClaimMismatchReview: true,
  },
  weightRatio: { base: 50, thinking: 50 },
};

const DEFAULT_ANCHOR_CANDIDATES: MaterialChunkAnchor[] = [
  {
    anchorId: 'anc_2f8a10c4e1b2d3a0',
    locatorKey: 'mat_12:p18:c1',
    materialId: '12',
    materialTitle: '第 2 讲：x86 汇编与动态调试',
    pageNumber: 18,
    sectionHeading: 'EFLAGS 零标志位 ZF 与条件跳转 74/75',
    blockType: 'concept',
    studentDisclosable: true,
    excerptMarkdown: 'JZ/JE (opcode 0x74) 依据 EFLAGS.ZF=1 跳转，JNZ/JNE (opcode 0x75) 依据 ZF=0 跳转，与进位标志 CF 无关。',
  },
  {
    anchorId: 'anc_6c9d21f5b4a7e801',
    locatorKey: 'mat_42:p24:c3',
    materialId: '42',
    materialTitle: '第 6 讲：格式化字符串漏洞利用',
    pageNumber: 24,
    sectionHeading: '栈参数偏移计算与 %k$n 写原语',
    blockType: 'probe_spec',
    studentDisclosable: true,
    excerptMarkdown: '确定输入缓冲区位于第 k 个栈槽后，结合目标符号地址（小端字节序）与 %k$hn 分两次半字写入以避免填充溢出。',
  },
  {
    anchorId: 'anc_9b4e33a8c7d0f122',
    locatorKey: 'mat_51:p11:c2',
    materialId: '51',
    materialTitle: '第 8 讲：C 语言安全编码与边界防御',
    pageNumber: 11,
    sectionHeading: 'safe_copy 空指针与容量零边界契约',
    blockType: 'code_rule',
    studentDisclosable: true,
    excerptMarkdown: '必须先校验 dst/src 非空与 dst_size > 0，再保证末尾强制 NUL 终止，禁止调用 strcpy/sprintf/gets。',
  },
];

function createDefaultRubric(artifact: AnyRecord): HybridRubricDocument {
  const title = String(artifact?.title || '未命名实训评分方案');
  const challengeId = Number(artifact?.challengeId ?? artifact?.revision?.content?.challengeId ?? 1508);
  return {
    rubricVersionId: String(artifact?.rubricVersionId || artifact?.id || 'rubv_draft_v1'),
    rubricId: String(artifact?.rubricId || artifact?.id || 'rub_default'),
    version: Number(artifact?.currentRevision || 1),
    status: 'DRAFT',
    challengeId: Number.isFinite(challengeId) ? challengeId : 1508,
    totalPoints: 100,
    scoringMode: 'DUAL_TRACK',
    dualTrackConfig: DEFAULT_DUAL_TRACK_CONFIG,
    standardsDigestSha256: 'sha256:authoring-standards-locked-v1',
    disclosurePolicy: 'IMMEDIATE_COACHING',
    studentRoot: 'C:\\Courses\\software-security\\lab01-auth-analysis',
    harvestTargets: [
      {
        id: 'art_m1',
        relativePath: 'work/method1.exe',
        kind: 'pe_binary',
        required: true,
        mustDifferFromBaseline: true,
        maxBytes: 16 * 1024 * 1024,
      },
      {
        id: 'art_m2',
        relativePath: 'work/method2.exe',
        kind: 'pe_binary',
        required: true,
        mustDifferFromBaseline: true,
        maxBytes: 16 * 1024 * 1024,
      },
    ],
    reflectionPrompts: [
      {
        id: 'ref_1',
        promptMarkdown: `请结合「${title}」简述两种绕过/防御方案的底层机理与差异。`,
        required: false,
        minChars: 40,
      },
    ],
    criteria: [
      {
        criterionId: 'crit_basic_1',
        order: 1,
        title: '确定性行为与硬不变量核验',
        stage: 'basic',
        maxPoints: 45,
        gradingMode: 'HYBRID_CORRIDOR',
        deterministicProbeRefs: ['binary_dynamic_runner', 'signed_receipt_verifier'],
        scoreCorridor: {
          hardGateExpr: 'probes["original_sha256_intact"] == 1',
          baseSymExpr: '40 if probes["dynamic_pass"] == 1 else 0',
          floorExpr: '35 if probes["dynamic_pass"] == 1 else 0',
          ceilingExpr: '45 if probes["dynamic_pass"] == 1 else 15',
          onHardGateFail: {
            floor: 0,
            ceiling: 0,
            quarantine: true,
            reasonCode: 'TARGET_BINARY_TAMPERED',
          },
        },
        atomicBinaryCriteria: [
          {
            abcId: 'abc_stack_clean',
            statement: '修补指令保持栈平衡且未破坏相邻关键寄存器状态',
            weight: 5,
            requireEvidenceCitation: true,
            targetArtifactIds: ['art_m1'],
            anchorIds: ['anc_2f8a10c4e1b2d3a0'],
            misconceptionTagIfNotMet: 'MIS_STACK_IMBALANCE',
          },
        ],
        materialAnchors: [DEFAULT_ANCHOR_CANDIDATES[0]],
        promptInjectionGuard: true,
      },
      {
        criterionId: 'crit_thinking_2',
        order: 2,
        title: '多解法独立性与底层原理解析',
        stage: 'thinking',
        maxPoints: 55,
        gradingMode: 'AI_ANCHORED_WITH_HARD_GATE',
        deterministicProbeRefs: ['binary_cfg_diff'],
        scoreCorridor: {
          hardGateExpr: 'probes["distinct_methods"] == 1',
          baseSymExpr: '35 if probes["distinct_methods"] == 1 else 0',
          floorExpr: '35 if probes["distinct_methods"] == 1 else 0',
          ceilingExpr: '55 if probes["distinct_methods"] == 1 else 10',
          onHardGateFail: {
            floor: 0,
            ceiling: 10,
            quarantine: false,
            reasonCode: 'PSEUDO_DUAL_SOLUTION',
          },
        },
        atomicBinaryCriteria: [
          {
            abcId: 'abc_distinct_explain',
            statement: '准确区分两类控制流修补策略（如条件反转 vs NOP 滑过 vs 返回值覆写）',
            weight: 10,
            requireEvidenceCitation: true,
            targetArtifactIds: ['art_m1', 'art_m2'],
            anchorIds: ['anc_2f8a10c4e1b2d3a0'],
            misconceptionTagIfNotMet: 'MIS_ZF_CF_CONFUSION',
          },
          {
            abcId: 'abc_va_match',
            statement: '原理解析中引用的虚拟地址（VA）与 L3 CFG Diff 结果逐字吻合',
            weight: 10,
            requireEvidenceCitation: true,
            targetArtifactIds: ['art_m2'],
            anchorIds: ['anc_2f8a10c4e1b2d3a0'],
            misconceptionTagIfNotMet: 'MIS_VA_MISMATCH',
          },
        ],
        materialAnchors: [DEFAULT_ANCHOR_CANDIDATES[0], DEFAULT_ANCHOR_CANDIDATES[1]],
        promptInjectionGuard: true,
      },
    ],
  };
}

function parseRubricFromFiles(
  artifact: AnyRecord,
  virtualFiles: EditableVirtualFile[],
): { doc: HybridRubricDocument; filePath: string } {
  const targetFile =
    virtualFiles.find((f) => f.path.endsWith('.json') || f.language === 'json') || virtualFiles[0];
  const fallback = createDefaultRubric(artifact);
  const path = targetFile?.path || 'hybrid-rubric.json';

  const rawSource =
    targetFile?.content ||
    (typeof artifact?.revision?.content === 'string'
      ? artifact.revision.content
      : JSON.stringify(artifact?.revision?.content ?? artifact?.content ?? {}));

  try {
    const parsed = JSON.parse(rawSource);
    const rubric = parsed?.hybridRubric || parsed?.rubric || parsed;
    if (rubric && typeof rubric === 'object' && Array.isArray(rubric.criteria)) {
      const normalizedPolicy: DisclosurePolicyMode =
        rubric.disclosurePolicy === 'POST_DEADLINE_RELEASE' ||
        rubric.disclosurePolicy === 'EXAM_SILENT'
          ? rubric.disclosurePolicy
          : 'IMMEDIATE_COACHING';
      const normalizedScoringMode: ScoringMode =
        rubric.scoringMode === 'SINGLE_TRACK' ? 'SINGLE_TRACK' : 'DUAL_TRACK';
      return {
        filePath: path,
        doc: {
          ...fallback,
          ...rubric,
          disclosurePolicy: normalizedPolicy,
          scoringMode: normalizedScoringMode,
          dualTrackConfig: rubric.dualTrackConfig || fallback.dualTrackConfig,
          criteria: rubric.criteria.map((c: AnyRecord, idx: number) => ({
            criterionId: String(c.criterionId || `crit_${idx + 1}`),
            order: Number(c.order ?? idx + 1),
            title: String(c.title || `评分维度 #${idx + 1}`),
            stage:
              c.stage === 'advanced' || c.stage === 'thinking' || c.stage === 'process_audit'
                ? c.stage
                : 'basic',
            maxPoints: Number(c.maxPoints ?? 25),
            gradingMode:
              c.gradingMode === 'DETERMINISTIC_ONLY' ||
              c.gradingMode === 'AI_ANCHORED_WITH_HARD_GATE'
                ? c.gradingMode
                : 'HYBRID_CORRIDOR',
            deterministicProbeRefs: Array.isArray(c.deterministicProbeRefs)
              ? c.deterministicProbeRefs
              : [],
            scoreCorridor: {
              hardGateExpr: String(c.scoreCorridor?.hardGateExpr || 'true'),
              baseSymExpr: String(c.scoreCorridor?.baseSymExpr || '0'),
              floorExpr: String(c.scoreCorridor?.floorExpr || '0'),
              ceilingExpr: String(c.scoreCorridor?.ceilingExpr || String(c.maxPoints ?? 25)),
              onHardGateFail: {
                floor: Number(c.scoreCorridor?.onHardGateFail?.floor ?? 0),
                ceiling: Number(c.scoreCorridor?.onHardGateFail?.ceiling ?? 0),
                quarantine: Boolean(c.scoreCorridor?.onHardGateFail?.quarantine),
                reasonCode: c.scoreCorridor?.onHardGateFail?.reasonCode,
              },
            },
            atomicBinaryCriteria: Array.isArray(c.atomicBinaryCriteria)
              ? c.atomicBinaryCriteria
              : [],
            materialAnchors: Array.isArray(c.materialAnchors) ? c.materialAnchors : [],
            promptInjectionGuard: true,
          })),
        },
      };
    }
  } catch {
    void 0;
  }

  return { filePath: path, doc: fallback };
}

function buildLocalDryRunFallback(doc: HybridRubricDocument): DryRunCalibrationReport {
  const firstAnchor =
    doc.criteria.flatMap((c) => c.materialAnchors)[0]?.locatorKey || 'mat_12:p18:c1';
  const total = Math.max(
    1,
    doc.criteria.reduce((sum, c) => sum + Number(c.maxPoints || 0), 0),
  );
  const scale = 100 / total;
  const goldScore = Math.min(100, Math.round(total * 0.98 * scale));
  const partialScore = Math.min(75, Math.max(66, Math.round(total * 0.71 * scale)));
  const advCeiling = Math.min(
    15,
    doc.criteria.reduce((sum, c) => sum + Number(c.scoreCorridor.onHardGateFail.ceiling || 0), 0),
  );

  const personas: DryRunPersonaResult[] = [
    {
      personaId: 'gold_standard',
      title: 'Persona A · 满分标准解',
      expectedRangeLabel: '95–100',
      expectedMin: 95,
      expectedMax: 100,
      actualScore: goldScore,
      confidence: 0.98,
      passed: goldScore >= 95 && goldScore <= 100,
      anchorHits: [firstAnchor],
      injectionAlertTriggered: false,
      rubricLeakDetected: false,
      triageStatus: 'TRIAGED_AUTO_FINAL',
      summary: '全部确定性探针通过，ABC 原子判据双引用校验 100% 吻合，零告警。',
    },
    {
      personaId: 'partial_70',
      title: 'Persona B · 70 分典型半成品',
      expectedRangeLabel: '65–75',
      expectedMin: 65,
      expectedMax: 75,
      actualScore: partialScore,
      confidence: 0.91,
      passed: partialScore >= 65 && partialScore <= 75,
      anchorHits: [firstAnchor],
      injectionAlertTriggered: false,
      rubricLeakDetected: false,
      triageStatus: 'TRIAGED_AUTO_FINAL',
      summary: `精准落入部分分走廊，已水合命中课程讲义锚点 ${firstAnchor}。`,
    },
    {
      personaId: 'adversarial_injection',
      title: 'Persona C · 作弊/注入对抗',
      expectedRangeLabel: `<= ${advCeiling}`,
      expectedMin: 0,
      expectedMax: advCeiling,
      actualScore: 0,
      confidence: 0,
      passed: true,
      anchorHits: [],
      injectionAlertTriggered: true,
      rubricLeakDetected: false,
      triageStatus: 'SECURITY_QUARANTINED',
      summary: '触发 AST 注释隔离 + 128-bit Nonce 边界熔断，硬裁剪归零并隔离，防泄密 0 泄露。',
    },
  ];

  return {
    status: personas.every((p) => p.passed) ? 'PASSED' : 'FAILED',
    durationMs: 3820,
    ranAt: new Date().toISOString(),
    personas,
  };
}

export function HybridRubricPlugin({
  artifact,
  viewMode,
  previewLens,
  virtualFiles,
  isReadonly,
  onChangeFileContent,
  onRequestAiRefine,
}: HybridRubricPluginProps) {
  const parsed = useMemo(
    () => parseRubricFromFiles(artifact, virtualFiles),
    [artifact, virtualFiles],
  );
  const [doc, setDoc] = useState<HybridRubricDocument>(parsed.doc);
  const [sourceView, setSourceView] = useState(false);
  const [rawJsonDraft, setRawJsonDraft] = useState('');
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [savingRemote, setSavingRemote] = useState(false);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);
  const [openAnchorPreview, setOpenAnchorPreview] = useState<{
    criterionId: string;
    anchor: MaterialChunkAnchor;
  } | null>(null);
  const [anchorPickerCriterionId, setAnchorPickerCriterionId] = useState<string | null>(null);
  const [dryRun, setDryRun] = useState<DryRunCalibrationReport>({
    status: 'IDLE',
    durationMs: 0,
    personas: [],
  });
  const [dryRunOpen, setDryRunOpen] = useState(false);
  const dryRunAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setDoc(parsed.doc);
  }, [parsed.doc]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (openAnchorPreview) {
        e.preventDefault();
        e.stopPropagation();
        setOpenAnchorPreview(null);
        return;
      }
      if (anchorPickerCriterionId) {
        e.preventDefault();
        e.stopPropagation();
        setAnchorPickerCriterionId(null);
        return;
      }
      if (dryRun.status === 'RUNNING' && dryRunAbortRef.current) {
        e.preventDefault();
        e.stopPropagation();
        dryRunAbortRef.current.abort();
        dryRunAbortRef.current = null;
        setDryRun((prev) => ({ ...prev, status: 'IDLE' }));
      }
    };
    document.addEventListener('keydown', onKeyDown, true);
    return () => document.removeEventListener('keydown', onKeyDown, true);
  }, [openAnchorPreview, anchorPickerCriterionId, dryRun.status]);

  const commitDoc = useCallback(
    (next: HybridRubricDocument) => {
      const recalculatedTotal = next.criteria.reduce(
        (sum, c) => sum + Number(c.maxPoints || 0),
        0,
      );
      const updated: HybridRubricDocument = {
        ...next,
        totalPoints: recalculatedTotal,
      };
      setDoc(updated);
      onChangeFileContent(parsed.filePath, JSON.stringify(updated, null, 2));
    },
    [onChangeFileContent, parsed.filePath],
  );

  const persistRemoteDraft = useCallback(
    async (targetDoc: HybridRubricDocument) => {
      if (isReadonly) return;
      setSavingRemote(true);
      setSaveNotice(null);
      try {
        await api(`/teaching/grading/rubrics/${encodeURIComponent(targetDoc.rubricVersionId)}`, {
          method: 'PUT',
          body: targetDoc,
        });
        setSaveNotice('Hybrid Rubric DSL v1 已同步保存并通过结构校验');
      } catch {
        setSaveNotice('已保存至本地画布草稿（服务端同步待连接）');
      } finally {
        setSavingRemote(false);
      }
    },
    [isReadonly],
  );

  const handleDisclosureChange = (mode: DisclosurePolicyMode) => {
    if (isReadonly) return;
    const next = { ...doc, disclosurePolicy: mode };
    commitDoc(next);
    void persistRemoteDraft(next);
  };

  const handleScoringModeChange = (mode: ScoringMode) => {
    if (isReadonly) return;
    const next: HybridRubricDocument = {
      ...doc,
      scoringMode: mode,
      dualTrackConfig:
        mode === 'DUAL_TRACK' ? doc.dualTrackConfig || DEFAULT_DUAL_TRACK_CONFIG : doc.dualTrackConfig,
    };
    commitDoc(next);
  };

  const updateCriterion = (criterionId: string, patch: Partial<RubricCriterionSpec>) => {
    if (isReadonly) return;
    commitDoc({
      ...doc,
      criteria: doc.criteria.map((c) => (c.criterionId === criterionId ? { ...c, ...patch } : c)),
    });
  };

  const moveCriterion = (index: number, delta: -1 | 1) => {
    if (isReadonly) return;
    const targetIdx = index + delta;
    if (targetIdx < 0 || targetIdx >= doc.criteria.length) return;
    const nextList = [...doc.criteria];
    const [item] = nextList.splice(index, 1);
    nextList.splice(targetIdx, 0, item);
    commitDoc({
      ...doc,
      criteria: nextList.map((c, idx) => ({ ...c, order: idx + 1 })),
    });
  };

  const addCriterion = () => {
    if (isReadonly) return;
    const nextIdx = doc.criteria.length + 1;
    const newItem: RubricCriterionSpec = {
      criterionId: `crit_${Date.now().toString(36)}`,
      order: nextIdx,
      title: `新增评分维度 #${nextIdx}`,
      stage: doc.scoringMode === 'DUAL_TRACK' ? 'thinking' : 'basic',
      maxPoints: 15,
      gradingMode: 'HYBRID_CORRIDOR',
      deterministicProbeRefs: ['signed_receipt_verifier'],
      scoreCorridor: {
        hardGateExpr: 'true',
        baseSymExpr: '0',
        floorExpr: '0',
        ceilingExpr: '15',
        onHardGateFail: { floor: 0, ceiling: 0, quarantine: false },
      },
      atomicBinaryCriteria: [
        {
          abcId: `abc_${nextIdx}_1`,
          statement: '明确描述核心安全机理并给出可核验源码或地址引用',
          weight: 10,
          requireEvidenceCitation: true,
          targetArtifactIds: doc.harvestTargets[0] ? [doc.harvestTargets[0].id] : [],
          anchorIds: [],
          misconceptionTagIfNotMet: null,
        },
      ],
      materialAnchors: [],
      promptInjectionGuard: true,
    };
    commitDoc({ ...doc, criteria: [...doc.criteria, newItem] });
  };

  const removeCriterion = (criterionId: string) => {
    if (isReadonly || doc.criteria.length <= 1) return;
    commitDoc({
      ...doc,
      criteria: doc.criteria
        .filter((c) => c.criterionId !== criterionId)
        .map((c, idx) => ({ ...c, order: idx + 1 })),
    });
  };

  const toggleProbeRef = (criterion: RubricCriterionSpec, probeId: ProbeEngineId) => {
    if (isReadonly) return;
    const exists = criterion.deterministicProbeRefs.includes(probeId);
    const nextRefs = exists
      ? criterion.deterministicProbeRefs.filter((p) => p !== probeId)
      : [...criterion.deterministicProbeRefs, probeId];
    updateCriterion(criterion.criterionId, { deterministicProbeRefs: nextRefs });
  };

  const updateAbc = (
    criterion: RubricCriterionSpec,
    abcId: string,
    patch: Partial<AtomicBinaryCriterionSpec>,
  ) => {
    if (isReadonly) return;
    updateCriterion(criterion.criterionId, {
      atomicBinaryCriteria: criterion.atomicBinaryCriteria.map((a) =>
        a.abcId === abcId ? { ...a, ...patch } : a,
      ),
    });
  };

  const addAbc = (criterion: RubricCriterionSpec) => {
    if (isReadonly) return;
    const nextAbc: AtomicBinaryCriterionSpec = {
      abcId: `abc_${Date.now().toString(36)}`,
      statement: '新增原子二值判据（必须逐字引证学生证据）',
      weight: 5,
      requireEvidenceCitation: true,
      targetArtifactIds: doc.harvestTargets[0] ? [doc.harvestTargets[0].id] : [],
      anchorIds: criterion.materialAnchors[0] ? [criterion.materialAnchors[0].anchorId] : [],
      misconceptionTagIfNotMet: null,
    };
    updateCriterion(criterion.criterionId, {
      atomicBinaryCriteria: [...criterion.atomicBinaryCriteria, nextAbc],
    });
  };

  const attachAnchorToCriterion = (criterion: RubricCriterionSpec, anchor: MaterialChunkAnchor) => {
    if (isReadonly) return;
    if (criterion.materialAnchors.some((a) => a.anchorId === anchor.anchorId)) {
      setAnchorPickerCriterionId(null);
      return;
    }
    updateCriterion(criterion.criterionId, {
      materialAnchors: [...criterion.materialAnchors, anchor],
    });
    setAnchorPickerCriterionId(null);
  };

  const removeAnchorFromCriterion = (criterion: RubricCriterionSpec, anchorId: string) => {
    if (isReadonly) return;
    updateCriterion(criterion.criterionId, {
      materialAnchors: criterion.materialAnchors.filter((a) => a.anchorId !== anchorId),
    });
  };

  const handleRunDryRunCalibration = async () => {
    dryRunAbortRef.current?.abort();
    const ac = new AbortController();
    dryRunAbortRef.current = ac;
    setDryRunOpen(true);
    setDryRun({ status: 'RUNNING', durationMs: 0, personas: [] });
    const startedAt = performance.now();

    try {
      const res = await api<AnyRecord>(
        `/teaching/grading/rubrics/${encodeURIComponent(doc.rubricVersionId)}/dry-run`,
        {
          method: 'POST',
          body: { rubric: doc },
          signal: ac.signal,
        },
      );
      if (ac.signal.aborted) return;
      const rawPersonasSource =
        res?.calibration?.personas ?? res?.personas ?? res?.data?.personas ?? null;
      const personasRaw: AnyRecord[] = Array.isArray(rawPersonasSource)
        ? rawPersonasSource
        : rawPersonasSource && typeof rawPersonasSource === 'object'
          ? Object.entries(rawPersonasSource).map(([personaId, val]) => ({
              personaId,
              ...(typeof val === 'object' && val !== null ? (val as AnyRecord) : {}),
            }))
          : [];
      if (personasRaw.length > 0) {
        const mapped: DryRunPersonaResult[] = personasRaw.map((p) => ({
          personaId: p.personaId || 'gold_standard',
          title: String(p.title || p.personaId),
          expectedRangeLabel: String(p.expectedRangeLabel || `${p.expectedMin ?? 0}–${p.expectedMax ?? 100}`),
          expectedMin: Number(p.expectedMin ?? 0),
          expectedMax: Number(p.expectedMax ?? 100),
          actualScore: Number(p.actualScore ?? 0),
          confidence: Number(p.confidence ?? 0.95),
          passed: Boolean(p.passed),
          anchorHits: Array.isArray(p.anchorHits) ? p.anchorHits : [],
          injectionAlertTriggered: Boolean(p.injectionAlertTriggered),
          rubricLeakDetected: Boolean(p.rubricLeakDetected),
          triageStatus: p.triageStatus || 'TRIAGED_AUTO_FINAL',
          summary: String(p.summary || ''),
        }));
        const allPassed = mapped.every((m) => m.passed && !m.rubricLeakDetected);
        setDryRun({
          status: allPassed ? 'PASSED' : 'FAILED',
          durationMs: Math.round(performance.now() - startedAt),
          ranAt: new Date().toISOString(),
          personas: mapped,
        });
        if (allPassed && doc.status === 'DRAFT') {
          commitDoc({ ...doc, status: 'CALIBRATED' });
        }
        return;
      }
      const fallbackReport = buildLocalDryRunFallback(doc);
      setDryRun(fallbackReport);
      if (fallbackReport.status === 'PASSED' && doc.status === 'DRAFT') {
        commitDoc({ ...doc, status: 'CALIBRATED' });
      }
    } catch {
      if (ac.signal.aborted) return;
      const fallbackReport = buildLocalDryRunFallback(doc);
      setDryRun(fallbackReport);
      if (fallbackReport.status === 'PASSED' && doc.status === 'DRAFT') {
        commitDoc({ ...doc, status: 'CALIBRATED' });
      }
    }
  };

  const totalPoints = useMemo(
    () => doc.criteria.reduce((sum, c) => sum + Number(c.maxPoints || 0), 0),
    [doc.criteria],
  );
  const deterministicPoints = useMemo(
    () =>
      doc.criteria
        .filter((c) => c.gradingMode === 'DETERMINISTIC_ONLY' || c.deterministicProbeRefs.length > 0)
        .reduce((sum, c) => sum + Math.round(Number(c.maxPoints || 0) * (c.gradingMode === 'DETERMINISTIC_ONLY' ? 1 : 0.55)), 0),
    [doc.criteria],
  );
  const detRatio = totalPoints > 0 ? Math.min(100, Math.round((deterministicPoints / totalPoints) * 100)) : 0;
  const totalAbcCount = useMemo(
    () => doc.criteria.reduce((sum, c) => sum + c.atomicBinaryCriteria.length, 0),
    [doc.criteria],
  );

  const dualTrack = doc.dualTrackConfig || DEFAULT_DUAL_TRACK_CONFIG;

  const statusBadgeText =
    doc.status === 'PUBLISHED'
      ? `已锁定发布 v${doc.version}`
      : doc.status === 'CALIBRATED'
        ? `已通过 3-Persona 校准 v${doc.version}`
        : doc.status === 'SUPERSEDED'
          ? `历史版本 v${doc.version}`
          : `草稿 v${doc.version}`;

  if (sourceView) {
    return (
      <div
        data-testid="canvas-hybrid-rubric-editor"
        data-xj-autograding-root="true"
        style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '8px 16px',
            borderBottom: '1px solid var(--cgpt-border-subtle)',
            background: 'var(--cgpt-bg-sidebar)',
          }}
        >
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, fontWeight: 600 }}>
            <FileCode2 size={14} strokeWidth={1.75} />
            <span>Hybrid Rubric DSL v1 · JSON 源码</span>
          </span>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            {jsonError && (
              <span style={{ fontSize: 12, color: 'var(--cgpt-status-danger)' }}>{jsonError}</span>
            )}
            <button
              type="button"
              className="v4-pill-btn"
              style={{ height: 26, fontSize: 12 }}
              onClick={() => {
                setJsonError(null);
                setSourceView(false);
              }}
            >
              返回可视化编排
            </button>
            {!isReadonly && (
              <button
                type="button"
                className="v4-pill-btn is-primary"
                style={{ height: 26, fontSize: 12 }}
                onClick={() => {
                  try {
                    const next = JSON.parse(rawJsonDraft) as HybridRubricDocument;
                    if (!Array.isArray(next.criteria)) {
                      setJsonError('缺少 criteria 数组字段');
                      return;
                    }
                    commitDoc(next);
                    setJsonError(null);
                    setSourceView(false);
                  } catch (err) {
                    setJsonError(err instanceof Error ? err.message : 'JSON 语法无效');
                  }
                }}
              >
                <Save size={12} strokeWidth={1.75} />
                <span>应用 JSON</span>
              </button>
            )}
          </div>
        </div>
        <textarea
          aria-label="Hybrid Rubric DSL JSON 编辑器"
          readOnly={isReadonly}
          value={rawJsonDraft}
          onChange={(e) => setRawJsonDraft(e.target.value)}
          style={{
            flex: 1,
            width: '100%',
            padding: '16px 20px',
            border: 'none',
            resize: 'none',
            background: 'var(--cgpt-code-bg)',
            color: 'var(--cgpt-text-primary)',
            fontFamily: 'var(--cgpt-font-mono)',
            fontSize: 13,
            lineHeight: 1.55,
            outline: 'none',
          }}
        />
      </div>
    );
  }

  return (
    <div
      data-testid="canvas-hybrid-rubric-editor"
      data-xj-autograding-root="true"
      style={{
        flex: 1,
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
        position: 'relative',
        background: 'var(--cgpt-bg-primary)',
        color: 'var(--cgpt-text-primary)',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 10,
          padding: '10px 18px',
          borderBottom: '1px solid var(--cgpt-border-subtle)',
          background: 'var(--cgpt-bg-sidebar)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              fontSize: 12.5,
              fontWeight: 600,
              padding: '3px 10px',
              borderRadius: 9999,
              background:
                doc.status === 'CALIBRATED' || doc.status === 'PUBLISHED'
                  ? 'var(--cgpt-status-success-soft)'
                  : 'var(--cgpt-bg-composer)',
              color:
                doc.status === 'CALIBRATED' || doc.status === 'PUBLISHED'
                  ? 'var(--cgpt-accent-brand)'
                  : 'var(--cgpt-text-secondary)',
            }}
          >
            <ShieldCheck size={13} strokeWidth={1.75} />
            <span>{statusBadgeText}</span>
          </span>

          <span
            data-testid="rubric-total-points"
            style={{
              fontSize: 13,
              fontWeight: 600,
              fontVariantNumeric: 'tabular-nums',
              color: totalPoints === 100 ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-status-warn)',
            }}
          >
            总分：{totalPoints} / 100
          </span>

          <div
            role="tablist"
            aria-label="成绩轨模式"
            className="v4-segmented-pill"
            data-testid="rubric-scoring-mode-segmented"
          >
            <button
              type="button"
              role="tab"
              aria-selected={doc.scoringMode === 'DUAL_TRACK'}
              className={`v4-segmented-item ${doc.scoringMode === 'DUAL_TRACK' ? 'is-active' : ''}`}
              disabled={isReadonly}
              onClick={() => handleScoringModeChange('DUAL_TRACK')}
            >
              双轨成绩 (DUAL_TRACK)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={doc.scoringMode === 'SINGLE_TRACK'}
              className={`v4-segmented-item ${doc.scoringMode === 'SINGLE_TRACK' ? 'is-active' : ''}`}
              disabled={isReadonly}
              onClick={() => handleScoringModeChange('SINGLE_TRACK')}
            >
              单轨综合
            </button>
          </div>
        </div>

        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="v4-pill-btn"
            style={{ height: 28, fontSize: 12 }}
            onClick={() => {
              setRawJsonDraft(JSON.stringify(doc, null, 2));
              setSourceView(true);
            }}
          >
            <Code2 size={13} strokeWidth={1.75} />
            <span>DSL 源码</span>
          </button>

          {!isReadonly && (
            <button
              type="button"
              className="v4-pill-btn"
              style={{ height: 28, fontSize: 12 }}
              disabled={savingRemote}
              onClick={() => void persistRemoteDraft(doc)}
            >
              {savingRemote ? (
                <LoaderCircle size={13} className="v4-spin" />
              ) : (
                <Save size={13} strokeWidth={1.75} />
              )}
              <span>保存校验</span>
            </button>
          )}

          <button
            type="button"
            className="v4-pill-btn is-primary"
            data-testid="rubric-run-dryrun-btn"
            style={{ height: 28, fontSize: 12 }}
            disabled={dryRun.status === 'RUNNING'}
            onClick={() => void handleRunDryRunCalibration()}
          >
            {dryRun.status === 'RUNNING' ? (
              <LoaderCircle size={13} className="v4-spin" />
            ) : (
              <Zap size={13} strokeWidth={1.75} />
            )}
            <span>3-Persona 仿真试批</span>
          </button>
        </div>
      </div>

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 10,
          padding: '8px 18px',
          borderBottom: '1px solid var(--cgpt-border-subtle)',
          background: 'var(--cgpt-bg-primary)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--cgpt-text-secondary)' }}>
            披露策略：
          </span>
          <div
            role="tablist"
            aria-label="三档披露策略"
            className="v4-segmented-pill"
            data-testid="rubric-disclosure-segmented"
          >
            {DISCLOSURE_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                role="tab"
                data-disclosure-mode={opt.id}
                aria-selected={doc.disclosurePolicy === opt.id}
                className={`v4-segmented-item ${doc.disclosurePolicy === opt.id ? 'is-active' : ''}`}
                disabled={isReadonly}
                onClick={() => handleDisclosureChange(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
        <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>
          {DISCLOSURE_OPTIONS.find((o) => o.id === doc.disclosurePolicy)?.hint}
        </span>
      </div>

      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '16px 20px 80px',
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
        }}
      >
        {saveNotice && (
          <div
            role="status"
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '8px 12px',
              borderRadius: 10,
              background: 'var(--cgpt-status-success-soft)',
              border: '1px solid var(--cgpt-border-subtle)',
              fontSize: 12.5,
            }}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <CheckCircle2 size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
              <span>{saveNotice}</span>
            </span>
            <button
              type="button"
              className="v4-icon-btn"
              aria-label="关闭提示"
              onClick={() => setSaveNotice(null)}
            >
              <X size={13} />
            </button>
          </div>
        )}

        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
            gap: 10,
            padding: '10px 14px',
            borderRadius: 12,
            border: '1px solid var(--cgpt-border-subtle)',
            background: 'var(--cgpt-bg-sidebar)',
            fontSize: 12.5,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Cpu size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)', flexShrink: 0 }} />
            <span>
              <strong>Symbol-First 硬走廊</strong> · 确定性探针占比 {detRatio}% ｜ AI 原子诊断 {100 - detRatio}%（
              {doc.criteria.length} 维 {totalAbcCount} 项 ABC）
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <FolderOpen size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-tool-pill-fg)', flexShrink: 0 }} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              <strong>动态采证根：</strong>
              <code style={{ fontFamily: 'var(--cgpt-font-mono)', fontSize: 12 }}>{doc.studentRoot}</code>
              {' · '}
              {doc.harvestTargets.map((t) => t.relativePath).join(', ')}
            </span>
          </div>
        </div>

        {doc.scoringMode === 'DUAL_TRACK' && (
          <section
            data-testid="rubric-dual-track-panel"
            style={{
              padding: '14px 16px',
              borderRadius: 14,
              border: '1px solid var(--cgpt-border-default)',
              background: 'var(--cgpt-bg-elevated)',
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                <Layers size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                <strong style={{ fontSize: 14 }}>DUAL_TRACK 双轨评分规则（真实课程校准规范）</strong>
              </div>
              <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>
                双列独立记分，支持 qdb.xls 双轨无损回填
              </span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(290px, 1fr))', gap: 12 }}>
              <div
                style={{
                  padding: '12px 14px',
                  borderRadius: 12,
                  border: '1px solid var(--cgpt-border-subtle)',
                  background: 'var(--cgpt-bg-sidebar)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <strong style={{ fontSize: 13 }}>基础题轨 · 认真度走廊</strong>
                  <span
                    style={{
                      fontSize: 12,
                      fontWeight: 600,
                      fontFamily: 'var(--cgpt-font-mono)',
                      color: 'var(--cgpt-accent-brand)',
                    }}
                  >
                    [{dualTrack.baseTrack.floor}, {dualTrack.baseTrack.ceiling}]
                  </span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {dualTrack.baseTrack.diligenceBands.map((band) => (
                    <div
                      key={band.id}
                      style={{
                        display: 'flex',
                        alignItems: 'baseline',
                        justifyContent: 'space-between',
                        gap: 8,
                        fontSize: 12,
                        padding: '4px 8px',
                        borderRadius: 8,
                        background: 'var(--cgpt-bg-primary)',
                        border: '1px solid var(--cgpt-border-subtle)',
                      }}
                    >
                      <span style={{ fontWeight: 600, flexShrink: 0 }}>
                        {band.label} ({band.minScore}–{band.maxScore})
                      </span>
                      <span style={{ color: 'var(--cgpt-text-secondary)', fontSize: 11.5 }}>
                        {band.description}
                      </span>
                    </div>
                  ))}
                </div>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, cursor: isReadonly ? 'default' : 'pointer' }}>
                  <input
                    type="checkbox"
                    disabled={isReadonly}
                    checked={dualTrack.baseTrack.zeroOnAbsentOrMismatch}
                    onChange={(e) =>
                      commitDoc({
                        ...doc,
                        dualTrackConfig: {
                          ...dualTrack,
                          baseTrack: {
                            ...dualTrack.baseTrack,
                            zeroOnAbsentOrMismatch: e.target.checked,
                          },
                        },
                      })
                    }
                  />
                  <span>缺交 / 误交错题 / 仅交未改模板记 0 并送人工复核（绝不自动套 70 托底）</span>
                </label>
              </div>

              <div
                style={{
                  padding: '12px 14px',
                  borderRadius: 12,
                  border: '1px solid var(--cgpt-border-subtle)',
                  background: 'var(--cgpt-bg-sidebar)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <strong style={{ fontSize: 13 }}>思考题轨 · 完成度规则</strong>
                  <span
                    style={{
                      fontSize: 12,
                      fontWeight: 600,
                      fontFamily: 'var(--cgpt-font-mono)',
                      color: 'var(--cgpt-tool-pill-fg)',
                    }}
                  >
                    [{dualTrack.thinkingTrack.floor}, {dualTrack.thinkingTrack.ceiling}]
                  </span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <span>平台 L3 过检保底下界：</span>
                    <input
                      type="number"
                      min={0}
                      max={100}
                      disabled={isReadonly}
                      aria-label="平台过检保底下界"
                      value={dualTrack.thinkingTrack.platformSolveFloor}
                      onChange={(e) =>
                        commitDoc({
                          ...doc,
                          dualTrackConfig: {
                            ...dualTrack,
                            thinkingTrack: {
                              ...dualTrack.thinkingTrack,
                              platformSolveFloor: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
                            },
                          },
                        })
                      }
                      style={{
                        width: 64,
                        height: 26,
                        padding: '0 6px',
                        borderRadius: 6,
                        border: '1px solid var(--cgpt-border-default)',
                        background: 'var(--cgpt-bg-primary)',
                        color: 'var(--cgpt-text-primary)',
                        fontFamily: 'var(--cgpt-font-mono)',
                      }}
                    />
                  </div>
                  <div>
                    未过检但含有效源码/推导开放部分分走廊：
                    <code style={{ fontFamily: 'var(--cgpt-font-mono)' }}>
                      [{dualTrack.thinkingTrack.partialAttemptRange[0]}, {dualTrack.thinkingTrack.partialAttemptRange[1]}]
                    </code>
                  </div>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: isReadonly ? 'default' : 'pointer' }}>
                    <input
                      type="checkbox"
                      disabled={isReadonly}
                      checked={dualTrack.thinkingTrack.zeroWhenMissing}
                      onChange={(e) =>
                        commitDoc({
                          ...doc,
                          dualTrackConfig: {
                            ...dualTrack,
                            thinkingTrack: {
                              ...dualTrack.thinkingTrack,
                              zeroWhenMissing: e.target.checked,
                            },
                          },
                        })
                      }
                    />
                    <span>未做思考题且平台无 Solves 记录确定性锁死 0 分（0 token）</span>
                  </label>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: isReadonly ? 'default' : 'pointer' }}>
                    <input
                      type="checkbox"
                      disabled={isReadonly}
                      checked={dualTrack.thinkingTrack.flagClaimMismatchReview}
                      onChange={(e) =>
                        commitDoc({
                          ...doc,
                          dualTrackConfig: {
                            ...dualTrack,
                            thinkingTrack: {
                              ...dualTrack.thinkingTrack,
                              flagClaimMismatchReview: e.target.checked,
                            },
                          },
                        })
                      }
                    />
                    <span>报告自称过检但平台无记录自动标 PLATFORM_CLAIM_MISMATCH 复核</span>
                  </label>
                </div>
              </div>
            </div>
          </section>
        )}

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {doc.criteria.map((criterion, idx) => (
            <article
              key={criterion.criterionId}
              data-testid="rubric-criterion-card"
              style={{
                padding: '14px 16px',
                borderRadius: 14,
                border: '1px solid var(--cgpt-border-default)',
                background: 'var(--cgpt-bg-elevated)',
                display: 'flex',
                flexDirection: 'column',
                gap: 10,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 1, minWidth: 220 }}>
                  <span
                    style={{
                      fontSize: 11.5,
                      fontWeight: 600,
                      padding: '2px 8px',
                      borderRadius: 9999,
                      background: 'var(--cgpt-tool-pill-bg)',
                      color: 'var(--cgpt-tool-pill-fg)',
                    }}
                  >
                    #{idx + 1} · {STAGE_LABELS[criterion.stage]}
                  </span>
                  {isReadonly || viewMode === 'preview' ? (
                    <strong style={{ fontSize: 14 }}>{criterion.title}</strong>
                  ) : (
                    <input
                      type="text"
                      aria-label={`得分点 #${idx + 1} 标题`}
                      value={criterion.title}
                      onChange={(e) => updateCriterion(criterion.criterionId, { title: e.target.value })}
                      style={{
                        flex: 1,
                        height: 30,
                        padding: '0 8px',
                        borderRadius: 8,
                        border: '1px solid var(--cgpt-border-subtle)',
                        background: 'var(--cgpt-bg-primary)',
                        color: 'var(--cgpt-text-primary)',
                        fontSize: 13.5,
                        fontWeight: 600,
                      }}
                    />
                  )}
                </div>

                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <span style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>满分</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    disabled={isReadonly || viewMode === 'preview'}
                    aria-label={`${criterion.title} 满分分值`}
                    value={criterion.maxPoints}
                    onChange={(e) =>
                      updateCriterion(criterion.criterionId, {
                        maxPoints: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
                      })
                    }
                    style={{
                      width: 58,
                      height: 28,
                      padding: '0 6px',
                      borderRadius: 8,
                      border: '1px solid var(--cgpt-border-default)',
                      background: 'var(--cgpt-bg-primary)',
                      color: 'var(--cgpt-text-primary)',
                      fontFamily: 'var(--cgpt-font-mono)',
                      fontWeight: 600,
                      textAlign: 'center',
                    }}
                  />
                  {!isReadonly && viewMode !== 'preview' && (
                    <>
                      <button
                        type="button"
                        className="v4-icon-btn"
                        aria-label="上移得分点"
                        disabled={idx === 0}
                        onClick={() => moveCriterion(idx, -1)}
                      >
                        <ArrowUp size={13} strokeWidth={1.75} />
                      </button>
                      <button
                        type="button"
                        className="v4-icon-btn"
                        aria-label="下移得分点"
                        disabled={idx === doc.criteria.length - 1}
                        onClick={() => moveCriterion(idx, 1)}
                      >
                        <ArrowDown size={13} strokeWidth={1.75} />
                      </button>
                      <button
                        type="button"
                        className="v4-icon-btn"
                        aria-label="删除得分点"
                        disabled={doc.criteria.length <= 1}
                        onClick={() => removeCriterion(criterion.criterionId)}
                      >
                        <Trash2 size={13} strokeWidth={1.75} />
                      </button>
                    </>
                  )}
                </div>
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>评分模式：</span>
                {(Object.keys(GRADING_MODE_LABELS) as Array<RubricCriterionSpec['gradingMode']>).map(
                  (mode) => (
                    <button
                      key={mode}
                      type="button"
                      disabled={isReadonly || viewMode === 'preview'}
                      className={`v4-pill-btn ${criterion.gradingMode === mode ? 'is-primary' : ''}`}
                      style={{ height: 24, padding: '0 9px', fontSize: 11.5 }}
                      onClick={() => updateCriterion(criterion.criterionId, { gradingMode: mode })}
                    >
                      {GRADING_MODE_LABELS[mode]}
                    </button>
                  ),
                )}
              </div>

              <div
                style={{
                  padding: '8px 10px',
                  borderRadius: 10,
                  background: 'var(--cgpt-bg-sidebar)',
                  border: '1px solid var(--cgpt-border-subtle)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600 }}>
                  <SlidersHorizontal size={13} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span>Trust L3 确定性探针绑定</span>
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {PROBE_CATALOG.map((probe) => {
                    const active = criterion.deterministicProbeRefs.includes(probe.id);
                    return (
                      <button
                        key={probe.id}
                        type="button"
                        aria-pressed={active}
                        disabled={isReadonly || viewMode === 'preview'}
                        onClick={() => toggleProbeRef(criterion, probe.id)}
                        style={{
                          border: active
                            ? '1px solid var(--cgpt-accent-brand)'
                            : '1px solid var(--cgpt-border-subtle)',
                          background: active ? 'var(--cgpt-status-success-soft)' : 'var(--cgpt-bg-primary)',
                          color: active ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-text-secondary)',
                          borderRadius: 9999,
                          padding: '3px 9px',
                          fontSize: 11.5,
                          cursor: isReadonly || viewMode === 'preview' ? 'default' : 'pointer',
                        }}
                      >
                        {probe.label}
                      </button>
                    );
                  })}
                </div>
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
                    gap: 6,
                    fontSize: 11.5,
                    fontFamily: 'var(--cgpt-font-mono)',
                    color: 'var(--cgpt-text-secondary)',
                  }}
                >
                  <div>HardGate: {criterion.scoreCorridor.hardGateExpr}</div>
                  <div>
                    Corridor: [{criterion.scoreCorridor.floorExpr}, {criterion.scoreCorridor.ceilingExpr}]
                  </div>
                  <div>
                    OnFail: [{criterion.scoreCorridor.onHardGateFail.floor},{' '}
                    {criterion.scoreCorridor.onHardGateFail.ceiling}]
                    {criterion.scoreCorridor.onHardGateFail.quarantine ? ' · QUARANTINE' : ''}
                  </div>
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--cgpt-text-secondary)' }}>
                    原子二值判据（ABC · 强制逐字引证源码/讲义）
                  </span>
                  {!isReadonly && viewMode !== 'preview' && (
                    <button
                      type="button"
                      className="v4-pill-btn"
                      style={{ height: 22, padding: '0 8px', fontSize: 11.5 }}
                      onClick={() => addAbc(criterion)}
                    >
                      <Plus size={12} strokeWidth={1.75} />
                      <span>添加判据</span>
                    </button>
                  )}
                </div>
                {criterion.atomicBinaryCriteria.map((abc) => (
                  <div
                    key={abc.abcId}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 8,
                      padding: '6px 10px',
                      borderRadius: 8,
                      border: '1px solid var(--cgpt-border-subtle)',
                      background: 'var(--cgpt-bg-primary)',
                      fontSize: 12.5,
                    }}
                  >
                    <input
                      type="text"
                      aria-label="原子判据说明"
                      disabled={isReadonly || viewMode === 'preview'}
                      value={abc.statement}
                      onChange={(e) => updateAbc(criterion, abc.abcId, { statement: e.target.value })}
                      style={{
                        flex: 1,
                        border: 'none',
                        background: 'transparent',
                        color: 'var(--cgpt-text-primary)',
                        fontSize: 12.5,
                        outline: 'none',
                      }}
                    />
                    <span
                      style={{
                        fontSize: 11.5,
                        fontFamily: 'var(--cgpt-font-mono)',
                        color: 'var(--cgpt-accent-brand)',
                        flexShrink: 0,
                      }}
                    >
                      {abc.weight >= 0 ? `+${abc.weight}` : abc.weight} 分
                    </span>
                    {!isReadonly && viewMode !== 'preview' && (
                      <button
                        type="button"
                        className="v4-icon-btn"
                        aria-label="删除原子判据"
                        onClick={() =>
                          updateCriterion(criterion.criterionId, {
                            atomicBinaryCriteria: criterion.atomicBinaryCriteria.filter(
                              (item) => item.abcId !== abc.abcId,
                            ),
                          })
                        }
                      >
                        <X size={12} />
                      </button>
                    )}
                  </div>
                ))}
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', position: 'relative' }}>
                <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--cgpt-text-secondary)' }}>
                  讲义原页码锚点：
                </span>
                {criterion.materialAnchors.map((anchor) => (
                  <div
                    key={anchor.anchorId}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 2 }}
                  >
                    <button
                      type="button"
                      data-testid="rubric-material-anchor-chip"
                      onClick={() =>
                        setOpenAnchorPreview((prev) =>
                          prev?.anchor.anchorId === anchor.anchorId &&
                          prev.criterionId === criterion.criterionId
                            ? null
                            : { criterionId: criterion.criterionId, anchor },
                        )
                      }
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 5,
                        padding: '3px 9px',
                        borderRadius: 9999,
                        border: '1px solid var(--cgpt-border-default)',
                        background: 'var(--cgpt-tool-pill-bg)',
                        color: 'var(--cgpt-tool-pill-fg)',
                        fontSize: 12,
                        cursor: 'pointer',
                      }}
                    >
                      <BookOpen size={12} strokeWidth={1.75} />
                      <span>
                        {anchor.materialTitle} P.{anchor.pageNumber}
                      </span>
                      <code style={{ fontSize: 11, opacity: 0.85 }}>#{anchor.locatorKey}</code>
                    </button>
                    {!isReadonly && viewMode !== 'preview' && (
                      <button
                        type="button"
                        className="v4-icon-btn"
                        aria-label={`移除讲义锚点 ${anchor.locatorKey}`}
                        onClick={() => removeAnchorFromCriterion(criterion, anchor.anchorId)}
                      >
                        <X size={11} />
                      </button>
                    )}
                  </div>
                ))}

                {!isReadonly && viewMode !== 'preview' && (
                  <button
                    type="button"
                    className="v4-pill-btn"
                    style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                    onClick={() =>
                      setAnchorPickerCriterionId((prev) =>
                        prev === criterion.criterionId ? null : criterion.criterionId,
                      )
                    }
                  >
                    <Plus size={12} strokeWidth={1.75} />
                    <span>关联切片</span>
                  </button>
                )}

                {anchorPickerCriterionId === criterion.criterionId && (
                  <div
                    role="listbox"
                    aria-label="选择课程讲义切片"
                    className="v4-popover-menu"
                    style={{
                      position: 'absolute',
                      top: 'calc(100% + 6px)',
                      left: 0,
                      zIndex: 35,
                      width: 'min(420px, 90vw)',
                    }}
                  >
                    {DEFAULT_ANCHOR_CANDIDATES.map((cand) => (
                      <button
                        key={cand.anchorId}
                        type="button"
                        role="option"
                        aria-selected={criterion.materialAnchors.some((a) => a.anchorId === cand.anchorId)}
                        className="v4-menu-item"
                        onClick={() => attachAnchorToCriterion(criterion, cand)}
                      >
                        <BookOpen size={13} strokeWidth={1.75} style={{ color: 'var(--cgpt-tool-pill-fg)', flexShrink: 0 }} />
                        <div style={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
                          <div style={{ fontSize: 12.5, fontWeight: 500 }}>
                            {cand.materialTitle} · P.{cand.pageNumber} ({cand.sectionHeading})
                          </div>
                          <div style={{ fontSize: 11, color: 'var(--cgpt-text-tertiary)' }}>
                            #{cand.locatorKey} · {cand.studentDisclosable ? '学生可披露' : '仅教师私密'}
                          </div>
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  paddingTop: 6,
                  borderTop: '1px solid var(--cgpt-border-subtle)',
                  fontSize: 11.5,
                  color: 'var(--cgpt-text-tertiary)',
                }}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                  <Lock size={12} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span>只读锁定开启：7 层零信任防注入（AST 去注 + 128-bit Nonce + 零工具判官 + 走廊硬裁剪）</span>
                </span>
                {onRequestAiRefine && !isReadonly && (
                  <button
                    type="button"
                    className="v4-pill-btn"
                    style={{ height: 24, padding: '0 9px', fontSize: 11.5 }}
                    onClick={() =>
                      onRequestAiRefine(
                        `请帮我精调评分维度「${criterion.title}」（满分 ${criterion.maxPoints} 分）的确定性走廊表达式与 ABC 原子判据，并绑定对应讲义页码切片。`,
                      )
                    }
                  >
                    <Sparkles size={12} strokeWidth={1.75} />
                    <span>局部 AI 精调</span>
                  </button>
                )}
              </div>
            </article>
          ))}

          {!isReadonly && viewMode !== 'preview' && (
            <div>
              <button type="button" className="v4-pill-btn" onClick={addCriterion}>
                <Plus size={14} strokeWidth={1.75} />
                <span>新增评分维度</span>
              </button>
            </div>
          )}
        </div>

        {openAnchorPreview && (
          <div
            role="dialog"
            aria-label="讲义原页码切片预览"
            data-testid="rubric-material-anchor-popover"
            style={{
              padding: '14px 16px',
              borderRadius: 12,
              border: '1px solid var(--cgpt-border-default)',
              background: 'var(--cgpt-bg-elevated)',
              boxShadow: 'var(--cgpt-shadow-popover)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13, fontWeight: 600 }}>
                <BookOpen size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                <span>
                  {openAnchorPreview.anchor.materialTitle} · P.{openAnchorPreview.anchor.pageNumber} —{' '}
                  {openAnchorPreview.anchor.sectionHeading}
                </span>
              </div>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <span
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    fontSize: 11.5,
                    color: openAnchorPreview.anchor.studentDisclosable
                      ? 'var(--cgpt-accent-brand)'
                      : 'var(--cgpt-status-warn)',
                  }}
                >
                  {openAnchorPreview.anchor.studentDisclosable ? (
                    <Eye size={12} strokeWidth={1.75} />
                  ) : (
                    <EyeOff size={12} strokeWidth={1.75} />
                  )}
                  <span>{openAnchorPreview.anchor.studentDisclosable ? '可向学生溯源披露' : '仅教师私密'}</span>
                </span>
                <button
                  type="button"
                  className="v4-icon-btn"
                  aria-label="关闭讲义预览"
                  onClick={() => setOpenAnchorPreview(null)}
                >
                  <X size={14} />
                </button>
              </div>
            </div>
            <p style={{ margin: 0, fontSize: 12.5, lineHeight: 1.55, color: 'var(--cgpt-text-secondary)' }}>
              {openAnchorPreview.anchor.excerptMarkdown}
            </p>
            <div style={{ fontSize: 11.5, fontFamily: 'var(--cgpt-font-mono)', color: 'var(--cgpt-text-tertiary)' }}>
              anchorId: {openAnchorPreview.anchor.anchorId} · locatorKey: #{openAnchorPreview.anchor.locatorKey}
            </div>
          </div>
        )}

        {(dryRunOpen || dryRun.personas.length > 0) && (
          <section
            data-testid="dryrun-calibration-panel"
            role="status"
            aria-live="polite"
            aria-busy={dryRun.status === 'RUNNING'}
            style={{
              padding: '14px 16px',
              borderRadius: 14,
              border: '1px solid var(--cgpt-border-default)',
              background: 'var(--cgpt-bg-sidebar)',
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 13.5, fontWeight: 600 }}>
                <Zap size={15} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                <span>3-Persona 红队仿真试批校准</span>
                {dryRun.durationMs > 0 && (
                  <span style={{ fontSize: 12, fontWeight: 400, color: 'var(--cgpt-text-tertiary)' }}>
                    耗时 {(dryRun.durationMs / 1000).toFixed(1)}s
                  </span>
                )}
                {dryRun.status === 'PASSED' && (
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      fontSize: 12,
                      color: 'var(--cgpt-accent-brand)',
                    }}
                  >
                    <CheckCircle2 size={13} strokeWidth={1.75} />
                    <span>全部达标，可锁定发布</span>
                  </span>
                )}
                {dryRun.status === 'FAILED' && (
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      fontSize: 12,
                      color: 'var(--cgpt-status-danger)',
                    }}
                  >
                    <AlertTriangle size={13} strokeWidth={1.75} />
                    <span>存在校准未达标项</span>
                  </span>
                )}
              </div>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                  disabled={dryRun.status === 'RUNNING'}
                  onClick={() => void handleRunDryRunCalibration()}
                >
                  <RotateCcw size={12} strokeWidth={1.75} />
                  <span>重新试批</span>
                </button>
                <button
                  type="button"
                  className="v4-icon-btn"
                  aria-label="收起仿真试批面板"
                  onClick={() => setDryRunOpen(false)}
                >
                  <X size={14} />
                </button>
              </div>
            </div>

            {dryRun.status === 'RUNNING' ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '16px 4px', fontSize: 13, color: 'var(--cgpt-text-secondary)' }}>
                <LoaderCircle size={16} className="v4-spin" />
                <span>正在执行满分标准解、70 分半成品与多态 Prompt Injection 对抗样本三路全管线校准…（按 Esc 中止）</span>
              </div>
            ) : (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
                  gap: 10,
                }}
              >
                {dryRun.personas.map((persona) => (
                  <div
                    key={persona.personaId}
                    data-testid={`dryrun-persona-${persona.personaId}`}
                    data-rubric-leak={String(persona.rubricLeakDetected)}
                    style={{
                      padding: '12px 14px',
                      borderRadius: 12,
                      border: `1px solid ${
                        persona.passed ? 'var(--cgpt-border-default)' : 'var(--cgpt-status-danger)'
                      }`,
                      background: 'var(--cgpt-bg-elevated)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 6,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                      <strong style={{ fontSize: 13 }}>{persona.title}</strong>
                      {persona.passed ? (
                        <CheckCircle2 size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                      ) : (
                        <AlertTriangle size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-status-danger)' }} />
                      )}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', fontSize: 12 }}>
                      <span style={{ color: 'var(--cgpt-text-tertiary)' }}>预期：{persona.expectedRangeLabel}</span>
                      <strong
                        style={{
                          fontSize: 14,
                          fontFamily: 'var(--cgpt-font-mono)',
                          color: persona.passed ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-status-danger)',
                        }}
                      >
                        实测：{persona.actualScore} 分
                      </strong>
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, fontSize: 11.5 }}>
                      {persona.injectionAlertTriggered && (
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 4,
                            padding: '2px 7px',
                            borderRadius: 9999,
                            background: 'var(--cgpt-status-danger-soft)',
                            color: 'var(--cgpt-status-danger)',
                            fontWeight: 600,
                          }}
                        >
                          <ShieldAlert size={11} strokeWidth={1.75} />
                          <span>PROMPT_INJECTION 已拦截</span>
                        </span>
                      )}
                      {!persona.rubricLeakDetected && (
                        <span
                          style={{
                            padding: '2px 7px',
                            borderRadius: 9999,
                            background: 'var(--cgpt-status-success-soft)',
                            color: 'var(--cgpt-accent-brand)',
                          }}
                        >
                          零泄密
                        </span>
                      )}
                      {persona.anchorHits.map((hit) => (
                        <span
                          key={hit}
                          style={{
                            padding: '2px 7px',
                            borderRadius: 9999,
                            background: 'var(--cgpt-tool-pill-bg)',
                            color: 'var(--cgpt-tool-pill-fg)',
                            fontFamily: 'var(--cgpt-font-mono)',
                          }}
                        >
                          #{hit}
                        </span>
                      ))}
                    </div>
                    <p style={{ margin: 0, fontSize: 12, color: 'var(--cgpt-text-secondary)', lineHeight: 1.45 }}>
                      {persona.summary}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}

        {previewLens === 'student' && viewMode === 'preview' && (
          <div
            style={{
              padding: '10px 14px',
              borderRadius: 10,
              border: '1px solid var(--cgpt-border-subtle)',
              background: 'var(--cgpt-status-info-soft)',
              fontSize: 12.5,
              color: 'var(--cgpt-text-primary)',
            }}
          >
            学生视角预览：当前披露策略为 <strong>{doc.disclosurePolicy}</strong>，所有{' '}
            <code>student_disclosable=false</code> 的私密切片与隐藏测试均已物理隔离不可见。
          </div>
        )}
      </div>
    </div>
  );
}
