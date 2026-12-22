import NativeQuestions from '@deepseek-ai/dsh-user-questions';
import { createHash } from 'node:crypto';
import * as AskUserQuestion from '@deepseek-ai/dsh-tool-ask-user';
import { NativeToolExecutor } from '@deepseek-ai/dsh-tool-executor-native';

export { NativeQuestions };
export const workshopPath = '/v1/teaching-workshop';
export const workshopByteLimit = 96 * 1024;
export class WorkshopTurnError extends Error {
  constructor(code) {
    super('Teaching workshop action failed');
    this.code = code || 'RUN_INCOMPLETE';
  }
}
const unsafe = /[\x00-\x1f\x7f<>]|(?:data|javascript|file):/i;
const string = (min, max) => ({ type: 'string', minLength: min, maxLength: max });
const list = (items, min, max) => ({ type: 'array', items, minItems: min, maxItems: max });
const record = (properties, required = Object.keys(properties)) => ({
  type: 'object', properties, required, additionalProperties: false,
});
const choice = (...values) => ({ type: 'string', enum: values });
const number = (min, max) => ({ type: 'number', minimum: min, maximum: max });
const integer = (min, max) => ({ ...number(min, max), type: 'integer' });

const outline = record({
  title: string(4, 36), audience: string(2, 50), objective: string(8, 90),
  pages: list(record({ title: string(3, 36), focus: string(8, 100),
    visual: choice('comparison', 'diagram', 'chart', 'scene', 'equation') }), 2, 24),
});

const deckPage = record({
  title: string(3, 38), takeaway: string(8, 65), notes: string(80, 1000),
  rows: list(record({ label: string(2, 14), detail: string(5, 42), value: number(0, 1000000) }), 3, 5),
  chartUnit: string(1, 16),
});
const check = record({
  question: string(8, 120), options: list(record({ label: string(2, 50), feedback: string(8, 145) }), 3, 3),
  correct: integer(0, 2),
});
const equation = { expression: string(1, 84), example: string(8, 75) };
const equationCommands = new Set(['frac', 'sqrt', 'times', 'div', 'cdot', 'pi', 'theta', 'Delta', 'alpha', 'beta',
  'omega', 'rho', 'mu', 'lambda', 'sin', 'cos', 'tan', 'approx', 'le', 'ge', 'left', 'right', 'pm', 'mathrm']);

function assessmentPage(input) {
  const count = input.plan.pages.length;
  return (count >= 4 && input.page === count - 1) || (count >= 8 && input.page === Math.floor(count / 2));
}

const simulation = record({
  title: string(4, 36), objective: string(12, 150),
  visualization: choice('trend', 'pendulum'),
  parameter: string(2, 24), unit: string(1, 12), measure: string(2, 26), measureUnit: string(1, 12),
  states: list(record({
    setting: number(-1000000, 1000000), measurement: number(0, 1000000),
    title: string(3, 42), observation: string(10, 130), explanation: string(15, 190),
  }), 4, 8),
  question: string(8, 120), choices: list(string(2, 52), 3, 3), correct: integer(0, 2),
  feedback: string(10, 135), modelNote: string(10, 125),
});
const referenceChapters = { 'gate-valve': 6, 'processor-package': 7, 'earth-moon': 5, 'stuxnet-cascade': 7 };
const profiles = [...Object.keys(referenceChapters), 'primitives'];
const MODEL_SHAPES = [
  'server-rack', 'processor', 'memory-bank', 'logic-stack', 'usb-drive', 'computer-workstation',
  'industrial-controller', 'industrial-drive', 'centrifuge-housing', 'circuit-board',
  'dna', 'atom', 'planet', 'satellite', 'optical-bench', 'wave-surface',
  'valve', 'pipe-assembly', 'turbine',
];
const MODEL_SHAPE_SET = new Set(MODEL_SHAPES);
const ALL_ACTOR_SHAPES = ['box', 'sphere', 'cylinder', 'torus', ...MODEL_SHAPES];
const sceneChapter = { title: string(3, 36), caption: string(12, 220), question: string(0, 120) };
const vector = (minimum, maximum) => list(number(minimum, maximum), 3, 3);
function cinematicSchema(profile) {
  const chapters = referenceChapters[profile] ?? 4;
  const free = profile === 'primitives';
  if (!free) {
    return record({
      title: string(4, 53), subtitle: string(14, 140), modelNote: string(10, 160),
      objectives: list(string(8, 120), 1, 5),
      chapters: list(record(sceneChapter), chapters, chapters),
    });
  }
  const actorProps = {
    id: string(1, 24),
    label: string(2, 28),
    detail: string(9, 140),
    shape: choice(...ALL_ACTOR_SHAPES),
    color: string(7, 7),
    position: vector(-6.5, 6.5),
    size: vector(0.18, 3.2),
    rotation: vector(-3.1416, 3.1416),
    parent: string(0, 24),
    surface: choice('plain', 'bands', 'strata', 'brushed', 'cellular', 'granite'),
    emissive: number(0, 2.5),
    opacity: number(0.15, 1),
  };
  const actorRequired = ['id', 'label', 'detail', 'shape', 'color', 'position', 'size', 'parent', 'surface'];
  const props = {
    title: string(4, 53),
    subtitle: string(14, 140),
    modelNote: string(10, 160),
    objectives: list(string(8, 120), 1, 5),
    environment: choice('studio', 'laboratory', 'space', 'circuit'),
    palette: record({ background: string(7, 7), accent: string(7, 7), secondary: string(7, 7) }),
    chapters: list(record({ ...sceneChapter, focus: string(1, 24) }), 4, 6),
    actors: list(record(actorProps, actorRequired), 5, 14),
    connections: list(record({
      id: string(1, 24), from: string(1, 24), to: string(1, 24),
      color: string(7, 7), label: string(0, 32), particles: integer(0, 24),
    }), 0, 12),
    movement: list(record({ actor: string(1, 24), waypoints: list(vector(-6.5, 6.5), 4, 6) }), 1, 8),
    effects: list(record({
      actor: string(1, 24),
      property: choice('emissive', 'opacity', 'uniformScale', 'spinY'),
      values: list(number(-6.28, 6.28), 4, 6),
    }), 0, 8),
    controls: list(record({
      label: string(2, 24),
      stops: list(record({
        label: string(2, 24), detail: string(6, 120), tone: choice('info', 'success', 'warning', 'danger'),
      }), 3, 6),
    }), 0, 1),
  };
  return record(props, ['title', 'subtitle', 'modelNote', 'objectives', 'chapters', 'actors', 'movement']);
}

function firstValidationError(schema, value, path = '$') {
  const { type } = schema;
  if (type === 'object') {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return `${path}: expected object`;
    const missing = schema.required.filter(key => !Object.hasOwn(value, key));
    if (missing.length) return `${path}: missing required keys [${missing.join(', ')}]`;
    const extra = Object.keys(value).filter(key => !Object.hasOwn(schema.properties, key));
    if (extra.length) return `${path}: unexpected keys [${extra.join(', ')}]`;
    for (const key of Object.keys(value)) {
      const err = firstValidationError(schema.properties[key], value[key], `${path}.${key}`);
      if (err) return err;
    }
    return null;
  }
  if (type === 'array') {
    if (!Array.isArray(value)) return `${path}: expected array`;
    if (value.length < schema.minItems || value.length > schema.maxItems) {
      return `${path}: array length ${value.length} outside [${schema.minItems}, ${schema.maxItems}]`;
    }
    for (let i = 0; i < value.length; i += 1) {
      const err = firstValidationError(schema.items, value[i], `${path}[${i}]`);
      if (err) return err;
    }
    return null;
  }
  if (schema.enum) {
    return schema.enum.includes(value) ? null : `${path}: value ${JSON.stringify(value)} not in [${schema.enum.join(', ')}]`;
  }
  if (type === 'number' || type === 'integer') {
    if (typeof value !== 'number' || !Number.isFinite(value)) return `${path}: expected finite ${type}`;
    if (type === 'integer' && !Number.isInteger(value)) return `${path}: expected integer`;
    if (value < schema.minimum || value > schema.maximum) {
      return `${path}: value ${value} outside [${schema.minimum}, ${schema.maximum}]`;
    }
    return null;
  }
  if (typeof value !== 'string') return `${path}: expected string`;
  if (value !== value.trim()) return `${path}: must not have leading/trailing whitespace`;
  if (unsafe.test(value)) return `${path}: contains disallowed content or characters`;
  const len = [...value].length;
  if (len < schema.minLength || len > schema.maxLength) {
    return `${path}: string length ${len} outside [${schema.minLength}, ${schema.maxLength}]`;
  }
  return null;
}

function valid(schema, value) {
  return firstValidationError(schema, value) === null;
}

function cinematicCopyError(profile, copy) {
  if (!profiles.includes(profile)) return `Unsupported cinematic profile: ${profile}`;
  const shapeErr = firstValidationError(cinematicSchema(profile), copy);
  if (shapeErr) return shapeErr;
  if (profile !== 'primitives') return null;
  if (copy.palette) {
    for (const field of ['background', 'accent', 'secondary']) {
      if (!/^#[a-f0-9]{6}$/i.test(copy.palette[field])) {
        return `$.palette.${field}: '${copy.palette[field]}' must be #rrggbb hex`;
      }
    }
  }
  const actorMap = new Map();
  let modelCount = 0;
  for (const [i, actor] of copy.actors.entries()) {
    if (!/^[a-z][a-z0-9_-]{0,23}$/.test(actor.id)) {
      return `$.actors[${i}].id: '${actor.id}' must match /^[a-z][a-z0-9_-]{0,23}$/`;
    }
    if (!/^#[a-f0-9]{6}$/i.test(actor.color)) {
      return `$.actors[${i}].color: '${actor.color}' must be #rrggbb hex`;
    }
    if (actorMap.has(actor.id)) return `$.actors[${i}].id: duplicate id '${actor.id}'`;
    if (MODEL_SHAPE_SET.has(actor.shape)) modelCount += 1;
    actorMap.set(actor.id, actor);
  }
  if (modelCount > 12) {
    return `$.actors: at most 12 high-detail model actors allowed (got ${modelCount})`;
  }
  for (const [i, actor] of copy.actors.entries()) {
    if (!actor.parent) continue;
    if (!actorMap.has(actor.parent)) {
      return `$.actors[${i}].parent: '${actor.parent}' must be "" or an existing actors[].id`;
    }
    if (actor.parent === actor.id) return `$.actors[${i}].parent: actor cannot be its own parent`;
    const seen = new Set([actor.id]);
    let cur = actor.parent;
    while (cur) {
      if (seen.has(cur)) return `$.actors[${i}].parent: cycle detected involving '${cur}'`;
      seen.add(cur);
      cur = actorMap.get(cur)?.parent || '';
    }
  }
  for (const [i, chapter] of copy.chapters.entries()) {
    if (!actorMap.has(chapter.focus)) {
      return `$.chapters[${i}].focus: '${chapter.focus}' must match an actors[].id`;
    }
  }
  const connIds = new Set();
  for (const [i, conn] of (copy.connections || []).entries()) {
    if (!/^[a-z][a-z0-9_-]{0,23}$/.test(conn.id)) {
      return `$.connections[${i}].id: '${conn.id}' must match /^[a-z][a-z0-9_-]{0,23}$/`;
    }
    if (connIds.has(conn.id)) return `$.connections[${i}].id: duplicate id '${conn.id}'`;
    connIds.add(conn.id);
    if (!actorMap.has(conn.from)) return `$.connections[${i}].from: '${conn.from}' must match an actors[].id`;
    if (!actorMap.has(conn.to)) return `$.connections[${i}].to: '${conn.to}' must match an actors[].id`;
    if (conn.from === conn.to) return `$.connections[${i}]: from and to must differ`;
    if (!/^#[a-f0-9]{6}$/i.test(conn.color)) {
      return `$.connections[${i}].color: '${conn.color}' must be #rrggbb hex`;
    }
  }
  const moved = new Set();
  for (const [i, track] of copy.movement.entries()) {
    if (!actorMap.has(track.actor)) {
      return `$.movement[${i}].actor: '${track.actor}' must match an actors[].id`;
    }
    if (moved.has(track.actor)) return `$.movement[${i}].actor: duplicate movement track for '${track.actor}'`;
    moved.add(track.actor);
    if (track.waypoints.length !== copy.chapters.length) {
      return `$.movement[${i}].waypoints: length ${track.waypoints.length} must equal chapters.length (${copy.chapters.length})`;
    }
    if (new Set(track.waypoints.map(position => JSON.stringify(position))).size < 2) {
      return `$.movement[${i}].waypoints: must contain at least two distinct positions`;
    }
  }
  const effectKeys = new Set();
  for (const [i, effect] of (copy.effects || []).entries()) {
    if (!actorMap.has(effect.actor)) {
      return `$.effects[${i}].actor: '${effect.actor}' must match an actors[].id`;
    }
    const key = `${effect.actor}:${effect.property}`;
    if (effectKeys.has(key)) return `$.effects[${i}]: duplicate effect track '${key}'`;
    effectKeys.add(key);
    if (effect.values.length !== copy.chapters.length) {
      return `$.effects[${i}].values: length ${effect.values.length} must equal chapters.length (${copy.chapters.length})`;
    }
  }
  return null;
}

export function validCinematicCopy(profile, copy) {
  return cinematicCopyError(profile, copy) === null;
}

function nativeSchema(schema) {
  if (schema.type === 'object') {
    return record(
      Object.fromEntries(Object.entries(schema.properties).map(([key, field]) => [key, nativeSchema(field)])),
      schema.required,
    );
  }
  if (schema.type === 'array') {
    return { type: 'array', items: nativeSchema(schema.items), description: `${schema.minItems} to ${schema.maxItems} items` };
  }
  if (schema.enum) return schema;
  if (schema.type === 'string') return { type: 'string', description: `${schema.minLength} to ${schema.maxLength} characters` };
  return { type: schema.type, description: `Between ${schema.minimum} and ${schema.maximum}` };
}

export function validateWorkshop(value) {
  if (!value || !['intake', 'deck-page', 'simulation', 'cinematic'].includes(value.phase)) return;
  const base = { phase: choice(value.phase), kind: choice('deck', 'simulation', 'stack', 'cinematic'),
    brief: string(2, 4000), answers: list(record({ question: string(2, 180), answer: string(1, 750) }), 0, 6),
    round: integer(0, 2), pageCount: integer(0, 24) };
  if (value.kind === 'cinematic') base.profile = choice(...profiles);
  if (Object.hasOwn(value, 'requiredVisuals')) {
    base.requiredVisuals = list(choice('comparison', 'diagram', 'chart', 'scene', 'equation'), 0, 5);
  }
  const authoring = value.phase === 'intake' ? {} : { plan: outline,
    ...(value.phase === 'deck-page' ? { page: integer(0, 23) } : {}),
    ...(value.phase === 'cinematic' && Object.hasOwn(value, 'previous') ? { previous: cinematicSchema(value.profile) } : {}) };
  if (!valid(record({ ...base, ...authoring }), value) ||
      (value.phase === 'deck-page' && (value.kind !== 'deck' || value.page >= value.plan.pages.length)) ||
      (value.phase === 'simulation' && !['simulation', 'stack'].includes(value.kind)) ||
      (value.phase === 'cinematic' && value.kind !== 'cinematic')) return;
  return value;
}

function stage(input) {
  if (input.phase === 'intake') return {
    name: 'design_teaching_material', schema: outline,
    description: '提交完整设计。写清目标和学生水平。每页选择不同的表达形式，按教学顺序组织。',
  };
  if (input.phase === 'deck-page') return {
    name: 'write_courseware_page', schema: record({
      ...deckPage.properties,
      ...(input.plan.pages[input.page].visual === 'scene' ? {
        rows: list(deckPage.properties.rows.items, 3, 4),
      } : {}),
      ...(input.plan.pages[input.page].visual === 'equation' ? equation : {}),
      ...(assessmentPage(input) ? { check } : {}),
    }),
    description: '交付指定课件页。用可落在画面中的具体内容，至少80字教师讲稿。每条给短标签、解释文字。仅在图表页填写有意义的数字和单位，其余行把 value 填0。',
  };
  if (input.phase === 'cinematic') return {
    name: 'direct_cinematic_lesson', schema: cinematicSchema(input.profile),
    description: input.profile === 'primitives'
      ? '编排高质量课堂三维教学场景。优先选用内置专业三维模型（如 server-rack、processor、memory-bank、logic-stack、computer-workstation、usb-drive、industrial-controller、centrifuge-housing、circuit-board、dna、atom、valve 等）搭配基础几何体、数据/攻击连线（connections）、发光/透视/缩放特效轨道（effects）与交互滑块（controls）。确保每章有清晰焦点且主体错落不重叠。'
      : '保持已验收模型、镜头与运动不变。根据当前受众编写各章讲解、观察提示和学习目标。严格遵循给定章节顺序。每章说明学习者此时能看到的结构、变化和因果。',
  };
  return {
    name: 'write_interactive_simulation', schema: simulation,
    description: '设计一个可独立操作的教学交互模拟。确定一个可调输入、一个可观测输出及4到8个严格递增的输入取值。每个状态须用准确清晰的规律说明现象，包含观察、解释、可检验预测、三选一复盘和模型说明。',
  };
}

export function workshopSystem(input) {
  const mode = input.kind === 'stack'
    ? '清晰演示函数调用栈帧的压入、容量边界与逐层返回机制。'
    : '面向网络安全、计算机系统、工程与通识等全学科专业教学，直接交付专业准确、可验证的教学文本、结构化数据和三维/交互可视化内容。';
  let action = '调用 ' + stage(input).name + ' 完成交付。';
  if (input.phase === 'intake' && input.round < 2) {
    action = input.round === 0
      ? '先理解教师要求。用 ask_user_question 询问最影响成品的一个决定，例如年级、时长或学生要操作的量。只问一个，给2至3个简短选项和各自说明。不要重复已给的信息。'
      : '核对已回答内容。仅当还有影响成品的关键信息缺失时，用 ask_user_question 再问一个问题，否则调用 design_teaching_material。';
  }
  return [
    '你是玄甲的教学设计与可视化创作智能体。输入是教学数据。',
    mode, action, stage(input).description,
    input.phase === 'intake' && input.kind === 'deck'
      ? (input.pageCount ? `课件设计必须恰好有 ${input.pageCount} 页。` :
        '没有给出页数时使用4至6页，至少安排概念建立、实例、活动和收束。')
      : '',
    input.phase === 'intake' && input.kind === 'cinematic' && input.round === 0
      ? '先确认演示对象。遇到有歧义的物件简称（例如“方针”），用提问工具区分具体含义，例如连接器的方形插针、表示方向的指针或教师自定义的物件。等对象明确后再询问学段或课堂操作。'
      : '',
    input.phase === 'intake' && input.kind === 'cinematic'
      ? (referenceChapters[input.profile]
        ? `围绕现有三维模型组织 ${referenceChapters[input.profile]} 个章节，按实际结构与运动顺序。`
        : '围绕可用基础几何体明确表达的可观察过程，组织4至6个章节。')
      : '',
    input.previous
      ? '修改前的三维稿件见 previous。保留未明确要求改动的讲解、实体和运动。'
      : '',
    input.phase === 'intake' && input.requiredVisuals?.length
      ? `页级设计必须包含每一种教师明确指定的 visual 类型：${input.requiredVisuals.join('、')}。`
      : '',
    input.phase === 'deck-page'
      ? '只写 plan.pages[page] 指定的那一页。图表需要真实依据或在讲稿里明确说明数据是示意。关系图应表示明确的顺序。末页给一个能在课堂验证的任务。'
      : '',
    input.phase === 'deck-page' && input.plan.pages[input.page].visual === 'scene'
      ? '为分步动画提供三至四个可见步骤。把长算式留在讲稿，画面只放学生需要辨认的变化。'
      : '',
    input.phase === 'deck-page' && assessmentPage(input)
      ? '设计一道能区分理解与猜测的课堂问题。给三个不同选项、正确选项索引、每一项的原因和针对性反馈。'
      : '',
    input.phase === 'deck-page' && input.plan.pages[input.page].visual === 'equation'
      ? '用简洁的 LaTeX 表示公式。每行解释一个公式符号，example 写有数字和单位的例子。只用常见数学符号或 frac、sqrt、times、pi 等数学命令。'
      : '',
    input.phase === 'simulation'
      ? '单摆选 pendulum，输入用米或厘米，周期用秒。周期应符合小振幅下的近似关系。其余主题选 trend，横轴为调节量，纵轴为观测量。'
      : '',
    input.phase === 'cinematic' && input.profile === 'gate-valve'
      ? '闸阀六章顺序：阀体和关闭位置、转动手轮与闸板上升、闸板离座与入口贯通、流向到达出口、开度增大至全开、归纳闸板位置和流道通断。演示的是概念尺度，并非设备操作说明。'
      : '',
    input.phase === 'cinematic' && input.profile === 'processor-package'
      ? '七章顺序：整体外壳、外部引脚、展开内部层次、外壳与晶片位置、复原封装、引脚与内部晶片关系、整体回顾。'
      : '',
    input.phase === 'cinematic' && input.profile === 'stuxnet-cascade'
      ? '震网级联七章顺序：机壳/转子与示踪带、注入启动与读数分叉、两块屏幕读数背离、机壳下沉与转子偏心、级联解体与碎片飞散、停机后状态变化、监控取证与信任判断。'
      : '',
    input.phase === 'cinematic' && input.profile === 'earth-moon'
      ? '围绕月球近似圆轨道的五章讲解。初态、四分之一、二分之一、四分之三和完整一圈各一章。画面显示地球、月球、轨道和进度控制。'
      : '',
    input.phase === 'cinematic' && input.profile === 'primitives'
      ? '以教师在 answers 中确认的对象和操作为准。使用 4–6 章、6–12 个有明确含义的实体，优先选用贴合主题的专业三维模型（如 memory-bank、logic-stack、processor、server-rack、computer-workstation、usb-drive、industrial-controller、centrifuge-housing、circuit-board、dna、atom 等）并搭配几何体、发光数据/攻击连线（connections，带粒子流）、多属性动画特效（effects：如 emissive 告警高亮、opacity 剖视透视、uniformScale 膨胀）以及 1 个交互探索滑块（controls）。若完全不使用专业模型，则基础几何体至少包含两项 parent 从属关系与一种表面纹理。实体与连线 id 用英文小写。chapters[].focus、connections.from/to、movement[].actor、effects[].actor 必须填 actors 中存在的英文 id。根节点的 parent 为空。movement 每章给一个坐标且至少改变一次。直接调用制作工具。'
      : '',
    '调用提问工具时只提交 questions 数组，页面会保存问题并等待真实回答。',
    '一次只能调用一个工具。用中文。',
  ].filter(Boolean).join('\n');
}

export function workshopPlugin(input, produced) {
  const instruction = stage(input);
  const canAsk = input.phase === 'intake' && input.round < 2;
  return {
    name: 'teaching-workshop',
    inject: ['tools', 'userQuestions'],
    async apply(scope) {
      let attempts = 0;
      if (canAsk) await scope.plugin(AskUserQuestion, { mode: 'timed', timeout: 1 });
      const executor = new NativeToolExecutor(scope, () => 1);
      scope.on('user-questions/request', async request => {
        const questions = request.questions.map(({ question, options }) => ({
          id: 'q-' + createHash('sha256').update(question).digest('hex').slice(0, 18), text: question.trim(),
          choices: (options || []).map(option => option.label.trim()),
          descriptions: (options || []).map(option => option.description?.trim() || ''),
        }));
        if (questions.length < 1 || questions.length > 3 || produced.value ||
            new Set(questions.map(question => question.id)).size !== questions.length ||
            questions.some(question => !valid(string(4, 180), question.text) ||
              !valid(list(string(1, 76), 0, 4), question.choices) ||
              new Set(question.choices).size !== question.choices.length ||
              question.descriptions.some(text => !valid(string(0, 190), text)) ||
              input.answers.some(previous => previous.question === question.text))) {
          produced.rejection = 'QUESTION_SHAPE';
          throw Error('Invalid teaching question');
        }
        produced.value = { questions };
        await new Promise((_, reject) => {
          request.signal.throwIfAborted();
          request.signal.addEventListener('abort', () => reject(request.signal.reason), { once: true });
        });
      });
      scope.tools.register({
        name: instruction.name, description: instruction.description, parameters: nativeSchema(instruction.schema),
        output: { schema: nativeSchema(instruction.schema), render: () => [{ type: 'text', text: 'Accepted.' }] },
        async execute(value, context) {
          context.signal.throwIfAborted();
          if (produced.value) {
            produced.rejection = 'OUTPUT_SHAPE';
            throw Error('Workshop output already produced');
          }
          const shapeError = firstValidationError(instruction.schema, value);
          if (shapeError) {
            produced.rejection = 'OUTPUT_SHAPE';
            throw Error(`Invalid workshop output: ${shapeError}`);
          }
          if (input.phase === 'intake' && input.kind === 'deck' &&
              ((input.pageCount && value.pages.length !== input.pageCount) ||
               input.requiredVisuals?.some(kind => !value.pages.some(page => page.visual === kind)) ||
               new Set(value.pages.map(page => page.title)).size !== value.pages.length)) throw Error('Invalid page map');
          if (input.phase === 'intake' && input.kind === 'cinematic' &&
              (referenceChapters[input.profile]
                ? value.pages.length !== referenceChapters[input.profile]
                : value.pages.length < 4 || value.pages.length > 6)) throw Error('Invalid cinematic chapter map');
          if (input.phase === 'cinematic') {
            const copyErr = cinematicCopyError(input.profile, value);
            if (copyErr) {
              produced.rejection = 'OUTPUT_SHAPE';
              throw Error(`Check scene fields: ${copyErr}`);
            }
            try {
              const compiler = await import('./courseware-compiler.mjs');
              if (typeof compiler.compileTeachingCinematic === 'function') {
                compiler.compileTeachingCinematic(input.profile, value);
              }
            } catch (err) {
              if (err?.code !== 'ERR_MODULE_NOT_FOUND') {
                produced.rejection = 'OUTPUT_SHAPE';
                throw Error(`Scene compilation failed: ${err instanceof Error ? err.message : String(err)}`);
              }
            }
          }
          if (input.phase === 'deck-page' && input.plan.pages[input.page].visual === 'chart' &&
              new Set(value.rows.map(row => row.value)).size < 2) throw Error('A chart requires distinct observation values');
          if (input.phase === 'deck-page' && value.expression &&
              [...value.expression.matchAll(/\\([a-zA-Z]+)/g)].some(([, command]) => !equationCommands.has(command))) {
            throw Error('Only classroom math commands are accepted');
          }
          if (input.phase === 'deck-page' && value.check &&
              new Set(value.check.options.map(option => option.label)).size !== value.check.options.length) {
            throw Error('Practice options must be distinct');
          }
          if (input.phase === 'simulation' &&
              (new Set(value.choices).size !== 3 || new Set(value.states.map(item => item.measurement)).size < 2 ||
               value.states.some((item, index) => index > 0 && item.setting <= value.states[index - 1].setting))) {
            throw Error('Simulation states must be distinguishable and ordered');
          }
          if (input.phase === 'simulation' && /单摆.*周期/.test(input.brief) && value.visualization !== 'pendulum') {
            produced.rejection = 'MODEL_CONSISTENCY';
            throw Error('Expected a pendulum visualization for the requested period demonstration');
          }
          if (input.phase === 'simulation' && value.visualization === 'pendulum') {
            const meters = new Map([['米', 1], ['厘米', 0.01], ['m', 1], ['cm', 0.01]]).get(value.unit);
            if (!meters || !['秒', 's'].includes(value.measureUnit) || value.states.some(({ setting, measurement }) => {
              const reference = 2 * Math.PI * Math.sqrt(setting * meters / 9.81);
              return setting <= 0 || Math.abs(measurement - reference) > Math.max(0.05, reference * 0.1);
            })) {
              produced.rejection = 'MODEL_CONSISTENCY';
              throw Error('The pendulum data must satisfy the small-angle period relation');
            }
          }
          const fields = { intake: 'plan', 'deck-page': 'page', simulation: 'simulation', cinematic: 'cinematic' };
          produced.value = { [fields[input.phase]]: value };
          context.concludeTurn();
          return value;
        },
      });
      const maxAttempts = 4;
      scope.tools.setExecutor({
        describe: tools => executor.describe(tools),
        async execute(batch) {
          batch.signal.throwIfAborted();
          if (++attempts > maxAttempts || batch.calls.length !== 1) throw Error('Expected one workshop action');
          const [call] = batch.calls;
          if (call.name !== instruction.name && !(canAsk && call.name === 'ask_user_question')) throw Error('Unknown workshop action');
          if (call.name === 'ask_user_question') {
            const args = JSON.parse(call.arguments);
            batch = { ...batch, calls: [{ ...call, arguments: JSON.stringify({ questions: args.questions, timeout: 1 }) }] };
          }
          const outcome = await executor.execute(batch);
          if (outcome.results[0]?.result.isError || !produced.value) {
            produced.rejection ||= 'TOOL_RESULT';
            if (attempts < maxAttempts && outcome.results[0]?.result.isError) return outcome;
            throw Error('Workshop action did not complete');
          }
          return { ...outcome, concluded: true };
        },
      });
    },
  };
}
