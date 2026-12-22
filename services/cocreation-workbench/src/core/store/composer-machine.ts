import type {
  ActiveSkillCapsule,
  ContextPill,
  PendingTurnItem,
  UploadCardItem,
} from '../types.ts';

export const MAX_PENDING_TURNS = 8;
export const PASTE_ATTACHMENT_CHAR_THRESHOLD = 8000;
export const WEBKIT_COMPOSITION_END_GUARD_MS = 40;

export const BUILTIN_TEACHING_SKILLS: ActiveSkillCapsule[] = [
  { id: 'simulation', slash: '互动演示', label: '互动演示 / 3D 仿真', artifactType: 'simulation', exerciseMode: 'SIMULATION', builtinName: 'simulation' },
  { id: 'slide-deck', slash: '课件', label: '互动课件', artifactType: 'slide-deck', builtinName: 'slide-deck' },
  { id: 'ctf-challenge', slash: '靶机题', label: '攻防靶机题', artifactType: 'question-set', questionType: 'practice', exerciseMode: 'CONTAINER', builtinName: 'ctf-challenge' },
  { id: 'coding', slash: '编程题', label: '安全编程题', artifactType: 'coding', questionType: 'coding', exerciseMode: 'CONTAINER', builtinName: 'coding' },
  { id: 'quiz', slash: '测验', label: '随堂测验', artifactType: 'quiz', questionType: 'quiz', builtinName: 'quiz' },
  { id: 'attack-defense-scene', slash: '攻防推演', label: '三维攻防场景', artifactType: 'attack-defense-scene', builtinName: 'attack-defense-scene' },
  { id: 'process-inquiry', slash: '探究学习', label: '流程探究式学习', artifactType: 'learning-flow', learningPattern: 'process-inquiry', builtinName: 'process-inquiry' },
  { id: 'lesson-plan', slash: '教案', label: '教学设计教案', artifactType: 'lesson-plan', builtinName: 'lesson-plan' },
  { id: 'debate', slash: '课堂辩论', label: 'AI 课堂辩论', artifactType: 'debate', builtinName: 'debate' },
  { id: 'autograde-rubric', slash: 'autograde-rubric', label: 'AI 自动批改双轨评分方案', artifactType: 'hybrid-rubric', builtinName: 'autograde-rubric' },
  { id: 'analytics-adapt', slash: '学情改编', label: '基于学情改编', builtinName: 'analytics-adapt' },
  { id: 'ask', slash: '问答', label: '纯资料问答', executionMode: 'ask', builtinName: 'ask' },
];

export interface SubmitKeyEventLike {
  key?: string;
  shiftKey?: boolean;
  isComposing?: boolean;
  keyCode?: number;
  which?: number;
  nativeEvent?: {
    isComposing?: boolean;
    keyCode?: number;
    which?: number;
  };
}

export class ImeGuard {
  private composing = false;
  private lastCompositionEndTs = -Infinity;
  private readonly nowFn: () => number;

  constructor(nowFn: () => number = () => performance.now()) {
    this.nowFn = nowFn;
  }

  onCompositionStart = (): void => {
    this.composing = true;
  };

  onCompositionEnd = (): void => {
    this.composing = false;
    this.lastCompositionEndTs = this.nowFn();
  };

  isCurrentlyComposing(): boolean {
    return this.composing;
  }

  shouldBlockSubmitKey(event: SubmitKeyEventLike): boolean {
    if (this.composing) return true;
    if (event.isComposing || event.nativeEvent?.isComposing) return true;
    const keyCode = event.nativeEvent?.keyCode ?? event.keyCode ?? event.nativeEvent?.which ?? event.which;
    if (keyCode === 229) return true;
    // WebKit/Safari dispatches compositionend immediately before the confirming Enter keydown in the same turn.
    if (this.nowFn() - this.lastCompositionEndTs < WEBKIT_COMPOSITION_END_GUARD_MS) return true;
    return false;
  }

  reset(): void {
    this.composing = false;
    this.lastCompositionEndTs = -Infinity;
  }
}

export interface DetectedPopoverTrigger {
  kind: 'mention' | 'skill';
  query: string;
  triggerStart: number;
  triggerEnd: number;
}

export function detectComposerTrigger(text: string, cursorOffset: number): DetectedPopoverTrigger | null {
  const safeCursor = Math.max(0, Math.min(text.length, cursorOffset));
  const prefix = text.slice(0, safeCursor);

  const mentionMatch = /(?:^|[\s(])@([^\s@]{0,60})$/.exec(prefix);
  if (mentionMatch) {
    const query = mentionMatch[1];
    const triggerStart = safeCursor - query.length - 1;
    return {
      kind: 'mention',
      query,
      triggerStart,
      triggerEnd: safeCursor,
    };
  }

  const skillMatch = /(?:^|[\s])\/([a-zA-Z0-9_\u4e00-\u9fa5-]{0,32})$/.exec(prefix);
  if (skillMatch) {
    const query = skillMatch[1];
    const triggerStart = safeCursor - query.length - 1;
    return {
      kind: 'skill',
      query,
      triggerStart,
      triggerEnd: safeCursor,
    };
  }

  return null;
}

export function stripTriggerToken(text: string, triggerStart: number, triggerEnd: number): string {
  const head = text.slice(0, triggerStart);
  const tail = text.slice(triggerEnd);
  if (head.endsWith(' ') && tail.startsWith(' ')) {
    return (head + tail.slice(1)).trimStart();
  }
  return head + tail;
}

export function filterSkillCapsules(
  query: string,
  installedSkills: Array<{ id?: string; name?: string; title?: string; description?: string; enabled?: boolean; user_invocable?: boolean; userInvocable?: boolean }> = [],
): ActiveSkillCapsule[] {
  const customCapsules: ActiveSkillCapsule[] = installedSkills
    .filter((item) => item.enabled !== false && item.user_invocable !== false && item.userInvocable !== false)
    .map((item) => {
      const slug = String(item.name || item.id || '').trim();
      return {
        id: slug,
        slash: slug,
        label: String(item.title || item.name || slug),
        builtinName: slug,
        isCustom: true,
      };
    })
    .filter((item) => item.id && !BUILTIN_TEACHING_SKILLS.some((b) => b.id === item.id || b.slash === item.slash));

  const all = [...BUILTIN_TEACHING_SKILLS, ...customCapsules];
  const normalized = query.trim().toLowerCase();
  if (!normalized) return all;
  return all.filter((s) => {
    const aliases =
      s.id === 'simulation'
        ? ' demo 3d 仿真 互动演示 三维演示 动态模拟 simulation'
        : s.id === 'slide-deck'
          ? ' ppt 幻灯片 课件 slides'
          : '';
    return `${s.slash} ${s.label} ${s.id} ${aliases}`.toLowerCase().includes(normalized);
  });
}

export function resolveImplicitExecutionMode(params: {
  text: string;
  contextPills: ContextPill[];
  uploads: UploadCardItem[];
  activeSkill: ActiveSkillCapsule | null;
}): { executionMode: 'auto' | 'ask'; materialQuestion: boolean } {
  if (params.activeSkill) {
    if (params.activeSkill.executionMode === 'ask') {
      return { executionMode: 'ask', materialQuestion: true };
    }
    return { executionMode: 'auto', materialQuestion: false };
  }

  const hasMaterialContext =
    params.uploads.some((u) => u.materialId) ||
    params.contextPills.some((p) => p.kind === 'material' || p.kind === 'library-item');

  if (!hasMaterialContext) {
    return { executionMode: 'auto', materialQuestion: false };
  }

  const hasGradingContext = params.uploads.some(
    (u) =>
      u.gradingKind === 'student_submissions_archive' ||
      u.gradingKind === 'gradebook_sheet',
  );
  if (hasGradingContext) {
    return { executionMode: 'auto', materialQuestion: false };
  }

  const generationIntentPattern =
    /(生成|制作|设计|创建|编写|出一道|出题|课件|靶机|测验|作业|仿真|3d|教案|辩论|改编|重构|批改|评分|打分|成绩|加分|减分|调分)/i;
  const questionIntentPattern = /(什么|哪些|如何|怎么|总结|概括|解释|第几页|讲了|区别|含义|为什么|\?|？)/i;

  if (!generationIntentPattern.test(params.text) && questionIntentPattern.test(params.text)) {
    return { executionMode: 'ask', materialQuestion: true };
  }
  return { executionMode: 'auto', materialQuestion: false };
}

export interface PersistedComposerDraft {
  scopeKey: string;
  text: string;
  contextPills: ContextPill[];
  activeSkill: ActiveSkillCapsule | null;
  updatedAt: number;
}

const IDB_NAME = 'aisecedu_workbench_v4';
const IDB_STORE = 'drafts';

export class DraftVault {
  private readonly ownerId: string;
  private memoryCache = new Map<string, PersistedComposerDraft>();
  private debounceTimers = new Map<string, ReturnType<typeof setTimeout>>();
  private dbPromise: Promise<IDBDatabase | null> | null = null;

  constructor(ownerId: string) {
    this.ownerId = ownerId || 'anonymous';
  }

  static makeScopeKey(threadId: string | null, projectDojoId?: number | null): string {
    if (threadId) return `thread:${threadId}`;
    if (projectDojoId != null) return `project:${projectDojoId}`;
    return 'new';
  }

  private compositeKey(scopeKey: string): string {
    return `aisecedu:v4:draft:${this.ownerId}:${scopeKey}`;
  }

  readSync(scopeKey: string): PersistedComposerDraft {
    const key = this.compositeKey(scopeKey);
    const cached = this.memoryCache.get(key);
    if (cached) return cached;

    if (typeof localStorage !== 'undefined') {
      try {
        const raw = localStorage.getItem(key);
        if (raw) {
          const parsed = JSON.parse(raw) as PersistedComposerDraft;
          const hydrated: PersistedComposerDraft = {
            scopeKey,
            text: typeof parsed.text === 'string' ? parsed.text : '',
            contextPills: Array.isArray(parsed.contextPills) ? parsed.contextPills : [],
            activeSkill: parsed.activeSkill ?? null,
            updatedAt: Number(parsed.updatedAt || Date.now()),
          };
          this.memoryCache.set(key, hydrated);
          return hydrated;
        }
      } catch {
        void 0;
      }
    }

    return {
      scopeKey,
      text: '',
      contextPills: [],
      activeSkill: null,
      updatedAt: Date.now(),
    };
  }

  async hydrateAsync(scopeKey: string): Promise<PersistedComposerDraft> {
    const syncValue = this.readSync(scopeKey);
    const db = await this.openDb();
    if (!db) return syncValue;

    const key = this.compositeKey(scopeKey);
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(IDB_STORE, 'readonly');
        const req = tx.objectStore(IDB_STORE).get(key);
        req.onsuccess = () => {
          const record = req.result as PersistedComposerDraft | undefined;
          if (record && (record.updatedAt ?? 0) >= syncValue.updatedAt) {
            this.memoryCache.set(key, record);
            resolve(record);
          } else {
            resolve(syncValue);
          }
        };
        req.onerror = () => resolve(syncValue);
      } catch {
        resolve(syncValue);
      }
    });
  }

  save(scopeKey: string, draft: Omit<PersistedComposerDraft, 'scopeKey' | 'updatedAt'>, immediate = false): void {
    const key = this.compositeKey(scopeKey);
    const payload: PersistedComposerDraft = {
      scopeKey,
      text: draft.text,
      contextPills: draft.contextPills,
      activeSkill: draft.activeSkill,
      updatedAt: Date.now(),
    };
    this.memoryCache.set(key, payload);

    if (typeof localStorage !== 'undefined') {
      try {
        localStorage.setItem(key, JSON.stringify(payload));
      } catch {
        void 0;
      }
    }

    const existingTimer = this.debounceTimers.get(key);
    if (existingTimer) clearTimeout(existingTimer);

    const flushIdb = () => {
      this.debounceTimers.delete(key);
      void this.writeIdb(key, payload);
    };

    if (immediate) {
      flushIdb();
    } else {
      this.debounceTimers.set(key, setTimeout(flushIdb, 250));
    }
  }

  clear(scopeKey: string): void {
    this.save(
      scopeKey,
      {
        text: '',
        contextPills: [],
        activeSkill: null,
      },
      true,
    );
  }

  dispose(): void {
    for (const timer of this.debounceTimers.values()) {
      clearTimeout(timer);
    }
    this.debounceTimers.clear();
  }

  private openDb(): Promise<IDBDatabase | null> {
    if (typeof indexedDB === 'undefined') return Promise.resolve(null);
    if (this.dbPromise) return this.dbPromise;
    this.dbPromise = new Promise((resolve) => {
      try {
        const req = indexedDB.open(IDB_NAME, 1);
        req.onupgradeneeded = () => {
          const db = req.result;
          if (!db.objectStoreNames.contains(IDB_STORE)) {
            db.createObjectStore(IDB_STORE);
          }
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => resolve(null);
      } catch {
        resolve(null);
      }
    });
    return this.dbPromise;
  }

  private async writeIdb(key: string, value: PersistedComposerDraft): Promise<void> {
    const db = await this.openDb();
    if (!db) return;
    try {
      const tx = db.transaction(IDB_STORE, 'readwrite');
      tx.objectStore(IDB_STORE).put(value, key);
    } catch {
      void 0;
    }
  }
}

export function enqueuePendingTurnItem(
  queue: PendingTurnItem[],
  nextItem: PendingTurnItem,
): PendingTurnItem[] {
  if (queue.length >= MAX_PENDING_TURNS) {
    throw new Error(`待发补充队列最多容纳 ${MAX_PENDING_TURNS} 条，请等待当前步骤消化或撤回旧项。`);
  }
  return [...queue, nextItem];
}
