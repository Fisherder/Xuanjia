import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  BookOpen,
  Folder,
  LayoutGrid,
  LoaderCircle,
  MessageSquare,
  Search,
  Settings,
  SquarePen,
  X,
} from 'lucide-react';
import { useFocusTrap } from '../shared/focus-trap';
import {
  api,
  formatRelativeTime,
  useNormalizedShellState,
} from '../shared/store-bridge';
import type { AnyRecord, SearchThreadHit } from '../shared/v4-types';

function renderHighlightedSnippet(raw: string): React.ReactNode {
  if (!raw) return null;
  const parts = raw.split(/(<mark>[\s\S]*?<\/mark>)/gi);
  return parts.map((part, idx) => {
    const match = /^<mark>([\s\S]*?)<\/mark>$/i.exec(part);
    if (match) {
      return (
        <mark
          key={idx}
          style={{
            background: 'rgba(16, 163, 127, 0.22)',
            color: 'var(--cgpt-text-primary)',
            borderRadius: 3,
            padding: '0 2px',
            fontWeight: 600,
          }}
        >
          {match[1]}
        </mark>
      );
    }
    return <React.Fragment key={idx}>{part.replace(/<\/?[^>]+>/g, '')}</React.Fragment>;
  });
}

interface SearchActionEntry {
  key: string;
  section: string;
  kind: 'command' | 'thread';
  title: string;
  projectName?: string;
  relativeTime?: string;
  snippetHtml?: string;
  isLive?: boolean;
  threadId?: string;
  messageId?: number | null;
  onExecute: () => void;
}

export function CommandKSearchModal({ onClose }: { onClose: () => void }) {
  const { rawState, actions, threads, projects } = useNormalizedShellState();
  const [query, setQuery] = useState('');
  const [remoteHits, setRemoteHits] = useState<SearchThreadHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);

  const trapRef = useFocusTrap(true, onClose);
  const listRef = useRef<HTMLDivElement | null>(null);

  const projectNameByDojoId = useMemo(() => {
    const map = new Map<number, string>();
    for (const p of projects) map.set(p.dojoId, p.name);
    return map;
  }, [projects]);

  const liveThreadIds = useMemo(() => {
    const set = new Set<string>();
    const jobs: AnyRecord[] = Array.isArray(rawState?.jobs) ? rawState.jobs : [];
    for (const j of jobs) {
      if (j?.threadId && ['QUEUED', 'RUNNING', 'STREAMING'].includes(String(j.status).toUpperCase())) {
        set.add(String(j.threadId));
      }
    }
    for (const t of threads) {
      if (t?.isStreaming || t?.hasActiveRun || t?.activeRun) set.add(String(t.id));
    }
    return set;
  }, [rawState?.jobs, threads]);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setRemoteHits([]);
      setSearching(false);
      return;
    }

    const ac = new AbortController();
    setSearching(true);
    const timer = setTimeout(() => {
      const qs = new URLSearchParams({ q: trimmed });
      api<AnyRecord>(`/threads/search?${qs.toString()}`, { signal: ac.signal })
        .then((res) => {
          if (ac.signal.aborted) return;
          const rows: AnyRecord[] = Array.isArray(res?.hits)
            ? res.hits
            : Array.isArray(res?.results)
              ? res.results
              : Array.isArray(res?.threads)
                ? res.threads
                : [];
          setRemoteHits(
            rows.map((r) => ({
              threadId: String(r.threadId || r.id),
              title: String(r.title || '新对话'),
              projectId: r.projectId ?? null,
              dojoId: r.dojoId != null ? Number(r.dojoId) : null,
              projectName:
                r.projectName ||
                (r.dojoId != null ? projectNameByDojoId.get(Number(r.dojoId)) : undefined),
              updated: r.updated || r.created,
              isLive: liveThreadIds.has(String(r.threadId || r.id)),
              messageId: r.messageId != null ? Number(r.messageId) : null,
              headlineHtml: r.headlineHtml || r.headline || r.snippet || '',
              snippet: r.snippet || r.latestMessage || '',
            })),
          );
        })
        .catch(() => {
          if (!ac.signal.aborted) setRemoteHits([]);
        })
        .finally(() => {
          if (!ac.signal.aborted) setSearching(false);
        });
    }, 150);

    return () => {
      clearTimeout(timer);
      ac.abort();
    };
  }, [query, projectNameByDojoId, liveThreadIds]);

  const entries = useMemo<SearchActionEntry[]>(() => {
    const trimmed = query.trim();
    const list: SearchActionEntry[] = [];

    if (!trimmed) {
      list.push({
        key: 'cmd-new',
        section: '快捷操作',
        kind: 'command',
        title: '新建对话',
        onExecute: () => {
          onClose();
          actions.startNewChat?.();
        },
      });
      list.push({
        key: 'cmd-library',
        section: '快捷操作',
        kind: 'command',
        title: '打开产物与素材库 (Library)',
        onExecute: () => {
          actions.openModal?.('library');
        },
      });
      list.push({
        key: 'cmd-settings',
        section: '快捷操作',
        kind: 'command',
        title: '设置、快捷键与个人教学技能',
        onExecute: () => {
          actions.openModal?.('settings');
        },
      });
      list.push({
        key: 'cmd-courses',
        section: '快捷操作',
        kind: 'command',
        title: '切换到「教学共创」课程中心 (/teacher/courses)',
        onExecute: () => {
          window.location.href = '/teacher/courses';
        },
      });
      list.push({
        key: 'cmd-space-learn',
        section: '空间切换',
        kind: 'command',
        title: '切换到「学习」空间 (/student)',
        onExecute: () => {
          window.location.href = '/student';
        },
      });
      if (rawState?.userProfile?.spaces?.some((s: any) => s.id === 'govern' || s.id === 'admin')) {
        list.push({
          key: 'cmd-space-govern',
          section: '空间切换',
          kind: 'command',
          title: '切换到「治理」空间 (/admin)',
          onExecute: () => {
            window.location.href = '/admin';
          },
        });
      }

      const activeThreads = threads.filter((t) => !t.archivedAt && t.status !== 'ARCHIVED' && t.status !== 'SUPERSEDED');
      const liveRows = activeThreads.filter((t) => liveThreadIds.has(String(t.id)));
      for (const t of liveRows) {
        list.push({
          key: `live-${t.id}`,
          section: '进行中的对话',
          kind: 'thread',
          title: t.title || '新对话',
          projectName: t.dojoId != null ? projectNameByDojoId.get(Number(t.dojoId)) : undefined,
          relativeTime: formatRelativeTime(t.updated || t.created),
          isLive: true,
          threadId: String(t.id),
          onExecute: () => {
            onClose();
            void actions.selectThread?.(String(t.id));
          },
        });
      }

      const now = new Date();
      const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
      const sevenDaysAgo = startToday - 7 * 86_400_000;

      for (const t of activeThreads.slice(0, 24)) {
        if (liveThreadIds.has(String(t.id))) continue;
        const ts = Date.parse(String(t.updated || t.created || '')) || 0;
        const section = ts >= startToday ? '今天' : ts >= sevenDaysAgo ? '过去 7 天' : '近期对话';
        list.push({
          key: `recent-${t.id}`,
          section,
          kind: 'thread',
          title: t.title || '新对话',
          projectName: t.dojoId != null ? projectNameByDojoId.get(Number(t.dojoId)) : undefined,
          relativeTime: formatRelativeTime(t.updated || t.created),
          threadId: String(t.id),
          onExecute: () => {
            onClose();
            void actions.selectThread?.(String(t.id));
          },
        });
      }
      return list;
    }

    const seen = new Set<string>();
    for (const hit of remoteHits) {
      const k = `${hit.threadId}:${hit.messageId ?? ''}`;
      if (seen.has(k)) continue;
      seen.add(k);
      list.push({
        key: `hit-${k}`,
        section: '全文检索结果',
        kind: 'thread',
        title: hit.title,
        projectName: hit.projectName,
        relativeTime: formatRelativeTime(hit.updated),
        snippetHtml: hit.headlineHtml || hit.snippet,
        isLive: hit.isLive,
        threadId: hit.threadId,
        messageId: hit.messageId,
        onExecute: () => {
          onClose();
          void actions.selectThread?.(hit.threadId, hit.messageId ?? undefined);
        },
      });
    }

    const lower = trimmed.toLowerCase();
    for (const t of threads) {
      if (t.archivedAt || t.status === 'ARCHIVED' || t.status === 'SUPERSEDED') continue;
      const tid = String(t.id);
      if (seen.has(`${tid}:`)) continue;
      const hay = `${t.title || ''} ${t.latestMessage || ''}`.toLowerCase();
      if (!hay.includes(lower)) continue;
      seen.add(`${tid}:`);
      list.push({
        key: `local-${tid}`,
        section: '标题与本地匹配',
        kind: 'thread',
        title: t.title || '新对话',
        projectName: t.dojoId != null ? projectNameByDojoId.get(Number(t.dojoId)) : undefined,
        relativeTime: formatRelativeTime(t.updated || t.created),
        snippetHtml: t.latestMessage || '',
        isLive: liveThreadIds.has(tid),
        threadId: tid,
        onExecute: () => {
          onClose();
          void actions.selectThread?.(tid);
        },
      });
    }
    return list;
  }, [query, threads, remoteHits, liveThreadIds, projectNameByDojoId, actions, onClose]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query, entries.length]);

  useEffect(() => {
    const el = listRef.current?.querySelector<HTMLElement>(`[data-cmdk-idx="${activeIndex}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex]);

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (entries.length > 0) setActiveIndex((i) => (i + 1) % entries.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (entries.length > 0) setActiveIndex((i) => (i - 1 + entries.length) % entries.length);
    } else if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
      event.preventDefault();
      entries[activeIndex]?.onExecute();
    }
  };

  let lastSection = '';

  return (
    <div
      className="v4-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="全局全文搜索对话"
      style={{ paddingTop: '14vh' }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={trapRef}
        className="v4-modal-card v4-cmdk-card"
        data-testid="cmdk-search-modal"
        onKeyDown={handleKeyDown}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            height: 52,
            padding: '0 16px',
            borderBottom: '1px solid var(--cgpt-border-subtle)',
            flexShrink: 0,
          }}
        >
          <Search size={18} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
          <input
            type="text"
            data-autofocus="true"
            data-testid="cmdk-search-input"
            placeholder="搜索历史对话标题、消息全文或快捷命令…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{
              flex: 1,
              border: 'none',
              background: 'transparent',
              color: 'var(--cgpt-text-primary)',
              fontSize: 15.5,
              outline: 'none',
            }}
          />
          {searching && <LoaderCircle size={15} className="v4-spin" style={{ color: 'var(--cgpt-text-tertiary)' }} />}
          {query && (
            <button
              type="button"
              className="v4-icon-btn"
              style={{ minWidth: 26, minHeight: 26 }}
              aria-label="清空搜索"
              onClick={() => setQuery('')}
            >
              <X size={14} />
            </button>
          )}
          <kbd
            style={{
              padding: '2px 6px',
              borderRadius: 5,
              border: '1px solid var(--cgpt-border-default)',
              fontSize: 11,
              color: 'var(--cgpt-text-tertiary)',
            }}
          >
            ESC
          </kbd>
        </div>

        <div ref={listRef} style={{ flex: 1, overflowY: 'auto', padding: '6px 8px 10px' }}>
          {entries.map((entry, idx) => {
            const showHeader = entry.section !== lastSection;
            lastSection = entry.section;

            return (
              <React.Fragment key={entry.key}>
                {showHeader && (
                  <div
                    style={{
                      padding: '8px 10px 4px',
                      fontSize: 11.5,
                      fontWeight: 500,
                      color: 'var(--cgpt-text-tertiary)',
                    }}
                  >
                    {entry.section}
                  </div>
                )}
                <button
                  type="button"
                  data-cmdk-idx={idx}
                  className="v4-menu-item"
                  style={{
                    flexDirection: 'column',
                    alignItems: 'stretch',
                    gap: 3,
                    padding: '8px 10px',
                    background: idx === activeIndex ? 'var(--cgpt-bg-hover)' : undefined,
                  }}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={entry.onExecute}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    {entry.key === 'cmd-new' ? (
                      <SquarePen size={15} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                    ) : entry.key === 'cmd-library' ? (
                      <BookOpen size={15} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                    ) : entry.key === 'cmd-settings' ? (
                      <Settings size={15} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                    ) : entry.key === 'cmd-courses' ? (
                      <LayoutGrid size={15} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                    ) : (
                      <MessageSquare size={15} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                    )}
                    <span
                      style={{
                        flex: 1,
                        fontWeight: 500,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {entry.title}
                    </span>
                    {entry.isLive && <span className="v4-live-dot" title="后台进行中" />}
                    {entry.projectName && (
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 3,
                          padding: '1px 7px',
                          borderRadius: 9999,
                          background: 'var(--cgpt-bg-composer)',
                          fontSize: 11,
                          color: 'var(--cgpt-text-secondary)',
                          flexShrink: 0,
                        }}
                      >
                        <Folder size={10} />
                        {entry.projectName}
                      </span>
                    )}
                    {entry.relativeTime && (
                      <span style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }}>
                        {entry.relativeTime}
                      </span>
                    )}
                  </div>

                  {entry.snippetHtml && (
                    <div
                      style={{
                        paddingLeft: 23,
                        fontSize: 12.5,
                        color: 'var(--cgpt-text-secondary)',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {renderHighlightedSnippet(entry.snippetHtml)}
                    </div>
                  )}
                </button>
              </React.Fragment>
            );
          })}

          {entries.length === 0 && !searching && (
            <div style={{ padding: '32px 16px', textAlign: 'center', fontSize: 13.5, color: 'var(--cgpt-text-tertiary)' }}>
              未找到与「{query}」匹配的对话或消息
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
