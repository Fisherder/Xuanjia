import React, { useEffect, useMemo, useState } from 'react';
import {
  BookOpen,
  Box,
  Check,
  FileCode2,
  FileText,
  Folder,
  LoaderCircle,
  Paperclip,
  Search,
  Star,
  Upload,
  X,
} from 'lucide-react';
import { useFocusTrap } from '../shared/focus-trap';
import {
  api,
  artifactTypeLabel,
  defaultWorkspaceStorage,
  formatRelativeTime,
  key,
  request,
  resolveSeedFavorites,
  useFavorites,
  useNormalizedShellState,
} from '../shared/store-bridge';
import type { AnyRecord, LibraryFilterTab } from '../shared/v4-types';

const FILTER_PILLS: Array<{ id: LibraryFilterTab; label: string }> = [
  { id: 'favorites', label: '精选收藏 ★' },
  { id: 'all', label: '全部' },
  { id: 'courseware', label: '课件' },
  { id: 'demos', label: '演示与3D' },
  { id: 'practice', label: '实训与测验' },
  { id: 'materials', label: '跨课素材' },
];

export function LibraryGalleryModal({ onClose }: { onClose: () => void }) {
  const { rawState, actions, activeProject, artifactsList } = useNormalizedShellState();
  const initialTab: LibraryFilterTab = rawState?.libraryFilter || rawState?.libraryInitialTab || 'all';

  const [activeTab, setActiveTab] = useState<LibraryFilterTab>(initialTab);
  const [query, setQuery] = useState('');
  const [onlyCurrentProject, setOnlyCurrentProject] = useState(Boolean(activeProject));
  const [artifacts, setArtifacts] = useState<AnyRecord[]>(artifactsList);
  const [libraryItems, setLibraryItems] = useState<AnyRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [savedIds, setSavedIds] = useState<Record<string, boolean>>({});

  const trapRef = useFocusTrap(true, onClose);

  const seedFavorites = useMemo(
    () =>
      resolveSeedFavorites(
        artifacts.map((a) => ({
          key: String(a.id),
          title: String(a.title || ''),
          category: ['simulation', 'attack-defense-scene'].includes(String(a.type)) ? 'demos' : 'other',
          status: String(a.status || '').toLowerCase(),
        })),
      ),
    [artifacts],
  );
  const { favoriteSet, toggleFavoriteKey } = useFavorites(defaultWorkspaceStorage, seedFavorites);

  useEffect(() => {
    const ac = new AbortController();
    setLoading(true);
    Promise.all([
      api<AnyRecord>('/artifacts', { signal: ac.signal }).catch(() => ({ artifacts: artifactsList })),
      request<AnyRecord>('/material-library/items?limit=100', { signal: ac.signal }).catch(() => ({ items: [] })),
    ])
      .then(([artRes, libRes]) => {
        if (ac.signal.aborted) return;
        const loadedArts = Array.isArray(artRes?.artifacts) ? artRes.artifacts : artifactsList;
        const loadedLibs = Array.isArray(libRes?.items) ? libRes.items : [];
        setArtifacts(loadedArts);
        setLibraryItems(loadedLibs);
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
  }, [artifactsList]);

  const filteredArtifacts = useMemo(() => {
    const q = query.trim().toLowerCase();
    return artifacts.filter((art) => {
      if (onlyCurrentProject && activeProject && Number(art.dojoId) !== activeProject.dojoId) {
        return false;
      }
      const t = String(art.type || '');
      if (activeTab === 'favorites' && !favoriteSet.has(String(art.id))) return false;
      if (activeTab === 'courseware' && !['slide-deck', 'interactive-lesson', 'lesson-plan', 'learning-flow'].includes(t)) {
        return false;
      }
      if (activeTab === 'demos' && !['simulation', 'attack-defense-scene', 'debate'].includes(t)) {
        return false;
      }
      if (activeTab === 'practice' && !['coding', 'practice', 'question-set', 'ctf-challenge', 'quiz', 'assessment'].includes(t)) {
        return false;
      }
      if (activeTab === 'materials') return false;
      if (q && !`${art.title || ''} ${t} ${artifactTypeLabel(t)}`.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [artifacts, activeTab, query, onlyCurrentProject, activeProject, favoriteSet]);

  const filteredLibraryItems = useMemo(() => {
    if (activeTab !== 'materials' && activeTab !== 'all') return [];
    const q = query.trim().toLowerCase();
    return libraryItems.filter((item) => {
      if (!q) return true;
      return `${item.title || ''} ${item.description || ''} ${item.contentType || ''}`
        .toLowerCase()
        .includes(q);
    });
  }, [libraryItems, activeTab, query]);

  const handleSaveToCrossCourseLibrary = async (art: AnyRecord) => {
    const artId = String(art.id);
    if (savingId) return;
    setSavingId(artId);
    try {
      await request('/material-library/items', {
        method: 'POST',
        key: key(),
        body: {
          sourceType: 'artifact',
          sourceId: artId,
          title: art.title,
          visibility: 'teachers',
        },
      });
      setSavedIds((prev) => ({ ...prev, [artId]: true }));
    } catch {
      setSavingId(null);
    } finally {
      setSavingId(null);
    }
  };

  return (
    <div
      className="v4-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="产物与素材库"
      style={{ paddingTop: '8vh' }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div ref={trapRef} className="v4-modal-card v4-library-card" data-testid="library-gallery-modal">
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '16px 20px',
            borderBottom: '1px solid var(--cgpt-border-subtle)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <BookOpen size={18} style={{ color: 'var(--cgpt-accent-brand)' }} />
            <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>产物与素材库</h2>
          </div>
          <button type="button" className="v4-icon-btn" aria-label="关闭产物库" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 10,
            padding: '12px 20px',
            borderBottom: '1px solid var(--cgpt-border-subtle)',
          }}
        >
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 6 }}>
            {FILTER_PILLS.map((pill) => (
              <button
                key={pill.id}
                type="button"
                data-testid={`library-filter-${pill.id}`}
                className={`v4-pill-btn ${activeTab === pill.id ? 'is-primary' : ''}`}
                style={{ height: 30, fontSize: 12.5 }}
                onClick={() => setActiveTab(pill.id)}
              >
                {pill.label}
              </button>
            ))}

            {activeProject && activeTab !== 'materials' && (
              <button
                type="button"
                className={`v4-pill-btn ${onlyCurrentProject ? 'is-primary' : ''}`}
                style={{ height: 30, fontSize: 12 }}
                onClick={() => setOnlyCurrentProject((v) => !v)}
              >
                <Folder size={12} />
                <span>仅看 {activeProject.name}</span>
              </button>
            )}
          </div>

          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              height: 32,
              padding: '0 10px',
              borderRadius: 9999,
              background: 'var(--cgpt-bg-composer)',
              minWidth: 200,
            }}
          >
            <Search size={14} style={{ color: 'var(--cgpt-text-tertiary)' }} />
            <input
              type="text"
              data-autofocus="true"
              placeholder="搜索课件、3D 演示、实训或素材…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              style={{
                border: 'none',
                background: 'transparent',
                color: 'var(--cgpt-text-primary)',
                fontSize: 13,
                outline: 'none',
                width: '100%',
              }}
            />
          </div>
        </div>

        <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px 24px' }}>
          {loading ? (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8, padding: 48, color: 'var(--cgpt-text-secondary)' }}>
              <LoaderCircle size={18} className="v4-spin" />
              <span>正在加载教学产物与跨课素材…</span>
            </div>
          ) : (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(248px, 1fr))',
                gap: 12,
              }}
            >
              {filteredArtifacts.map((art) => {
                const artId = String(art.id);
                const fav = favoriteSet.has(artId);
                const is3D = ['simulation', 'attack-defense-scene'].includes(String(art.type));

                return (
                  <div
                    key={artId}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'space-between',
                      gap: 10,
                      padding: 14,
                      borderRadius: 14,
                      border: '1px solid var(--cgpt-border-default)',
                      background: 'var(--cgpt-bg-primary)',
                    }}
                  >
                    <div
                      role="button"
                      tabIndex={0}
                      style={{ cursor: 'pointer' }}
                      onClick={() => {
                        onClose();
                        void actions.openCanvas?.({
                          kind: 'artifact',
                          artifactId: artId,
                          revisionNumber: Number(art.currentRevision || 1),
                        });
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onClose();
                          void actions.openCanvas?.({
                            kind: 'artifact',
                            artifactId: artId,
                            revisionNumber: Number(art.currentRevision || 1),
                          });
                        }
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 4,
                            fontSize: 11.5,
                            padding: '2px 8px',
                            borderRadius: 9999,
                            background: 'var(--cgpt-bg-composer)',
                            color: 'var(--cgpt-text-secondary)',
                          }}
                        >
                          {is3D ? <Box size={11} /> : <FileCode2 size={11} />}
                          <span>{artifactTypeLabel(art.type)}</span>
                        </span>
                        <button
                          type="button"
                          className="v4-icon-btn"
                          style={{ minWidth: 26, minHeight: 26, padding: 2 }}
                          aria-label={fav ? '取消精选收藏' : '加入精选收藏'}
                          aria-pressed={fav}
                          onClick={(e) => {
                            e.stopPropagation();
                            toggleFavoriteKey(artId);
                          }}
                        >
                          <Star
                            size={14}
                            fill={fav ? 'currentColor' : 'none'}
                            style={{ color: fav ? '#d97706' : 'var(--cgpt-text-tertiary)' }}
                          />
                        </button>
                      </div>

                      <div
                        style={{
                          marginTop: 8,
                          fontSize: 14.5,
                          fontWeight: 600,
                          color: 'var(--cgpt-text-primary)',
                          display: '-webkit-box',
                          WebkitLineClamp: 2,
                          WebkitBoxOrient: 'vertical',
                          overflow: 'hidden',
                        }}
                      >
                        {art.title || '未命名产物'}
                      </div>
                      <div style={{ marginTop: 4, fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                        v{art.currentRevision || 1} · {formatRelativeTime(art.updated)}
                      </div>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                      <button
                        type="button"
                        className="v4-pill-btn"
                        style={{ height: 26, fontSize: 11.5, padding: '0 9px' }}
                        disabled={savingId === artId || Boolean(savedIds[artId])}
                        onClick={() => void handleSaveToCrossCourseLibrary(art)}
                      >
                        {savedIds[artId] ? <Check size={11} /> : <Upload size={11} />}
                        <span>{savedIds[artId] ? '已存素材库' : '存入素材库'}</span>
                      </button>
                      <button
                        type="button"
                        className="v4-pill-btn is-primary"
                        style={{ height: 26, fontSize: 11.5, padding: '0 10px' }}
                        onClick={() => {
                          onClose();
                          void actions.openCanvas?.({
                            kind: 'artifact',
                            artifactId: artId,
                            revisionNumber: Number(art.currentRevision || 1),
                          });
                        }}
                      >
                        打开画布
                      </button>
                    </div>
                  </div>
                );
              })}

              {filteredLibraryItems.map((item) => {
                const lid = String(item.id);
                return (
                  <div
                    key={`lib-${lid}`}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'space-between',
                      gap: 10,
                      padding: 14,
                      borderRadius: 14,
                      border: '1px solid var(--cgpt-border-default)',
                      background: 'var(--cgpt-bg-primary)',
                    }}
                  >
                    <div>
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                          fontSize: 11.5,
                          padding: '2px 8px',
                          borderRadius: 9999,
                          background: 'var(--cgpt-tool-pill-bg)',
                          color: 'var(--cgpt-tool-pill-fg)',
                        }}
                      >
                        <BookOpen size={11} />
                        <span>跨课素材 · V{item.version || 1}</span>
                      </span>
                      <div style={{ marginTop: 8, fontSize: 14.5, fontWeight: 600 }}>
                        {item.title || lid}
                      </div>
                      {item.description && (
                        <p
                          style={{
                            margin: '4px 0 0',
                            fontSize: 12,
                            color: 'var(--cgpt-text-secondary)',
                            display: '-webkit-box',
                            WebkitLineClamp: 2,
                            WebkitBoxOrient: 'vertical',
                            overflow: 'hidden',
                          }}
                        >
                          {item.description}
                        </p>
                      )}
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                      <button
                        type="button"
                        className="v4-pill-btn"
                        style={{ height: 26, fontSize: 11.5, padding: '0 9px' }}
                        onClick={() => {
                          actions.addContextPill?.({
                            kind: 'library-item',
                            id: lid,
                            label: String(item.title || lid),
                            version: item.version ? Number(item.version) : undefined,
                            raw: item,
                          });
                          onClose();
                        }}
                      >
                        <Paperclip size={11} />
                        <span>引用到对话</span>
                      </button>
                      <button
                        type="button"
                        className="v4-pill-btn is-primary"
                        style={{ height: 26, fontSize: 11.5, padding: '0 10px' }}
                        onClick={() => {
                          onClose();
                          void actions.openCanvas?.({
                            kind: 'material',
                            material: {
                              kind: 'library',
                              id: lid,
                              title: String(item.title || lid),
                              courseName: '跨课程素材库',
                              raw: item,
                            },
                          });
                        }}
                      >
                        预览素材
                      </button>
                    </div>
                  </div>
                );
              })}

              {filteredArtifacts.length === 0 && filteredLibraryItems.length === 0 && (
                <div
                  style={{
                    gridColumn: '1 / -1',
                    padding: '40px 16px',
                    textAlign: 'center',
                    color: 'var(--cgpt-text-tertiary)',
                    fontSize: 13.5,
                  }}
                >
                  <FileText size={26} style={{ marginBottom: 8, opacity: 0.6 }} />
                  <div>当前筛选条件下暂无产物或素材</div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
