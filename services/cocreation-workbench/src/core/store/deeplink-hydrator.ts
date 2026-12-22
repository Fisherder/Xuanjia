import {
  readStoredCoCreateOrigin,
  safeInternalPath,
  saveCoCreateOrigin,
} from '../../../../../packages/xuanjia-ui-kernel/core/deeplink-contract.ts';
import { BUILTIN_TEACHING_SKILLS } from './composer-machine.ts';
import type {
  ActiveModalKind,
  ActiveSkillCapsule,
  ContextPill,
  LibraryFilterTab,
} from '../types.ts';

export type DeepLinkRouteId =
  | 'L1'
  | 'L2'
  | 'L3'
  | 'L4'
  | 'L5'
  | 'L6'
  | 'L7'
  | 'L8'
  | 'L9'
  | 'L10'
  | 'L11'
  | 'L12'
  | 'L13'
  | 'L14'
  | 'L15'
  | 'L16'
  | 'L17'
  | 'L18'
  | 'L19'
  | 'L20'
  | 'L21'
  | 'L22'
  | 'L23'
  | 'L24';

export interface AuthorizedDojoCandidate {
  id: number;
  referenceId?: string;
  name: string;
  modules?: Array<{
    moduleIndex?: number;
    index?: number;
    id?: string;
    name: string;
  }>;
}

export interface DeepLinkHydrationPlan {
  routeId: DeepLinkRouteId;
  mode: 'new_chat' | 'project_landing' | 'thread';
  targetDojoId: number | null;
  targetDojoRef: string | null;
  targetThreadId: string | null;
  targetMessageId: number | null;
  targetJobId: string | null;
  targetArtifactId: string | null;
  targetFileId: string | null;
  classroomSessionId: string | null;
  prefillPrompt: string | null;
  intent: string | null;
  contextPills: ContextPill[];
  activeSkill: ActiveSkillCapsule | null;
  openModal: ActiveModalKind;
  libraryFilter?: LibraryFilterTab;
  focusComposer: boolean;
  error: string | null;
  cleanedSearch: string;
  returnTo: string | null;
  returnLabel: string | null;
}

function findAuthorizedCourse(
  dojoQuery: string | null,
  promptText: string | null,
  teacherDojos: AuthorizedDojoCandidate[],
): { course: AuthorizedDojoCandidate | null; explicitMissing: boolean } {
  if (dojoQuery && dojoQuery.trim()) {
    const raw = dojoQuery.trim();
    const byRef = teacherDojos.find(
      (d) => (d.referenceId && d.referenceId === raw) || String(d.id) === raw,
    );
    if (byRef) return { course: byRef, explicitMissing: false };
    return { course: null, explicitMissing: true };
  }

  if (promptText) {
    const quotedMatches = [
      ...promptText.matchAll(/[“"「《]([^”"」》]{1,80})[”"」》]/g),
    ].map((m) => m[1].trim());

    for (const candidateName of quotedMatches) {
      const exactMatches = teacherDojos.filter((d) => d.name.trim() === candidateName);
      if (exactMatches.length === 1) {
        return { course: exactMatches[0], explicitMissing: false };
      }
    }
  }

  return { course: null, explicitMissing: false };
}

function resolveCourseModulePill(
  course: AuthorizedDojoCandidate | null,
  moduleParam: string | null,
  promptText: string | null,
): ContextPill | null {
  if (!course) return null;
  const modules = Array.isArray(course.modules) ? course.modules : [];

  if (moduleParam !== null && moduleParam.trim() !== '') {
    const raw = moduleParam.trim();
    const numericIdx = Number(raw);
    const matched = modules.find(
      (m, idx) =>
        (Number.isInteger(numericIdx) && (m.moduleIndex ?? m.index ?? idx) === numericIdx) ||
        m.id === raw ||
        m.name === raw,
    );
    if (matched) {
      const modIdx = matched.moduleIndex ?? matched.index ?? 0;
      return {
        kind: 'module',
        id: matched.id || `module_${course.id}_${modIdx}`,
        label: `章节：${matched.name}`,
        dojoId: course.id,
        dojoRef: course.referenceId,
        moduleIndex: modIdx,
      };
    }
    if (Number.isInteger(numericIdx) && numericIdx >= 0) {
      return {
        kind: 'module',
        id: `module_${course.id}_${numericIdx}`,
        label: `第 ${numericIdx + 1} 章`,
        dojoId: course.id,
        dojoRef: course.referenceId,
        moduleIndex: numericIdx,
      };
    }
  }

  if (promptText && modules.length > 0) {
    const chapterMatch = /章节[“"「《]([^”"」》]{1,80})[”"」》]/.exec(promptText);
    if (chapterMatch) {
      const chapterName = chapterMatch[1].trim();
      const exact = modules.filter((m) => m.name.trim() === chapterName);
      if (exact.length === 1) {
        const mod = exact[0];
        const modIdx = mod.moduleIndex ?? mod.index ?? 0;
        return {
          kind: 'module',
          id: mod.id || `module_${course.id}_${modIdx}`,
          label: `章节：${mod.name}`,
          dojoId: course.id,
          dojoRef: course.referenceId,
          moduleIndex: modIdx,
        };
      }
    }
  }

  return null;
}

function mapArtifactTypeToSkill(
  artifactType: string | null,
  objectType: string | null,
  inquiry: boolean,
): ActiveSkillCapsule | null {
  if (inquiry) {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'process-inquiry') ?? null;
  }
  const key = (artifactType || objectType || '').trim().toLowerCase();
  if (!key || key === 'auto') return null;

  if (key === 'slide-deck' || key === 'interactive-lesson' || key === 'courseware') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'slide-deck') ?? null;
  }
  if (key === 'question-set' || key === 'practice' || key === 'ctf-challenge') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'ctf-challenge') ?? null;
  }
  if (key === 'coding') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'coding') ?? null;
  }
  if (key === 'hybrid-rubric' || key === 'rubric' || key === 'autograde-rubric' || key === 'grading-rubric') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'autograde-rubric') ?? null;
  }
  if (key === 'quiz' || key === 'assessment') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'quiz') ?? null;
  }
  if (key === 'simulation') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'simulation') ?? null;
  }
  if (key === 'attack-defense-scene') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'attack-defense-scene') ?? null;
  }
  if (key === 'lesson-plan') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'lesson-plan') ?? null;
  }
  if (key === 'debate') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'debate') ?? null;
  }
  if (key === 'learning-flow') {
    return BUILTIN_TEACHING_SKILLS.find((s) => s.id === 'process-inquiry') ?? null;
  }
  return null;
}

const FIELD_LABELS: Record<string, string> = {
  title: '标题设计',
  description: '题面与实验描述',
  objectives: '教学目标',
  hints: '分级提示',
};

const INTENT_SKILL_MAP: Record<string, string> = {
  create_course: 'lesson-plan',
  refine_course: 'lesson-plan',
  create_chapter: 'slide-deck',
  create_lab: 'ctf-challenge',
  create_assignment: 'quiz',
  create_demo: 'attack-defense-scene',
  remediate_cluster: 'quiz',
  refine_slide: 'slide-deck',
  audit_health_fix: 'lesson-plan',
  inspect_submission: 'quiz',
  process_inquiry: 'process-inquiry',
  author_rubric: 'autograde-rubric',
  calibrate_rubric: 'autograde-rubric',
  generate_lecture_debrief: 'slide-deck',
  remediate_grading_cluster: 'quiz',
};

const INTENT_ROUTE_MAP: Record<string, DeepLinkRouteId> = {
  create_course: 'L14',
  create_assignment: 'L15',
  refine_course: 'L16',
  create_demo: 'L17',
  audit_health_fix: 'L18',
  inspect_submission: 'L19',
  remediate_cluster: 'L13',
  create_lab: 'L13',
  refine_slide: 'L13',
  create_chapter: 'L3',
  process_inquiry: 'L6',
  author_rubric: 'L21',
  calibrate_rubric: 'L22',
  generate_lecture_debrief: 'L23',
  remediate_grading_cluster: 'L24',
};

function resolveReturnLabel(
  rawLabel: string | null,
  returnTo: string | null,
  courseName?: string,
  intent?: string | null,
): string | null {
  if (rawLabel && rawLabel.trim()) return rawLabel.trim().slice(0, 60);
  if (!returnTo) return null;
  if (intent === 'audit_health_fix') return '课程体检抽屉';
  if (intent === 'create_course') return '创建课程';
  if (intent === 'create_assignment') return '作业管理';
  if (intent === 'grading') return '成绩管理';
  if (intent === 'inspect_submission' || intent === 'remediate_cluster') return '学情成绩';
  if (returnTo.startsWith('/teacher/courses')) return '课程中心';
  if (courseName) return `课程〈${courseName}〉`;
  return '原课程章节';
}

export function resolveDeepLinkPlan(
  rawUrlOrSearch: string,
  context: {
    teacherDojos?: AuthorizedDojoCandidate[];
    jobs?: Array<{ id: string; threadId?: string }>;
    artifacts?: Array<{ id: string; threadId?: string; dojoId?: number | null }>;
  } = {},
): DeepLinkHydrationPlan {
  const teacherDojos = Array.isArray(context.teacherDojos) ? context.teacherDojos : [];
  const jobs = Array.isArray(context.jobs) ? context.jobs : [];
  const artifacts = Array.isArray(context.artifacts) ? context.artifacts : [];

  const searchStr = rawUrlOrSearch.includes('?')
    ? rawUrlOrSearch.slice(rawUrlOrSearch.indexOf('?'))
    : rawUrlOrSearch.startsWith('&')
      ? '?' + rawUrlOrSearch.slice(1)
      : rawUrlOrSearch;
  const params = new URLSearchParams(searchStr);

  const view = params.get('view');
  const legacyTab = (params.get('tab') || '').trim().toLowerCase();
  const threadId = params.get('thread');
  const messageParam = params.get('message');
  const artifactId = params.get('artifact');
  const fileId = params.get('file');
  const jobId = params.get('job');
  const tasks = params.get('tasks') === '1' || legacyTab === 'tasks';
  const library = params.get('library') === '1' || legacyTab === 'library';
  const resources = params.get('resources') === '1' || legacyTab === 'resources';
  const favorites = params.get('favorites') === '1';
  const inquiry = params.get('inquiry') === '1';
  const newProject = params.get('newProject') === '1';
  const classroom = params.get('classroom');
  const dojoParam = params.get('dojo');
  const moduleParam = params.get('module') ?? params.get('moduleIndex');
  const itemParam = params.get('item');
  const anchorParam = params.get('anchor');
  const artifactType = params.get('artifactType');
  const objectType = params.get('objectType');
  const fieldParam = params.get('field');
  const promptParam = params.get('prompt');
  const intentParam = params.get('intent');
  const targetIdParam = params.get('target_id');
  const bottleneckParam = params.get('bottleneck');
  const rawReturnTo = params.get('returnTo') ?? params.get('from');
  const rawOriginTitle = params.get('originTitle') ?? params.get('returnLabel');

  const safeReturnTo = safeInternalPath(rawReturnTo, '/teacher');
  const storedOrigin = !safeReturnTo ? readStoredCoCreateOrigin() : null;
  const resolvedReturnTo = safeReturnTo || storedOrigin?.href || null;
  const resolvedReturnLabel = resolveReturnLabel(
    rawOriginTitle || storedOrigin?.title || null,
    resolvedReturnTo,
    undefined,
    intentParam,
  );

  if (safeReturnTo) {
    saveCoCreateOrigin({
      href: safeReturnTo,
      title: resolvedReturnLabel || '原课程章节',
    });
  }

  const basePlan: DeepLinkHydrationPlan = {
    routeId: 'L1',
    mode: 'new_chat',
    targetDojoId: null,
    targetDojoRef: null,
    targetThreadId: null,
    targetMessageId: null,
    targetJobId: null,
    targetArtifactId: null,
    targetFileId: null,
    classroomSessionId: null,
    prefillPrompt: null,
    intent: null,
    contextPills: [],
    activeSkill: null,
    openModal: null,
    focusComposer: false,
    error: null,
    cleanedSearch: '?view=conversation',
    returnTo: resolvedReturnTo,
    returnLabel: resolvedReturnLabel,
  };

  if (view === 'dashboard') {
    if (classroom && threadId) {
      return {
        ...basePlan,
        routeId: 'L12',
        mode: 'thread',
        targetThreadId: threadId,
        classroomSessionId: classroom,
        cleanedSearch: `?view=conversation&thread=${encodeURIComponent(threadId)}`,
      };
    }
    return {
      ...basePlan,
      routeId: 'L12',
      mode: threadId ? 'thread' : 'new_chat',
      targetThreadId: threadId || null,
      focusComposer: !threadId,
      cleanedSearch: threadId
        ? `?view=conversation&thread=${encodeURIComponent(threadId)}`
        : '?view=conversation',
    };
  }

  if (library || resources || favorites) {
    const libraryFilter: LibraryFilterTab = favorites
      ? 'favorites'
      : library
        ? 'materials'
        : 'all';
    return {
      ...basePlan,
      routeId: 'L11',
      openModal: 'library',
      libraryFilter,
      cleanedSearch: '?view=conversation',
    };
  }

  if (artifactId || fileId) {
    const matchedArtifact = artifactId ? artifacts.find((a) => a.id === artifactId) : undefined;
    const resolvedThreadId = threadId || matchedArtifact?.threadId || null;
    return {
      ...basePlan,
      routeId: 'L10',
      mode: resolvedThreadId ? 'thread' : 'new_chat',
      targetThreadId: resolvedThreadId,
      targetArtifactId: artifactId || null,
      targetFileId: fileId || null,
      cleanedSearch: resolvedThreadId
        ? `?view=conversation&thread=${encodeURIComponent(resolvedThreadId)}`
        : '?view=conversation',
    };
  }

  if (tasks || jobId) {
    const matchedJob = jobId ? jobs.find((j) => j.id === jobId) : undefined;
    const resolvedThreadId = threadId || matchedJob?.threadId || null;
    if (resolvedThreadId) {
      return {
        ...basePlan,
        routeId: 'L9',
        mode: 'thread',
        targetThreadId: resolvedThreadId,
        targetJobId: jobId || null,
        cleanedSearch: `?view=conversation&thread=${encodeURIComponent(resolvedThreadId)}`,
      };
    }
    return {
      ...basePlan,
      routeId: 'L9',
      mode: 'new_chat',
      targetJobId: jobId || null,
      openModal: 'search',
      cleanedSearch: '?view=conversation',
    };
  }

  if (threadId) {
    const parsedMsgId = messageParam ? Number(messageParam) : null;
    return {
      ...basePlan,
      routeId: 'L8',
      mode: 'thread',
      targetThreadId: threadId,
      targetMessageId: parsedMsgId && Number.isFinite(parsedMsgId) ? parsedMsgId : null,
      cleanedSearch: `?view=conversation&thread=${encodeURIComponent(threadId)}`,
    };
  }

  if (newProject) {
    return {
      ...basePlan,
      routeId: 'L7',
      mode: 'new_chat',
      focusComposer: true,
      cleanedSearch: '?view=conversation',
    };
  }

  if (intentParam === 'grading') {
    const { course, explicitMissing } = findAuthorizedCourse(dojoParam, promptParam, teacherDojos);
    if (explicitMissing && teacherDojos.length > 0) {
      return {
        ...basePlan,
        routeId: 'L13',
        mode: 'new_chat',
        intent: 'grading',
        error: '目标课程不存在或无权访问，请重新选择课程。',
        cleanedSearch: '?view=conversation',
      };
    }

    const pills: ContextPill[] = [];
    const modulePill = resolveCourseModulePill(course, moduleParam, promptParam);
    if (modulePill) pills.push(modulePill);

    return {
      ...basePlan,
      routeId: 'L13',
      mode: course ? 'project_landing' : 'new_chat',
      targetDojoId: course?.id ?? null,
      targetDojoRef: course?.referenceId ?? null,
      prefillPrompt: promptParam ?? null,
      intent: 'grading',
      contextPills: pills,
      activeSkill: null,
      focusComposer: true,
      cleanedSearch: '?view=conversation',
      returnTo: resolvedReturnTo,
      returnLabel: resolveReturnLabel(
        rawOriginTitle || storedOrigin?.title || null,
        resolvedReturnTo,
        course?.name,
        intentParam,
      ),
    };
  }

  if (intentParam || targetIdParam || bottleneckParam || itemParam || anchorParam) {
    const { course, explicitMissing } = findAuthorizedCourse(dojoParam, promptParam, teacherDojos);
    const routeId: DeepLinkRouteId =
      itemParam || anchorParam
        ? 'L20'
        : intentParam && INTENT_ROUTE_MAP[intentParam]
          ? INTENT_ROUTE_MAP[intentParam]
          : 'L13';

    if (explicitMissing && teacherDojos.length > 0) {
      return {
        ...basePlan,
        routeId,
        mode: 'new_chat',
        error: '目标课程不存在或无权访问，请重新选择课程。',
        cleanedSearch: '?view=conversation',
      };
    }

    const pills: ContextPill[] = [];
    const modulePill = resolveCourseModulePill(course, moduleParam, promptParam);
    if (modulePill) pills.push(modulePill);

    if (itemParam || anchorParam) {
      pills.push({
        kind: 'module',
        id: `player_item_${itemParam || anchorParam}`,
        label: itemParam ? `学习项：${itemParam}` : `锚点：${anchorParam}`,
        dojoId: course?.id,
        dojoRef: course?.referenceId,
        raw: { item: itemParam || null, anchor: anchorParam || null },
      });
    }

    if (intentParam || targetIdParam || bottleneckParam) {
      const clusterId = bottleneckParam || targetIdParam || intentParam || 'cluster';
      const pillLabel = bottleneckParam
        ? `失分簇：${bottleneckParam}`
        : intentParam === 'create_course'
          ? '一键 AI 建课'
          : intentParam === 'create_assignment'
            ? `作业共创：${targetIdParam || '新作业'}`
            : intentParam === 'refine_course'
              ? `整课优化：${course?.name || dojoParam || '课程'}`
              : intentParam === 'create_demo'
                ? '攻防演示共创'
                : intentParam === 'audit_health_fix'
                  ? `体检修复：${targetIdParam || '课程健康项'}`
                  : intentParam === 'inspect_submission'
                    ? `提交辅导：${targetIdParam || '学生提交'}`
                    : `定向意图：${intentParam || targetIdParam}`;
      pills.push({
        kind: 'analytics',
        id: `bottleneck_${clusterId}`,
        label: pillLabel,
        sublabel: intentParam || 'remediate_cluster',
        dojoId: course?.id,
        dojoRef: course?.referenceId,
        raw: {
          intent: intentParam || 'remediate_cluster',
          targetId: targetIdParam || null,
          bottleneck: bottleneckParam || null,
        },
      });
    }

    const mappedType = intentParam ? INTENT_SKILL_MAP[intentParam] || null : null;
    const activeSkill = mapArtifactTypeToSkill(mappedType || artifactType, objectType, inquiry || intentParam === 'process_inquiry');
    const defaultPrompt = bottleneckParam
      ? `请基于脱敏学情失分簇「${bottleneckParam}」生成靶向补救讲解与随堂微测验。`
      : intentParam === 'create_course'
        ? '请协助我设计一门新的网络安全课程大纲、章节结构与配套实训路线。'
        : intentParam === 'create_assignment'
          ? '请为当前课程设计一份结构化作业与评分细则。'
          : intentParam === 'refine_course'
            ? `请结合课程「${course?.name || dojoParam || ''}」的大纲结构提出整体优化方案。`
            : intentParam === 'create_demo'
              ? '请设计一个交互式攻防演练演示场景。'
              : intentParam === 'audit_health_fix'
                ? `请针对体检项「${targetIdParam || '课程缺口'}」生成修复内容与补齐方案。`
                : intentParam === 'inspect_submission'
                  ? `请分析提交记录「${targetIdParam || ''}」的共性问题并生成定向辅导建议。`
                  : intentParam === 'create_lab'
                    ? '请为当前章节设计一道符合五层规范的新实训题。'
                    : intentParam === 'refine_slide'
                      ? '请优化当前章节课件讲解与互动微测验。'
                      : null;

    const finalReturnLabel = resolveReturnLabel(
      rawOriginTitle || storedOrigin?.title || null,
      resolvedReturnTo,
      course?.name,
      intentParam,
    );

    return {
      ...basePlan,
      routeId,
      mode: course ? 'project_landing' : 'new_chat',
      targetDojoId: course?.id ?? null,
      targetDojoRef: course?.referenceId ?? null,
      prefillPrompt: promptParam ?? defaultPrompt,
      contextPills: pills,
      activeSkill,
      focusComposer: true,
      cleanedSearch: '?view=conversation',
      returnTo: resolvedReturnTo,
      returnLabel: finalReturnLabel,
    };
  }

  if (inquiry || objectType || fieldParam || artifactType || dojoParam || moduleParam !== null || promptParam !== null) {
    const { course, explicitMissing } = findAuthorizedCourse(dojoParam, promptParam, teacherDojos);
    if (explicitMissing && teacherDojos.length > 0) {
      return {
        ...basePlan,
        routeId: inquiry ? 'L6' : 'L2',
        mode: 'new_chat',
        error: '目标课程不存在或无权访问，请重新选择课程。',
        cleanedSearch: '?view=conversation',
      };
    }

    const pills: ContextPill[] = [];
    const modulePill = resolveCourseModulePill(course, moduleParam, promptParam);
    if (modulePill) pills.push(modulePill);

    if (fieldParam) {
      pills.push({
        kind: 'field',
        id: `field_${fieldParam}`,
        label: `辅助字段：${FIELD_LABELS[fieldParam] || fieldParam}`,
        dojoId: course?.id,
      });
    }

    const activeSkill = mapArtifactTypeToSkill(artifactType, objectType, inquiry);
    const resolvedPrompt =
      promptParam ??
      (inquiry ? '创建 AES-128 流程探究式学习项目，先保存草稿。' : null);

    let routeId: DeepLinkRouteId = 'L2';
    if (inquiry) routeId = 'L6';
    else if (objectType || fieldParam) routeId = 'L5';
    else if (artifactType) routeId = 'L4';
    else if (moduleParam !== null || modulePill) routeId = 'L3';

    return {
      ...basePlan,
      routeId,
      mode: course ? 'project_landing' : 'new_chat',
      targetDojoId: course?.id ?? null,
      targetDojoRef: course?.referenceId ?? null,
      prefillPrompt: resolvedPrompt,
      contextPills: pills,
      activeSkill,
      focusComposer: true,
      cleanedSearch: '?view=conversation',
      returnTo: resolvedReturnTo,
      returnLabel: resolveReturnLabel(rawOriginTitle || storedOrigin?.title || null, resolvedReturnTo, course?.name),
    };
  }

  return {
    ...basePlan,
    routeId: 'L1',
    mode: 'new_chat',
    focusComposer: true,
    cleanedSearch: '?view=conversation',
  };
}

export function cleanDeepLinkHistory(cleanedSearch: string): void {
  if (typeof window === 'undefined' || typeof history === 'undefined') return;
  try {
    const nextUrl = `${window.location.pathname}${cleanedSearch}${window.location.hash || ''}`;
    if (`${window.location.pathname}${window.location.search}${window.location.hash || ''}` !== nextUrl) {
      window.history.replaceState(window.history.state ?? {}, '', nextUrl);
    }
  } catch {
    return;
  }
}
