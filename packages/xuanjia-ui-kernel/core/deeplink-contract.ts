import type { ShellSpaceId } from './bus.ts';

export type DeepLinkRouteId =
  | 'L01' | 'L02' | 'L03' | 'L04' | 'L05' | 'L06' | 'L07' | 'L08' | 'L09' | 'L10'
  | 'L11' | 'L12' | 'L13' | 'L14' | 'L15' | 'L16' | 'L17' | 'L18' | 'L19' | 'L20'
  | 'L21' | 'L22' | 'L23' | 'L24';

export type CoCreateIntent =
  | 'general'
  | 'create_course'
  | 'refine_course'
  | 'create_chapter'
  | 'create_lab'
  | 'create_assignment'
  | 'create_demo'
  | 'refine_slide'
  | 'remediate_cluster'
  | 'audit_health_fix'
  | 'inspect_submission'
  | 'process_inquiry'
  | 'author_rubric'
  | 'calibrate_rubric'
  | 'generate_lecture_debrief'
  | 'remediate_grading_cluster';

export interface XJDeepLinkOrigin {
  href: string;
  title: string;
  space?: ShellSpaceId;
  scrollTop?: number;
}

export interface XJDeepLinkPayload {
  v?: 2;
  routeId?: DeepLinkRouteId;
  intent?: CoCreateIntent;
  dojoRef?: string;
  moduleIndex?: number;
  moduleId?: string;
  itemId?: string;
  anchor?: string;
  targetId?: string;
  bottleneckId?: string;
  threadId?: string;
  messageId?: number;
  jobId?: string;
  artifactId?: string;
  fileId?: string;
  materialId?: string;
  anchorId?: string;
  anchorIds?: string[];
  rubricVersionId?: string;
  challengeId?: number | string;
  clusterId?: string;
  misconceptionTag?: string;
  classroomSessionId?: string;
  skillId?: string;
  artifactType?: string;
  objectType?: string;
  field?: 'title' | 'description' | 'objectives' | 'hints';
  prompt?: string;
  openModal?: 'library' | 'search' | 'settings' | null;
  libraryFilter?: 'all' | 'materials' | 'favorites';
  origin?: XJDeepLinkOrigin;
}

const COCREATE_ORIGIN_KEY = 'xj:cocreate-origin';
const RESTORE_SCROLL_KEY = 'xj:restore-scroll';
const FORBIDDEN_RETURN_PREFIXES = ['/login', '/logout', '/register', '/activate-account', '/reset_password'];

export function safeInternalPath(raw: string | null | undefined, currentPathname?: string): string | null {
  if (!raw || typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || trimmed.includes('\\')) return null;
  if (/^\/[\s]*javascript:/i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed, 'http://xj.local');
    if (parsed.origin !== 'http://xj.local') return null;
    if (FORBIDDEN_RETURN_PREFIXES.some((prefix) => parsed.pathname === prefix || parsed.pathname.startsWith(`${prefix}/`))) {
      return null;
    }
    if (/\/delete(\/|$)/.test(parsed.pathname)) return null;
    if (currentPathname && parsed.pathname === currentPathname && !parsed.search && !parsed.hash) {
      return null;
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return null;
  }
}

export function saveCoCreateOrigin(origin: XJDeepLinkOrigin, storage?: Storage | null): void {
  const safeHref = safeInternalPath(origin.href);
  if (!safeHref) return;
  const store = storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
  if (!store) return;
  try {
    store.setItem(
      COCREATE_ORIGIN_KEY,
      JSON.stringify({
        href: safeHref,
        title: String(origin.title || '原页面').slice(0, 80),
        space: origin.space,
        scrollTop: typeof origin.scrollTop === 'number' ? origin.scrollTop : undefined,
      }),
    );
  } catch {
    return;
  }
}

export function readStoredCoCreateOrigin(storage?: Storage | null): XJDeepLinkOrigin | null {
  const store = storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
  if (!store) return null;
  try {
    const raw = store.getItem(COCREATE_ORIGIN_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    const safeHref = safeInternalPath(parsed?.href);
    if (!safeHref) return null;
    return {
      href: safeHref,
      title: String(parsed?.title || '原页面').slice(0, 80),
      space: parsed?.space,
      scrollTop: typeof parsed?.scrollTop === 'number' ? parsed.scrollTop : undefined,
    };
  } catch {
    return null;
  }
}

export function saveRestoreScroll(href: string, scrollTop: number, storage?: Storage | null): void {
  const store = storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
  if (!store || !Number.isFinite(scrollTop)) return;
  try {
    store.setItem(RESTORE_SCROLL_KEY, JSON.stringify({ href, scrollTop: Math.max(0, Math.round(scrollTop)) }));
  } catch {
    return;
  }
}

export function consumeRestoreScroll(currentHref: string, storage?: Storage | null): number | null {
  const store = storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
  if (!store) return null;
  try {
    const raw = store.getItem(RESTORE_SCROLL_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed?.href === currentHref && typeof parsed.scrollTop === 'number') {
      store.removeItem(RESTORE_SCROLL_KEY);
      return parsed.scrollTop;
    }
    return null;
  } catch {
    return null;
  }
}

export function buildTeacherDeepLink(payload: XJDeepLinkPayload): string {
  const params = new URLSearchParams();
  if (payload.dojoRef) params.set('dojo', payload.dojoRef);
  if (payload.moduleIndex !== undefined && Number.isFinite(payload.moduleIndex)) {
    params.set('module', String(payload.moduleIndex));
  } else if (payload.moduleId) {
    params.set('module', payload.moduleId);
  }
  if (payload.itemId) params.set('item', payload.itemId);
  if (payload.anchor) params.set('anchor', payload.anchor);
  if (payload.intent && payload.intent !== 'general') params.set('intent', payload.intent);
  if (payload.targetId) params.set('target_id', payload.targetId);
  if (payload.bottleneckId) params.set('bottleneck', payload.bottleneckId);
  if (payload.threadId) params.set('thread', payload.threadId);
  if (payload.messageId !== undefined) params.set('message', String(payload.messageId));
  if (payload.jobId) params.set('job', payload.jobId);
  if (payload.artifactId) params.set('artifact', payload.artifactId);
  if (payload.fileId) params.set('file', payload.fileId);
  if (payload.materialId) params.set('material_id', payload.materialId);
  if (payload.anchorId) params.set('anchor_id', payload.anchorId);
  if (payload.anchorIds && payload.anchorIds.length > 0) {
    params.set('anchor_ids', payload.anchorIds.join(','));
  }
  if (payload.rubricVersionId) params.set('rubric_version_id', payload.rubricVersionId);
  if (payload.challengeId !== undefined && String(payload.challengeId).trim() !== '') {
    params.set('challenge_id', String(payload.challengeId));
  }
  if (payload.clusterId) params.set('cluster_id', payload.clusterId);
  if (payload.misconceptionTag) params.set('misconception_tag', payload.misconceptionTag);
  if (payload.routeId) params.set('route_id', payload.routeId);
  if (payload.classroomSessionId) {
    params.set('view', 'dashboard');
    params.set('classroom', payload.classroomSessionId);
  }
  if (payload.artifactType || payload.skillId) {
    params.set('artifactType', payload.artifactType || payload.skillId || '');
  }
  if (payload.objectType) params.set('objectType', payload.objectType);
  if (payload.field) params.set('field', payload.field);
  if (payload.prompt) params.set('prompt', payload.prompt);
  if (payload.openModal === 'library') {
    if (payload.libraryFilter === 'favorites') params.set('favorites', '1');
    else if (payload.libraryFilter === 'materials') params.set('library', '1');
    else params.set('resources', '1');
  }

  let origin = payload.origin;
  if (!origin && typeof window !== 'undefined') {
    const here = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    const safeHere = safeInternalPath(here);
    if (safeHere && !window.location.pathname.startsWith('/teacher') || (safeHere && window.location.pathname !== '/teacher')) {
      const stage = document.getElementById('main-content');
      origin = {
        href: safeHere,
        title: document.title.replace(/\s*·\s*玄甲$/, '') || '原页面',
        scrollTop: stage ? stage.scrollTop : window.scrollY,
      };
    }
  }
  if (origin) {
    const safeReturn = safeInternalPath(origin.href);
    if (safeReturn) {
      params.set('returnTo', safeReturn);
      if (origin.title) params.set('originTitle', origin.title.slice(0, 80));
      saveCoCreateOrigin({ ...origin, href: safeReturn });
    }
  }

  const qs = params.toString();
  return qs ? `/teacher?${qs}` : '/teacher';
}
