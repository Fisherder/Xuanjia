export type Sm2Quality = 1 | 3 | 4 | 5;

export interface Sm2CardState {
  intervalDays: number;
  repetitions: number;
  easeFactor: number;
}

export interface Sm2ReviewResult extends Sm2CardState {
  nextReviewAt: string;
}

export function computeSm2NextReview(
  state: Sm2CardState,
  quality: Sm2Quality,
  now: Date = new Date(),
): Sm2ReviewResult {
  const clampedEase = Math.max(1.3, Number(state.easeFactor) || 2.5);
  let repetitions = Math.max(0, Math.floor(Number(state.repetitions) || 0));
  let intervalDays = Math.max(0, Number(state.intervalDays) || 0);

  if (quality < 3) {
    repetitions = 0;
    intervalDays = 1;
  } else {
    if (repetitions === 0) {
      intervalDays = 1;
    } else if (repetitions === 1) {
      intervalDays = 6;
    } else {
      intervalDays = Math.max(1, Math.round(intervalDays * clampedEase));
    }
    repetitions += 1;
  }

  const nextEase = Math.max(
    1.3,
    Number((clampedEase + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))).toFixed(2)),
  );
  const nextDate = new Date(now.getTime() + intervalDays * 86_400_000);

  return {
    intervalDays,
    repetitions,
    easeFactor: nextEase,
    nextReviewAt: nextDate.toISOString(),
  };
}

export type HintLevelId = 'H0' | 'H1' | 'H2' | 'H3' | 'H4';

export interface HintLevelSpec {
  id: HintLevelId;
  numeric: number;
  label: string;
  description: string;
  examAllowed: boolean;
}

export const HINT_LADDER: readonly HintLevelSpec[] = [
  { id: 'H0', numeric: 0, label: 'H0 概念反问', description: '只提苏格拉底引导问题，引导独立分析', examAllowed: true },
  { id: 'H1', numeric: 1, label: 'H1 方向定位', description: '指出观察目标、日志或关键概念范围', examAllowed: true },
  { id: 'H2', numeric: 2, label: 'H2 思路拆解', description: '给出分步排错与验证假设路径', examAllowed: false },
  { id: 'H3', numeric: 3, label: 'H3 局部示例', description: '提供类比代码片段或脱敏命令结构', examAllowed: false },
  { id: 'H4', numeric: 4, label: 'H4 根因诊断', description: '结合报错定位具体逻辑缺陷，绝不泄露 Flag', examAllowed: false },
] as const;

export function resolveAllowedHintLevels(isHighStakesExam: boolean): HintLevelSpec[] {
  return HINT_LADDER.filter((spec) => (!isHighStakesExam ? true : spec.examAllowed));
}

export function clampHintLevel(requested: HintLevelId, isHighStakesExam: boolean): HintLevelId {
  const allowed = resolveAllowedHintLevels(isHighStakesExam);
  if (allowed.some((s) => s.id === requested)) return requested;
  return allowed[allowed.length - 1]?.id ?? 'H0';
}
