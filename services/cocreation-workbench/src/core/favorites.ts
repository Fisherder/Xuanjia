import { useCallback, useEffect, useMemo, useState } from 'react';
import type { WorkspaceStorage } from './storage';
import type { Data } from './types';

export const DEFAULT_FAVORITE_IDS: string[] = [
  'artifact_38b9f1f1448045fba5209435fc6d126b',
  'artifact_f1b4b880fda04c90851bdb121e59c053',
  'artifact_01b5f2260cce45e497e96a1131bdccd7',
  'artifact_c475994935344d518ce2c7776016ecb8',
  'artifact_20cac9ac9f8c45e6a41555d84d0e3bf6',
  'artifact_eb35f90c9e364de89efdafc374725ac5',
  'artifact_4cd97b77f0504821b3b3b57d44b99d3b',
  'artifact_5fc5d304db804196b86d3a9d207694eb',
  'artifact_e9637bc6fb83439f843add058caf9c34',
  'artifact_e54106fe31cf48f9b9b146622d480bc9',
  'artifact_81404940f95948dfbaf539ee93ca1de9',
  'artifact_1c2f5ba3326d402f9d0fe735c8062515',
  'artifact_6b99774b017c4d9d8907d1e8047c5869',
];

export const DEFAULT_FAVORITE_SET = new Set(DEFAULT_FAVORITE_IDS);
export const FAVORITES_STORAGE_KEY = 'resourceOverviewFavorites';

const CURATED_TITLE_PATTERNS: RegExp[] = [
  /旗舰\s*3D|旗舰.*交互/i,
  /震网.*历史机制链|Stuxnet.*三维/i,
  /安全字符串复制.*三维/i,
  /银行大厅里的虚拟内存/i,
  /CPU\s*与内存怎样配合/i,
  /一句话的多层封装.*3D/i,
  /防火墙规则匹配/i,
  /攻击链推演互动/i,
  /TCP\s*滑动窗口/i,
  /快速排序划分与递归/i,
  /三维|3D\s*演示|3D\s*教学|三维实景/i,
];

export interface MaterialPreviewTarget {
  kind: 'material' | 'library';
  id: string;
  title: string;
  filename?: string;
  mimeType?: string;
  size?: number;
  dojoId?: number | null;
  courseName?: string;
  raw?: Data;
}

const listeners = new Set<() => void>();

function emitFavoritesChange() {
  listeners.forEach((fn) => fn());
}

export function resolveSeedFavorites(
  items: { key: string; title: string; category: string; is3D?: boolean; status?: string }[],
): string[] {
  const existingKeys = new Set(items.map((item) => item.key));
  const matchedDefaults = DEFAULT_FAVORITE_IDS.filter((id) => existingKeys.has(id));
  if (matchedDefaults.length > 0) return matchedDefaults;

  const picked: string[] = [];
  const seen = new Set<string>();
  for (const pattern of CURATED_TITLE_PATTERNS) {
    for (const item of items) {
      if (seen.has(item.key) || item.category !== 'demos') continue;
      if (pattern.test(item.title)) {
        seen.add(item.key);
        picked.push(item.key);
        if (picked.length >= 10) return picked;
      }
    }
  }
  for (const item of items) {
    if (seen.has(item.key)) continue;
    if (item.category === 'demos' && item.status === 'published') {
      seen.add(item.key);
      picked.push(item.key);
      if (picked.length >= 8) return picked;
    }
  }
  return picked;
}

export function useFavorites(storage: WorkspaceStorage, fallbackIds: string[] = DEFAULT_FAVORITE_IDS) {
  const [stored, setStored] = useState<string[] | null>(() => {
    const value = storage.value<string[] | null>(FAVORITES_STORAGE_KEY, null);
    return Array.isArray(value) ? value : null;
  });

  useEffect(() => {
    const sync = () => {
      const value = storage.value<string[] | null>(FAVORITES_STORAGE_KEY, null);
      setStored(Array.isArray(value) ? value : null);
    };
    listeners.add(sync);
    return () => {
      listeners.delete(sync);
    };
  }, [storage]);

  const favoriteIds = useMemo(() => (stored !== null ? stored : fallbackIds), [stored, fallbackIds]);
  const favoriteSet = useMemo(() => new Set(favoriteIds), [favoriteIds]);

  const toggleFavoriteKey = useCallback(
    (favKey: string) => {
      const current = storage.value<string[] | null>(FAVORITES_STORAGE_KEY, null);
      const base = Array.isArray(current) ? current : fallbackIds;
      const next = base.includes(favKey) ? base.filter((item) => item !== favKey) : [favKey, ...base];
      storage.set(FAVORITES_STORAGE_KEY, next);
      setStored(next);
      emitFavoritesChange();
    },
    [storage, fallbackIds],
  );

  const resetFavorites = useCallback(
    (seedIds: string[] = fallbackIds) => {
      const next = [...seedIds];
      storage.set(FAVORITES_STORAGE_KEY, next);
      setStored(next);
      emitFavoritesChange();
    },
    [storage, fallbackIds],
  );

  return {
    favoriteIds,
    favoriteSet,
    hasCustomFavorites: stored !== null,
    toggleFavoriteKey,
    resetFavorites,
  };
}
