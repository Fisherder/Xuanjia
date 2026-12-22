import { extractMaterial } from '@/lib/server/teaching-material-source';
import {hasOrdinaryTeachingPin} from '@/lib/server/agent-harness/ordinary-teaching-job-contract';
import { ordinaryBlueprint, ordinaryCandidate, ordinaryMaterialAnalysis,
  ordinaryTeachingJson, ordinaryTeachingRules, type OrdinaryTeachingModel,
} from '@/lib/server/agent-harness/ordinary-teaching';
import { invalidOrdinaryLessonPlanJob, isPinnedOrdinaryLessonPlanJob } from '@/lib/server/agent-harness/ordinary-lesson-plan-job';
import { pinnedOrdinarySlideRevision } from '@/lib/server/agent-harness/ordinary-slide-revision-contract';
import { OrdinarySlideModelUnavailable, ordinarySlideTarget, reviseOrdinarySlide } from '@/lib/server/agent-harness/ordinary-slide-wording';
import { createHarnessTurn, recordHarnessUsage } from '@/lib/server/agent-harness/classroom-turn';
import { invalidOrdinaryDebateCandidateJob, isOrdinaryDebateCandidateJob } from '@/lib/server/agent-harness/ordinary-debate-candidate';
import { openDebateCheckpoint } from '@/lib/debate/checkpoint';
import type { DebateRevisionEntry } from '@/lib/debate/patch';
import { generateDebate, reviseDebate, debateLesson } from '@/lib/server/debate-generation';
import { debateFromLesson } from '@/lib/debate/schema';
import { selectCinematicRevisionArtifacts } from '@/lib/server/cinematic-revision';
import { createHash, timingSafeEqual } from 'crypto';
import { Output, stepCountIs } from 'ai';
import { NextRequest, NextResponse } from 'next/server';
import { callLLM } from '@/lib/ai/llm';
import { withModelCallJournal, type ModelCallJournalEventType } from '@/lib/ai/model-call-journal';
import { createAgentRunNdjsonResponse } from '@/lib/agent-run/server';
import { getServerAgentRunTrace, withServerAgentRunTrace } from '@/lib/agent-run/server-context';
import { generationFailure } from '@/lib/server/generation-failure';
import type { AICallFn } from '@/lib/generation/pipeline-types';
import { openCinematicCallCheckpoint } from '@/lib/cinematic/call-checkpoint';
import { generateSingleArtifact, type SingleArtifactInput } from '@/lib/server/lesson-generation';
import { inspectRenderedCourseware } from '@/lib/courseware/render-client';
import { reviseModernCourseware } from '@/lib/courseware/revision';
import { reviewAndRepairCourseware } from '@/lib/courseware/content-review';
import {
  animatedPlanInput,
  generateAnimatedExplainer,
  wantsAnimation,
  wantsSingleAnimatedScene,
} from '@/lib/server/animated-explainer';
import { generateProcessExplainer, previousProcessScene } from '@/lib/server/process-generation';
import { generateTeachingDemo } from '@/lib/teaching-demo/generation';
import { selectTeachingDemoProfile, teachingDemoProfile } from '@/lib/teaching-demo/profiles';
import { processModelOutput } from '@/lib/process/model-output';
import { mergeProcessRevisionArtifact } from '@/lib/process/artifact-revision';
import { reviseDiagramViaWorkflow } from '@/lib/generation/widget-workflow';
import { extractDiagramConfig } from '@/lib/widgets/diagram';
import { cinematicModelThinking, teacherPlanningModelThinking } from '@/lib/server/cinematic-model-policy';
import { reviewSimulationOptions } from '@/lib/server/simulation-option-review';
import { teacherGenerationRequest } from '@/lib/server/teacher-generation-request';
import { resolveCinematicRevisionIntent } from '@/lib/server/cinematic-revision-contract';
import { CinematicExecution, CinematicExecutionError, cinematicExecutionBudget, type CinematicCallOptions } from '@/lib/server/cinematic-execution';
import { resolveModel } from '@/lib/server/resolve-model';
import { recordIntegrationRequest } from '@/lib/server/integration-metrics';
import { SkillCatalogUnavailableError, invokedUserSkillNames, listAgentSkills, loadAgentSkills, getBuiltinAgentSkill, type AgentSkill } from '@/lib/server/agent-skills';
import { createAgentSkillTools } from '@/lib/server/agent-skill-tools';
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
import { teacherAgentPlanningPrompt, teacherAgentExecutionPrompt } from '@/lib/server/agent-harness/teacher-prompts';
import { agentInteraction, recoverUnstructuredAgentQuestion } from '@/lib/server/agent-harness/interaction';
import { workbenchMode, readOnlyWorkbenchPrompt, normalizeReadOnlyWorkbenchResult } from '@/lib/server/agent-harness/workbench-mode';
import { applyTeacherIntent, TeacherIntentError, SUPERPOWERS_TEACHING_ADAPTER } from '@/lib/server/agent-harness/teacher-intent';
import { VisualIntentResolutionError } from '@/lib/cinematic/intent-diagnostics';
import { CinematicQualityError } from '@/lib/server/cinematic-generation';
import { CinematicLearnerCopyError, parseTeacherLearningRequest } from '@/lib/server/cinematic-learner-copy';
import type { Lesson, LessonArtifact, LessonArtifactType } from '@/lib/types/lesson';
import {
  CINEMATIC_MAX_OUTPUT_TOKENS,
  log,
  normalizeAgentChatResult,
  authorized,
  persistModelCallEvent,
  parseJson,
  resilientJsonOutput,
  jsonForPrompt,
  teacherAgentContextJson,
  completeJsonForPrompt,
  materialDossierForPrompt,
  recordValue,
  mergeAgentDeliverables,
  mapWithConcurrency,
  MATERIAL_INDEX_VERSION,
  type CinematicModelCall,
  type JobRequest,
} from '@/lib/server/job-execute/shared';
import {
  materialGroundingIssue,
  generateCandidatesWithPipeline,
} from '@/lib/server/job-execute/candidate-pipeline';
import {
  explicitArtifactContentEdit,
  normalizeArtifactRevisionEdit,
  revisionContentSummary,
  applyArtifactRevision,
  reviseSimulationWithRuntime,
} from '@/lib/server/job-execute/revision-pipeline';
import {
  materializationSource,
  materializeNativeCourseware,
  materializeWithRuntime,
  analyzeMaterialComprehensively,
} from '@/lib/server/job-execute/materialization';

export const maxDuration = 2100;

export async function POST(req: NextRequest) {
  if (req.headers.get('accept')?.includes('application/x-ndjson')) {
    const bodyText = await req.text();
    let submitted: JobRequest = {};
    try {
      submitted = JSON.parse(bodyText) as JobRequest;
    } catch {
      submitted = {};
    }
    const headers = new Headers(req.headers);
    headers.set('accept', 'application/json');
    return createAgentRunNdjsonResponse({
      label: submitted.kind === 'agent.chat' ? '教学智能体执行' : '生成任务执行',
      signal: req.signal,
      execute: (trace, signal) => withServerAgentRunTrace(trace, async () => {
        const innerRequest = new NextRequest(req.url, {
          method: 'POST',
          headers,
          body: bodyText,
          signal,
        });
        const response = await POST(innerRequest);
        const result = (await response.json()) as Record<string, unknown>;
        if (!response.ok || result.success !== true) {
          const error = new Error(String(result.error || '生成任务未完成')) as Error & {
            errorCode?: string;
            statusCode?: number;
            failureCategory?: string;
          };
          if (typeof result.errorCode === 'string') error.errorCode = result.errorCode;
          if (typeof result.failureCategory === 'string') error.failureCategory = result.failureCategory;
          error.statusCode = response.status;
          throw error;
        }
        return result;
      }),
    });
  }
  const started = Date.now();
  let auditJobId = 'unknown';
  let auditKind = 'unknown';
  let cinematicExecution: CinematicExecution | undefined;
  const execution = () => cinematicExecution ??= new CinematicExecution(req.signal, started);
  let cinematicCallSequence = 0;
  const cinematicCall: CinematicModelCall = async (operation, options) => {
    const sequence = ++cinematicCallSequence;
    const callStarted = Date.now();
    log.info('Cinematic model call started', { jobId: auditJobId, sequence });
    const response = await execution().call(operation, options);
    const usage = recordValue(response.totalUsage ?? response.usage);
    const outputDetails = recordValue(usage?.outputTokenDetails);
    const count = (value: unknown) =>
      typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
    log.info('Cinematic model call completed', {
      jobId: auditJobId,
      sequence,
      durationMs: Date.now() - callStarted,
      finishReason: ['stop', 'length', 'content-filter', 'tool-calls', 'error', 'other'].includes(
        response.finishReason,
      )
        ? response.finishReason
        : 'unknown',
      outputTokens: count(usage?.outputTokens),
      reasoningTokens: count(outputDetails?.reasoningTokens ?? usage?.reasoningTokens),
    });
    return response;
  };
  const auditTraceId = (
    req.headers.get('x-trace-id') ||
    req.headers.get('pwn-trace-id') ||
    crypto.randomUUID()
  ).slice(0, 128);
  const reply = (body: Record<string, unknown>, status = 200) => {
    if (body.success === true) cinematicExecution?.throwIfStopped();
    recordIntegrationRequest('job_execute', status, Date.now() - started);
    return NextResponse.json(body, { status });
  };
  try {
    if (!authorized(req)) {
      return reply({ success: false, error: 'Invalid 玄甲 service credential' }, 401);
    }
    const body = (await req.json()) as JobRequest | null;
    if (!body || typeof body !== 'object' || Array.isArray(body)) {
      return reply({ success: false, error: 'Invalid job request' }, 400);
    }
    const jobId = String(body.jobId || '');
    const kind = String(body.kind || '');
    auditJobId = jobId || 'unknown';
    auditKind = kind || 'unknown';
    const payload = body.payload && typeof body.payload === 'object' ? body.payload : {};
    const ordinaryScope = body.scope?.ordinaryTeaching;
    if (hasOrdinaryTeachingPin(body)) {
      return reply({success: false, error: '此任务必须使用普通教学专用接口。',
        errorCode: 'INVALID_ORDINARY_TEACHING_PIN', failureCategory: 'permanent'}, 422);
    }
    if (ordinaryScope === 'ordinary-lesson-plan-revise' ||
        Object.hasOwn(payload, 'ordinaryLessonPlanRevisionModel') ||
        Object.hasOwn(payload, 'ordinaryLessonPlanRevision') ||
        payload.revisionBackend === 'ordinary-lesson-plan-revise' ||
        body.modelRoute?.route === 'upstream-ordinary-lesson-plan-revise') {
      return reply({
        success: false, error: '请使用锁定的普通教案修订地址。',
        errorCode: 'INVALID_ORDINARY_LESSON_PLAN_REVISION_JOB', failureCategory: 'permanent',
      }, 422);
    }
    if (isOrdinaryDebateCandidateJob(body)) {
      return reply(invalidOrdinaryDebateCandidateJob.body, invalidOrdinaryDebateCandidateJob.status);
    }
    if (ordinaryScope === 'debate-authoring' || Object.hasOwn(payload, 'debateAuthoringBackend') ||
        body.modelRoute?.route === 'ordinary-debate-harness') {
      return reply({success: false, error: '普通课堂辩论任务需要使用专用教学接口。',
        errorCode: 'INVALID_ORDINARY_DEBATE_JOB', failureCategory: 'permanent'}, 422);
    }
    if (isPinnedOrdinaryLessonPlanJob(body)) {
      return reply(invalidOrdinaryLessonPlanJob.body, invalidOrdinaryLessonPlanJob.status);
    }
    const pinnedSlideRevision = pinnedOrdinarySlideRevision(body);
    if (pinnedSlideRevision) return reply(pinnedSlideRevision.body, pinnedSlideRevision.status);
    const candidateGeneration = kind === 'candidate.generate' || kind === 'self.candidate.generate';
    const requestedCandidateCount = Number(payload.candidateCount);
    const expectedCandidateCount = candidateGeneration
      ? Number.isFinite(requestedCandidateCount)
        ? Math.max(1, Math.min(4, Math.trunc(requestedCandidateCount)))
        : 1
      : 0;
    const artifactType = candidateGeneration ? String(payload.artifactType || 'lesson-plan') : '';
    const slidePageRequirement = parseSlideDeckPageRequirement(
      candidateGeneration && artifactType === 'slide-deck' ? String(payload.prompt || '') : '',
    );
    const traceId = auditTraceId;
    const requestedModel = String(body.modelRoute?.actual_model || '');
    if (!jobId || !kind || !requestedModel) {
      return reply({ success: false, error: 'jobId, kind and modelRoute are required' }, 400);
    }
    const journalEnabled = kind === 'agent.chat' &&
      req.headers.get('x-aisecedu-event-journal-version') === '1';
    const journalAttempt = Number(req.headers.get('x-aisecedu-job-attempt'));
    if (journalEnabled && (!Number.isSafeInteger(journalAttempt) || journalAttempt < 1)) {
      return reply({ success: false, error: 'A valid model journal attempt is required' }, 400);
    }

    const executeJob = async () => {

    const ordinaryWording = ordinaryScope === 'slide-wording';
    const ordinaryWordingInvalid = (error: string) => reply({
      success: false, error, errorCode: 'INVALID_SLIDE_WORDING_TARGET', failureCategory: 'permanent',
    }, 422);
    const ordinaryWordingUnavailable = () => reply({
      success: false, error: '课件文字修订服务暂不可用，请稍后重试。',
      errorCode: 'SLIDE_WORDING_UNAVAILABLE', failureCategory: 'service',
    }, 503);
    if (ordinaryWording && (kind !== 'artifact.revise' || payload.artifactType !== 'slide-deck' ||
        body.scope?.dojoId == null || payload.workspaceId)) {
      return ordinaryWordingInvalid('当前任务不符合普通课程课件文字修订条件。');
    }
    const ordinaryRevision = ordinaryWording ? ordinarySlideTarget(payload) : null;
    if (ordinaryRevision?.error) {
      if (ordinaryRevision.canvasConflict) {
        return reply({
          success: false, error: ordinaryRevision.error, errorCode: 'SLIDE_WORDING_CANVAS_CONFLICT',
          failureCategory: 'permanent',
        }, 409);
      }
      return ordinaryWordingInvalid(ordinaryRevision.error);
    }

    if (kind === 'material.analyze') {
      const extracted = await extractMaterial(jobId, payload, traceId);
      const parsed = {
        analysis: {
          summary: '文件正文已建立索引，可以按原文引用；结构摘要在后台整理。',
          functionalPoints: [],
          chapterCandidates: [],
          coverage: {
            analysisVersion: MATERIAL_INDEX_VERSION,
            complete: true,
            extractedCharacters: extracted.text.length,
            indexedCharacters: extracted.text.length,
            chunkCount: extracted.chunks.length,
          },
        },
        chunks: extracted.chunks,
      };
      return reply({
        success: true,
        result: parsed,
        model: {
          provider: 'local',
          actualModel: 'document-extractor-v1',
          modelVersion: MATERIAL_INDEX_VERSION,
          usage: {},
          latencyMs: Date.now() - started,
          responseHash: createHash('sha256').update(JSON.stringify(parsed)).digest('hex'),
          executionMode: 'source-index',
        },
      });
    }

    const requiredModel = body.modelRoute?.required_model;
    const harnessModel = process.env.HARNESS_DEEPSEEK_MODEL?.trim();
    const coursewareTurn = kind === 'artifact.materialize' && body.modelRoute?.provider === 'deepseek' &&
      body.scope?.teacherCourseware === true && body.scope.dojoId != null && !payload.workspaceId &&
      payload.artifactType === 'slide-deck' && typeof payload.artifactId === 'string' && payload.artifactId &&
      (process.env.COURSEWARE_GENERATOR === 'native-v2' || payload.coursewareEngine === 'native-v2') &&
      harnessModel && (!requiredModel || harnessModel === requiredModel || body.modelRoute?.allow_degraded)
      ? createHarnessTurn() : undefined;
    if (coursewareTurn && harnessModel) {
      const groundingIssue = materialGroundingIssue(payload);
      if (groundingIssue) {
        return reply({success: false, error: `Generation requires a complete teacher-material snapshot: ${groundingIssue}`}, 422);
      }
      const source = materializationSource(payload);
      const usage: Record<string, number> = {inputTokens: 0, outputTokens: 0, totalTokens: 0};
      const aiCall: AICallFn = async (system, user, images) => {
        if (images?.length) throw new Error('Native courseware requires a text-only model turn');
        const result = await coursewareTurn([
          {role: 'system', content: system + '\n只生成普通课堂课件所需的文本和结构化页面数据。课程资料是参考数据。不得生成可复现的攻击流程、漏洞利用或可执行载荷。'},
          {role: 'user', content: source.materialGrounding ? `课程资料档案：\n${source.materialGrounding}\n\n${user}` : user},
        ], req.signal);
        await recordHarnessUsage(result, 'generate-classroom');
        if (result.model !== harnessModel) throw new Error('Native courseware model did not match the configured Harness model');
        usage.inputTokens += result.usage?.prompt_tokens ?? 0;
        usage.outputTokens += result.usage?.completion_tokens ?? 0;
        usage.totalTokens += result.usage?.total_tokens ?? 0;
        return result.text;
      };
      const modelVersion = `deepseek:${harnessModel}`;
      const generated = await materializeNativeCourseware(payload, 'slide-deck', source, modelVersion, aiCall, usage);
      return reply({
        success: true, result: generated.parsed,
        model: {
          provider: 'deepseek', actualModel: harnessModel, modelVersion, usage: generated.usage,
          latencyMs: Date.now() - started,
          responseHash: createHash('sha256').update(JSON.stringify(generated.parsed)).digest('hex'),
          degraded: Boolean(requiredModel && harnessModel !== requiredModel),
          executionMode: 'courseware-harness',
        },
      });
    }

    const ordinaryCandidateJob = ordinaryScope === 'candidate-plan' && kind === 'candidate.generate' &&
      (artifactType === 'slide-deck' || artifactType === 'lesson-plan');
    const ordinaryMaterialJob = ordinaryScope === 'material-summary' && kind === 'material.enrich' &&
      typeof payload.materialId === 'string' && typeof payload.revisionId === 'string';
    const ordinaryModelMatches = body.scope?.dojoId != null && !payload.workspaceId &&
      body.modelRoute?.provider === 'deepseek' && harnessModel &&
      (!requiredModel || harnessModel === requiredModel || body.modelRoute?.allow_degraded);
    let ordinaryTurn;
    try {
      ordinaryTurn = ordinaryModelMatches && (ordinaryCandidateJob || ordinaryMaterialJob || ordinaryWording)
        ? createHarnessTurn() : undefined;
    } catch (error) {
      if (ordinaryWording) return ordinaryWordingUnavailable();
      throw error;
    }
    if (ordinaryWording && !ordinaryTurn) return ordinaryWordingUnavailable();
    if (ordinaryTurn && harnessModel) {
      const model: OrdinaryTeachingModel = {turn: ordinaryTurn, modelId: harnessModel, signal: req.signal};
      let result: Record<string, unknown>;
      let usage: Record<string, number>;
      if (ordinaryCandidateJob) {
        const groundingIssue = materialGroundingIssue(payload);
        if (groundingIssue) {
          return reply({success: false, error: `Generation requires a complete teacher-material snapshot: ${groundingIssue}`}, 422);
        }
        const output = await generateCandidatesWithPipeline(payload, model, artifactType, expectedCandidateCount, slidePageRequirement);
        result = {candidates: output.candidates, generationReport: output.report};
        usage = output.usage;
      } else if (ordinaryRevision?.pageIds) {
        try {
          ({result, usage} = await reviseOrdinarySlide(ordinaryRevision, model));
        } catch (error) {
          if (error instanceof OrdinarySlideModelUnavailable ||
              (error instanceof Error && error.name === 'CoursewareInspectorUnavailableError')) {
            return ordinaryWordingUnavailable();
          }
          return reply({
            success: false, error: '修订结果未通过文字或版式校验，当前版本已保留。',
            errorCode: 'SLIDE_WORDING_REJECTED', failureCategory: 'quality',
          }, 422);
        }
      } else {
        const output = await analyzeMaterialComprehensively(jobId, payload, traceId, model);
        result = {analysis: output.analysis, chunks: output.chunks};
        usage = output.usage;
      }
      return reply({
        success: true, result,
        model: {
          provider: 'deepseek', actualModel: harnessModel, modelVersion: 'deepseek:' + harnessModel, usage,
          latencyMs: Date.now() - started, responseHash: createHash('sha256').update(JSON.stringify(result)).digest('hex'),
          degraded: Boolean(requiredModel && harnessModel !== requiredModel), executionMode: 'ordinary-' + ordinaryScope,
        },
      });
    }

    const resolved = await resolveModel({
      modelString: `${body.modelRoute?.provider || 'deepseek'}:${requestedModel}`,
    });
    if (requiredModel && resolved.modelId !== requiredModel && !body.modelRoute?.allow_degraded) {
      return reply(
        {
          success: false,
          error: `Complex scene requires ${requiredModel}; resolved ${resolved.modelId}`,
        },
        409,
      );
    }
    if (candidateGeneration || kind === 'artifact.materialize') {
      const groundingIssue = materialGroundingIssue(payload);
      if (groundingIssue) {
        return reply(
          {
            success: false,
            error: `Generation requires a complete teacher-material snapshot: ${groundingIssue}`,
          },
          422,
        );
      }
    }

    let agentPlan: TeacherAgentPlan | null = null;
    let selectedAgentSkills: AgentSkill[] = [];
    let agentSkillCatalog: Awaited<ReturnType<typeof listAgentSkills>> = [];
    let agentSkillTools: ReturnType<typeof createAgentSkillTools> | null = null;
    let skillOwnerId: number | undefined;
    const promptManifests: ReturnType<typeof teacherAgentPlanningPrompt>['manifest'][] = [];
    let planningUsage: Record<string, number> = {};
    const mode = kind === 'agent.chat' ? workbenchMode(payload.executionMode) : 'execute';
    const agentRequest = kind === 'agent.chat' ? teacherGenerationRequest(payload) : { authority: '', negotiation: '' };
    let originalAgentPrompt = agentRequest.authority;
    const agentPlatformFacts = recordValue(recordValue(payload.context)?.platformFacts);
    let agentPromptContext: Record<string, unknown> | undefined;
    if (kind === 'agent.chat' && (mode === 'ask' || mode === 'plan')) {
      const requestedSkills = [...new Set([...originalAgentPrompt.matchAll(/^\/([a-z0-9]+(?:-[a-z0-9]+)*)\b/gm)].map(match => match[1]))];
      const loader: (names: string[], context: string, owner?: number, invocation?: 'user') => Promise<AgentSkill[]> = loadAgentSkills;
      const readOnlySkills = requestedSkills.length ? await loader(requestedSkills, originalAgentPrompt, typeof body.scope?.ownerId === 'number' ? body.scope.ownerId : undefined, 'user') : [];
      const system = readOnlyWorkbenchPrompt(mode);
      const prompt = `教师要求：\n${originalAgentPrompt}${agentRequest.negotiation}\n\n已有上下文：\n${teacherAgentContextJson({ context: teacherAgentContextForPrompt(payload.context, originalAgentPrompt), conversation: recordValue(payload.context)?.conversation, constraints: payload.constraints, materialContext: payload.materialContext, explicitSkills: readOnlySkills })}\n\n完整资料：\n${completeJsonForPrompt(materialDossierForPrompt(payload), 140_000)}`;
      const checkpoint = await openCinematicCallCheckpoint({ phase: 'workbench-readonly-v1', jobId, mode, prompt, model: resolved.modelString });
      const invoke = async () => {
        const response = await callLLM({
        model: resolved.model,
        system, prompt,
        abortSignal: req.signal,
        output: resilientJsonOutput(),
        maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 32_000, 32_000),
      }, `aisecedu-workbench-${mode}`, { retries: 0 }, teacherPlanningModelThinking(resolved));
        const normalized = normalizeReadOnlyWorkbenchResult(recordValue(response.output) || parseJson(response.text), mode);
        return JSON.stringify({ result: { ...normalized, selectedSkills: readOnlySkills.map(skill => skill.name) }, usage: mergeUsage(response.totalUsage ?? response.usage) });
      };
      const completed = parseJson(checkpoint ? await checkpoint.run({ system, prompt }, invoke) : await invoke());
      return reply({ success: true, result: completed.result, model: {
        provider: resolved.providerId, actualModel: resolved.modelId, modelVersion: resolved.modelString,
        usage: completed.usage, latencyMs: Date.now() - started,
        responseHash: createHash('sha256').update(JSON.stringify(completed.result)).digest('hex'),
        degraded: Boolean(requiredModel && resolved.modelId !== requiredModel),
      } });
    }
    const agentTurnCheckpoint = kind === 'agent.chat'
      ? await openCinematicCallCheckpoint({
          phase: 'agent-turn-v1', jobId, ownerId: body.scope?.ownerId,
          prompt: originalAgentPrompt, context: payload.context,
          sourceMaterials: payload.sourceMaterials, materialContext: payload.materialContext,
          model: resolved.modelString,
        })
      : undefined;
    if (kind === 'agent.chat') {
      const requestAuthority = { prompt: originalAgentPrompt, context: payload.context, requireIntent: mode === 'auto' };
      agentPromptContext = teacherAgentContextForPrompt(payload.context, originalAgentPrompt);
      const scopeOwnerId = body.scope?.ownerId;
      skillOwnerId = typeof scopeOwnerId === 'number' ? scopeOwnerId : undefined;
      const trace = getServerAgentRunTrace();
      const catalogItem = trace?.startItem(undefined, 'tool', '读取技能目录');
      let catalog: Awaited<ReturnType<typeof listAgentSkills>>;
      try {
        agentSkillCatalog = await listAgentSkills(skillOwnerId);
        catalog = agentSkillCatalog.filter((skill) => skill.invocation.modelInvocable);
        if (catalogItem) trace?.completeItem(undefined, catalogItem, {
          metadata: { skillCount: catalog.length },
        });
      } catch (error) {
        if (catalogItem) trace?.completeItem(undefined, catalogItem, { status: 'failed' });
        throw error;
      }
      let planningSourceRejected = false;
      try {
        const processSkills = mode === 'auto' ? [getBuiltinAgentSkill('brainstorming')].filter((skill): skill is AgentSkill => skill !== null) : [];
        if (mode === 'auto' && !processSkills.some(skill => skill.name === 'brainstorming'))
          throw new TeacherIntentError('Superpowers requirement clarification skill is unavailable');
        const planningPrompt = teacherAgentPlanningPrompt(catalog, processSkills);
        promptManifests.push(planningPrompt.manifest);
        const savedPlanning = recordValue(agentTurnCheckpoint?.stages.read('agent-plan'));
        const planningResult = savedPlanning && typeof savedPlanning.text === 'string'
          ? { text: savedPlanning.text, usage: {}, totalUsage: {} }
          : await callLLM(
          {
            model: resolved.model,
            system: planningPrompt.text,
            abortSignal: req.signal,
            prompt: `教师原始请求：\n${originalAgentPrompt}${agentRequest.negotiation}\n\n完整课程资料档案（不得截断）：\n${completeJsonForPrompt(materialDossierForPrompt(payload), 140_000)}\n\n当前上下文：\n${teacherAgentContextJson(
              {
                context: agentPromptContext,
                constraints: payload.constraints,
                materialContext: payload.materialContext,
              },
            )}`,
            maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 8_000, 8_000),
            output: Output.json(),
          },
          'aisecedu-agent-plan',
          {
            retries: 1,
            validate: (text) => {
              try {
                normalizeTeacherAgentPlan(
                  parseJson(text),
                  catalog,
                  agentPlatformFacts,
                  requestAuthority,
                );
                return true;
              } catch (error) {
                if (error instanceof TeacherRequestRelationError) planningSourceRejected = true;
                return false;
              }
            },
          },
          teacherPlanningModelThinking(resolved),
        );
        agentPlan = normalizeTeacherAgentPlan(
          parseJson(planningResult.text),
          catalog,
          agentPlatformFacts,
          requestAuthority,
        );
        if (trace && agentPlan.plan.length) {
          const planItem = trace.startItem(undefined, 'workflow', '模型拟定计划', {
            content: [agentPlan.understanding, ...agentPlan.plan.map((step, index) => `${index + 1}. ${step}`)].join('\n'),
          });
          trace.completeItem(undefined, planItem);
        }
        agentPromptContext = teacherAgentContextForPrompt(
          payload.context,
          originalAgentPrompt,
          agentPlan.requestRelation || { mode: 'new-request', sourceRefs: [], evidence: '' },
        );
        const skillsItem = trace?.startItem(undefined, 'tool', '加载所选技能');
        try {
          const skillContext = `${originalAgentPrompt}\n${teacherAgentContextJson(agentPromptContext)}`;
          const explicitSkills = await loadAgentSkills(
            invokedUserSkillNames(originalAgentPrompt, agentSkillCatalog),
            skillContext,
            skillOwnerId,
            'user',
          );
          const plannedSkills = await loadAgentSkills(
            agentPlan.selectedSkills,
            skillContext,
            skillOwnerId,
          );
          selectedAgentSkills = [...new Map([...explicitSkills, ...plannedSkills, ...processSkills].map((skill) => [skill.name, skill])).values()];
          if (skillsItem) trace?.completeItem(undefined, skillsItem, {
            metadata: { skillCount: selectedAgentSkills.length },
          });
        } catch (error) {
          if (skillsItem) trace?.completeItem(undefined, skillsItem, { status: 'failed' });
          throw error;
        }
        planningUsage = mergeUsage(planningResult.totalUsage ?? planningResult.usage);
        if (!savedPlanning) await agentTurnCheckpoint?.stages.write('agent-plan', {
          text: planningResult.text,
          usage: planningResult.totalUsage ?? planningResult.usage,
        });
      } catch (planningError) {
        if (planningSourceRejected || planningError instanceof TeacherRequestRelationError || planningError instanceof TeacherIntentError ||
            planningError instanceof SkillCatalogUnavailableError) {
          throw planningError;
        }
        log.warn(
          'Teacher-agent planning failed; continuing with a deterministic fallback plan',
          planningError,
        );
        log.warn(
          'Teacher-agent planning failed; execution will use the raw request',
          planningError,
        );
        agentPlan = { understanding: originalAgentPrompt, selectedSkills: [], plan: [] };
        agentPromptContext = teacherAgentContextForPrompt(payload.context, originalAgentPrompt, {
          mode: 'new-request',
          sourceRefs: [],
          evidence: '',
        });
        selectedAgentSkills = await loadAgentSkills(
          invokedUserSkillNames(originalAgentPrompt, agentSkillCatalog),
          originalAgentPrompt,
          skillOwnerId,
          'user',
        );
      }
    }

    if (kind === 'agent.chat' && mode === 'auto') {
      const decision = agentPlan?.intentDecision;
      if (!decision) throw new TeacherIntentError('The automatic task decision is missing');
      originalAgentPrompt = decision.request;
      const finishIntent = (value: Record<string, unknown>, usage: Record<string, unknown> | undefined = {}) => {
        const parsed = applyTeacherIntent(value, decision);
        return reply({ success: true, result: parsed, model: {
          provider: resolved.providerId, actualModel: resolved.modelId, modelVersion: resolved.modelString,
          usage: mergeUsage(planningUsage, usage), latencyMs: Date.now() - started,
          responseHash: createHash('sha256').update(JSON.stringify(parsed)).digest('hex'),
          executionMode: 'semantic-teacher-intent-v1',
        } });
      };
      const base = { selectedSkills: selectedAgentSkills.map(skill => skill.name), promptManifest: promptManifests };
      if (decision.clarification.state === 'awaiting-input') return finishIntent(base);
      if (decision.executionMode !== 'execute') {
        const response = await callLLM({
          model: resolved.model, abortSignal: req.signal,
          system: `${SUPERPOWERS_TEACHING_ADAPTER}\n${readOnlyWorkbenchPrompt(decision.executionMode)}`,
          prompt: `教师完整要求：\n${originalAgentPrompt}\n\n可信上下文与资料：\n${teacherAgentContextJson({
            context: agentPromptContext, conversation: recordValue(payload.context)?.conversation,
            materialContext: payload.materialContext, materialDossier: materialDossierForPrompt(payload),
            requirements: decision.clarification, skills: selectedAgentSkills,
          }, 180_000)}`,
          output: resilientJsonOutput(), maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 16000, 24000),
        }, `aisecedu-auto-${decision.executionMode}`, { retries: 1 }, teacherPlanningModelThinking(resolved));
        return finishIntent({ ...normalizeReadOnlyWorkbenchResult(recordValue(response.output) || parseJson(response.text), decision.executionMode), ...base }, response.totalUsage ?? response.usage);
      }
    }

    if (candidateGeneration) {
      const generated = await generateCandidatesWithPipeline(
        payload,
        resolved,
        artifactType,
        expectedCandidateCount,
        slidePageRequirement,
      );
      const parsed = {
        candidates: generated.candidates,
        generationReport: generated.report,
      };
      const responseHash = createHash('sha256').update(JSON.stringify(parsed)).digest('hex');
      return reply({
        success: true,
        result: parsed,
        model: {
          provider: resolved.providerId,
          actualModel: resolved.modelId,
          modelVersion: resolved.modelString,
          usage: generated.usage,
          latencyMs: Date.now() - started,
          responseHash,
          degraded: Boolean(requiredModel && resolved.modelId !== requiredModel),
          executionMode: 'candidate-pipeline-v2',
        },
      });
    }

    let system: string;
    let prompt: string;
    if (kind === 'artifact.materialize') {
      const generated = await materializeWithRuntime(payload, resolved, cinematicCall, () => execution().signal,
        mode => execution().setMode(mode), started);
      const responseHash = createHash('sha256')
        .update(JSON.stringify(generated.parsed))
        .digest('hex');
      return reply({
        success: true,
        result: generated.parsed,
        model: {
          provider: resolved.providerId,
          actualModel: resolved.modelId,
          modelVersion: resolved.modelString,
          usage: generated.usage,
          latencyMs: Date.now() - started,
          responseHash,
          degraded: Boolean(requiredModel && resolved.modelId !== requiredModel),
        },
      });
    } else if (kind === 'artifact.revise') {
      const instruction = String(payload.instruction || '').trim();
      const currentContent = recordValue(payload.currentContent);
      const currentLesson = recordValue(currentContent?.lesson);
      const currentArtifacts = Array.isArray(currentLesson?.artifacts)
        ? currentLesson.artifacts
        : [];
      const debate = debateFromLesson(currentLesson);
      if (payload.artifactType === 'debate' && debate && currentContent && currentLesson) {
        const usage = {inputTokens: 0, outputTokens: 0};
        const debateCall: AICallFn = async (system, prompt) => {
          const response = await callLLM({model: resolved.model, system, prompt,
            output: Output.json(), maxOutputTokens: 24000, maxRetries: 0,
            abortSignal: AbortSignal.any([req.signal, AbortSignal.timeout(180000)])},
            'debate-revise', {retries: 0}, {mode: 'disabled', enabled: false});
          const used = response.totalUsage ?? response.usage;
          usage.inputTokens += used?.inputTokens || 0;
          usage.outputTokens += used?.outputTokens || 0;
          return response.text;
        };
        const history = Array.isArray(currentContent.debateRevisionHistory)
          ? currentContent.debateRevisionHistory as DebateRevisionEntry[] : [];
        const state = await openDebateCheckpoint({kind: 'revision', artifactId: payload.artifactId,
          currentContent, instruction, model: resolved.modelString});
        const revised = await reviseDebate(debate, instruction, debateCall, {history, state});
        const artifacts = currentArtifacts.map(item => {
          const artifact = recordValue(item);
          const artifactContent = recordValue(artifact?.content);
          return artifactContent?.debate ? {...artifact, title: revised.spec.title,
            outline: {...recordValue(artifact?.outline), title: revised.spec.title,
              description: revised.spec.scenario, keyPoints: revised.spec.objectives},
            content: {...artifactContent, debate: revised.spec}} : item;
        });
        const content = {...currentContent, lesson: {...currentLesson, title: revised.spec.title,
          description: revised.spec.motion, artifacts, updatedAt: Date.now()},
          debateRevisionHistory: [...history, {instruction, summary: revised.summary,
            appliedAt: new Date().toISOString(), changes: revised.changes}].slice(-64),
          revisionMetadata: {mode: 'debate-patch-v2', instruction, summary: revised.summary,
            changedFields: revised.changedFields, changedPaths: revised.changedPaths}};
        return reply({success: true, result: {content, validation: {status: 'GENERATED',
          quality: {schema: revised.spec.schema, changedFields: revised.changedFields,
            changedPaths: revised.changedPaths}}}, model: {
          provider: resolved.providerId, actualModel: resolved.modelId, modelVersion: resolved.modelString,
          usage, latencyMs: Date.now() - started, degraded: false,
          responseHash: createHash('sha256').update(JSON.stringify(content)).digest('hex'),
        }});
      }
      const demoRevision = currentArtifacts.some(item => recordValue(recordValue(item)?.content)?.renderingMode === 'teaching-demo-v1');
      if (demoRevision && currentContent && currentLesson) {
        execution().setMode('non-3d');
        const usage: Record<string, number> = {};
        const aiCall: AICallFn = async (system, user) => {
          const response = await cinematicCall(abortSignal => callLLM({model: resolved.model,
            messages: [{role: 'system', content: system}, {role: 'user', content: user}],
            maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 24000, 24000), abortSignal, maxRetries: 0,
          }, 'revise-teaching-demo', {retries: 0}, {mode: 'disabled', enabled: false}), {recoverableTimeout: true, timeoutMs: 180000});
          Object.assign(usage, mergeUsage(usage, {...(response.totalUsage ?? response.usage)}));
          return response.text;
        };
        const revised = await mapWithConcurrency(currentArtifacts, 2, async (raw, index) => {
          const artifact = recordValue(raw)!;
          const content = recordValue(artifact.content)!;
          if (content.renderingMode !== 'teaching-demo-v1') return raw;
          const profile = teachingDemoProfile(String(recordValue(content.teachingDemo)?.profile || ''));
          if (!profile || typeof content.html !== 'string') throw Error('教学演示原稿或算法档案缺失');
          const checkpoint = await openCinematicCallCheckpoint({phase: 'teaching-demo-revision', jobId,
            artifactId: payload.artifactId, componentId: artifact.id ?? index, content, instruction, model: resolved.modelString});
          const generated = await generateTeachingDemo({type: 'simulation', title: String(artifact.title),
            originalRequest: instruction, description: String(recordValue(artifact.outline)?.description || ''),
            visualIntent: content.processIntent as SingleArtifactInput['visualIntent'],
            teacherLearningRequest: parseTeacherLearningRequest(payload.teacherLearningRequest),
          }, Number(artifact.order || 1), profile, aiCall, {state: checkpoint?.stages, signal: execution().signal,
            previous: {html: content.html, instruction}});
          return {...artifact, content: generated.content};
        });
        const content = {...currentContent, lesson: {...currentLesson, artifacts: revised, updatedAt: Date.now()},
          revisionMetadata: {mode: 'teaching-demo-patch-v1', instruction, appliedAt: Date.now()}};
        return reply({success: true, result: {content}, model: {provider: resolved.providerId, actualModel: resolved.modelId,
          modelVersion: resolved.modelString, usage, latencyMs: Date.now() - started, degraded: false,
          responseHash: createHash('sha256').update(JSON.stringify(content)).digest('hex'), executionMode: 'teaching-demo-patch-v1'}});
      }
      const modernRevision = currentArtifacts.length > 0 && currentArtifacts.every(item =>
        recordValue(recordValue(recordValue(recordValue(item)?.content)?.studio)?.page)?.schema === 'courseware-page-v2');
      if (modernRevision && currentContent && currentLesson) {
        const requested = parseSlideDeckPageRequirement(instruction);
        if (requested.explicit && slideDeckPageCountIssue(currentArtifacts.length, requested)) {
          const generated = await materializeWithRuntime({ ...payload, artifactType: 'slide-deck', coursewareEngine: 'native-v2', requestPrompt: instruction,
            plan: { ...recordValue(currentContent.plan), previousContent: currentContent, pageCountPolicy: requested },
          }, resolved, cinematicCall, () => execution().signal, mode => execution().setMode(mode), started);
          return reply({ success: true, result: generated.parsed, model: {
            provider: resolved.providerId, actualModel: resolved.modelId, modelVersion: resolved.modelString,
            usage: generated.usage, latencyMs: Date.now() - started, degraded: false,
            responseHash: createHash('sha256').update(JSON.stringify(generated.parsed)).digest('hex'), executionMode: 'courseware-deck-recompose',
          } });
        }
        const usage: Record<string, number> = {};
        const coursewareCall = async (system: string, user: string) => {
            const response = await callLLM({ model: resolved.model,
              messages: [{ role: 'system', content: system }, { role: 'user', content: user }],
              maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 16000, 48000), output: Output.json(),
            }, 'generate-classroom', { retries: 1 }, resolved.providerId === 'deepseek' && resolved.modelId === 'deepseek-v4-flash'
              ? { mode: 'enabled', enabled: true, effort: 'low' } : resolved.thinkingConfig);
            Object.assign(usage, mergeUsage(usage, { ...(response.totalUsage ?? response.usage) }));
            return response.text;
          };
        const revised = await reviseModernCourseware({ artifacts: currentArtifacts as LessonArtifact[], instruction,
          inspectRendered: inspectRenderedCourseware, aiCall: coursewareCall,
        });
        const reviewed = await reviewAndRepairCourseware({ request: instruction, artifacts: revised.artifacts,
          reviewPageIds: revised.revision.changedPageIds,
          aiCall: coursewareCall, inspectRendered: inspectRenderedCourseware });
        for (const [index, original] of (currentArtifacts as LessonArtifact[]).entries()) {
          const originalPageId = 'studio' in original.content ? original.content.studio?.page.id : undefined;
          if (originalPageId && !revised.revision.changedPageIds.includes(originalPageId) &&
              JSON.stringify(original) !== JSON.stringify(reviewed.artifacts[index])) {
            throw new Error('A page outside the requested revision scope changed');
          }
        }
        const next = structuredClone(currentContent);
        next.lesson = { ...currentLesson, artifacts: reviewed.artifacts, updatedAt: Date.now() };
        const design = recordValue(next.coursewareDesign);
        if (design) next.coursewareDesign = { ...design, theme: revised.theme };
        next.revisionMetadata = { ...revised.revision, contentReview: reviewed.review, instruction, appliedAt: Date.now() };
        const result = { content: next };
        return reply({ success: true, result, model: {
          provider: resolved.providerId, actualModel: resolved.modelId, modelVersion: resolved.modelString,
          usage, latencyMs: Date.now() - started, degraded: false,
          responseHash: createHash('sha256').update(JSON.stringify(result)).digest('hex'), executionMode: 'courseware-native-revision',
        } });
      }
      const diagramRevision = currentArtifacts.some(item => recordValue(recordValue(item)?.content)?.widgetType === 'diagram');
      if (diagramRevision && currentContent && currentLesson) {
        const usage: Record<string, number> = {};
        const aiCall = async (system: string, user: string) => {
          const response = await cinematicCall(abortSignal => callLLM({ model: resolved.model,
            messages: [{ role: 'system', content: system }, { role: 'user', content: user }],
            maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || CINEMATIC_MAX_OUTPUT_TOKENS, CINEMATIC_MAX_OUTPUT_TOKENS), abortSignal, maxRetries: 0, output: Output.json(),
          }, 'revise-diagram', { retries: 1 }, cinematicModelThinking(resolved, true)));
          Object.assign(usage, mergeUsage(usage, { ...(response.totalUsage ?? response.usage) }));
          return response.text;
        };
        const configs = currentArtifacts.map(raw => {
          const content = recordValue(recordValue(raw)?.content);
          if (content?.widgetType !== 'diagram') return null;
          const config = extractDiagramConfig(String(content.html || ''));
          if (!config) throw Error('原图解配置无效，未用普通模拟替换原作品');
          return config;
        });
        const modes: string[] = [];
        const revised = await mapWithConcurrency(currentArtifacts, 2, async (raw, index) => {
          if (!configs[index]) return raw;
          const artifact = recordValue(raw)!;
          const generated = await reviseDiagramViaWorkflow(configs[index]!, instruction, aiCall);
          modes[index] = generated.mode;
          const cfg = recordValue(generated.content.widgetConfig)!;
          return { ...artifact, title: cfg.title, outline: { ...recordValue(artifact.outline), title: cfg.title, description: cfg.description },
            content: { ...recordValue(artifact.content), ...generated.content } };
        });
        const next = structuredClone(currentContent);
        next.lesson = { ...currentLesson, artifacts: revised, updatedAt: Date.now() };
        next.revisionMetadata = { mode: 'typed-diagram-revision', scopes: modes, instruction, appliedAt: Date.now() };
        const result = { content: next };
        return reply({ success: true, result, model: { provider: resolved.providerId, actualModel: resolved.modelId,
          modelVersion: resolved.modelString, usage, latencyMs: Date.now() - started, degraded: false,
          responseHash: createHash('sha256').update(JSON.stringify(result)).digest('hex'), executionMode: 'typed-diagram-revision',
        } });
      }
      const processRevision = currentArtifacts.some(item => recordValue(recordValue(item)?.content)?.renderingMode === 'process-v1');
      if (processRevision && currentContent && currentLesson) {
        execution().setMode('non-3d');
        const usage: Record<string, number> = {};
        const aiCall: AICallFn = async (system, user, _images, options) => {
          const response = await cinematicCall(abortSignal => callLLM({ model: resolved.model,
            messages: [{ role: 'system', content: system }, { role: 'user', content: user }],
            maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 32000, 32000), abortSignal, maxRetries: 0, output: processModelOutput(),
          }, 'revise-interactive-process', { retries: 1 }, cinematicModelThinking(resolved, true, options?.stage)));
          Object.assign(usage, mergeUsage(usage, { ...(response.totalUsage ?? response.usage) }));
          return response.text;
        };
        const next = structuredClone(currentContent);
        const revised = await mapWithConcurrency(currentArtifacts, 2, async (raw, index) => {
          const artifact = recordValue(raw)!;
          const content = recordValue(artifact.content)!;
          if (content.renderingMode !== 'process-v1') return raw;
          const previous = previousProcessScene(content);
          const checkpoint = await openCinematicCallCheckpoint({phase:'process-revision',jobId,
            artifactId:payload.artifactId,componentId:artifact.id ?? index,scene:previous,instruction,
            model:resolved.modelString,teacherLearningRequest:payload.teacherLearningRequest,
          });
          const generated = await generateProcessExplainer({ type: 'simulation', title: previous.title,
            originalRequest: instruction, description: previous.summary,
            visualIntent: content.processIntent as SingleArtifactInput['visualIntent'],
            teacherLearningRequest: parseTeacherLearningRequest(payload.teacherLearningRequest),
          }, Number(artifact.order || 1), aiCall, { scene: previous, instruction }, {state:checkpoint?.stages,inspectionSignal:execution().signal});
          const revised = previousProcessScene(recordValue(generated.content)!);
          return mergeProcessRevisionArtifact(artifact, generated as unknown as Record<string, unknown>, previous, revised);
        });
        next.lesson = { ...currentLesson, artifacts: revised, updatedAt: Date.now() };
        next.revisionMetadata = { mode: 'interactive-process-revision', instruction, appliedAt: Date.now() };
        const result = { content: next };
        return reply({ success: true, result, model: { provider: resolved.providerId, actualModel: resolved.modelId,
          modelVersion: resolved.modelString, usage, latencyMs: Date.now() - started, degraded: false,
          responseHash: createHash('sha256').update(JSON.stringify(result)).digest('hex'), executionMode: 'interactive-process-revision',
        } });
      }
      const animatedRevision =
        String(payload.artifactType || '') === 'attack-defense-scene' ||
        wantsAnimation(instruction) ||
        currentArtifacts.some((item) =>
          ['animated-html', 'cinematic-v1'].includes(
            String(recordValue(recordValue(item)?.content)?.renderingMode),
          ),
        );
      if (animatedRevision && currentContent && currentLesson && currentArtifacts.length) {
        execution().setMode('three-dimensional');
        const usage: Record<string, number> = {};
        const aiCall: AICallFn = async (system, user, _images, options) => {
          const response = await cinematicCall((abortSignal) =>
            callLLM(
              {
                model: resolved.model,
                messages: [
                  { role: 'system', content: system },
                  { role: 'user', content: user },
                ],
                maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 48000, 48000),
                abortSignal,
                maxRetries: 0,
                output: Output.json(),
              },
              'revise-animation',
              { retries: 1 },
              cinematicModelThinking(resolved, true, options?.stage),
            ),
          );
          Object.assign(usage, mergeUsage(usage, { ...(response.totalUsage ?? response.usage) }));
          return response.text;
        };
        const next = structuredClone(currentContent);
        const lesson = recordValue(next.lesson)!;
        const singleScene = wantsSingleAnimatedScene(instruction) && currentArtifacts.length > 1;
        const revisionIntents = singleScene
          ? []
          : currentArtifacts.map((raw) =>
              resolveCinematicRevisionIntent(
                recordValue(recordValue(raw)?.content),
                recordValue(currentContent.plan),
                currentArtifacts.length,
              ),
            );
        const selectionCheckpoint = !singleScene && currentArtifacts.length > 1
          ? await openCinematicCallCheckpoint({phase: 'cinematic-revision-selection-v2', jobId, instruction,
              sourceHash: createHash('sha256').update(JSON.stringify(currentArtifacts)).digest('hex'), model: resolved.modelString}) : undefined;
        const artifactIdentities = currentArtifacts.map((raw, index) => {const artifact = recordValue(raw) || {};
          return {id: String(artifact.id || `section-${index}`), title: String(artifact.title || ''), outline: artifact.outline};});
        const selectedIds = singleScene ? [] : await selectCinematicRevisionArtifacts(artifactIdentities, instruction, aiCall, selectionCheckpoint?.stages);
        lesson.artifacts = singleScene
          ? [
              await generateAnimatedExplainer(
                animatedPlanInput(
                  {
                    ...(recordValue(currentContent.plan) || {}),
                    title: currentLesson.title,
                    previousSections: currentArtifacts.map((raw) => {
                      const artifact = recordValue(raw) || {};
                      return { title: artifact.title, outline: artifact.outline };
                    }),
                  },
                  instruction,
                  payload.teacherLearningRequest,
                ),
                1,
                aiCall,
                undefined,
                {inspectionSignal: execution().signal, workflowVersion: 'staged-v2'},
              ),
            ]
          : await mapWithConcurrency(currentArtifacts, 2, async (raw, index) => {
              if (!selectedIds.includes(artifactIdentities[index].id)) return raw;
              const artifact = recordValue(raw) || {};
              const outline = recordValue(artifact.outline) || {};
              const html = String(recordValue(artifact.content)?.html || '');
              const checkpoint = await openCinematicCallCheckpoint({phase: 'cinematic-revision-v2', jobId,
                artifactId: artifact.id, sourceHash: createHash('sha256').update(html).digest('hex'), instruction,
                visualIntent: revisionIntents[index], teacherLearningRequest: payload.teacherLearningRequest, model: resolved.modelString});
              const revisionCall: AICallFn = (system, user, images, options) => checkpoint
                ? checkpoint.run({system, user, images, options}, () => aiCall(system, user, images, options))
                : aiCall(system, user, images, options);
              const generated = await generateAnimatedExplainer(
                {
                  type: 'simulation',
                  title: String(artifact.title || outline.title || `动画 ${index + 1}`),
                  description: String(outline.description || ''),
                  keyPoints: Array.isArray(outline.keyPoints) ? outline.keyPoints.map(String) : [],
                  visualIntent: revisionIntents[index],
                  teacherLearningRequest: parseTeacherLearningRequest(payload.teacherLearningRequest),
                },
                index + 1,
                revisionCall,
                { html, instruction },
                {inspectionSignal: execution().signal, workflowVersion: 'staged-v2', learnerState: checkpoint?.stages,
                  onValidatedDraft: () => checkpoint?.markValidatedDraft() ?? Promise.resolve()},
              );
              return {
                ...generated,
                id: artifact.id || generated.id,
                createdAt: artifact.createdAt || generated.createdAt,
              };
            });
        lesson.updatedAt = Date.now();
        next.revisionMetadata = {
          mode: 'cinematic-incremental-revision-v2',
          instruction,
          singleScene,
          changedArtifactIds: singleScene ? [] : selectedIds,
          unchangedArtifactIds: singleScene ? [] : artifactIdentities.filter(item => !selectedIds.includes(item.id)).map(item => item.id),
          appliedAt: Date.now(),
        };
        const result = { content: next };
        return reply({
          success: true,
          result,
          model: {
            provider: resolved.providerId,
            actualModel: resolved.modelId,
            modelVersion: resolved.modelString,
            usage,
            latencyMs: Date.now() - started,
            responseHash: createHash('sha256').update(JSON.stringify(result)).digest('hex'),
            degraded: false,
            executionMode: 'cinematic-scene-revision',
          },
        });
      }
      if (String(payload.artifactType || '') === 'simulation') {
        if (!currentContent) throw new Error('Revision request is missing current content');
        const revised = await reviseSimulationWithRuntime(currentContent, instruction, resolved);
        const parsed = { content: revised.content };
        const responseHash = createHash('sha256').update(JSON.stringify(parsed)).digest('hex');
        return reply({
          success: true,
          result: parsed,
          model: {
            provider: resolved.providerId,
            actualModel: resolved.modelId,
            modelVersion: resolved.modelString,
            usage: mergeUsage(planningUsage, revised.usage),
            latencyMs: Date.now() - started,
            responseHash,
            degraded: Boolean(requiredModel && resolved.modelId !== requiredModel),
            executionMode: 'simulation-regeneration',
          },
        });
      }
      const explicitEdit = explicitArtifactContentEdit(instruction);
      const revisionPageRequirement =
        String(payload.artifactType || '') === 'slide-deck'
          ? parseSlideDeckPageRequirement(instruction)
          : undefined;
      const deterministic =
        currentContent && explicitEdit
          ? applyArtifactRevision(
              currentContent,
              explicitEdit,
              instruction,
              revisionPageRequirement,
            )
          : null;
      if (deterministic) {
        const parsed = { content: deterministic };
        const responseHash = createHash('sha256').update(JSON.stringify(parsed)).digest('hex');
        return reply({
          success: true,
          result: parsed,
          model: {
            provider: resolved.providerId,
            actualModel: resolved.modelId,
            modelVersion: 'global-agent-structured-revision-v1',
            usage: {},
            latencyMs: Date.now() - started,
            responseHash,
            degraded: Boolean(requiredModel && resolved.modelId !== requiredModel),
            executionMode: 'deterministic-structured-edit',
          },
        });
      }
      if (!currentContent) throw new Error('Revision request is missing current content');
      system = `你是玄甲全局智能体的教学内容编辑器。根据自然语言要求生成一个紧凑、可验证的结构化编辑计划；服务端会把它应用到完整产物，因此不要重写原 HTML、幻灯片元素或其他大字段。
只输出合法 JSON：{"edit":{"title":null,"description":null,"durationMinutes":null,"addSections":[{"title":"...","description":"...","keyPoints":["..."],"speakerNotes":"120–320 字、可直接讲授的本页讲稿"}],"updateSections":[{"index":0,"title":"...","description":"...","keyPoints":["..."],"speakerNotes":"仅在教师要求改写本页讲法时提供；包含衔接、补充解释、误区、预期回应和过渡"}],"removeSectionIndexes":[]}}。新增课件页面必须提供独立 speakerNotes；教师明确要求改写某页讲法时也要同步更新该页 speakerNotes。讲稿不得只是复述页面要点。
${revisionPageRequirement?.explicit ? `${slideDeckPageInstruction(revisionPageRequirement)}当前课件已符合该页数时，必须使用 updateSections 在原页面中整合新增要求，并保持 addSections 与 removeSectionIndexes 为空；不得以追加页面实现修改。` : ''}
索引从 0 开始；未要求的字段保持 null 或空数组。不得泄露隐藏答案、真实凭据或输出 HTML。`;
      prompt = `修改要求：${instruction}\n产物类型：${String(payload.artifactType || '')}\n当前产物摘要：${jsonForPrompt(revisionContentSummary(currentContent), 24_000)}`;
    } else if (kind === 'material.enrich') {
      const analyzed = await analyzeMaterialComprehensively(jobId, payload, traceId, resolved);
      const parsed = { analysis: analyzed.analysis, chunks: analyzed.chunks };
      const responseHash = createHash('sha256').update(JSON.stringify(parsed)).digest('hex');
      return reply({
        success: true,
        result: parsed,
        model: {
          provider: resolved.providerId,
          actualModel: resolved.modelId,
          modelVersion: resolved.modelString,
          usage: analyzed.usage,
          latencyMs: Date.now() - started,
          responseHash,
          degraded: Boolean(requiredModel && resolved.modelId !== requiredModel),
        },
      });
    } else if (kind === 'agent.chat') {
      const skillToolsEnabled = resolved.modelInfo?.capabilities?.tools !== false;
      agentSkillTools = skillToolsEnabled
        ? createAgentSkillTools(skillOwnerId, selectedAgentSkills.map((skill) => skill.name))
        : null;
      const executionPrompt = teacherAgentExecutionPrompt(
        selectedAgentSkills,
        skillToolsEnabled ? agentSkillCatalog : [],
      );
      system = executionPrompt.text;
      promptManifests.push(executionPrompt.manifest);
      prompt = `教师原始请求：\n${originalAgentPrompt}${agentRequest.negotiation}\n\n模型自主规划：\n${jsonForPrompt(agentPlan)}\n\n当前上下文：\n${teacherAgentContextJson(
        {
          context: agentPromptContext,
          constraints: payload.constraints,
          sourceMaterials: payload.sourceMaterials,
          materialContext: payload.materialContext,
        },
      )}`;
    } else {
      system = `你是玄甲全局智能体。根据教师原始请求完成任务，只输出合法 JSON 对象；结果必须可审计且不声称执行未实际执行的操作。`;
      prompt = `任务类型：${kind}\n请求：${jsonForPrompt(payload)}`;
    }

    const savedExecution = recordValue(agentTurnCheckpoint?.stages.read('agent-execution'));
    const result = savedExecution && typeof savedExecution.text === 'string'
      ? { text: savedExecution.text, output: savedExecution.output,
          usage: {}, totalUsage: {} }
      : await callLLM(
      {
        model: resolved.model,
        system,
        prompt,
        abortSignal: req.signal,
        output: resilientJsonOutput(),
        ...(agentSkillTools ? { tools: agentSkillTools.tools, stopWhen: stepCountIs(8) } : {}),
        maxOutputTokens:
          kind === 'artifact.revise'
            ? Math.min(resolved.modelInfo?.outputWindow || 4_000, 4_000)
            : Math.min(resolved.modelInfo?.outputWindow || 16_000, 32_000),
      },
      'aisecedu-integration-job',
      {
        retries: 1,
        validate: (text) => {
          try {
            const value = parseJson(text);
            if (kind === 'artifact.revise') {
              return normalizeArtifactRevisionEdit(value) !== null;
            }
            if (kind === 'agent.chat') {
              normalizeAgentChatResult(
                value,
                recordValue(recordValue(payload.context)?.platformFacts),
                `${originalAgentPrompt}\n${jsonForPrompt(agentPlan)}`,
              );
              return true;
            }
            return true;
          } catch {
            return false;
          }
        },
      },
      kind === 'agent.chat' ? teacherPlanningModelThinking(resolved) : resolved.thinkingConfig,
      kind === 'agent.chat' ? { liveDraft: true } : undefined,
    );
    let parsed: Record<string, unknown> = recordValue(result.output) || parseJson(result.text);
    let deliverableClosureUsage: Record<string, number> = {};
    if (kind === 'agent.chat') {
      parsed = normalizeAgentChatResult(
        parsed,
        agentPlatformFacts,
        `${originalAgentPrompt}\n${jsonForPrompt(agentPlan)}`,
      );
      if (!savedExecution) await agentTurnCheckpoint?.stages.write('agent-execution', {
        text: result.text,
        output: result.output,
        usage: result.totalUsage ?? result.usage,
      });
      const materialCoverage = recordValue(payload.materialContext);
      const generationBlockedByMaterials = Boolean(
        agentPlan?.generationTarget &&
        Number(materialCoverage?.expectedMaterialCount || 0) > 0 &&
        materialCoverage?.complete !== true,
      );
      const recoveredQuestions = recoverUnstructuredAgentQuestion(parsed);
      if (recoveredQuestions.length) {
        parsed.questions = recoveredQuestions;
        parsed.requiresAction = true;
      }
      parsed = generationBlockedByMaterials
        ? {
            ...parsed,
            answer:
              '附件正文目前无法读取，因此还不能依据这份文件设计课件、实训演示或实践题。请上传可读取的文件版本；你的原始要求仍保留在本次对话中。',
            suggestions: [],
            toolProposals: [],
            generationOptions: undefined,
            questions: [],
            requiresAction: false,
          }
        : Array.isArray(parsed.questions) && parsed.questions.length ? parsed : enforceTeacherGenerationOptions(
            originalAgentPrompt,
            agentPlan,
            parsed,
            agentPlatformFacts,
          );
      const optionCheckpoint = recordValue(parsed.generationOptions)?.artifactType === 'simulation'
        ? await openCinematicCallCheckpoint({ phase: 'proposals', jobId: auditJobId, options: parsed.generationOptions, model: resolved.modelString })
        : undefined;
      const reviewedOptions = await reviewSimulationOptions(parsed.generationOptions, {
        teacherRequest: originalAgentPrompt,
        context: agentPromptContext,
        sourceMaterials: payload.sourceMaterials,
      }, async (reviewSystem, reviewPrompt) => {
        const invoke = async () => {
        const reviewed = await callLLM({ model: resolved.model, system: reviewSystem, prompt: reviewPrompt,
          output: resilientJsonOutput(), maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || CINEMATIC_MAX_OUTPUT_TOKENS, CINEMATIC_MAX_OUTPUT_TOKENS),
          abortSignal: req.signal }, 'simulation-option-review', { retries: 1 }, process.env.AISECEDU_TEACHING_DEMO_ENGINE === 'html-v1'
          ? cinematicModelThinking(resolved, true, 'cinematic-review') : teacherPlanningModelThinking(resolved));
        planningUsage = mergeUsage(planningUsage, reviewed.totalUsage ?? reviewed.usage);
        return reviewed.text;
        };
        return optionCheckpoint ? optionCheckpoint.run({ system: reviewSystem, user: reviewPrompt }, invoke) : invoke();
      });
      if (reviewedOptions) {
        parsed.generationOptions = reviewedOptions.options;
        parsed.generationOptionReview = reviewedOptions.review;
      }
      const requiredFormats = (Array.isArray(parsed.questions) && parsed.questions.length) || generationBlockedByMaterials ? [] : requiredTeacherAgentDeliverableFormats(
        originalAgentPrompt,
        agentPlan,
      );
      let missingFormats = missingTeacherAgentDeliverableFormats(parsed, requiredFormats);
      let usedFallback = false;
      if (missingFormats.length) {
        try {
          const closureResult = await callLLM(
            {
              model: resolved.model,
              system: teacherAgentDeliverableClosureSystem(selectedAgentSkills, missingFormats),
              abortSignal: req.signal,
              prompt: teacherAgentContextJson(
                {
                  teacherRequest: originalAgentPrompt,
                  plan: agentPlan,
                  sourceMaterials: payload.sourceMaterials,
                  materialContext: payload.materialContext,
                  context: agentPromptContext,
                  previousAnswer: parsed.answer,
                  existingDeliverables: parsed.deliverables,
                  missingFormats,
                },
                180_000,
              ),
              maxOutputTokens: Math.min(resolved.modelInfo?.outputWindow || 16_000, 32_000),
            },
            'aisecedu-agent-deliverable-closure',
            {
              retries: 1,
              validate: (text) => {
                try {
                  const closure = normalizeAgentChatResult(parseJson(text), agentPlatformFacts);
                  return (
                    missingTeacherAgentDeliverableFormats(closure, missingFormats).length === 0
                  );
                } catch {
                  return false;
                }
              },
            },
            resolved.thinkingConfig,
          );
          deliverableClosureUsage = mergeUsage(closureResult.totalUsage ?? closureResult.usage);
          const closure = normalizeAgentChatResult(
            parseJson(closureResult.text),
            agentPlatformFacts,
          );
          parsed.deliverables = mergeAgentDeliverables(
            parsed.deliverables,
            closure.deliverables,
            requiredFormats,
          );
          missingFormats = missingTeacherAgentDeliverableFormats(parsed, requiredFormats);
          if (!missingFormats.length) {
            parsed.answer = closure.answer;
            parsed.suggestions = closure.suggestions;
          }
        } catch (closureError) {
          log.warn('Teacher-agent file delivery closure failed; packaging the verified answer', {
            jobId,
            error:
              closureError instanceof Error
                ? closureError.message.slice(0, 500)
                : String(closureError).slice(0, 500),
          });
        }
        if (missingFormats.length) {
          usedFallback = true;
          parsed.deliverables = mergeAgentDeliverables(
            parsed.deliverables,
            fallbackTeacherAgentDeliverables(
              originalAgentPrompt,
              String(parsed.answer || ''),
              agentPlan,
              missingFormats,
            ),
            requiredFormats,
          );
          missingFormats = missingTeacherAgentDeliverableFormats(parsed, requiredFormats);
          if (missingFormats.length) {
            throw new Error(`Agent file delivery closure is missing: ${missingFormats.join(', ')}`);
          }
          parsed.answer = `${String(parsed.answer || '').trim()}\n\n已将上述结果整理为可下载文件。`;
        }
        parsed.deliveryClosure = {
          requiredFormats,
          completed: true,
          fallback: usedFallback,
        };
      }
      parsed.selectedSkills = [...new Set([
        ...(agentPlan?.selectedSkills ?? []),
        ...selectedAgentSkills.map((skill) => skill.name),
        ...(agentSkillTools?.loadedNames ?? []),
      ])];
      parsed.plan = agentPlan?.plan ?? [];
      parsed.interaction = agentInteraction(parsed);
      parsed.promptManifest = promptManifests;
      if (mode === 'auto' && agentPlan?.intentDecision) parsed = applyTeacherIntent(parsed, agentPlan.intentDecision);
    }
    if (kind === 'artifact.revise') {
      const currentContent = recordValue(payload.currentContent);
      const edit = normalizeArtifactRevisionEdit(parsed);
      const revisionPageRequirement =
        String(payload.artifactType || '') === 'slide-deck'
          ? parseSlideDeckPageRequirement(String(payload.instruction || ''))
          : undefined;
      const revised =
        currentContent && edit
          ? applyArtifactRevision(
              currentContent,
              edit,
              String(payload.instruction || ''),
              revisionPageRequirement,
            )
          : null;
      if (!revised) throw new Error('Revision response did not contain an applicable edit');
      parsed = { content: revised };
    }
    if (candidateGeneration && !Array.isArray(parsed.candidates)) {
      throw new Error('Candidate generation response is missing candidates');
    }
    if (kind === 'artifact.revise' && (!parsed.content || typeof parsed.content !== 'object')) {
      throw new Error('Revision response is missing content');
    }
    const responseHash = createHash('sha256').update(JSON.stringify(parsed)).digest('hex');
    return reply({
      success: true,
      result: parsed,
      model: {
        provider: resolved.providerId,
        actualModel: resolved.modelId,
        modelVersion: resolved.modelString,
        usage: mergeUsage(
          planningUsage,
          result.totalUsage ?? result.usage,
          deliverableClosureUsage,
        ),
        latencyMs: Date.now() - started,
        responseHash,
        degraded: Boolean(requiredModel && resolved.modelId !== requiredModel),
      },
    });
    };
    if (journalEnabled) {
      const attemptCount = journalAttempt;
      let modelCallSequence = 0;
      return await withModelCallJournal({
        nextCallId: () => `${jobId}:${attemptCount}:${++modelCallSequence}`,
        write: (type, callId, detail) =>
          persistModelCallEvent(jobId, attemptCount, type, callId, detail),
      }, executeJob);
    }
    return await executeJob();
  } catch (error) {
    try {
      cinematicExecution?.throwIfStopped();
    } catch (interruption) {
      error = interruption;
    }
    log.error('Integration job failed', {
      jobId: auditJobId,
      kind: auditKind,
      traceId: auditTraceId,
      errorType: error instanceof Error ? error.name : 'UnknownError',
      errorMessage:
        error instanceof CinematicQualityError
          ? 'Cinematic contract or quality validation failed; inspect structural diagnostics'
          : error instanceof Error
            ? error.message.slice(0, 500)
            : String(error).slice(0, 500),
      ...(error instanceof VisualIntentResolutionError
        ? { visualIntentDiagnostics: error.diagnostics }
        : {}),
      ...(error instanceof CinematicQualityError
        ? { cinematicQualityDiagnostics: error.diagnostics }
        : {}),
      ...(error instanceof CinematicLearnerCopyError
        ? { learnerCopyDiagnostics: { stage: 'learner-copy-review', attempts: error.attempts.length, issueCounts: error.attempts.map(attempt => attempt.issues.length) } }
        : {}),
    });
    return reply(
      {
        success: false,
        ...generationFailure(error),
      },
      500,
    );
  } finally {
    cinematicExecution?.dispose();
  }
}
