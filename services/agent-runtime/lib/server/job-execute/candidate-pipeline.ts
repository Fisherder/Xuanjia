import { materialChapterMinimum, materialChapterOutlineIssue, slideDeckCandidateIssue } from '@/lib/server/teaching-generation-quality';
import { ordinaryBlueprint, ordinaryCandidate, ordinaryMaterialAnalysis,
  ordinaryTeachingJson, ordinaryTeachingRules, type OrdinaryTeachingModel,
} from '@/lib/server/agent-harness/ordinary-teaching';
import { createHash, timingSafeEqual } from 'crypto';
import { getServerAgentRunTrace, withServerAgentRunTrace } from '@/lib/agent-run/server-context';
import {
  runCandidatePipeline,
  type CandidatePipelineIssue,
} from '@/lib/generation/candidate-pipeline';
import {
  resolveVisualGenerationIntent,
  verifyVisualIntentSource,
  CINEMATIC_CAPABILITY_BRIEF,
} from '@/lib/cinematic/capabilities';
import { teachingDemoCapabilityBrief } from '@/lib/teaching-demo/capabilities';
import {
  parseSlideDeckPageRequirement,
  slideDeckPageCountIssue,
  slideDeckPageInstruction,
  slideDeckPageRequirementFromValue,
  type SlideDeckPageRequirement,
} from '@/lib/server/slide-page-policy';
import {
  enforceTeacherGenerationOptions,
  fallbackTeacherAgentDeliverables,
  mergeUsage,
  missingTeacherAgentDeliverableFormats,
  normalizeTeacherAgentPlan,
  normalizeTeacherAgentResult,
  requiredTeacherAgentDeliverableFormats,
  TeacherRequestRelationError,
  teacherAgentDeliverableClosureSystem,
  teacherAgentContextForPrompt,
  type TeacherAgentPlan,
} from '@/lib/server/teacher-agent';
import {
  parseJson,
  resilientJsonOutput,
  jsonForPrompt,
  completeJsonForPrompt,
  recordValue,
  nonEmptyArray,
  candidateText,
  candidateTextArray,
  stableCandidateJson,
  callTeachingJobJson,
  type TeachingJobModel,
} from '@/lib/server/job-execute/shared';
import {
  normalizedPlanSection,
  fallbackSlideDeckSections,
} from '@/lib/server/job-execute/deck-quality';

export function materialGroundingIssue(payload: Record<string, unknown>): string | null {
  const coverage = recordValue(payload.materialContext);
  const expected = Number(coverage?.expectedMaterialCount || 0);
  if (!Number.isFinite(expected) || expected < 0) return 'materialContext count is invalid';
  if (expected === 0) return null;
  if (coverage?.complete !== true) return 'course material coverage is incomplete';
  const expectedIds = Array.isArray(coverage.materialIds)
    ? coverage.materialIds.map(String).filter(Boolean)
    : [];
  const materials = Array.isArray(payload.sourceMaterials) ? payload.sourceMaterials : [];
  const readyIds = new Set(
    materials
      .map((item) => recordValue(item))
      .filter((item): item is Record<string, unknown> => Boolean(item))
      .filter((item) => recordValue(item.coverage)?.complete === true)
      .map((item) => String(item.id || ''))
      .filter(Boolean),
  );
  if (expectedIds.length !== expected || readyIds.size !== expected) {
    return 'course material snapshot does not cover every expected material';
  }
  const missing = expectedIds.filter((id) => !readyIds.has(id));
  if (missing.length) return `course material snapshot is missing: ${missing.join(', ')}`;
  const dossier = recordValue(payload.materialDossier);
  const dossierCoverage = recordValue(dossier?.coverage);
  const dossierMaterials = Array.isArray(dossier?.materials) ? dossier.materials : [];
  const dossierRecords = dossierMaterials
    .map((item) => recordValue(item))
    .filter((item): item is Record<string, unknown> => Boolean(item));
  const dossierIds = new Set(dossierRecords.map((item) => String(item.id || '')).filter(Boolean));
  if (dossierCoverage?.complete !== true || dossierIds.size !== expected) {
    return 'complete course material dossier is missing or inconsistent';
  }
  if (
    dossierRecords.some(
      (item) =>
        recordValue(item.coverage)?.complete !== true ||
        Object.keys(recordValue(item.analysis) || {}).length === 0,
    )
  ) {
    return 'course material dossier contains an incomplete analysis';
  }
  if (JSON.stringify(dossier).length > 140_000) {
    return 'complete course material dossier exceeds the generation context limit';
  }
  const dossierMissing = expectedIds.filter((id) => !dossierIds.has(id));
  return dossierMissing.length
    ? `course material dossier is missing: ${dossierMissing.join(', ')}`
    : null;
}

/**
 * Models occasionally represent an otherwise complete outline as a string,
 * an object containing `sections`, or leave the top-level array empty while
 * returning fully populated experience slides/scenes. Preserve that authored
 * content and adapt only its shape to the 玄甲 persistence contract.
 */
export function recoverCandidateOutline(content: Record<string, unknown>): unknown[] {
  const direct = nonEmptyArray(content.outline);
  if (direct) return direct;
  if (typeof content.outline === 'string' && content.outline.trim()) {
    return [content.outline.trim()];
  }
  const outlineObject = recordValue(content.outline);
  if (outlineObject) {
    for (const key of ['sections', 'items', 'steps', 'chapters', 'slides', 'scenes']) {
      const nested = nonEmptyArray(outlineObject[key]);
      if (nested) return nested;
    }
  }

  const experience = recordValue(content.experience) || recordValue(content.openmaic);
  const sources = [
    experience?.slides,
    experience?.scenes,
    recordValue(experience?.whiteboard)?.frames,
    experience?.agents,
    recordValue(experience?.quiz)?.questions,
    recordValue(experience?.lab)?.steps,
    content.activities,
    content.objectives,
  ];
  for (const source of sources) {
    const items = nonEmptyArray(source);
    if (!items) continue;
    const recovered = items
      .map((item, index) => {
        if (typeof item === 'string') return item.trim();
        const object = recordValue(item);
        if (!object) return '';
        const label = object.title || object.name || object.objective || object.description;
        return typeof label === 'string' && label.trim()
          ? { ...object, title: String(object.title || object.name || label).trim() }
          : `步骤 ${index + 1}`;
      })
      .filter(Boolean);
    if (recovered.length) return recovered;
  }
  return [];
}

export function normalizeCandidateGenerationResult(
  value: Record<string, unknown>,
  pageRequirement?: SlideDeckPageRequirement,
): Record<string, unknown> {
  if (!Array.isArray(value.candidates)) return value;
  return {
    ...value,
    candidates: value.candidates.map((candidate) => {
      const item = recordValue(candidate);
      const content = recordValue(item?.content);
      if (!item || !content) return candidate;
      const experience = recordValue(content.experience) || recordValue(content.openmaic);
      const { openmaic: _legacyExperience, ...current } = content;
      const normalized = experience ? { ...current, experience } : current;
      let outline = recoverCandidateOutline(normalized);
      if (
        String(normalized.type || '')
          .trim()
          .toLowerCase() === 'slide-deck'
      ) {
        const requirement = pageRequirement || parseSlideDeckPageRequirement('');
        const experienceSlides = Array.isArray(experience?.slides) ? experience.slides : [];
        const total = Math.max(outline.length, experienceSlides.length, 1);
        const detailed = Array.from({ length: total }, (_, index) =>
          normalizedPlanSection(outline[index], experienceSlides[index], index, total),
        ).filter((page): page is Record<string, unknown> => Boolean(page));
        outline =
          slideDeckPageCountIssue(detailed.length, requirement) === null
            ? detailed
            : fallbackSlideDeckSections(
                { ...normalized, title: item.title },
                detailed,
                requirement.preferred,
              );
      }
      return {
        ...item,
        content: {
          ...normalized,
          ...(outline.length ? { outline } : {}),
          ...(pageRequirement ? { pageCountPolicy: pageRequirement } : {}),
        },
      };
    }),
  };
}

export function candidateGenerationIssue(
  value: Record<string, unknown>,
  expectedCount: number,
  artifactType = '',
  pageRequirement: SlideDeckPageRequirement = parseSlideDeckPageRequirement(''),
  materialContext: unknown = null,
): string | null {
  if (!Array.isArray(value.candidates) || value.candidates.length !== expectedCount) {
    return `candidates must contain exactly ${expectedCount} item(s)`;
  }
  const requiredSections = [
    'type',
    'objectives',
    'outline',
    'activities',
    'assessment',
    'experience',
  ];
  const titles = new Set<string>();
  const strategies = new Set<string>();
  const contents = new Set<string>();
  const expectedMaterialIds = Array.isArray(recordValue(materialContext)?.materialIds)
    ? (recordValue(materialContext)?.materialIds as unknown[]).map(String).filter(Boolean)
    : [];
  for (let index = 0; index < value.candidates.length; index++) {
    const candidate = recordValue(value.candidates[index]);
    const content = recordValue(candidate?.content);
    if (!candidate || !content) return `candidate ${index + 1} content must be an object`;
    const missing = requiredSections.filter((section) => !(section in content));
    if (missing.length) return `candidate ${index + 1} is missing ${missing.join(', ')}`;
    if (!nonEmptyArray(content.objectives)) return `candidate ${index + 1} objectives are empty`;
    if (!nonEmptyArray(content.outline)) return `candidate ${index + 1} outline is empty`;
    const experience = recordValue(content.experience);
    if (!experience || Object.keys(experience).length === 0) {
      return `candidate ${index + 1} interactive experience is empty`;
    }
    if (artifactType === 'slide-deck') {
      const slideIssue = slideDeckCandidateIssue(content, index + 1, pageRequirement);
      if (slideIssue) return slideIssue;
    }
    if (expectedMaterialIds.length) {
      const grounding = Array.isArray(content.sourceGrounding) ? content.sourceGrounding : [];
      const covered = new Map<string, Record<string, unknown>>();
      for (const source of grounding) {
        const record = recordValue(source);
        if (record?.materialId) covered.set(String(record.materialId), record);
      }
      const missingSources = expectedMaterialIds.filter((id) => !covered.has(id));
      if (missingSources.length) {
        return `candidate ${index + 1} sourceGrounding is missing material(s): ${missingSources.join(', ')}`;
      }
      for (const id of expectedMaterialIds) {
        const uses = covered.get(id)?.uses;
        if (!Array.isArray(uses) || !uses.some((item) => candidateText(item))) {
          return `candidate ${index + 1} sourceGrounding for ${id} needs a concrete use`;
        }
      }
    }
    const title = String(candidate.title || `方案 ${index + 1}`)
      .trim()
      .toLocaleLowerCase();
    const strategy = String(candidate.strategy || '')
      .trim()
      .toLocaleLowerCase();
    if (!strategy) return `candidate ${index + 1} strategy is empty`;
    const contentKey = JSON.stringify(content);
    if (titles.has(title) || strategies.has(strategy) || contents.has(contentKey)) {
      return 'candidate titles, strategies, and content must be distinct';
    }
    titles.add(title);
    strategies.add(strategy);
    contents.add(contentKey);
  }
  return null;
}

export function candidateIssueCode(issue: string): string {
  const normalized = issue.toLocaleLowerCase();
  if (normalized.includes('exactly') || normalized.includes('contain exactly')) {
    return 'COUNT_MISMATCH';
  }
  if (normalized.includes('missing') || normalized.includes('must be an object')) {
    return 'SCHEMA';
  }
  if (
    normalized.includes('objectives') ||
    normalized.includes('outline') ||
    normalized.includes('experience')
  ) {
    return 'REQUIRED_SECTION';
  }
  if (
    normalized.includes('slide deck') ||
    normalized.includes('speaker notes') ||
    normalized.includes('layout')
  ) {
    return 'SLIDE_POLICY';
  }
  if (normalized.includes('sourcegrounding') || normalized.includes('material')) {
    return 'MATERIAL_GROUNDING';
  }
  if (normalized.includes('strategy')) return 'STRATEGY';
  if (normalized.includes('distinct')) return 'DUPLICATE_CANDIDATE';
  return 'CANDIDATE_CONTRACT';
}

export type CandidateBlueprint = {
  title: string;
  summary: string;
  strategy: string;
  variant: string;
  objectives: string[];
  outline: Array<{ title: string; purpose: string }>;
  assessment: string[];
  safety: string[];
};

export const CANDIDATE_VARIANTS = ['概念—证据—应用', '案例—推理—修复', '操作—反馈—迁移', '对比—验证—复盘'];

export function candidateVariant(ordinal: number): string {
  return CANDIDATE_VARIANTS[(Math.max(1, ordinal) - 1) % CANDIDATE_VARIANTS.length];
}

export function candidateMaterialPrompt(payload: Record<string, unknown>): Record<string, unknown> {
  const context = recordValue(payload.materialContext) || {};
  const dossier = recordValue(payload.materialDossier) || {};
  const rawMaterials = Array.isArray(dossier.materials)
    ? dossier.materials
    : Array.isArray(payload.sourceMaterials)
      ? payload.sourceMaterials
      : [];
  const materials = rawMaterials
    .map((raw) => {
      const material = recordValue(raw);
      if (!material) return null;
      const analysis = recordValue(material.analysis) || {};
      const points = Array.isArray(analysis.functionalPoints)
        ? analysis.functionalPoints.slice(0, 12).map((point) => {
            const item = recordValue(point);
            return item
              ? {
                  name: String(item.name || item.title || '').slice(0, 180),
                  evidence: String(item.evidence || item.description || '').slice(0, 700),
                }
              : String(point || '').slice(0, 700);
          })
        : [];
      const excerpts = Array.isArray(material.excerpts)
        ? material.excerpts.slice(0, 6).map((excerpt) => {
            const item = recordValue(excerpt);
            return item
              ? {
                  locator: item.locator || item.sourceLocator || {},
                  content: String(item.content || '').slice(0, 1400),
                }
              : String(excerpt || '').slice(0, 1400);
          })
        : [];
      return {
        id: String(material.id || '').slice(0, 80),
        title: String(material.title || '').slice(0, 240),
        revisionId: String(material.revisionId || '').slice(0, 80),
        sha256: String(material.sha256 || '').slice(0, 80),
        summary: String(analysis.summary || '').slice(0, 4000),
        functionalPoints: points,
        excerpts,
      };
    })
    .filter((item): item is Exclude<typeof item, null> => Boolean(item?.id));
  return {
    coverage: {
      complete: context.complete === true,
      materialIds: Array.isArray(context.materialIds) ? context.materialIds : [],
      expectedMaterialCount: Number(context.expectedMaterialCount || materials.length || 0),
    },
    materials,
  };
}

export function normalizeCandidateBlueprint(
  value: Record<string, unknown>,
  ordinal: number,
  artifactType: string,
  prompt: string,
): CandidateBlueprint {
  const legacyCandidates = Array.isArray(value.candidates) ? value.candidates : [];
  const raw =
    recordValue(value.blueprint) ||
    recordValue(legacyCandidates[Math.max(0, ordinal - 1)]) ||
    value;
  const rawContent = recordValue(raw.content);
  const rawExperience = recordValue(rawContent?.experience) || recordValue(rawContent?.openmaic);
  const title =
    candidateText(raw.title || raw.name) || `${artifactType || '教学内容'}方案 ${ordinal}`;
  const strategy = candidateText(raw.strategy) || `${candidateVariant(ordinal)} · ${artifactType}`;
  const objectives = candidateTextArray(
    raw.objectives,
    raw.learningObjectives,
    rawContent?.objectives,
  );
  const outlineSource: unknown[] =
    nonEmptyArray(raw.outline) ||
    nonEmptyArray(raw.sections) ||
    nonEmptyArray(rawContent?.outline) ||
    (Array.isArray(rawExperience?.slides) ? rawExperience.slides : null) ||
    (Array.isArray(rawExperience?.scenes) ? rawExperience.scenes : null) ||
    [];
  const outline = outlineSource
    .map((item: unknown, index: number) => {
      const record = recordValue(item);
      const sectionTitle = candidateText(record?.title || record?.name || item);
      return sectionTitle
        ? {
            title: sectionTitle.slice(0, 180),
            purpose:
              candidateText(record?.purpose || record?.description) ||
              `围绕${sectionTitle}形成可检查的理解。`,
          }
        : { title: `学习环节 ${index + 1}`, purpose: '建立一个可观察、可反馈的学习步骤。' };
    })
    .filter((item: { title: string }) => item.title)
    .slice(0, 20);
  if (!objectives.length || !outline.length) {
    throw new Error('Candidate blueprint is missing objectives or outline');
  }
  return {
    title: title.slice(0, 240),
    summary: (candidateText(raw.summary || raw.description) || prompt).slice(0, 5000),
    strategy: strategy.slice(0, 160),
    variant: (candidateText(raw.variant) || candidateVariant(ordinal)).slice(0, 120),
    objectives: objectives.slice(0, 12),
    outline,
    assessment: candidateTextArray(
      raw.assessment,
      raw.assessmentPlan,
      rawContent?.assessment,
    ).slice(0, 8),
    safety: candidateTextArray(raw.safety, raw.safetyBoundaries).slice(0, 8),
  };
}

export function candidateBlueprintSystem(
  artifactType: string,
  ordinal: number,
  count: number,
  pageRequirement: SlideDeckPageRequirement,
  materialIds: string[],
): string {
  const legacyContract = `为兼容持久化候选契约，本批最终仍必须得到一个候选；数组必须恰好包含 ${count} 项；`;
  const slideContract =
    artifactType === 'slide-deck' && pageRequirement.explicit
      ? `必须恰好生成 ${pageRequirement.preferred} 个页面；`
      : '';
  const groundingContract = materialIds.length
    ? `后续扩展阶段的 sourceGrounding 必须逐份覆盖 ${materialIds.join(', ')}；`
    : '';
  return `你是玄甲的教学题目蓝图 Agent。只负责把需求拆成一份轻量、可执行的蓝图，不生成 HTML、代码、真实凭据、flag 或完整讲稿。
${CINEMATIC_CAPABILITY_BRIEF}\n${teachingDemoCapabilityBrief()}
只输出 JSON 对象：{"blueprint":{"title":"...","summary":"...","strategy":"...","variant":"...","objectives":["..."],"outline":[{"title":"...","purpose":"..."}],"assessment":["..."],"safety":["..."]}}。
本次是第 ${ordinal}/${count} 个候选，必须采用“${candidateVariant(ordinal)}”的教学路径；title、strategy 和 outline 要与同批其他方案保持实质差异。artifactType=${artifactType}。${legacyContract}${slideContract}${groundingContract}目标和步骤要能在后续扩展阶段被直接物化，避免泛泛而谈。`;
}

export function candidateExpansionSystem(
  artifactType: string,
  pageRequirement: SlideDeckPageRequirement,
  materialIds: string[],
): string {
  const grounding = materialIds.length
    ? `sourceGrounding 必须逐一覆盖这些真实 materialId：${materialIds.join(', ')}；每项写出具体承接方式，不得只写“已参考”。`
    : '没有课程材料绑定，不能虚构材料 id。';
  const slideRule =
    artifactType === 'slide-deck'
      ? `${slideDeckPageInstruction(pageRequirement)}每页必须有 title、description、keyPoints、layout、visualBrief、speakerNotes；speakerNotes 是可直接讲授的完整讲稿，不得只复述要点。`
      : '';
  return `你是玄甲的教学题目扩展 Agent。根据给定蓝图生成一份可编辑、可预览的候选方案。只输出 JSON 对象：{"candidate":{"title":"...","summary":"...","strategy":"...","differences":["..."],"recommendation":"...","content":{"type":"${artifactType}","objectives":["..."],"outline":[{}],"activities":[{}],"assessment":{},"experience":{},"sourceGrounding":[{}]}}}。
${CINEMATIC_CAPABILITY_BRIEF}\n${teachingDemoCapabilityBrief()}
content 必须包含 objectives、outline、activities、assessment、experience；outline 不能为空，experience 必须描述真实可渲染的课堂/实验交互，不能用一段问题文字冒充。${slideRule}${grounding}只使用授权隔离教学场景，不生成面向公网的攻击自动化、真实密钥或隐藏答案。`;
}

export function candidateSourceGrounding(
  payload: Record<string, unknown>,
): Array<Record<string, unknown>> {
  const context = recordValue(payload.materialContext) || {};
  const materials = candidateMaterialPrompt(payload).materials as Array<Record<string, unknown>>;
  const byId = new Map(materials.map((material) => [String(material.id), material]));
  const ids = Array.isArray(context.materialIds)
    ? context.materialIds.map(String).filter(Boolean)
    : [];
  return ids.map((id) => {
    const material = byId.get(id);
    const title = String(material?.title || id);
    const summary = String(material?.summary || '课程材料中的相关知识与教学意图');
    return {
      materialId: id,
      uses: [`以《${title}》中的${summary.slice(0, 180)}作为题目目标、术语和案例边界。`],
      sourceLocators: Array.isArray(material?.excerpts)
        ? (material.excerpts as Array<Record<string, unknown>>)
            .slice(0, 3)
            .map((excerpt) => excerpt.locator || {})
        : [],
    };
  });
}

export function deterministicCandidateFallback(
  payload: Record<string, unknown>,
  blueprint: CandidateBlueprint,
  artifactType: string,
  pageRequirement: SlideDeckPageRequirement,
  ordinal: number,
): Record<string, unknown> {
  const topic = blueprint.title || `教学内容 ${ordinal}`;
  const objectives = blueprint.objectives.length
    ? blueprint.objectives
    : [`解释${topic}的核心机制`, `在授权环境中验证${topic}`];
  const outline =
    artifactType === 'slide-deck'
      ? fallbackSlideDeckSections({ title: topic, objectives }, [], pageRequirement.preferred)
      : blueprint.outline.length
        ? blueprint.outline.map((item, index) => ({
            title: item.title,
            description: item.purpose,
            keyPoints: [item.title, item.purpose],
            order: index + 1,
          }))
        : [
            {
              title: '目标与边界',
              description: `明确${topic}的学习目标、授权范围和成功标准。`,
              keyPoints: objectives.slice(0, 3),
              order: 1,
            },
          ];
  const experience = {
    mode: artifactType,
    variant: blueprint.variant,
    steps: outline.slice(0, 12).map((item, index) => ({
      id: `step-${index + 1}`,
      title: String((item as Record<string, unknown>).title || `步骤 ${index + 1}`),
      learnerAction: '观察证据、提出判断并记录依据。',
      feedback: '根据可观察结果确认或修正当前假设。',
    })),
    resetPolicy: 'deterministic',
  };
  return {
    title: topic,
    summary: blueprint.summary,
    strategy: `${blueprint.strategy} · variant-${ordinal}`,
    differences: [blueprint.variant, '确定性检查点与可回放过程证据'],
    recommendation: '该方案由确定性兜底生成，可直接预览并继续编辑。',
    content: {
      type: artifactType,
      objectives,
      outline,
      activities: outline.slice(0, 6).map((item, index) => ({
        title: String((item as Record<string, unknown>).title || `活动 ${index + 1}`),
        instruction: '完成当前步骤并提交观察依据。',
        expectedEvidence: '可观察状态、输入输出差异或过程记录。',
      })),
      assessment: {
        method: 'objective-and-process-evidence',
        criteria: blueprint.assessment.length
          ? blueprint.assessment
          : ['目标完成', '证据充分', '边界意识'],
      },
      experience,
      sourceGrounding: candidateSourceGrounding(payload),
    },
  };
}

export function candidateModelShape(value: Record<string, unknown>, ordinal = 1): Record<string, unknown> {
  const legacyCandidates = Array.isArray(value.candidates) ? value.candidates : [];
  const candidate =
    recordValue(value.candidate) ||
    recordValue(legacyCandidates[Math.max(0, ordinal - 1)]) ||
    value;
  const content = recordValue(candidate.content);
  if (!content) throw new Error('Candidate response is missing content');
  return {
    ...candidate,
    title: candidateText(candidate.title) || '未命名候选方案',
    summary: candidateText(candidate.summary) || '候选方案摘要',
    strategy: candidateText(candidate.strategy) || '结构化教学路径',
    differences: candidateTextArray(candidate.differences),
    recommendation: candidateText(candidate.recommendation) || '可继续审阅并物化。',
    content,
  };
}

export function candidateDistinctKey(candidate: Record<string, unknown>): string {
  const content = recordValue(candidate.content) || {};
  // A title-only comparison lets two candidates with different labels but the
  // same teaching path slip through.  Include a compact content digest so the
  // duplicate repair gate protects the actual learner experience as well.
  const contentDigest = createHash('sha256')
    .update(stableCandidateJson(content))
    .digest('hex')
    .slice(0, 24);
  return [
    candidateText(content.type),
    candidateText(candidate.title),
    candidateText(candidate.strategy),
    contentDigest,
  ]
    .join('|')
    .toLocaleLowerCase();
}


export async function generateCandidatesWithPipeline(
  payload: Record<string, unknown>,
  resolved: TeachingJobModel,
  artifactType: string,
  expectedCount: number,
  pageRequirement: SlideDeckPageRequirement,
) {
  const ordinary = 'turn' in resolved;
  const trace = getServerAgentRunTrace();
  const observed = async <T>(
    kind: 'workflow' | 'tool',
    title: string,
    operation: () => Promise<T>,
    describe?: (value: T) => string,
  ): Promise<T> => {
    const item = trace?.startItem(undefined, kind, title);
    try {
      const value = await operation();
      if (item && describe) trace?.updateItem(undefined, item, { content: describe(value).slice(0, 1600) });
      if (item) trace?.completeItem(undefined, item);
      return value;
    } catch (error) {
      if (item) trace?.completeItem(undefined, item, {
        status: 'failed',
        output: error instanceof Error ? error.message.slice(0, 1000) : '操作未完成',
      });
      throw error;
    }
  };
  const prompt = String(payload.prompt || '').trim();
  const materialIds = Array.isArray(recordValue(payload.materialContext)?.materialIds)
    ? (recordValue(payload.materialContext)?.materialIds as unknown[]).map(String).filter(Boolean)
    : [];
  const context = (ordinary ? completeJsonForPrompt : jsonForPrompt)(
    {
      prompt,
      artifactType,
      constraints: payload.constraints,
      sourceCandidates: payload.sourceCandidates,
      materialContext: candidateMaterialPrompt(payload),
      courseContext: payload.courseContext,
      personal: payload.personal,
    },
    90_000,
  );
  let usage: Record<string, number> = {};
  const addUsage = (value: unknown) => {
    const record = recordValue(value);
    if (!record) return;
    usage = mergeUsage(usage, record as Record<string, number>);
  };
  const parseCandidate = (text: string) => {
    const parsed = parseJson(text);
    if (!ordinary) return parsed;
    const validated = ordinaryCandidate(parsed, artifactType, materialIds);
    const plan = validated.candidate.content;
    if (artifactType === 'slide-deck' && slideDeckPageCountIssue(plan.outline.length, pageRequirement)) {
      throw new Error('Ordinary slide candidate did not match the required page count');
    }
    const locators = new Map(candidateSourceGrounding(payload).map(row => [row.materialId, row.sourceLocators]));
    return {candidate: {...validated.candidate, content: {...plan,
      sourceGrounding: plan.sourceGrounding.map(row => ({
        ...row,
        sourceLocators: locators.get(row.materialId) || [],
      })),
    }}};
  };
  const normalizedCandidate = (value: Record<string, unknown>, ordinal = 1) => {
    const shaped = candidateModelShape(value, ordinal);
    const shapedContent = recordValue(shaped.content) || {};
    const normalized = normalizeCandidateGenerationResult(
      {
        candidates: [
          {
            ...shaped,
            // The requested artifact type is a trusted job boundary.  A model
            // cannot silently switch a slide deck into a quiz during repair.
            content: { ...shapedContent, type: artifactType },
          },
        ],
      },
      artifactType === 'slide-deck' ? pageRequirement : undefined,
    );
    const first = (normalized.candidates as unknown[])[0] as Record<string, unknown>;
    return first;
  };
  const validate = (candidate: Record<string, unknown>): CandidatePipelineIssue[] => {
    const issue = candidateGenerationIssue(
      { candidates: [candidate] },
      1,
      artifactType,
      pageRequirement,
      payload.materialContext,
    );
    return issue ? [{ code: candidateIssueCode(issue), message: issue }] : [];
  };
  const makeBlueprint = async (ordinal: number) => {
    return observed('workflow', `构思第 ${ordinal}/${expectedCount} 个教学蓝图`, async () => {
    const response = await callTeachingJobJson(resolved,
      {
        system: ordinary ? `${ordinaryTeachingRules} 输出第 ${ordinal}/${expectedCount} 个教学蓝图，路径与同批其他候选不同。
只返回 {"blueprint":{"title":"...","summary":"...","strategy":"...","variant":"...","objectives":["..."],"outline":[{"title":"...","purpose":"..."}],"assessment":["..."],"safety":["..."]}}。` : candidateBlueprintSystem(
          artifactType,
          ordinal,
          expectedCount,
          pageRequirement,
          materialIds,
        ),
        prompt: `教学需求：${prompt}\n上下文：${context}`,
        output: resilientJsonOutput(),
        maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 3_000, 3_000),
      },
      // Keep the historical invocation label for downstream accounting.  The
      // persisted generation report carries the finer blueprint/expansion
      // stage names, so observability does not depend on this legacy label.
      'aisecedu-integration-job',
      {
        retries: 2,
        validate: (text) => {
          try {
            const parsed = parseJson(text);
            if (ordinary) ordinaryBlueprint.parse(parsed);
            normalizeCandidateBlueprint(parsed, ordinal, artifactType, prompt);
            return true;
          } catch {
            if (ordinary) return false;
            // During rolling upgrades some providers still return the former
            // {candidates:[...]} envelope.  Accept it only when it contains
            // enough material to form a real blueprint; malformed/empty
            // candidates still take the repair/fallback path.
            try {
              const parsed = parseJson(text);
              const legacy = Array.isArray(parsed.candidates)
                ? recordValue(parsed.candidates[Math.max(0, ordinal - 1)])
                : null;
              const content = recordValue(legacy?.content);
              return Boolean(
                legacy &&
                content &&
                nonEmptyArray(content.objectives) &&
                nonEmptyArray(content.outline),
              );
            } catch {
              return false;
            }
          }
        },
      },
      { mode: 'disabled', enabled: false },
    );
    addUsage(response.totalUsage ?? response.usage);
    return normalizeCandidateBlueprint(parseJson(response.text), ordinal, artifactType, prompt);
    }, (blueprint) => `${blueprint.title}\n目标：${blueprint.objectives.join('、')}\n环节：${blueprint.outline.map((step) => step.title).join(' → ')}`);
  };
  const fallbackBlueprint = (ordinal: number): CandidateBlueprint => ({
    title: `${prompt.slice(0, 80) || artifactType} · ${candidateVariant(ordinal)}`,
    summary: `围绕${prompt || artifactType}组织一条可验证的学习路径。`,
    strategy: `${candidateVariant(ordinal)} · 确定性检查点`,
    variant: candidateVariant(ordinal),
    objectives: [
      `解释${prompt || artifactType}的核心机制`,
      `在授权环境中完成并验证${prompt || artifactType}`,
    ],
    outline: [
      { title: '目标与边界', purpose: '明确学习目标、授权范围和成功标准。' },
      { title: '证据与机制', purpose: '根据可观察证据解释关键状态变化。' },
      { title: '实践与反馈', purpose: '完成一个最小实践并根据反馈修正判断。' },
      { title: '迁移与复盘', purpose: '把方法迁移到新情境并总结边界。' },
    ],
    assessment: ['目标完成', '过程证据', '安全边界'],
    safety: ['仅限授权隔离环境', '不生成真实凭据或公网攻击步骤'],
  });
  const expansionSystem = ordinary ? `${ordinaryTeachingRules} 生成 ${artifactType} 候选，仅返回 {"candidate":{"title":"...","summary":"...","strategy":"...","differences":["..."],"recommendation":"...","content":{"type":"${artifactType}","objectives":["..."],"outline":[{"title":"...","description":"...","keyPoints":["..."],"layout":"concept","visualBrief":"...","speakerNotes":"..."}],"activities":[{"title":"...","instruction":"..."}],"assessment":{"criteria":["..."]},"sourceGrounding":[{"materialId":"...","uses":["..."]}]}}}。
sourceGrounding 必须准确覆盖授权资料 ${JSON.stringify(materialIds)}。${artifactType === 'slide-deck' ? slideDeckPageInstruction(pageRequirement) : ''}`
    : candidateExpansionSystem(artifactType, pageRequirement, materialIds);
  const makeCandidate = async (blueprint: CandidateBlueprint, ordinal: number) => {
    return observed('workflow', `扩展第 ${ordinal}/${expectedCount} 个候选方案`, async () => {
    const response = await callTeachingJobJson(resolved,
      {
        system: expansionSystem,
        prompt: `教学需求：${prompt}\n候选序号：${ordinal}/${expectedCount}\n蓝图：${jsonForPrompt(blueprint, 18_000)}\n课程上下文：${context}`,
        output: resilientJsonOutput(),
        maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 16_000, 20_000),
      },
      'aisecedu-candidate-expansion',
      {
        retries: 1,
        validate: (text) => {
          try {
            const candidate = normalizedCandidate(parseCandidate(text), ordinal);
            return validate(candidate).length === 0;
          } catch {
            return false;
          }
        },
      },
      { mode: 'disabled', enabled: false },
    );
    addUsage(response.totalUsage ?? response.usage);
    return normalizedCandidate(parseCandidate(response.text), ordinal);
    }, (candidate) => `${String(candidate.title || blueprint.title)}\n生成内容类型：${artifactType}`);
  };
  const repairCandidate = async (
    candidate: Record<string, unknown>,
    blueprint: CandidateBlueprint,
    issues: CandidatePipelineIssue[],
    ordinal: number,
    repairAttempt: number,
  ) => {
    return observed('tool', `定向修复第 ${ordinal} 个候选 · 第 ${repairAttempt} 轮`, async () => {
    const response = await callTeachingJobJson(resolved,
      {
        system: `${expansionSystem}\n这是第 ${repairAttempt} 次定向修复。只修复列出的缺陷，保留蓝图目标和已有有效内容。`,
        prompt: `缺陷：${jsonForPrompt(issues, 8_000)}\n蓝图：${jsonForPrompt(blueprint, 18_000)}\n当前候选：${jsonForPrompt(candidate, 70_000)}\n上下文：${context}`,
        output: resilientJsonOutput(),
        maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 20_000, 24_000),
      },
      'aisecedu-candidate-repair',
      {
        retries: 1,
        validate: (text) => {
          try {
            const repaired = normalizedCandidate(parseCandidate(text), ordinal);
            return validate(repaired).length === 0;
          } catch {
            return false;
          }
        },
      },
      { mode: 'disabled', enabled: false },
    );
    addUsage(response.totalUsage ?? response.usage);
    return normalizedCandidate(parseCandidate(response.text), ordinal);
    }, () => `依据检查结果修复：${issues.map((issue) => issue.code).join('、')}`);
  };
  const result = await runCandidatePipeline<CandidateBlueprint, Record<string, unknown>>({
    count: expectedCount,
    maxRepairs: 1,
    concurrency: 3,
    makeBlueprint,
    fallbackBlueprint: ordinal => {
      if (ordinary) throw new Error('The ordinary teaching blueprint did not meet the teaching schema');
      return fallbackBlueprint(ordinal);
    },
    makeCandidate,
    repairCandidate,
    fallbackCandidate: (blueprint, issues, ordinal) => {
      if (ordinary) throw new Error('The ordinary teaching candidate did not meet the approved schema');
      const item = trace?.startItem(undefined, 'tool', `第 ${ordinal} 个候选使用可复现后备生成`, {
        content: issues.map((issue) => `${issue.code}: ${issue.message}`).join('\n').slice(0, 1600),
      });
      const candidate = deterministicCandidateFallback(payload, blueprint, artifactType, pageRequirement, ordinal);
      if (item) trace?.completeItem(undefined, item);
      return candidate;
    },
    normalizeCandidate: normalizedCandidate,
    validateCandidate: validate,
    distinctKey: candidateDistinctKey,
  });
  const validation = trace?.startItem(undefined, 'tool', '核对候选数量、结构与差异', {
    content: `候选：${result.candidates.length}/${expectedCount}\n生成报告：${JSON.stringify(result.report).slice(0, 1600)}`,
  });
  if (validation) trace?.completeItem(undefined, validation);
  return {
    ...result,
    materialCount: materialIds.length,
    usage,
  };
}
