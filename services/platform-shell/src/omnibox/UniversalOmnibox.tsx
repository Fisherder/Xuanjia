import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  Command,
  Compass,
  FileText,
  Moon,
  Search,
  Sparkles,
  Sun,
  Terminal,
} from 'lucide-react';
import {
  buildTeacherDeepLink,
  ESCAPE_LEVEL,
  readRecentEntities,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import {
  apiJson,
  applyThemeToDocument,
  escStack,
  navigateWithTransition,
  shellBus,
  type ShellBootstrap,
} from '../shared/runtime.ts';

interface OmniboxItem {
  id: string;
  group: string;
  title: string;
  subtitle?: string;
  badge?: string;
  href?: string;
  action?: () => void;
}

export interface UniversalOmniboxProps {
  open: boolean;
  initialPrefix?: string;
  bootstrap: ShellBootstrap;
  onClose: () => void;
  onToggleSidebar: () => void;
  onTogglePreview?: () => void;
}

function resolvePrefixScope(raw: string): { prefix: '' | '>' | '@' | '#' | '/'; term: string; scope: string } {
  const trimmed = raw.trimStart();
  if (trimmed.startsWith('>')) return { prefix: '>', term: trimmed.slice(1).trim(), scope: 'commands' };
  if (trimmed.startsWith('@')) return { prefix: '@', term: trimmed.slice(1).trim(), scope: 'courses' };
  if (trimmed.startsWith('#')) return { prefix: '#', term: trimmed.slice(1).trim(), scope: 'items' };
  if (trimmed.startsWith('/')) return { prefix: '/', term: trimmed.slice(1).trim(), scope: 'threads' };
  return { prefix: '', term: trimmed.trim(), scope: 'all' };
}

export function UniversalOmnibox({
  open,
  initialPrefix = '',
  bootstrap,
  onClose,
  onToggleSidebar,
  onTogglePreview,
}: UniversalOmniboxProps) {
  const [query, setQuery] = useState(initialPrefix);
  const [remoteItems, setRemoteItems] = useState<OmniboxItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    prevFocusRef.current = document.activeElement as HTMLElement | null;
    setQuery(initialPrefix);
    setActiveIndex(0);
    const raf = requestAnimationFrame(() => inputRef.current?.focus());
    const unsubEsc = escStack.push('universal-omnibox', ESCAPE_LEVEL.MODAL_OR_DRAWER, () => {
      onClose();
      return true;
    });
    return () => {
      cancelAnimationFrame(raf);
      unsubEsc();
      prevFocusRef.current?.focus?.();
    };
  }, [open, initialPrefix, onClose]);

  const parsed = useMemo(() => resolvePrefixScope(query), [query]);

  const localCommands = useMemo<OmniboxItem[]>(() => {
    const list: OmniboxItem[] = [
      {
        id: 'cmd-theme',
        group: '快捷指令',
        title: '切换浅色 / 深色外观',
        subtitle: '全站实时同步至所有打开的标签页',
        badge: '外观',
        action: () => {
          const isDark = document.documentElement.dataset.aiseceduTheme === 'dark';
          const next = isDark ? 'light' : 'dark';
          const palette = next === 'dark' ? 'midnight' : 'academy';
          applyThemeToDocument(next, palette);
          try {
            localStorage.setItem('aisecedu-appearance', next);
            localStorage.setItem('aisecedu-palette', palette);
          } catch {
            void 0;
          }
          shellBus.publish({ type: 'theme', appearance: next, palette });
          onClose();
        },
      },
      {
        id: 'cmd-sidebar',
        group: '快捷指令',
        title: '折叠 / 展开左侧导航脊柱',
        badge: '⌘⇧S',
        action: () => {
          onToggleSidebar();
          onClose();
        },
      },
    ];

    for (const sp of bootstrap.availableSpaces) {
      const idx = sp.id === 'learn' ? '1' : sp.id === 'teach' ? '2' : sp.id === 'govern' ? '3' : '';
      list.push({
        id: `cmd-space-${sp.id}`,
        group: '空间切换',
        title: `切换到「${sp.label}」空间`,
        href: sp.href,
        badge: sp.shortcut || (idx ? `⌘⇧${idx}` : undefined),
      });
    }

    if (bootstrap.isTeacher || bootstrap.isAdmin) {
      list.push({
        id: 'cmd-new-chat',
        group: '教学与共创',
        title: '新建 AI 共创对话',
        href: buildTeacherDeepLink({ intent: 'general' }),
        badge: '⌘⇧O',
      });
      if (onTogglePreview) {
        list.push({
          id: 'cmd-mirror-preview',
          group: '教学与共创',
          title: bootstrap.isPreviewStudent ? '退出预览' : '切换为学生视角无状态预览',
          badge: '⌘⇧P',
          action: () => {
            onTogglePreview();
            onClose();
          },
        });
      }
    }

    return list;
  }, [bootstrap, onClose, onTogglePreview, onToggleSidebar]);

  useEffect(() => {
    if (!open || parsed.prefix === '>' || parsed.term.length < 1) {
      setRemoteItems([]);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      setLoading(true);
      try {
        const endpoint = bootstrap.authed
          ? `/pwncollege_api/v1/omnibox/search?q=${encodeURIComponent(parsed.term)}&scope=${encodeURIComponent(parsed.scope)}`
          : `/pwncollege_api/v1/search?q=${encodeURIComponent(parsed.term)}`;
        const res = await apiJson<any>(endpoint, { signal: controller.signal });
        const flattened: OmniboxItem[] = [];
        if (res.ok && res.data) {
          const payload = res.data.data || res.data;
          if (Array.isArray(payload.groups)) {
            for (const g of payload.groups) {
              for (const item of g.items || []) {
                flattened.push({
                  id: `${g.kind}-${item.id}`,
                  group: g.label || g.kind || '搜索结果',
                  title: item.title || item.name || String(item.id),
                  subtitle: item.subtitle || item.description,
                  badge: item.badge || g.kind,
                  href: item.href || item.url,
                });
              }
            }
          } else if (Array.isArray(payload.results)) {
            for (const item of payload.results) {
              flattened.push({
                id: String(item.id || item.href),
                group: item.type || '课程与题目',
                title: item.name || item.title || '',
                subtitle: item.dojo_name || item.module_name || item.description,
                badge: item.type,
                href: item.href || item.link,
              });
            }
          }
        }
        if (!controller.signal.aborted) {
          setRemoteItems(flattened);
          setActiveIndex(0);
        }
      } catch {
        if (!controller.signal.aborted) setRemoteItems([]);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 150);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [open, parsed.prefix, parsed.term, parsed.scope, bootstrap.authed]);

  const items = useMemo<OmniboxItem[]>(() => {
    if (parsed.prefix === '>') {
      const needle = parsed.term.toLowerCase();
      return localCommands.filter(
        (cmd) =>
          !needle ||
          cmd.title.toLowerCase().includes(needle) ||
          (cmd.subtitle || '').toLowerCase().includes(needle),
      );
    }

    if (!parsed.term) {
      const initial: OmniboxItem[] = [];
      if (bootstrap.liveSummary?.runtime?.running) {
        initial.push({
          id: 'live-runtime',
          group: '运行中现场',
          title: `回到实训靶机 · ${bootstrap.liveSummary.runtime.challengeName || '进行中'}`,
          href: bootstrap.liveSummary.runtime.href || '/workspace',
          badge: 'LIVE',
        });
      }
      if (bootstrap.dojoRef && (bootstrap.isTeacher || bootstrap.isAdmin)) {
        initial.push({
          id: 'ctx-cocreate',
          group: '当前上下文',
          title: `在 AI 共创中编辑〈${bootstrap.dojoName || bootstrap.dojoRef}〉`,
          href: buildTeacherDeepLink({ dojoRef: bootstrap.dojoRef, intent: 'refine_course' }),
          badge: '共创',
        });
      }
      const recents = readRecentEntities().slice(0, 6);
      for (const rec of recents) {
        initial.push({
          id: `recent-${rec.id}`,
          group: '最近访问',
          title: rec.title,
          subtitle: rec.subtitle,
          href: rec.href,
          badge: rec.kind,
        });
      }
      return [...initial, ...localCommands.slice(0, 5)];
    }

    return remoteItems;
  }, [parsed, localCommands, remoteItems, bootstrap]);

  if (!open) return null;

  const grouped: Array<{ name: string; rows: Array<{ item: OmniboxItem; flatIndex: number }> }> = [];
  items.forEach((item, flatIndex) => {
    let bucket = grouped.find((g) => g.name === item.group);
    if (!bucket) {
      bucket = { name: item.group, rows: [] };
      grouped.push(bucket);
    }
    bucket.rows.push({ item, flatIndex });
  });

  const executeItem = (item: OmniboxItem, openInNewTab = false) => {
    if (item.action) {
      item.action();
      return;
    }
    if (item.href) {
      onClose();
      if (openInNewTab) {
        window.open(item.href, '_blank', 'noopener');
      } else {
        navigateWithTransition(item.href, item.id.startsWith('cmd-space-') ? 'space' : 'forward');
      }
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((i) => (items.length ? (i + 1) % items.length : 0));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((i) => (items.length ? (i - 1 + items.length) % items.length : 0));
    } else if (e.key === 'Enter' && items[activeIndex]) {
      e.preventDefault();
      executeItem(items[activeIndex], Boolean(e.metaKey || e.ctrlKey));
    }
  };

  const prefixes: Array<{ sym: '' | '>' | '@' | '#' | '/'; label: string }> = [
    { sym: '', label: '全部' },
    { sym: '>', label: '> 指令' },
    { sym: '@', label: '@ 课程' },
    { sym: '#', label: '# 实训/笔记' },
    ...(bootstrap.isTeacher || bootstrap.isAdmin ? [{ sym: '/' as const, label: '/ 共创' }] : []),
  ];

  return (
    <div
      className="xj-modal-backdrop"
      data-testid="universal-omnibox-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="xj-omnibox"
        role="dialog"
        aria-modal="true"
        aria-label="全站命令与检索中枢"
        data-testid="universal-omnibox"
        data-xj-omnibox="true"
      >
        <div className="xj-omnibox-header">
          <Search size={17} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
          <input
            ref={inputRef}
            type="search"
            className="xj-omnibox-input"
            data-testid="omnibox-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="搜索课程、实训、笔记，或输入 > 指令 / @ 课程 / # 题目…"
            aria-label="全站命令与检索输入"
          />
          <span className="xj-kbd">Esc</span>
        </div>

        <div style={{ display: 'flex', gap: 6, padding: '8px 12px', borderBottom: '1px solid var(--cgpt-border-subtle)' }}>
          {prefixes.map((p) => (
            <button
              key={p.label}
              type="button"
              className="xj-pill"
              data-active={parsed.prefix === p.sym ? 'true' : 'false'}
              onClick={() => {
                setQuery(p.sym + parsed.term);
                inputRef.current?.focus();
              }}
            >
              {p.label}
            </button>
          ))}
        </div>

        <div className="xj-omnibox-results" role="listbox">
          {loading && (
            <div style={{ padding: '18px 12px', fontSize: 13.5, color: 'var(--cgpt-text-tertiary)' }}>
              正在检索…
            </div>
          )}
          {!loading && items.length === 0 && (
            <div style={{ padding: '24px 12px', textAlign: 'center', fontSize: 14, color: 'var(--cgpt-text-tertiary)' }}>
              未找到匹配结果，可尝试切换前缀过滤
            </div>
          )}
          {grouped.map((group) => (
            <div key={group.name}>
              <div className="xj-omnibox-group-title">{group.name}</div>
              {group.rows.map(({ item, flatIndex }) => (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={flatIndex === activeIndex}
                  className="xj-menu-item"
                  onMouseEnter={() => setActiveIndex(flatIndex)}
                  onClick={() => executeItem(item)}
                >
                  {item.id.startsWith('cmd-theme') ? (
                    document.documentElement.dataset.aiseceduTheme === 'dark' ? <Sun size={15} /> : <Moon size={15} />
                  ) : item.id.startsWith('cmd-') ? (
                    <Command size={15} />
                  ) : item.badge === 'LIVE' ? (
                    <Terminal size={15} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  ) : item.badge === '共创' ? (
                    <Sparkles size={15} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  ) : item.group === '最近访问' ? (
                    <Compass size={15} />
                  ) : item.badge === 'note' ? (
                    <FileText size={15} />
                  ) : (
                    <BookOpen size={15} />
                  )}
                  <span style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {item.title}
                    </span>
                    {item.subtitle && (
                      <span
                        style={{
                          fontSize: 12,
                          color: 'var(--cgpt-text-tertiary)',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {item.subtitle}
                      </span>
                    )}
                  </span>
                  {item.badge && <span className="xj-kbd">{item.badge}</span>}
                  {item.href && <ArrowRight size={13} style={{ color: 'var(--cgpt-text-tertiary)' }} />}
                </button>
              ))}
            </div>
          ))}
        </div>

        <div className="xj-omnibox-footer">
          <span>↑↓ 选择 · Enter 打开 · ⌘Enter 新标签打开</span>
          <span>⌘K 关闭</span>
        </div>
      </div>
    </div>
  );
}
