import type { Data, Thread } from './types';

function parseTimestamp(value?: string): number | null {
  if (!value) return null;
  const normalized = value.endsWith('Z') || /[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z';
  const time = Date.parse(normalized);
  return Number.isNaN(time) ? null : time;
}

function dateBucketLabel(value?: string, now = new Date()): string {
  const time = parseTimestamp(value);
  if (time === null) return '更早';
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dayMs = 86_400_000;
  if (time >= startOfToday) return '今天';
  if (time >= startOfToday - dayMs) return '昨天';
  if (time >= startOfToday - 7 * dayMs) return '过去 7 天';
  if (time >= startOfToday - 30 * dayMs) return '过去 30 天';
  return '更早';
}

export function groupSidebarThreads(
  threads: Thread[],
  options: { groupByCourse: boolean; courses: Data[] },
): [string, Thread[]][] {
  const { groupByCourse, courses } = options;
  const courseMap = new Map<number, string>();
  for (const course of courses) {
    if (course?.id !== undefined && course?.name) courseMap.set(Number(course.id), String(course.name));
  }

  const groups = new Map<string, Thread[]>();
  const now = new Date();
  for (const thread of threads) {
    const label = thread.pinned
      ? '置顶'
      : groupByCourse
        ? (thread.dojoId !== null && thread.dojoId !== undefined
            ? courseMap.get(Number(thread.dojoId))
            : undefined) || '独立创作'
        : dateBucketLabel(thread.updated, now);
    groups.set(label, [...(groups.get(label) || []), thread]);
  }

  if (groupByCourse) {
    const entries = [...groups.entries()];
    entries.sort(([a], [b]) => {
      if (a === '置顶') return -1;
      if (b === '置顶') return 1;
      if (a === '独立创作') return 1;
      if (b === '独立创作') return -1;
      return 0;
    });
    return entries;
  }

  const order = ['置顶', '今天', '昨天', '过去 7 天', '过去 30 天', '更早'];
  return order
    .filter((key) => groups.has(key))
    .map((key) => [key, groups.get(key)!]);
}
