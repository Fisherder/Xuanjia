import { generateSingleArtifact, type SingleArtifactInput } from '@/lib/server/lesson-generation';
import {
  parseSlideDeckPageRequirement,
  slideDeckPageCountIssue,
  slideDeckPageInstruction,
  slideDeckPageRequirementFromValue,
  type SlideDeckPageRequirement,
} from '@/lib/server/slide-page-policy';
import type { Lesson, LessonArtifact, LessonArtifactType } from '@/lib/types/lesson';
import {
  recordValue,
  candidateText,
  candidateTextArray,
  stableCandidateJson,
} from '@/lib/server/job-execute/shared';

export function lessonArtifactType(kind: string, index: number): LessonArtifactType {
  if (kind === 'slide-deck' || kind === 'slides') return 'slide';
  if (
    kind === 'quiz' ||
    kind === 'assessment' ||
    kind === 'question-set' ||
    kind === 'knowledge-test'
  )
    return 'quiz';
  if (kind === 'attack-defense-scene') return 'simulation';
  if (kind === 'simulation' || kind === 'classroom-activity' || kind === 'classroom-scenario')
    return 'simulation';
  if (kind === 'whiteboard' || kind === 'chapter-outline') return index === 0 ? 'diagram' : 'slide';
  if (kind === 'debate' || kind === 'roleplay') return index === 0 ? 'slide' : 'procedural-skill';
  return index === 1 ? 'diagram' : 'slide';
}

export const SLIDE_LAYOUTS = [
  'cover',
  'concept',
  'comparison',
  'process',
  'timeline',
  'case',
  'code',
  'activity',
  'checkpoint',
  'summary',
] as const;

export function normalizedSlideLayout(value: unknown, index: number, total: number): string {
  if (index === 0) return 'cover';
  if (index === total - 1) return 'summary';
  const raw = candidateText(value).toLowerCase();
  if ((SLIDE_LAYOUTS as readonly string[]).includes(raw)) return raw;
  const aliases: Record<string, string> = {
    'two-column': 'comparison',
    compare: 'comparison',
    flow: 'process',
    steps: 'process',
    example: 'case',
    exercise: 'activity',
    quiz: 'checkpoint',
    recap: 'summary',
  };
  return aliases[raw] || SLIDE_LAYOUTS[1 + ((index - 1) % (SLIDE_LAYOUTS.length - 2))];
}

export function normalizedPlanSection(
  item: unknown,
  experienceItem: unknown,
  index: number,
  total: number,
): Record<string, unknown> | null {
  const direct =
    typeof item === 'string' && item.trim() ? { title: item.trim() } : recordValue(item);
  const experience = recordValue(experienceItem);
  if (!direct && !experience) return null;
  const merged = { ...(experience || {}), ...(direct || {}) };
  const title = candidateText(merged.title || merged.name || merged.heading);
  if (!title) return null;
  const description = candidateText(
    merged.description || merged.purpose || merged.teachingIntent || merged.summary,
  );
  const keyPoints = candidateTextArray(
    merged.keyPoints,
    merged.coreMessages,
    merged.contentPoints,
    merged.bullets,
  );
  const layout = normalizedSlideLayout(
    merged.layout || merged.pageType || merged.visualType,
    index,
    total,
  );
  const minimumKeyPoints = layout === 'cover' ? 1 : 2;
  return {
    ...merged,
    title,
    description: description || `围绕“${title}”建立清晰、可讲授且可检查的理解。`,
    keyPoints:
      keyPoints.length >= minimumKeyPoints
        ? keyPoints.slice(0, 6)
        : [description || `解释${title}的关键关系`, `用例证或问题检查对${title}的理解`],
    layout,
    visualBrief:
      candidateText(merged.visualBrief || merged.visual || merged.visualIntent) ||
      `使用 ${layout} 版式突出“${title}”的结构与关系。`,
    speakerNotes:
      candidateText(merged.speakerNotes || merged.teacherNotes || merged.teachingNotes) ||
      `先用一句话说明本页与上一页的因果联系，再围绕“${title}”补充一个页面上没有展开的具体例子或证据。提醒学习者不要把表面现象当作结论，并追问“哪一项可观察结果能够支持你的判断”。确认回答同时包含结论和依据后，再说明下一页将如何应用这一理解。`,
    order: index + 1,
  };
}

export function fallbackSlideDeckSections(
  plan: Record<string, unknown>,
  existing: Record<string, unknown>[],
  targetPageCount: number,
): Record<string, unknown>[] {
  const topic = candidateText(plan.title || plan.name) || '本主题';
  const objectives = candidateTextArray(plan.objectives);
  const objectivePoints = objectives.slice(0, 4);
  if (objectivePoints.length === 0) objectivePoints.push(`解释${topic}的核心机制`);
  if (objectivePoints.length === 1) {
    objectivePoints.push(`在授权环境中应用并验证${topic}`);
  }
  const seedTitles = existing.map((item) => candidateText(item.title)).filter(Boolean);
  const focus = seedTitles.length ? seedTitles.join('、') : `${topic}的核心概念与实践`;
  const rows: Array<[string, string, string[], string, string]> = [
    [
      topic,
      `建立本次课程的真实问题、学习价值和安全边界。`,
      [topic, '本节课将解决什么问题'],
      'cover',
      '用主标题、关键问题和课程标签形成开场视觉。',
    ],
    [
      '学习目标与先修诊断',
      `明确完成课程后能够做什么，并快速激活已有知识。`,
      objectivePoints,
      'checkpoint',
      '用目标卡片与一个先修诊断问题建立学习契约。',
    ],
    [
      `${topic}知识地图`,
      `先给出全局结构，再进入局部细节，降低认知负荷。`,
      [focus, '概念、证据、操作与验证之间的关系'],
      'concept',
      '用概念地图呈现核心节点及相互关系。',
    ],
    [
      '关键术语与适用边界',
      `统一课堂语言，区分容易混淆的概念和使用边界。`,
      [`定义${topic}中的核心术语`, '说明授权、隔离和验证边界'],
      'comparison',
      '用双栏对比术语含义与常见误区。',
    ],
    [
      '核心机制：从输入到结果',
      `沿因果链解释机制，回答“为什么会这样”。`,
      [`梳理${topic}的关键输入与状态`, '追踪状态变化如何产生可观察结果'],
      'process',
      '用步骤流程展示输入、处理、状态与输出。',
    ],
    [
      '关键概念一：建立心智模型',
      `把抽象原理转化为可复述的心智模型。`,
      [seedTitles[0] || `${topic}的基本结构`, '用一个最小例子验证模型'],
      'concept',
      '用中心概念与三个关联要素构成解释图。',
    ],
    [
      '关键概念二：识别决定性条件',
      `识别影响结果的变量、前提与约束。`,
      [seedTitles[1] || `${topic}的关键条件`, '比较条件变化前后的结果差异'],
      'comparison',
      '用条件对照卡突出决定性差异。',
    ],
    [
      '完整案例：现象与问题',
      `以一个经过授权的完整案例承载后续分析。`,
      [seedTitles[2] || `${topic}案例的初始现象`, '记录可观察证据并提出待验证假设'],
      'case',
      '用案例背景、证据和问题三块区域组织信息。',
    ],
    [
      '证据链：定位与解释',
      `把案例证据连接到原理，避免只给结论。`,
      ['区分事实、推断与待验证信息', `用${topic}机制解释关键证据`],
      'timeline',
      '按时间或因果顺序排列证据并标出转折点。',
    ],
    [
      '操作示例：逐步验证',
      `给出教师可演示、学生可复现的安全步骤。`,
      ['明确输入、动作与预期输出', '每一步都设置可观察的检查点'],
      'process',
      '用编号步骤和检查结果展示完整操作。',
    ],
    [
      '代码或配置走查',
      `把关键机制落到可检查的实现细节。`,
      ['标出影响行为的关键行', '对比不安全做法与推荐做法'],
      'code',
      '使用带行号的代码区域与右侧解释卡。',
    ],
    [
      '引导练习：做出判断',
      `让学习者立即应用刚建立的模型。`,
      ['根据证据选择下一步动作', '说明选择依据并得到即时反馈'],
      'activity',
      '用任务、可用证据和完成标准构成练习卡。',
    ],
    [
      '常见误区与失败模式',
      `显式纠正常见错误，说明错误为何发生。`,
      [`列出${topic}中的高频误区`, '给出识别信号与修正方法'],
      'comparison',
      '用“错误信号—原因—修正”对照布局。',
    ],
    [
      '理解检查：解释而非猜测',
      `通过检索与解释检查是否真正理解。`,
      ['回答一个概念问题和一个应用问题', '使用证据或步骤说明理由'],
      'checkpoint',
      '突出问题、作答时间与教师反馈标准。',
    ],
    [
      '迁移任务：应用到新情境',
      `把方法迁移到不同但相关的情境中。`,
      [`识别新情境中的${topic}线索`, '提出操作方案、风险边界和验证标准'],
      'activity',
      '用新情境、约束和交付物定义迁移挑战。',
    ],
    [
      '总结与下一步',
      `收束知识链，帮助学习者带走可复用的方法。`,
      [objectivePoints[0], objectivePoints[1] || `在实践中验证${topic}`],
      'summary',
      '用三条结论、一个自检问题和下一步行动结束。',
    ],
  ];
  const generated = rows.map(([title, description, keyPoints, layout, visualBrief], index) => ({
    title,
    description,
    keyPoints,
    layout,
    visualBrief,
    speakerNotes: `先说明本页在“${topic}”学习路径中的作用，并连接上一页形成的结论。围绕页面要点补充一个具体证据、对照或最小示例，提醒学习者区分事实、推断与常见误区。随后提出一个能够观察答案依据的问题，确认学习者不仅能复述，还能解释为什么；最后预告下一页将如何继续验证或应用。`,
    order: index + 1,
  }));
  if (existing.length) {
    generated[0] = { ...generated[0], ...existing[0], layout: 'cover', order: 1 };
    const middle = existing.slice(1, -1).slice(0, 10);
    middle.forEach((item, index) => {
      const target = index + 4;
      generated[target] = { ...generated[target], ...item, order: target + 1 };
    });
    if (existing.length > 1) {
      generated[generated.length - 1] = {
        ...generated[generated.length - 1],
        ...existing[existing.length - 1],
        layout: 'summary',
        order: generated.length,
      };
    }
  }
  const target = Math.max(1, targetPageCount);
  if (target === 1) return [{ ...generated[0], order: 1 }];
  if (target === 2) {
    return [generated[0], generated[generated.length - 1]].map((item, index) => ({
      ...item,
      order: index + 1,
    }));
  }
  if (target === 3) {
    return [generated[0], generated[4], generated[generated.length - 1]].map((item, index) => ({
      ...item,
      order: index + 1,
    }));
  }
  if (target === 4) {
    return [generated[0], generated[4], generated[13], generated[generated.length - 1]].map(
      (item, index) => ({ ...item, order: index + 1 }),
    );
  }
  if (target < generated.length) {
    const removeOrder = [3, 5, 6, 10, 12, 2, 8, 9, 1, 14, 11, 13, 7, 4];
    const kept = new Set(generated.map((_, index) => index));
    for (const index of removeOrder) {
      if (kept.size <= target) break;
      kept.delete(index);
    }
    return generated
      .filter((_, index) => kept.has(index))
      .slice(0, target)
      .map((item, index, all) => ({
        ...item,
        layout: normalizedSlideLayout(item.layout, index, all.length),
        order: index + 1,
      }));
  }
  while (generated.length < target) {
    const number = generated.length - 14;
    generated.splice(generated.length - 1, 0, {
      title: `深化专题 ${number}：${seedTitles[(number - 1) % Math.max(seedTitles.length, 1)] || topic}`,
      description: `从新的证据、边界或应用情境深化“${topic}”，保持与前后页面的因果联系。`,
      keyPoints: [`补充一个可验证的${topic}细节`, '用对比、证据或操作说明其影响'],
      layout: SLIDE_LAYOUTS[1 + ((number - 1) % (SLIDE_LAYOUTS.length - 2))],
      visualBrief: '用结构化图示、对比或流程表达本页的新关系。',
      speakerNotes: `先回顾上一页留下的证据缺口，说明本页为何是对“${topic}”的必要深化。用一个不同情境下的具体例子展示条件变化如何影响结果，并指出最容易混淆的边界。要求学习者用可观察证据解释判断；确认回答完整后，再过渡到后续的迁移或总结任务。`,
      order: generated.length,
    });
  }
  return generated.map((item, index, all) => ({
    ...item,
    layout: normalizedSlideLayout(item.layout, index, all.length),
    order: index + 1,
  }));
}

export function planSections(plan: Record<string, unknown>, kind: string): Record<string, unknown>[] {
  const source = Array.isArray(plan.sections)
    ? plan.sections
    : Array.isArray(plan.outline)
      ? plan.outline
      : [];
  const experience = recordValue(plan.experience);
  const experienceSlides = Array.isArray(experience?.slides) ? experience.slides : [];
  const total = Math.max(source.length, experienceSlides.length, 1);
  const sections = Array.from({ length: total }, (_, index) =>
    normalizedPlanSection(source[index], experienceSlides[index], index, total),
  ).filter((item): item is Record<string, unknown> => Boolean(item));
  if (kind === 'slide-deck' || kind === 'slides') {
    const pageRequirement = slideDeckPageRequirementFromValue(plan.pageCountPolicy);
    return slideDeckPageCountIssue(sections.length, pageRequirement) === null
      ? sections.map((section, index, all) => ({
          ...section,
          layout: normalizedSlideLayout(section.layout, index, all.length),
          order: index + 1,
        }))
      : fallbackSlideDeckSections(plan, sections, pageRequirement.preferred);
  }
  return sections.length
    ? sections.slice(0, 12)
    : [{ title: String(plan.title || '核心内容'), keyPoints: plan.objectives || [] }];
}

export function quizMaterializationPolicy(
  plan: Record<string, unknown>,
  sectionCount: number,
  requestPrompt = '',
): NonNullable<SingleArtifactInput['quizConfig']> {
  const planText = stableCandidateJson(plan).toLocaleLowerCase();
  const requestText = String(requestPrompt || '')
    .slice(0, 16_000)
    .toLocaleLowerCase();
  const text = `${requestText}\n${planText}`;
  const chineseDigits: Record<string, number> = {
    一: 1,
    二: 2,
    两: 2,
    三: 3,
    四: 4,
    五: 5,
    六: 6,
    七: 7,
    八: 8,
    九: 9,
    十: 10,
  };
  const chineseCount = (value: string) => {
    if (value === '十') return 10;
    if (!value.includes('十')) return chineseDigits[value];
    const [tens, ones] = value.split('十');
    return (tens ? chineseDigits[tens] || 0 : 1) * 10 + (ones ? chineseDigits[ones] || 0 : 0);
  };
  const requestedQuizCount = (value: string) => {
    if (!value) return undefined;
    const arabic =
      value.match(/([1-9][0-9]?)\s*(?:道|个)\s*[^，。；;,\n]{0,24}?(?:题|questions?)/i) ||
      value.match(/([1-9][0-9]?)\s*questions?/i) ||
      value.match(/([1-9][0-9]?)\s*[^，。；;,\n]{0,16}?(?:题|questions?)/i);
    if (arabic) return Number(arabic[1]);
    const chinese =
      value.match(/([一二两三四五六七八九十]{1,3})\s*(?:道|个)\s*[^，。；;,\n]{0,24}?题/) ||
      value.match(/([一二两三四五六七八九十]{1,3})\s*[^，。；;,\n]{0,16}?题/);
    return chinese ? chineseCount(chinese[1]) : undefined;
  };
  const requestedCount =
    requestedQuizCount(requestText) ?? requestedQuizCount(planText) ?? sectionCount;
  const questionTypes: NonNullable<SingleArtifactInput['quizConfig']>['questionTypes'] = [];
  if (/(?:单选|single(?:[-_\s]?choice)?)/i.test(text)) questionTypes.push('single');
  if (/(?:多选|multiple(?:[-_\s]?choice)?)/i.test(text)) questionTypes.push('multiple');
  if (/(?:简答|问答|short[_\s-]?answer|free[_\s-]?text)/i.test(text)) {
    questionTypes.push('text');
  }
  return {
    questionCount: Math.max(1, Math.min(20, Math.trunc(requestedCount || sectionCount || 1))),
    difficulty: /(?:困难|高难|hard)/i.test(text)
      ? 'hard'
      : /(?:简单|入门|easy)/i.test(text)
        ? 'easy'
        : 'medium',
    questionTypes: questionTypes.length ? [...new Set(questionTypes)] : ['single'],
  };
}

export type DeckQuality = {
  pageCount: number;
  substantivePages: number;
  uniqueTitles: number;
  layoutCount: number;
  speakerNotePages: number;
  averageVisibleCharacters: number;
  casePages: number;
  learnerCheckPages: number;
  visualRelationshipPages: number;
  hasSummary: boolean;
};

export function textWithoutMarkup(value: unknown): string {
  return typeof value === 'string'
    ? value
        .replace(/<style[\s\S]*?<\/style>/gi, ' ')
        .replace(/<script[\s\S]*?<\/script>/gi, ' ')
        .replace(/<[^>]+>/g, ' ')
        .replace(/&[a-z0-9#]+;/gi, ' ')
        .replace(/\s+/g, ' ')
        .trim()
    : '';
}

export function artifactVisibleText(artifact: LessonArtifact): string {
  const content = recordValue(artifact.content) || {};
  const elements = Array.isArray(content.elements) ? content.elements : [];
  const elementText = elements
    .map((element) => {
      const item = recordValue(element);
      if (!item) return '';
      if (Array.isArray(item.lines)) {
        return item.lines
          .map((line) => candidateText(recordValue(line)?.content))
          .filter(Boolean)
          .join(' ');
      }
      return textWithoutMarkup(item.content || item.text);
    })
    .filter(Boolean)
    .join(' ');
  return [artifact.title, elementText, textWithoutMarkup(content.html)]
    .filter(Boolean)
    .join(' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function inspectDeckQuality(artifacts: LessonArtifact[]): DeckQuality {
  const layouts = new Set<string>();
  const titles = new Set<string>();
  let substantivePages = 0;
  let speakerNotePages = 0;
  let visibleCharacters = 0;
  let casePages = 0;
  let learnerCheckPages = 0;
  let visualRelationshipPages = 0;
  let hasSummary = false;
  for (const artifact of artifacts) {
    const content = recordValue(artifact.content) || {};
    const elements = Array.isArray(content.elements) ? content.elements : [];
    const layout = candidateText(content.layout).toLowerCase();
    if (layout) layouts.add(layout);
    const title = candidateText(artifact.title).toLocaleLowerCase();
    if (title) titles.add(title);
    const visible = artifactVisibleText(artifact).replace(/\s+/g, '');
    visibleCharacters += visible.length;
    if (elements.length >= 5 && visible.length >= 55) substantivePages += 1;
    const speakerNotes = candidateText(content.speakerNotes || content.remark);
    if (speakerNotes.replace(/\s+/g, '').length >= 60) speakerNotePages += 1;
    if (layout === 'case') casePages += 1;
    if (layout === 'activity' || layout === 'checkpoint') learnerCheckPages += 1;
    if (['comparison', 'process', 'timeline', 'concept'].includes(layout)) {
      visualRelationshipPages += 1;
    }
    if (layout === 'summary') hasSummary = true;
  }
  return {
    pageCount: artifacts.length,
    substantivePages,
    uniqueTitles: titles.size,
    layoutCount: layouts.size,
    speakerNotePages,
    averageVisibleCharacters: artifacts.length
      ? Math.round(visibleCharacters / artifacts.length)
      : 0,
    casePages,
    learnerCheckPages,
    visualRelationshipPages,
    hasSummary,
  };
}

export function deckQualityIssue(
  quality: DeckQuality,
  pageRequirement: SlideDeckPageRequirement,
): string | null {
  const pageCountIssue = slideDeckPageCountIssue(quality.pageCount, pageRequirement);
  if (pageCountIssue) return `deck ${pageCountIssue}`;
  if (quality.substantivePages < Math.ceil(quality.pageCount * 0.9)) {
    return 'too many pages are empty or visually underdeveloped';
  }
  if (quality.uniqueTitles !== quality.pageCount) return 'slide titles are duplicated';
  const requiredLayouts =
    quality.pageCount >= 8 ? 4 : quality.pageCount >= 5 ? 3 : quality.pageCount >= 3 ? 2 : 1;
  if (quality.layoutCount < requiredLayouts) {
    return `deck uses fewer than ${requiredLayouts} page structures`;
  }
  if (quality.speakerNotePages !== quality.pageCount) {
    return 'speaker-note coverage is not complete';
  }
  if (quality.averageVisibleCharacters < 70) return 'deck content is too sparse';
  if (quality.pageCount >= 5 && quality.casePages < 1) {
    return 'deck is missing a worked case or example';
  }
  const requiredLearnerChecks = quality.pageCount >= 8 ? 2 : quality.pageCount >= 5 ? 1 : 0;
  if (quality.learnerCheckPages < requiredLearnerChecks) {
    return `deck needs at least ${requiredLearnerChecks} learner check(s)`;
  }
  if (quality.pageCount >= 3 && quality.visualRelationshipPages < 1) {
    return 'deck is missing a relationship visual';
  }
  if (quality.pageCount >= 2 && !quality.hasSummary) {
    return 'deck is missing a closing summary';
  }
  return null;
}
