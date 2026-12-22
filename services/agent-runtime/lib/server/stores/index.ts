/** Storage factory — integrated mode uses 玄甲 API; local fallback uses FileLessonStore. */
import type { LessonStore } from './types';
import { FileLessonStore } from './file-lesson-store';

let lessonStoreInstance: LessonStore | undefined;

/** Get the active lesson store (singleton). */
export function getLessonStore(): LessonStore {
  if (!lessonStoreInstance) {
    lessonStoreInstance = new FileLessonStore();
  }
  return lessonStoreInstance;
}

/** Resolve principal from a request. */
export { resolvePrincipal } from '@/lib/server/auth/session';
export type { Principal, LessonStore } from './types';
