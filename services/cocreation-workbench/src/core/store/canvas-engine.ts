import { diffLines } from 'diff';
import type { ConversationFile } from '../conversation-files.ts';
import type { MaterialPreviewTarget } from '../favorites.ts';
import type {
  AnyRecord,
  Artifact,
  CanvasSelectionAnchor,
  CanvasViewMode,
  DiffHunkItem,
  EditableVirtualFile,
  PreviewLensMode,
  QuickPolishAction,
  SandboxVerifyReportView,
  TutorPreviewMessage,
} from '../types.ts';

export type CanvasPluginId =
  | 'markdown-courseware'
  | 'interactive-demo'
  | 'quiz-assessment'
  | 'coding-workspace'
  | 'container-target-lab'
  | 'hybrid-rubric'
  | 'grade-sheet';

export interface InteractiveHtmlScene {
  index: number;
  title: string;
  html: string;
  widgetType?: string;
  renderingMode?: string;
}

export interface NormalizedSlideItem {
  id: string;
  title: string;
  subtitle?: string;
  content: string;
  bullets?: string[];
  speakerNotes?: string;
  html?: string;
  theme?: AnyRecord;
}

export interface StreamingPatchSession {
  artifactId: string;
  baseRevision: number;
  filePath: string;
  headLines: string[];
  originalTargetLines: string[];
  tailLines: string[];
  streamedReplacementBuffer: string;
  isComplete: boolean;
  activeSweepLineNumber: number;
  diffHunks: DiffHunkItem[];
}

export interface CanvasEngineState {
  isOpen: boolean;
  widthPx: number;
  isResizing: boolean;
  targetKind: 'artifact' | 'file' | 'material';
  activeArtifactId: string | null;
  lastBoundArtifactId: string | null;
  activeRevisionNumber: number | null;
  artifact: Artifact | null;
  revisions: AnyRecord[];
  pluginId: CanvasPluginId;
  viewMode: CanvasViewMode;
  previewLens: PreviewLensMode;
  previewUrl: string | null;
  studentPreviewData: AnyRecord | null;
  virtualFiles: EditableVirtualFile[];
  activeFilePath: string;
  isDirty: boolean;
  isSaving: boolean;
  isReadonlyCourse: boolean;
  historyBarOpen: boolean;
  showVersionDiff: boolean;
  compareBaseRevision: number | null;
  versionDiffHunks: DiffHunkItem[];
  selectionAnchor: CanvasSelectionAnchor | null;
  inlineAskOpen: boolean;
  streamingPatch: StreamingPatchSession | null;
  activeDiffHunkIndex: number;
  verifyReport: SandboxVerifyReportView;
  tutorPreviewOpen: boolean;
  tutorMessages: TutorPreviewMessage[];
  tutorBusy: boolean;
  selectedFile: ConversationFile | null;
  selectedMaterial: MaterialPreviewTarget | null;
  selectedGradeStudentNumber: string | null;
}

export function createInitialCanvasState(defaultWidthPx = 720): CanvasEngineState {
  return {
    isOpen: false,
    widthPx: defaultWidthPx,
    isResizing: false,
    targetKind: 'artifact',
    activeArtifactId: null,
    lastBoundArtifactId: null,
    activeRevisionNumber: null,
    artifact: null,
    revisions: [],
    pluginId: 'markdown-courseware',
    viewMode: 'edit',
    previewLens: 'teacher',
    previewUrl: null,
    studentPreviewData: null,
    virtualFiles: [],
    activeFilePath: 'content.md',
    isDirty: false,
    isSaving: false,
    isReadonlyCourse: false,
    historyBarOpen: false,
    showVersionDiff: false,
    compareBaseRevision: null,
    versionDiffHunks: [],
    selectionAnchor: null,
    inlineAskOpen: false,
    streamingPatch: null,
    activeDiffHunkIndex: 0,
    verifyReport: {
      status: 'IDLE',
      stages: [],
    },
    tutorPreviewOpen: false,
    tutorMessages: [],
    tutorBusy: false,
    selectedFile: null,
    selectedMaterial: null,
    selectedGradeStudentNumber: null,
  };
}

export function resolveCanvasPluginId(artifactType?: string): CanvasPluginId {
  switch (artifactType) {
    case 'grade-sheet':
    case 'grade_sheet':
      return 'grade-sheet';
    case 'hybrid-rubric':
    case 'rubric':
    case 'grading-rubric':
    case 'autograde-rubric':
      return 'hybrid-rubric';
    case 'quiz':
    case 'assessment':
      return 'quiz-assessment';
    case 'coding':
      return 'coding-workspace';
    case 'simulation':
    case 'attack-defense-scene':
    case 'learning-flow':
    case 'debate':
      return 'interactive-demo';
    case 'question-set':
    case 'ctf-challenge':
    case 'practice':
      return 'container-target-lab';
    default:
      return 'markdown-courseware';
  }
}

export function shouldDefaultOpenInPreview(artifactType?: string): boolean {
  switch (artifactType) {
    case 'simulation':
    case 'attack-defense-scene':
    case 'learning-flow':
    case 'debate':
    case 'slide-deck':
    case 'interactive-lesson':
      return true;
    default:
      return false;
  }
}

export function supportsSandboxVerify(artifactType?: string): boolean {
  const plugin = resolveCanvasPluginId(artifactType);
  return plugin === 'coding-workspace' || plugin === 'container-target-lab';
}

export function resolveArtifactPreviewUrl(
  artifact: AnyRecord | null | undefined,
  revisionNumber?: number | null,
): string | null {
  if (!artifact) return null;
  if (typeof artifact.previewUrl === 'string' && artifact.previewUrl.trim()) {
    return artifact.previewUrl.trim();
  }
  if (typeof artifact.revision?.previewUrl === 'string' && artifact.revision.previewUrl.trim()) {
    return artifact.revision.previewUrl.trim();
  }
  const artifactId = artifact.id || artifact.artifactId;
  if (!artifactId) return null;
  const rev = Math.max(
    1,
    Number(revisionNumber ?? artifact.revision?.revision ?? artifact.currentRevision ?? artifact.revisionNumber ?? 1),
  );
  return `/pwncollege_api/v1/teaching/artifacts/${encodeURIComponent(String(artifactId))}/preview?revision=${rev}`;
}

export function extractAutoValidation(source: AnyRecord | null | undefined): AnyRecord | null {
  if (!source || typeof source !== 'object') return null;
  const candidates = [
    source.autoValidation,
    source.revision?.autoValidation,
    source.revision?.metadata?.autoValidation,
    source.metadata?.autoValidation,
  ];
  for (const item of candidates) {
    if (item && typeof item === 'object') return item;
  }
  return null;
}

export function isArtifactAutoVerified(source: AnyRecord | null | undefined): boolean {
  const validation = extractAutoValidation(source);
  if (!validation) return false;
  if (validation.verified === true) return true;
  const status = String(validation.status || '').toUpperCase();
  const hasRealChecks =
    (Array.isArray(validation.checks) && validation.checks.length > 0) ||
    Boolean(validation.checkedAt);
  return status === 'PASS' && hasRealChecks && validation.verified !== false;
}

export function extractInteractiveHtmlScenes(artifact: AnyRecord | null | undefined): InteractiveHtmlScene[] {
  if (!artifact || typeof artifact !== 'object') return [];
  const revContent = artifact.revision?.content ?? artifact.content;
  if (!revContent || typeof revContent !== 'object') return [];

  const scenes: InteractiveHtmlScene[] = [];
  const pushScene = (item: AnyRecord, idx: number) => {
    const html =
      typeof item?.content?.html === 'string'
        ? item.content.html
        : typeof item?.html === 'string'
          ? item.html
          : '';
    if (!html.trim()) return;
    scenes.push({
      index: scenes.length,
      title: String(item?.title || item?.content?.title || artifact.title || `互动场景 ${idx + 1}`),
      html,
      widgetType: typeof item?.content?.widgetType === 'string' ? item.content.widgetType : undefined,
      renderingMode: typeof item?.content?.renderingMode === 'string' ? item.content.renderingMode : undefined,
    });
  };

  if (Array.isArray(revContent.lesson?.artifacts)) {
    revContent.lesson.artifacts.forEach((item: AnyRecord, idx: number) => pushScene(item, idx));
  }
  if (scenes.length === 0 && Array.isArray(revContent.artifacts)) {
    revContent.artifacts.forEach((item: AnyRecord, idx: number) => pushScene(item, idx));
  }
  if (scenes.length === 0) {
    const directHtml =
      typeof revContent.html === 'string'
        ? revContent.html
        : typeof revContent.bundleHtml === 'string'
          ? revContent.bundleHtml
          : typeof revContent.files?.['index.html'] === 'string'
            ? revContent.files['index.html']
            : '';
    if (directHtml.trim()) {
      scenes.push({
        index: 0,
        title: String(artifact.title || '互动演示'),
        html: directHtml,
      });
    } else if (Array.isArray(revContent.files)) {
      const htmlFile = revContent.files.find(
        (f: AnyRecord) =>
          typeof f?.content === 'string' &&
          f.content.trim() &&
          String(f.path || f.name || '').toLowerCase().endsWith('.html'),
      );
      if (htmlFile) {
        scenes.push({
          index: 0,
          title: String(artifact.title || htmlFile.path || '互动演示'),
          html: htmlFile.content,
        });
      }
    }
  }
  return scenes;
}

function elementToMarkdown(el: AnyRecord): string {
  if (!el || typeof el !== 'object') return '';
  if (typeof el.markdown === 'string' && el.markdown.trim()) return el.markdown.trim();
  const kind = String(el.type || el.kind || '').toLowerCase();
  const textVal =
    typeof el.text === 'string'
      ? el.text
      : typeof el.content === 'string'
        ? el.content
        : typeof el.body === 'string'
          ? el.body
          : typeof el.value === 'string'
            ? el.value
            : '';
  if (kind === 'code' || typeof el.code === 'string') {
    const lang = typeof el.language === 'string' ? el.language : '';
    const code = typeof el.code === 'string' ? el.code : textVal;
    return code.trim() ? `\`\`\`${lang}\n${code.trim()}\n\`\`\`` : '';
  }
  if (Array.isArray(el.items) && el.items.length > 0) {
    const lines = el.items
      .map((it: unknown) => {
        if (typeof it === 'string') return `- ${it}`;
        if (it && typeof it === 'object') {
          const rec = it as AnyRecord;
          const label = rec.title || rec.label || rec.text || rec.content || '';
          const desc = rec.description || rec.detail || '';
          return label ? `- **${label}**${desc ? `：${desc}` : ''}` : '';
        }
        return '';
      })
      .filter(Boolean);
    if (lines.length > 0) return lines.join('\n');
  }
  if (Array.isArray(el.bullets) && el.bullets.length > 0) {
    return el.bullets.map((b: unknown) => `- ${String(b)}`).join('\n');
  }
  if (kind.includes('heading') || kind === 'title') {
    return textVal.trim() ? `### ${textVal.trim()}` : '';
  }
  if (typeof el.title === 'string' && el.title.trim() && textVal.trim() && el.title.trim() !== textVal.trim()) {
    return `**${el.title.trim()}**\n\n${textVal.trim()}`;
  }
  return textVal.trim() || (typeof el.title === 'string' ? el.title.trim() : '');
}

export function extractNormalizedSlides(artifact: AnyRecord | null | undefined): NormalizedSlideItem[] {
  if (!artifact || typeof artifact !== 'object') return [];
  const rev = artifact.revision?.content ?? artifact.content;
  if (!rev || typeof rev !== 'object') return [];

  if (Array.isArray(rev.slides) && rev.slides.length > 0) {
    return rev.slides.map((slide: AnyRecord, idx: number) => ({
      id: String(slide.id || `slide_${idx + 1}`),
      title: String(slide.title || `第 ${idx + 1} 页`),
      subtitle: typeof slide.subtitle === 'string' ? slide.subtitle : undefined,
      content:
        typeof slide.content === 'string'
          ? slide.content
          : Array.isArray(slide.bullets)
            ? slide.bullets.map((b: string) => `- ${b}`).join('\n')
            : typeof slide.summary === 'string'
              ? slide.summary
              : '',
      bullets: Array.isArray(slide.bullets) ? slide.bullets.map(String) : undefined,
      speakerNotes: typeof slide.speakerNotes === 'string' ? slide.speakerNotes : undefined,
      html: typeof slide.html === 'string' ? slide.html : undefined,
    }));
  }

  const rawItems: AnyRecord[] = Array.isArray(rev.lesson?.artifacts)
    ? rev.lesson.artifacts
    : Array.isArray(rev.artifacts)
      ? rev.artifacts
      : [];

  if (rawItems.length === 0) return [];

  const slideLike = rawItems.filter((item) => {
    if (!item || typeof item !== 'object') return false;
    const content = item.content && typeof item.content === 'object' ? item.content : {};
    return (
      item.type === 'slide' ||
      Boolean(content.studio) ||
      Array.isArray(content.elements) ||
      typeof content.markdown === 'string' ||
      Array.isArray(content.bullets) ||
      (artifact.type === 'interactive-lesson' && (typeof content.html === 'string' || typeof content.text === 'string'))
    );
  });

  if (slideLike.length === 0) return [];

  return slideLike.map((item: AnyRecord, idx: number) => {
    const content = item.content && typeof item.content === 'object' ? item.content : {};
    const page = content.studio?.page && typeof content.studio.page === 'object' ? content.studio.page : {};
    const elements: AnyRecord[] = Array.isArray(content.elements) ? content.elements : [];
    const title = String(
      item.title ||
        page.title ||
        elements.find((e) => ['title', 'heading', 'header'].includes(String(e?.type || '').toLowerCase()))?.text ||
        `第 ${idx + 1} 页`,
    );
    const subtitle =
      typeof page.subtitle === 'string'
        ? page.subtitle
        : typeof content.subtitle === 'string'
          ? content.subtitle
          : undefined;
    const bodyParts: string[] = [];
    if (typeof content.markdown === 'string' && content.markdown.trim()) {
      bodyParts.push(content.markdown.trim());
    } else if (elements.length > 0) {
      for (const el of elements) {
        const piece = elementToMarkdown(el);
        if (piece && piece !== title && piece !== `### ${title}`) {
          bodyParts.push(piece);
        }
      }
    } else if (Array.isArray(content.bullets) && content.bullets.length > 0) {
      bodyParts.push(content.bullets.map((b: unknown) => `- ${String(b)}`).join('\n'));
    } else if (typeof content.text === 'string' && content.text.trim()) {
      bodyParts.push(content.text.trim());
    } else if (typeof content.summary === 'string' && content.summary.trim()) {
      bodyParts.push(content.summary.trim());
    }
    const speakerNotes =
      typeof content.speakerNotes === 'string'
        ? content.speakerNotes
        : typeof page.speakerNotes === 'string'
          ? page.speakerNotes
          : typeof page.notes === 'string'
            ? page.notes
            : typeof item.speakerNotes === 'string'
              ? item.speakerNotes
              : undefined;

    return {
      id: String(item.id || `slide_${idx + 1}`),
      title,
      subtitle,
      content: bodyParts.join('\n\n'),
      speakerNotes,
      html: typeof content.html === 'string' ? content.html : undefined,
      theme: content.studio?.theme,
    };
  });
}

export function getQuickPolishActions(artifactType?: string): QuickPolishAction[] {
  const plugin = resolveCanvasPluginId(artifactType);
  if (plugin === 'coding-workspace' || plugin === 'container-target-lab') {
    return [
      { id: 'harden-boundary', label: '加固安全边界', instruction: '检查并加固判题脚本与起始代码的安全边界，防止硬编码绕过或非预期提权。' },
      { id: 'audit-leak', label: '排查泄题隐患', instruction: '全面排查公开题面与 starterFiles 中是否泄露了私有答案、偏移常量或敏感提示。' },
      { id: 'enrich-docs', label: '补全实验说明', instruction: '优化学生端实验背景、环境构建步骤与验收标准说明，使其清晰易读。' },
      { id: 'socratic-hints', label: '生成三级渐进提示', instruction: '为本题设计三层由浅入深的苏格拉底式启发提示，严禁直接给出答案代码。' },
    ];
  }
  if (plugin === 'grade-sheet') {
    return [
      { id: 'review-attention', label: '复核需关注学生', instruction: '请重点复核所有需关注的学生，核对报告描述与平台做题记录的差异并说明理由。' },
      { id: 'list-missing', label: '核对未交名单', instruction: '请列出本次未提交作业的学生名单与平台做题进度，方便我跟进提醒。' },
      { id: 'polish-comments', label: '润色教师评语', instruction: '请把所有学生的批改评语润色得更具体温和，指出亮点与可改进之处。' },
      { id: 'check-range', label: '检查分值分布', instruction: '请检查当前所有成绩列的分数分布、平均分与异常高/低分，给出是否需要微调的建议。' },
    ];
  }
  if (plugin === 'hybrid-rubric') {
    return [
      { id: 'corridor-harden', label: '加固确定性走廊', instruction: '校验并收紧各评分维度的 Hard Invariant Gate 与 [Floor, Ceiling] 走廊表达式，防止越界抬分。' },
      { id: 'dual-track-align', label: '校准双轨规则', instruction: '将评分方案对齐为 DUAL_TRACK 双轨评分（基础题 70–100 认真度走廊 + 思考题 0–100 完成度规则）。' },
      { id: 'bind-anchors', label: '补全讲义页码锚点', instruction: '为每条 ABC 原子判据绑定带精确页码与 locatorKey 的课程讲义切片。' },
      { id: 'redteam-abc', label: '优化防注入 ABC 判据', instruction: '将主观笼统打分拆解为可逐字引证的原子二值判据（ABC），消除评分漂移。' },
    ];
  }
  if (plugin === 'interactive-demo') {
    return [
      { id: 'enhance-controls', label: '优化交互控件', instruction: '优化演示页面的播放、步进、重置和参数滑块控件，确保操作直观响应流畅。' },
      { id: 'enrich-visuals', label: '增强动态演示效果', instruction: '提升三维/二维可视化过渡动画与关键状态高亮，让核心机制一目了然。' },
      { id: 'add-annotations', label: '补全分步讲解标注', instruction: '为每个演示阶段补充简明中文讲解标注与课堂提问提示。' },
      { id: 'theme-contrast', label: '优化明暗对比与排版', instruction: '改善页面文字对比度、画布自适应尺寸与面板排布，避免控件遮挡。' },
    ];
  }
  if (plugin === 'quiz-assessment') {
    return [
      { id: 'distractors', label: '增强干扰项迷惑度', instruction: '基于常见概念误区优化选择题干扰项，使每个错误选项都具有教学诊断价值。' },
      { id: 'difficulty', label: '拉开难度梯度', instruction: '将题目调整为入门、进阶、挑战三级递进梯度。' },
      { id: 'explanations', label: '补全逐项解析', instruction: '为每道题补全正确原因与各错误选项的针对性解析。' },
      { id: 'rubric', label: '对齐评分细则', instruction: '核对并完善知识点标签与评分 Rubric。' },
    ];
  }
  return [
    { id: 'adjust-length', label: '精炼篇幅密度', instruction: '精简冗余铺垫，突出核心安全机制、关键代码对比与知识骨架。' },
    { id: 'reading-depth', label: '调节技术深度', instruction: '补充底层内存布局或真实漏洞机制细节，提升讲解深度。' },
    { id: 'polish-tone', label: '润色教学表达', instruction: '润色讲义与讲者备注的教学引导语，使课堂节奏更自然生动。' },
    { id: 'add-example', label: '增补课堂互动例题', instruction: '在关键概念处增补一段可现场演示或提问的课堂互动微案例。' },
  ];
}

function guessLanguageFromPath(filePath: string): string {
  const lower = filePath.toLowerCase();
  if (lower.endsWith('.c') || lower.endsWith('.h')) return 'c';
  if (lower.endsWith('.cpp') || lower.endsWith('.hpp')) return 'cpp';
  if (lower.endsWith('.py')) return 'python';
  if (lower.endsWith('.sh')) return 'bash';
  if (lower.endsWith('.rs')) return 'rust';
  if (lower.endsWith('.go')) return 'go';
  if (lower.endsWith('.ts') || lower.endsWith('.tsx')) return 'typescript';
  if (lower.endsWith('.js') || lower.endsWith('.jsx')) return 'javascript';
  if (lower.endsWith('.json')) return 'json';
  if (lower.endsWith('.yaml') || lower.endsWith('.yml')) return 'yaml';
  if (lower.endsWith('.html')) return 'html';
  if (lower.includes('dockerfile')) return 'dockerfile';
  if (lower.includes('makefile')) return 'makefile';
  return 'markdown';
}

function isPrivateChallengePath(filePath: string): boolean {
  const lower = filePath.toLowerCase();
  return (
    lower.includes('private') ||
    lower.includes('/check') ||
    lower === 'check' ||
    lower === 'check.py' ||
    lower.includes('hidden') ||
    lower.includes('exploit') ||
    lower.includes('solution')
  );
}

export function serializeArtifactToVirtualFiles(artifact: Artifact | null): EditableVirtualFile[] {
  if (!artifact) return [];
  const revContent = artifact.revision?.content ?? artifact.content ?? {};
  const readOnly = Boolean(artifact.readonlyCourse);

  if (typeof revContent === 'string') {
    return [
      {
        path: 'content.md',
        label: artifact.title || 'content.md',
        language: 'markdown',
        content: revContent,
        readOnly,
      },
    ];
  }

  if (revContent && typeof revContent === 'object') {
    const files: EditableVirtualFile[] = [];

    if (Array.isArray(revContent.files) && revContent.files.length > 0) {
      for (const f of revContent.files) {
        const path = String(f.path || f.name || `file_${files.length + 1}.txt`);
        files.push({
          path,
          label: path,
          language: f.language || guessLanguageFromPath(path),
          content: typeof f.content === 'string' ? f.content : JSON.stringify(f.content ?? '', null, 2),
          isPrivate: Boolean(f.isPrivate || isPrivateChallengePath(path)),
          readOnly,
        });
      }
      return files;
    }

    if (revContent.starterFiles && typeof revContent.starterFiles === 'object') {
      if (typeof revContent.statement === 'string' || typeof revContent.description === 'string') {
        files.push({
          path: 'README.md',
          label: 'README.md',
          language: 'markdown',
          content: String(revContent.statement ?? revContent.description ?? ''),
          readOnly,
        });
      }
      for (const [path, body] of Object.entries(revContent.starterFiles)) {
        files.push({
          path,
          label: path,
          language: guessLanguageFromPath(path),
          content: typeof body === 'string' ? body : JSON.stringify(body, null, 2),
          isPrivate: isPrivateChallengePath(path),
          readOnly,
        });
      }
      if (revContent.checkScript || revContent.oracleContract) {
        files.push({
          path: '/challenge/check',
          label: '/challenge/check',
          language: typeof revContent.checkScript === 'string' ? 'python' : 'json',
          content:
            typeof revContent.checkScript === 'string'
              ? revContent.checkScript
              : JSON.stringify(revContent.oracleContract, null, 2),
          isPrivate: true,
          readOnly,
        });
      }
      if (revContent.privateSolution) {
        files.push({
          path: 'privateSolution.py',
          label: 'privateSolution.py',
          language: typeof revContent.privateSolution === 'string' ? 'python' : 'json',
          content:
            typeof revContent.privateSolution === 'string'
              ? revContent.privateSolution
              : JSON.stringify(revContent.privateSolution, null, 2),
          isPrivate: true,
          readOnly,
        });
      }
      if (files.length > 0) return files;
    }

    if (typeof revContent.markdown === 'string') {
      files.push({
        path: 'courseware.md',
        label: '讲义正文 (courseware.md)',
        language: 'markdown',
        content: revContent.markdown,
        readOnly,
      });
      if (typeof revContent.speakerNotes === 'string') {
        files.push({
          path: 'speaker-notes.md',
          label: '讲者备注 (speaker-notes.md)',
          language: 'markdown',
          content: revContent.speakerNotes,
          isPrivate: true,
          readOnly,
        });
      }
      return files;
    }

    const pluginId = resolveCanvasPluginId(artifact.type);
    const htmlScenes = extractInteractiveHtmlScenes(artifact);
    if (
      htmlScenes.length > 0 &&
      (pluginId === 'interactive-demo' ||
        artifact.type === 'simulation' ||
        artifact.type === 'debate' ||
        artifact.type === 'attack-defense-scene')
    ) {
      htmlScenes.forEach((scene, idx) => {
        const path = idx === 0 ? 'index.html' : `scene-${idx + 1}.html`;
        files.push({
          path,
          label: idx === 0 ? '交互演示页面 (index.html)' : `${scene.title} (${path})`,
          language: 'html',
          content: scene.html,
          readOnly,
        });
      });
      return files;
    }

    const normalizedSlides = extractNormalizedSlides(artifact);
    if (normalizedSlides.length > 0) {
      const md = normalizedSlides
        .map((slide, idx) => {
          const heading = `## 第 ${idx + 1} 页：${slide.title || '未命名页'}`;
          const sub = slide.subtitle ? `*${slide.subtitle}*\n\n` : '';
          const body = slide.content || '';
          const notes = slide.speakerNotes ? `\n\n> 讲者备注：${slide.speakerNotes}` : '';
          return `${heading}\n\n${sub}${body}${notes}`.trim();
        })
        .join('\n\n---\n\n');
      files.push({
        path: 'slides.md',
        label: '课件讲稿 (slides.md)',
        language: 'markdown',
        content: md,
        readOnly,
      });
      files.push({
        path: 'slides.json',
        label: '结构化源码 (slides.json)',
        language: 'json',
        content: JSON.stringify(revContent, null, 2),
        readOnly,
      });
      return files;
    }

    if (htmlScenes.length > 0) {
      htmlScenes.forEach((scene, idx) => {
        const path = idx === 0 ? 'index.html' : `scene-${idx + 1}.html`;
        files.push({
          path,
          label: idx === 0 ? '交互页面 (index.html)' : `${scene.title} (${path})`,
          language: 'html',
          content: scene.html,
          readOnly,
        });
      });
      return files;
    }

    if (resolveCanvasPluginId(artifact.type) === 'grade-sheet') {
      return [
        {
          path: 'grade-sheet.json',
          label: '批改成绩单 (grade-sheet.json)',
          language: 'json',
          content: JSON.stringify(revContent, null, 2),
          readOnly,
        },
      ];
    }

    if (
      resolveCanvasPluginId(artifact.type) === 'hybrid-rubric' ||
      (Array.isArray(revContent.criteria) &&
        (revContent.disclosurePolicy || revContent.scoringMode || revContent.rubricVersionId))
    ) {
      return [
        {
          path: 'hybrid-rubric.json',
          label: '双轨评分方案 (hybrid-rubric.json)',
          language: 'json',
          content: JSON.stringify(revContent, null, 2),
          readOnly,
        },
      ];
    }

    if (Array.isArray(revContent.questions) && resolveCanvasPluginId(artifact.type) === 'quiz-assessment') {
      return [
        {
          path: 'quiz.json',
          label: '测验题库 (quiz.json)',
          language: 'json',
          content: JSON.stringify(revContent, null, 2),
          readOnly,
        },
      ];
    }

    return [
      {
        path: 'artifact.json',
        label: 'artifact.json',
        language: 'json',
        content: JSON.stringify(revContent, null, 2),
        readOnly,
      },
    ];
  }

  return [
    {
      path: 'content.md',
      label: 'content.md',
      language: 'markdown',
      content: String(revContent ?? ''),
      readOnly,
    },
  ];
}

export function applyVirtualFilesToArtifactPayload(
  artifact: Artifact,
  virtualFiles: EditableVirtualFile[],
): AnyRecord | string {
  const original = artifact.revision?.content ?? artifact.content ?? {};
  if (typeof original === 'string') {
    return virtualFiles[0]?.content ?? original;
  }
  if (!original || typeof original !== 'object') {
    return virtualFiles[0]?.content ?? '';
  }

  if (virtualFiles.length === 1 && virtualFiles[0].language === 'json') {
    try {
      return JSON.parse(virtualFiles[0].content);
    } catch {
      return { ...original, rawText: virtualFiles[0].content };
    }
  }

  if (Array.isArray(original.files)) {
    return {
      ...original,
      files: virtualFiles.map((vf) => ({
        path: vf.path,
        language: vf.language,
        content: vf.content,
        isPrivate: vf.isPrivate,
      })),
    };
  }

  if (original.starterFiles && typeof original.starterFiles === 'object') {
    const nextStarter: Record<string, string> = {};
    let nextStatement = original.statement;
    let nextCheck = original.checkScript;
    let nextPrivateSolution = original.privateSolution;

    for (const vf of virtualFiles) {
      if (vf.path === 'README.md') {
        nextStatement = vf.content;
      } else if (vf.path === '/challenge/check') {
        nextCheck = vf.content;
      } else if (vf.path === 'privateSolution.py') {
        nextPrivateSolution = vf.content;
      } else {
        nextStarter[vf.path] = vf.content;
      }
    }

    return {
      ...original,
      ...(nextStatement !== undefined ? { statement: nextStatement } : {}),
      starterFiles: nextStarter,
      ...(nextCheck !== undefined ? { checkScript: nextCheck } : {}),
      ...(nextPrivateSolution !== undefined ? { privateSolution: nextPrivateSolution } : {}),
    };
  }

  if (typeof original.markdown === 'string') {
    const main = virtualFiles.find((f) => f.path === 'courseware.md')?.content ?? original.markdown;
    const notes = virtualFiles.find((f) => f.path === 'speaker-notes.md')?.content;
    return {
      ...original,
      markdown: main,
      ...(notes !== undefined ? { speakerNotes: notes } : {}),
    };
  }

  const htmlFiles = virtualFiles.filter((f) => f.language === 'html' || f.path.endsWith('.html'));
  if (htmlFiles.length > 0) {
    if (Array.isArray(original.lesson?.artifacts)) {
      let htmlCursor = 0;
      const nextArtifacts = original.lesson.artifacts.map((item: AnyRecord) => {
        if (typeof item?.content?.html === 'string' && htmlCursor < htmlFiles.length) {
          const nextHtml = htmlFiles[htmlCursor++]?.content ?? item.content.html;
          return { ...item, content: { ...item.content, html: nextHtml } };
        }
        return item;
      });
      return {
        ...original,
        lesson: {
          ...original.lesson,
          artifacts: nextArtifacts,
        },
      };
    }
    if (Array.isArray(original.artifacts)) {
      let htmlCursor = 0;
      const nextArtifacts = original.artifacts.map((item: AnyRecord) => {
        if (typeof item?.content?.html === 'string' && htmlCursor < htmlFiles.length) {
          const nextHtml = htmlFiles[htmlCursor++]?.content ?? item.content.html;
          return { ...item, content: { ...item.content, html: nextHtml } };
        }
        return item;
      });
      return {
        ...original,
        artifacts: nextArtifacts,
      };
    }
    if (typeof original.html === 'string') {
      return {
        ...original,
        html: htmlFiles[0].content,
      };
    }
    if (typeof original.bundleHtml === 'string') {
      return {
        ...original,
        bundleHtml: htmlFiles[0].content,
      };
    }
  }

  const jsonFile = virtualFiles.find((f) => f.path.endsWith('.json'));
  if (jsonFile) {
    try {
      return JSON.parse(jsonFile.content);
    } catch {
      // Fall back to markdown merge
    }
  }

  return {
    ...original,
    markdown: virtualFiles[0]?.content ?? '',
  };
}

export function locateAnchoredLineRange(
  fullText: string,
  anchor: Pick<CanvasSelectionAnchor, 'startLine' | 'endLine' | 'selectedText' | 'prefixContext' | 'suffixContext'>,
): { startIdx: number; endIdx: number } {
  const lines = fullText.split('\n');
  if (lines.length === 0) {
    throw new Error('文档为空，无法定位选区。');
  }
  const nominalStart = Math.max(0, Math.min(lines.length - 1, anchor.startLine - 1));
  const nominalEnd = Math.max(nominalStart, Math.min(lines.length - 1, anchor.endLine - 1));
  const expectedTrimmed = anchor.selectedText.replace(/\r\n/g, '\n').trim();

  if (!expectedTrimmed) {
    return { startIdx: nominalStart, endIdx: nominalEnd };
  }

  if (lines.slice(nominalStart, nominalEnd + 1).join('\n').trim() === expectedTrimmed) {
    return { startIdx: nominalStart, endIdx: nominalEnd };
  }

  const windowLen = Math.max(1, anchor.selectedText.replace(/\r\n/g, '\n').split('\n').length);
  let bestCandidate: { startIdx: number; endIdx: number; contextScore: number } | null = null;

  // Slide ±8 lines around the nominal range and score 3-line prefix/suffix context anchors to survive concurrent edits.
  for (let delta = -8; delta <= 8; delta++) {
    const s = nominalStart + delta;
    const e = s + windowLen - 1;
    if (s < 0 || e >= lines.length) continue;
    if (lines.slice(s, e + 1).join('\n').trim() !== expectedTrimmed) continue;

    let score = 10 - Math.abs(delta) * 0.1;
    const prefix = anchor.prefixContext || [];
    for (let p = 0; p < prefix.length; p++) {
      const targetIdx = s - prefix.length + p;
      if (targetIdx >= 0 && lines[targetIdx].trim() === prefix[p].trim()) {
        score += 3;
      }
    }
    const suffix = anchor.suffixContext || [];
    for (let q = 0; q < suffix.length; q++) {
      const targetIdx = e + 1 + q;
      if (targetIdx < lines.length && lines[targetIdx].trim() === suffix[q].trim()) {
        score += 3;
      }
    }

    if (!bestCandidate || score > bestCandidate.contextScore) {
      bestCandidate = { startIdx: s, endIdx: e, contextScore: score };
    }
  }

  if (bestCandidate) {
    return { startIdx: bestCandidate.startIdx, endIdx: bestCandidate.endIdx };
  }

  throw new Error('选区上下文已发生变更，请重新框选要修改的段落。');
}

export function computeMyersLineDiffHunks(
  originalBlock: string,
  candidateBlock: string,
  baseLineOffset = 1,
): DiffHunkItem[] {
  const changes = diffLines(originalBlock, candidateBlock) || [];
  const hunks: DiffHunkItem[] = [];
  let cursorLineNo = baseLineOffset;
  let hunkSeq = 0;

  for (const part of changes) {
    if (!part.value) continue;
    const partLines = part.value.endsWith('\n')
      ? part.value.slice(0, -1).split('\n')
      : part.value.split('\n');
    const type: DiffHunkItem['type'] = part.added ? 'add' : part.removed ? 'del' : 'same';
    hunks.push({
      id: `hunk_${hunkSeq++}_${type}_${cursorLineNo}`,
      type,
      lines: partLines,
      startLineNo: cursorLineNo,
    });
    if (type !== 'del') {
      cursorLineNo += partLines.length;
    }
  }

  return hunks;
}

export function createStreamingPatchSession(params: {
  artifactId: string;
  baseRevision: number;
  filePath: string;
  fullText: string;
  anchor?: Pick<CanvasSelectionAnchor, 'startLine' | 'endLine' | 'selectedText' | 'prefixContext' | 'suffixContext'> | null;
}): StreamingPatchSession {
  const lines = params.fullText.split('\n');
  if (!params.anchor) {
    return {
      artifactId: params.artifactId,
      baseRevision: params.baseRevision,
      filePath: params.filePath,
      headLines: [],
      originalTargetLines: lines,
      tailLines: [],
      streamedReplacementBuffer: '',
      isComplete: false,
      activeSweepLineNumber: 1,
      diffHunks: [],
    };
  }

  const { startIdx, endIdx } = locateAnchoredLineRange(params.fullText, params.anchor);
  return {
    artifactId: params.artifactId,
    baseRevision: params.baseRevision,
    filePath: params.filePath,
    headLines: lines.slice(0, startIdx),
    originalTargetLines: lines.slice(startIdx, endIdx + 1),
    tailLines: lines.slice(endIdx + 1),
    streamedReplacementBuffer: '',
    isComplete: false,
    activeSweepLineNumber: startIdx + 1,
    diffHunks: [],
  };
}

export function applyStreamingCanvasPatchDelta(
  session: StreamingPatchSession,
  deltaChunk: string,
  isFinalChunk: boolean,
): StreamingPatchSession {
  const nextBuffer = session.streamedReplacementBuffer + deltaChunk;
  const normalizedReplacement =
    isFinalChunk && nextBuffer.endsWith('\n') && !session.originalTargetLines.join('\n').endsWith('\n')
      ? nextBuffer.slice(0, -1)
      : nextBuffer;
  const rawStreamLines = normalizedReplacement.length > 0 ? normalizedReplacement.split('\n') : [];
  const originalBlock = session.originalTargetLines.join('\n');
  const candidateBlock = rawStreamLines.join('\n');
  const diffHunks = computeMyersLineDiffHunks(
    originalBlock,
    candidateBlock,
    session.headLines.length + 1,
  );

  return {
    ...session,
    streamedReplacementBuffer: normalizedReplacement,
    isComplete: isFinalChunk,
    activeSweepLineNumber: session.headLines.length + Math.max(1, rawStreamLines.length),
    diffHunks,
  };
}

export function finalizePatchedDocument(
  session: StreamingPatchSession,
  decision: 'accept' | 'revert',
): string {
  const middle =
    decision === 'accept'
      ? session.streamedReplacementBuffer.length > 0
        ? session.streamedReplacementBuffer.split('\n')
        : []
      : session.originalTargetLines;
  return [...session.headLines, ...middle, ...session.tailLines].join('\n');
}

export function stepChangedDiffHunkIndex(
  hunks: DiffHunkItem[],
  currentIndex: number,
  direction: 1 | -1,
): number {
  const changedIndices: number[] = [];
  for (let i = 0; i < hunks.length; i++) {
    if (hunks[i].type !== 'same') changedIndices.push(i);
  }
  if (changedIndices.length === 0) return 0;

  const currentPos = changedIndices.indexOf(currentIndex);
  if (currentPos === -1) {
    return direction === 1 ? changedIndices[0] : changedIndices[changedIndices.length - 1];
  }
  const nextPos = (currentPos + direction + changedIndices.length) % changedIndices.length;
  return changedIndices[nextPos];
}
