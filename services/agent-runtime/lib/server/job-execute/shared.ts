import { ordinaryBlueprint, ordinaryCandidate, ordinaryMaterialAnalysis,
  ordinaryTeachingJson, ordinaryTeachingRules, type OrdinaryTeachingModel,
} from '@/lib/server/agent-harness/ordinary-teaching';
import { persistDurableModelEvent } from '@/lib/server/durable-model-events';
import { createHash, timingSafeEqual } from 'crypto';
import { Output, stepCountIs } from 'ai';
import { NextRequest, NextResponse } from 'next/server';
import { callLLM } from '@/lib/ai/llm';
import { withModelCallJournal, type ModelCallJournalEventType } from '@/lib/ai/model-call-journal';
import { parseJsonResponse } from '@/lib/generation/json-repair';
import { CinematicExecution, CinematicExecutionError, cinematicExecutionBudget, type CinematicCallOptions } from '@/lib/server/cinematic-execution';
import { resolveModel } from '@/lib/server/resolve-model';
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
import { createLogger } from '@/lib/logger';
import {
  AISECEDU_SERVICE_HEADER,
  aiseceduInternalOrigin,
  serviceTokenForInternalCall,
} from '@/lib/server/aisecedu-integration';

export const log = createLogger('AISecEduJobIntegration');
export type CinematicModelResult = Awaited<ReturnType<typeof callLLM>>;
export const CINEMATIC_MAX_OUTPUT_TOKENS = Math.max(
  2000,
  Math.min(
    24000,
    Number.parseInt(process.env.AISECEDU_CINEMATIC_MAX_OUTPUT_TOKENS ?? '8000', 10) || 8000,
  ),
);
export type CinematicModelCall = (
  operation: (signal: AbortSignal) => Promise<CinematicModelResult>,
  options?: CinematicCallOptions,
) => Promise<CinematicModelResult>;

export type JobRequest = {
  jobId?: string;
  kind?: string;
  scope?: { ownerId?: number; dojoId?: number | null; moduleIndex?: number | null; teacherCourseware?: boolean; ordinaryTeaching?: 'material-summary' | 'candidate-plan' | 'slide-wording' | 'lesson-plan-materialize' | 'slide-layout' | 'deck-revision' | 'debate-authoring' | 'ordinary-lesson-plan-revise' };
  payload?: Record<string, unknown>;
  modelRoute?: {
    route?: string;
    provider?: string;
    actual_model?: string;
    required_model?: string | null;
    allow_degraded?: boolean;
  };
};

export const AGENT_TOOLS = new Set([
  'generation.start',
  'module.inquiry',
  'dojo.select',
  'course.list',
  'course.read',
  'course.open',
  'course.studio',
  'course.settings',
  'course.members',
  'course.create',
  'course.update',
  'course.sync',
  'course.promote',
  'course.delete',
  'course.member.add',
  'course.member.remove',
  'module.open',
  'module.create',
  'module.update',
  'module.delete',
  'challenge.open',
  'challenge.generate',
  'challenge.revise',
  'challenge.publish',
  'challenge.delete',
  'assignment.list',
  'assignment.read',
  'assignment.submissions',
  'assignment.generate',
  'assignment.update',
  'assignment.publish',
  'assignment.close',
  'assignment.delete',
  'assignment.grade.override',
  'progress.read',
  'material.list',
  'material.add_to_module',
  'material.apply_chapters',
  'candidate.generate',
  'candidate.compare',
  'artifact.list',
  'artifact.open',
  'artifact.revise',
  'artifact.validate',
  'artifact.request_publish',
  'job.list',
  'job.retry',
  'approval.list',
  'approval.approve',
  'approval.reject',
  'classroom.list',
  'classroom.prepare',
  'classroom.request_start',
  'classroom.request_end',
  'skill.list',
  'skill.read',
  'skill.create',
  'skill.update',
  'skill.toggle',
  'skill.import',
  'skill.delete',
]);

export function normalizeAgentChatResult(
  value: Record<string, unknown>,
  platformFacts?: Record<string, unknown> | null,
  targetingContext = '',
): Record<string, unknown> {
  return normalizeTeacherAgentResult(value, AGENT_TOOLS, platformFacts, targetingContext);
}

export function authorized(req: NextRequest): boolean {
  const expected = serviceTokenForInternalCall();
  const supplied = req.headers.get(AISECEDU_SERVICE_HEADER) || '';
  const left = Buffer.from(expected);
  const right = Buffer.from(supplied);
  return left.length === right.length && timingSafeEqual(left, right);
}

export async function persistModelCallEvent(
  jobId: string,
  attemptCount: number,
  type: ModelCallJournalEventType,
  callId: string,
  detail: Record<string, unknown>,
): Promise<void> {
  await persistDurableModelEvent(
    `${aiseceduInternalOrigin()}/pwncollege_api/v1/teaching/runtime/jobs/${encodeURIComponent(jobId)}/model-events`,
    {
      [AISECEDU_SERVICE_HEADER]: serviceTokenForInternalCall(),
      'Content-Type': 'application/json',
    },
    {attemptCount, type, callId, detail},
  );
}

export function parseJson(text: string): Record<string, unknown> {
  const value = parseJsonResponse<unknown>(text);
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('Model response did not contain a JSON object');
  }
  return value as Record<string, unknown>;
}

export function resilientJsonOutput() {
  const output = Output.json({
    name: 'aisecedu_job_result',
    description: '玄甲可持久化、可校验的任务结果 JSON 对象',
  });
  return {
    ...output,
    parseCompleteOutput: async ({ text }: { text: string }) => parseJson(text),
  };
}

export function jsonForPrompt(value: unknown, max = 140_000): string {
  const serialized = JSON.stringify(value ?? {}, null, 2);
  return serialized.length <= max ? serialized : `${serialized.slice(0, max)}\n[truncated]`;
}

export function teacherAgentContextJson(value: unknown, max = 140_000): string {
  const serialized = JSON.stringify(value ?? {}, null, 2);
  if (serialized.length > max)
    throw new Error(
      `Complete teacher-agent context exceeds the prompt limit (${serialized.length}/${max}); request sources were not truncated`,
    );
  return serialized;
}

export function completeJsonForPrompt(value: unknown, max = 140_000): string {
  const serialized = JSON.stringify(value ?? {});
  if (serialized.length > max) {
    throw new Error(
      `Complete course-material dossier exceeds the prompt limit (${serialized.length}/${max})`,
    );
  }
  return serialized;
}

export function materialDossierForPrompt(payload: Record<string, unknown>): Record<string, unknown> {
  return (
    recordValue(payload.materialDossier) || {
      coverage: recordValue(payload.materialContext) || {},
      materials: Array.isArray(payload.sourceMaterials) ? payload.sourceMaterials : [],
    }
  );
}

export function recordValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function mergeAgentDeliverables(
  existing: unknown,
  additions: unknown,
  requiredFormats: string[],
): Record<string, unknown>[] {
  const records = [
    ...(Array.isArray(existing) ? existing : []),
    ...(Array.isArray(additions) ? additions : []),
  ]
    .map((item) => recordValue(item))
    .filter((item): item is Record<string, unknown> => Boolean(item));
  const required = new Set(requiredFormats);
  const ordered = [
    ...records.filter((item) => required.has(String(item.format || '').toLowerCase())),
    ...records.filter((item) => !required.has(String(item.format || '').toLowerCase())),
  ];
  const seen = new Set<string>();
  return ordered
    .filter((item) => {
      const format = String(item.format || '').toLowerCase();
      if (!format || seen.has(format)) return false;
      seen.add(format);
      return true;
    })
    .slice(0, 4);
}

export function nonEmptyArray(value: unknown): unknown[] | null {
  return Array.isArray(value) && value.length > 0 ? value : null;
}

export function candidateText(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

export function candidateTextArray(...values: unknown[]): string[] {
  for (const value of values) {
    if (!Array.isArray(value)) continue;
    const items = value.map(candidateText).filter(Boolean);
    if (items.length) return items;
  }
  return [];
}


export function stableCandidateJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableCandidateJson(item)).join(',')}]`;
  }
  const record = recordValue(value);
  if (record) {
    return `{${Object.keys(record)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${stableCandidateJson(record[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}

export type TeachingJobModel = Awaited<ReturnType<typeof resolveModel>> | OrdinaryTeachingModel;

export function callTeachingJobJson(
  resolved: TeachingJobModel,
  params: Pick<Parameters<typeof callLLM>[0], 'maxOutputTokens' | 'output'> & {system: string; prompt: string},
  source: string,
  options: NonNullable<Parameters<typeof callLLM>[2]>,
  thinking: Parameters<typeof callLLM>[3],
) {
  if ('turn' in resolved) {
    return ordinaryTeachingJson(resolved, params.system, params.prompt, source, options.retries ?? 0, options.validate ?? (() => true));
  }
  return callLLM({...params, model: resolved.model}, source, options, thinking);
}

export async function mapWithConcurrency<T, R>(
  items: T[],
  limit: number,
  mapper: (item: T, index: number) => Promise<R>,
): Promise<R[]> {
  const results = new Array<R>(items.length);
  let cursor = 0;
  const workers = Array.from({ length: Math.min(Math.max(limit, 1), items.length) }, async () => {
    while (cursor < items.length) {
      const index = cursor++;
      results[index] = await mapper(items[index], index);
    }
  });
  await Promise.all(workers);
  return results;
}

export const COMPLETE_MATERIAL_ANALYSIS_VERSION = 'complete-map-reduce-v1';
export const MATERIAL_INDEX_VERSION = 'source-index-v1';
export const MATERIAL_ANALYSIS_SEGMENT_CHARACTERS = 24_000;
