import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  LayoutGrid,
  List,
  Search,
  RefreshCw,
  Box,
  Presentation,
  Terminal,
  ShieldAlert,
  ClipboardCheck,
  Sparkles,
  ExternalLink,
  Eye,
  Layers,
  Filter,
  ChevronDown,
  ChevronRight,
  FolderOpen,
  Star,
  RotateCcw,
} from 'lucide-react';
import { useWorkbench } from '../core/context';
import { api, request, safeLink } from '../core/api';
import {
  resolveSeedFavorites,
  useFavorites,
} from '../core/favorites';
import { dateLabel, typeLabels } from '../core/types';
import { Button, Empty } from './ui';

type CategoryKey = 'favorites' | 'all' | 'demos' | 'courseware' | 'questions';
type GroupMode = 'course' | 'type' | 'flat';

export interface OverviewItem {
  uid: string;
  id: string;
  category: 'demos' | 'courseware' | 'questions';
  subType: string;
  typeLabel: string;
  is3D: boolean;
  title: string;
  courseId: number | null;
  courseRef: string;
  courseName: string;
  moduleIndex: number | null;
  moduleName: string;
  status: 'published' | 'draft' | 'other';
  statusLabel: string;
  updated?: string;
  href?: string;
  canPreviewInPanel: boolean;
}

interface OverviewCache {
  items: OverviewItem[];
  courses: { id: number; referenceId: string; name: string }[];
  loadedAt: number;
}

const DEMO_TYPES = new Set([
  'simulation',
  'attack-defense-scene',
  'debate',
  'learning-flow',
  'classroom-scenario',
]);

let cachedOverview: OverviewCache | null = null;

function itemFavKey(item: Pick<OverviewItem, 'category' | 'id' | 'uid'>): string {
  return item.category === 'questions' ? item.uid : item.id;
}

function detect3D(title: string, subType: string): boolean {
  if (/3D|三维|立体/i.test(title)) return true;
  if (subType === 'attack-defense-scene' && /震网|仿真|沙盘|攻防/i.test(title)) return true;
  return false;
}

function classifyStatus(raw?: string): { status: 'published' | 'draft' | 'other'; label: string } {
  const s = String(raw || '').toLowerCase();
  if (s === 'published') return { status: 'published', label: '已发布' };
  if (s === 'draft' || s === 'ready' || s === 'needs_review' || s === 'personal_draft') {
    return { status: 'draft', label: s === 'ready' ? '待发布' : '草稿' };
  }
  return { status: 'other', label: raw || '草稿' };
}

function subTypeDisplay(category: OverviewItem['category'], subType: string, is3D: boolean): string {
  if (category === 'demos') {
    if (subType === 'attack-defense-scene') return is3D ? '3D 攻防演示' : '攻防演示';
    if (subType === 'simulation') return is3D ? '3D 交互演示' : '交互演示';
    return typeLabels[subType] || '教学演示';
  }
  if (category === 'courseware') {
    if (subType === 'interactive-lesson') return '互动课件';
    if (subType === 'slide-deck') return '讲授课件';
    return typeLabels[subType] || '课件';
  }
  if (subType === 'quiz' || subType === 'assignment') return '测验作业';
  return '实践题目';
}

async function fetchAllCoursePages(
  courseId: number,
  kind: 'artifacts' | 'questions',
): Promise<any[]> {
  const first = await api<any>(`/courses/${courseId}/content?kind=${kind}&page=1&pageSize=100`);
  const items = [...(first?.items || [])];
  const totalPages = Number(first?.pagination?.totalPages || 1);
  if (totalPages > 1) {
    const rest = await Promise.all(
      Array.from({ length: Math.min(totalPages - 1, 5) }, (_, idx) =>
        api<any>(`/courses/${courseId}/content?kind=${kind}&page=${idx + 2}&pageSize=100`).catch(
          () => ({ items: [] }),
        ),
      ),
    );
    for (const page of rest) items.push(...(page?.items || []));
  }
  return items;
}

async function loadAllOverviewData(teacherDojos: any[]): Promise<OverviewCache> {
  const courseListRes = await api<any>('/courses?page=1&pageSize=100');
  const rawCourses: any[] = courseListRes?.items || [];
  const moduleNameMap = new Map<string, string>();
  for (const d of teacherDojos || []) {
    for (const m of d.modules || []) {
      moduleNameMap.set(`${d.id}:${m.index}`, m.name || m.id || `第 ${m.index + 1} 章`);
    }
  }

  const courses = rawCourses.map((course) => ({
    id: Number(course.id),
    referenceId: String(course.referenceId || course.id),
    name: String(course.name || course.id),
  }));

  const collected: OverviewItem[] = [];
  const seenArtifactIds = new Set<string>();

  for (let i = 0; i < courses.length; i += 4) {
    const slice = courses.slice(i, i + 4);
    await Promise.all(
      slice.map(async (course) => {
        const [arts, qs, asgs] = await Promise.all([
          fetchAllCoursePages(course.id, 'artifacts').catch(() => []),
          fetchAllCoursePages(course.id, 'questions').catch(() => []),
          request<any>(`/coursework/dojos/${course.id}/assignments`)
            .then((d) => d?.assignments || d?.items || [])
            .catch(() => []),
        ]);

        for (const a of arts) {
          if (!a?.id) continue;
          seenArtifactIds.add(String(a.id));
          const subType = String(a.type || 'simulation').toLowerCase();
          const category: OverviewItem['category'] = DEMO_TYPES.has(subType)
            ? 'demos'
            : 'courseware';
          const title = String(a.title || '未命名内容');
          const is3D = detect3D(title, subType);
          const st = classifyStatus(a.status);
          const modIdx = a.moduleIndex ?? null;
          const modName =
            modIdx !== null
              ? moduleNameMap.get(`${course.id}:${modIdx}`) || `第 ${Number(modIdx) + 1} 章`
              : '未分章节';
          collected.push({
            uid: `art:${a.id}`,
            id: String(a.id),
            category,
            subType,
            typeLabel: subTypeDisplay(category, subType, is3D),
            is3D,
            title,
            courseId: course.id,
            courseRef: course.referenceId,
            courseName: course.name,
            moduleIndex: modIdx,
            moduleName: modName,
            status: st.status,
            statusLabel: st.label,
            updated: a.updated || a.created,
            href: `/teacher/artifacts/${encodeURIComponent(a.id)}`,
            canPreviewInPanel: true,
          });
        }

        for (const q of qs) {
          if (!q?.id) continue;
          const st = classifyStatus(q.state || q.status);
          const modIdx = q.moduleIndex ?? null;
          const modName =
            q.moduleName ||
            (modIdx !== null
              ? moduleNameMap.get(`${course.id}:${modIdx}`) || `第 ${Number(modIdx) + 1} 章`
              : '未分章节');
          const subType = q.kind === 'quiz' ? 'quiz' : 'practice';
          collected.push({
            uid: `q:${course.id}:${q.id}`,
            id: String(q.id),
            category: 'questions',
            subType,
            typeLabel: q.exerciseMode ? `实践题目 · ${q.exerciseMode}` : '实践题目',
            is3D: false,
            title: String(q.title || '未命名题目'),
            courseId: course.id,
            courseRef: course.referenceId,
            courseName: course.name,
            moduleIndex: modIdx,
            moduleName: modName,
            status: st.status,
            statusLabel: st.label,
            updated: q.updated,
            href:
              q.href ||
              `/teacher/courses?dojo=${encodeURIComponent(course.referenceId)}&tab=questions`,
            canPreviewInPanel: false,
          });
        }

        for (const asg of asgs) {
          if (!asg?.id) continue;
          const st = classifyStatus(asg.status);
          const modIdx = asg.moduleIndex ?? null;
          const modName =
            modIdx !== null
              ? moduleNameMap.get(`${course.id}:${modIdx}`) || `第 ${Number(modIdx) + 1} 章`
              : '课程测验';
          collected.push({
            uid: `asg:${asg.id}`,
            id: String(asg.id),
            category: 'questions',
            subType: 'quiz',
            typeLabel: '测验作业',
            is3D: false,
            title: String(asg.title || '课程测验'),
            courseId: course.id,
            courseRef: course.referenceId,
            courseName: course.name,
            moduleIndex: modIdx,
            moduleName: modName,
            status: st.status,
            statusLabel: st.label,
            updated: asg.updated || asg.created,
            href: `/teacher/assignments/${encodeURIComponent(asg.id)}`,
            canPreviewInPanel: false,
          });
        }
      }),
    );
  }

  try {
    const proj = await api<any>('/artifacts?scope=projects&limit=100');
    const list: any[] = proj?.items || proj?.artifacts || [];
    for (const a of list) {
      if (!a?.id || seenArtifactIds.has(String(a.id))) continue;
      if (['ARCHIVED', 'FAILED', 'CANCELED'].includes(String(a.status || '').toUpperCase())) {
        continue;
      }
      const subType = String(a.type || 'simulation').toLowerCase();
      const category: OverviewItem['category'] = DEMO_TYPES.has(subType) ? 'demos' : 'courseware';
      const title = String(a.title || '未命名独立作品');
      const is3D = detect3D(title, subType);
      const st = classifyStatus(a.status);
      collected.push({
        uid: `proj:${a.id}`,
        id: String(a.id),
        category,
        subType,
        typeLabel: subTypeDisplay(category, subType, is3D),
        is3D,
        title,
        courseId: null,
        courseRef: '',
        courseName: '独立未归属成品',
        moduleIndex: null,
        moduleName: '生成项目合集',
        status: st.status,
        statusLabel: st.label,
        updated: a.updated || a.created,
        href: `/teacher/artifacts/${encodeURIComponent(a.id)}`,
        canPreviewInPanel: true,
      });
    }
  } catch {
  }

  return { items: collected, courses, loadedAt: Date.now() };
}

export function ResourceOverview({ initialCategory }: { initialCategory?: CategoryKey }) {
  const { state, controller: c } = useWorkbench();
  const [data, setData] = useState<OverviewCache | null>(cachedOverview);
  const [loading, setLoading] = useState(!cachedOverview);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [category, setCategory] = useState<CategoryKey>(initialCategory || 'all');
  const [courseFilter, setCourseFilter] = useState<string>('all');
  const [subTypeFilter, setSubTypeFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [only3D, setOnly3D] = useState(false);
  const [groupMode, setGroupMode] = useState<GroupMode>('course');
  const [viewMode, setViewMode] = useState<'grid' | 'list'>('grid');
  const [query, setQuery] = useState('');
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (initialCategory) setCategory(initialCategory);
  }, [initialCategory]);

  const refresh = useCallback(
    async (force = false) => {
      if (!force && cachedOverview && Date.now() - cachedOverview.loadedAt < 60_000) {
        setData(cachedOverview);
        setLoading(false);
        return;
      }
      setLoading(true);
      setLoadError(null);
      try {
        const fresh = await loadAllOverviewData(state.context.teacherDojos || []);
        cachedOverview = fresh;
        setData(fresh);
      } catch (err) {
        setLoadError(err instanceof Error ? err.message : '加载资源总览失败');
      } finally {
        setLoading(false);
      }
    },
    [state.context.teacherDojos],
  );

  useEffect(() => {
    void refresh(false);
  }, [refresh]);

  const items = data?.items || [];

  const seedFavorites = useMemo(
    () =>
      resolveSeedFavorites(
        items.map((it) => ({
          key: itemFavKey(it),
          title: it.title,
          category: it.category,
          is3D: it.is3D,
          status: it.status,
        })),
      ),
    [items],
  );

  const { favoriteIds, favoriteSet, toggleFavoriteKey, resetFavorites } = useFavorites(
    c.storage,
    seedFavorites,
  );

  const isDefaultFavorites = useMemo(
    () =>
      favoriteIds.length === seedFavorites.length &&
      seedFavorites.every((key) => favoriteSet.has(key)),
    [favoriteIds, seedFavorites, favoriteSet],
  );

  const favoriteItems = useMemo(() => {
    const order = new Map(favoriteIds.map((key, idx) => [key, idx]));
    return items
      .filter((it) => favoriteSet.has(itemFavKey(it)))
      .sort((a, b) => (order.get(itemFavKey(a)) ?? 9999) - (order.get(itemFavKey(b)) ?? 9999));
  }, [items, favoriteIds, favoriteSet]);

  const counts = useMemo(() => {
    let demos = 0;
    let courseware = 0;
    let questions = 0;
    let count3D = 0;
    const byCourse = new Map<string, number>();
    for (const it of items) {
      if (it.category === 'demos') demos++;
      else if (it.category === 'courseware') courseware++;
      else questions++;
      if (it.is3D) count3D++;
      const cKey = it.courseId === null ? 'unassigned' : String(it.courseId);
      byCourse.set(cKey, (byCourse.get(cKey) || 0) + 1);
    }
    return {
      total: items.length,
      favorites: favoriteItems.length,
      demos,
      courseware,
      questions,
      count3D,
      byCourse,
    };
  }, [items, favoriteItems.length]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = items.filter((it) => {
      if (category === 'favorites') {
        if (!favoriteSet.has(itemFavKey(it))) return false;
      } else if (category !== 'all' && it.category !== category) {
        return false;
      }
      if (courseFilter !== 'all') {
        const key = it.courseId === null ? 'unassigned' : String(it.courseId);
        if (key !== courseFilter) return false;
      }
      if (subTypeFilter !== 'all' && it.subType !== subTypeFilter) return false;
      if (statusFilter !== 'all' && it.status !== statusFilter) return false;
      if (only3D && !it.is3D) return false;
      if (q) {
        const hay = `${it.title} ${it.courseName} ${it.moduleName} ${it.typeLabel}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    if (category === 'favorites') {
      const order = new Map(favoriteIds.map((key, idx) => [key, idx]));
      list.sort((a, b) => (order.get(itemFavKey(a)) ?? 9999) - (order.get(itemFavKey(b)) ?? 9999));
    }
    return list;
  }, [items, category, courseFilter, subTypeFilter, statusFilter, only3D, query, favoriteIds, favoriteSet]);

  const showPinnedFavorites =
    category === 'all' &&
    courseFilter === 'all' &&
    subTypeFilter === 'all' &&
    statusFilter === 'all' &&
    !only3D &&
    !query.trim() &&
    favoriteItems.length > 0;

  const grouped = useMemo(() => {
    if (groupMode === 'flat' || category === 'favorites') {
      return [
        {
          key: category === 'favorites' ? 'favorites' : 'all',
          title: category === 'favorites' ? '精选收藏作品' : '全部匹配资源',
          courseRef: '',
          items: filtered,
        },
      ];
    }
    const map = new Map<string, { key: string; title: string; courseRef: string; items: OverviewItem[] }>();
    for (const it of filtered) {
      const key =
        groupMode === 'course'
          ? it.courseId === null
            ? 'unassigned'
            : String(it.courseId)
          : it.typeLabel;
      const title = groupMode === 'course' ? it.courseName : it.typeLabel;
      const existing = map.get(key);
      if (existing) {
        existing.items.push(it);
      } else {
        map.set(key, {
          key,
          title,
          courseRef: groupMode === 'course' ? it.courseRef : '',
          items: [it],
        });
      }
    }
    return [...map.values()].sort((a, b) => b.items.length - a.items.length);
  }, [filtered, groupMode, category]);

  const renderIcon = (it: OverviewItem) => {
    if (it.category === 'demos') {
      return it.subType === 'attack-defense-scene' ? (
        <ShieldAlert size={16} />
      ) : (
        <Box size={16} />
      );
    }
    if (it.category === 'courseware') return <Presentation size={16} />;
    return it.subType === 'quiz' ? <ClipboardCheck size={16} /> : <Terminal size={16} />;
  };

  const renderCard = (item: OverviewItem, keyPrefix = '') => {
    const active = state.panel === 'artifacts' && state.selectedArtifact === item.id && state.panelOpen;
    const safeHref = safeLink(item.href);
    const favKey = itemFavKey(item);
    const isFav = favoriteSet.has(favKey);
    return (
      <article
        key={`${keyPrefix}${item.uid}`}
        className={`ro-card cat-${item.category} ${viewMode === 'list' ? 'list-mode' : ''} ${active ? 'selected' : ''} ${isFav ? 'favorited' : ''}`}
      >
        <div className="ro-card-top">
          <div className="ro-card-badges">
            <span className={`ro-type-badge cat-${item.category}`}>
              {renderIcon(item)}
              {item.typeLabel}
            </span>
            {item.status !== 'published' && (
              <span className={`ro-status-dot status-${item.status}`}>
                {item.statusLabel}
              </span>
            )}
          </div>
          <div className="ro-card-top-right">
            <button
              type="button"
              className={`ro-star-btn ${isFav ? 'active' : ''}`}
              onClick={() => toggleFavoriteKey(favKey)}
              title={isFav ? '取消收藏' : '加入收藏'}
              aria-label={isFav ? `取消收藏 ${item.title}` : `收藏 ${item.title}`}
              aria-pressed={isFav}
            >
              <Star size={14} fill={isFav ? 'currentColor' : 'none'} />
            </button>
          </div>
        </div>
        {item.canPreviewInPanel ? (
          <button
            type="button"
            className="ro-card-body-btn"
            onClick={() => void c.openArtifact(item.id, true)}
          >
            <h3 className="ro-card-title" title={item.title}>
              {item.title}
            </h3>
            <p className="ro-card-meta">
              <span>{item.courseName}</span>
              <i>·</i>
              <span>{item.moduleName}</span>
            </p>
          </button>
        ) : (
          <div className="ro-card-body-btn static">
            <h3 className="ro-card-title" title={item.title}>
              {item.title}
            </h3>
            <p className="ro-card-meta">
              <span>{item.courseName}</span>
              <i>·</i>
              <span>{item.moduleName}</span>
            </p>
          </div>
        )}
        <div className="ro-card-foot">
          <time className="ro-time">
            {item.updated ? dateLabel(item.updated).split(' ')[0] : ''}
          </time>
          <div className="ro-card-actions">
            {item.canPreviewInPanel && (
              <button
                type="button"
                className={`ro-act ${active ? 'active-preview' : ''}`}
                onClick={() => void c.openArtifact(item.id, true)}
                title="在右侧工作区即时预览"
              >
                <Eye size={13} />
                {active ? '预览中' : '预览'}
              </button>
            )}
            <button
              type="button"
              className="ro-act"
              onClick={() =>
                c.startCoCreateWithPrompt(
                  `请结合课程《${item.courseName}》章节「${item.moduleName}」中的${item.typeLabel}《${item.title}》，帮我继续优化或扩展配套教学内容。`,
                )
              }
              title="基于此资源发起 AI 共创"
            >
              <Sparkles size={13} />
              共创
            </button>
            {safeHref && (
              <a
                className={`ro-act ${item.canPreviewInPanel ? 'icon-only' : ''}`}
                href={safeHref}
                target="_blank"
                rel="noopener noreferrer"
                title={item.canPreviewInPanel ? '在新页面打开' : '查看题目'}
                aria-label={item.canPreviewInPanel ? `在新页面打开 ${item.title}` : `查看题目 ${item.title}`}
              >
                <ExternalLink size={13} />
                {!item.canPreviewInPanel && '查看'}
              </a>
            )}
          </div>
        </div>
      </article>
    );
  };

  return (
    <section className="resource-overview" aria-label="资源总览">
      <header className="ro-header">
        <div className="ro-stats" role="tablist" aria-label="资源大类筛选">
          {[
            {
              key: 'favorites' as CategoryKey,
              label: '精选收藏',
              count: counts.favorites,
              icon: <Star size={16} fill={category === 'favorites' ? 'currentColor' : 'none'} />,
              highlight: true,
            },
            { key: 'all' as CategoryKey, label: '全部资源', count: counts.total, icon: <Layers size={16} /> },
            { key: 'demos' as CategoryKey, label: '演示与仿真', count: counts.demos, icon: <Box size={16} /> },
            { key: 'courseware' as CategoryKey, label: '课件与互动课', count: counts.courseware, icon: <Presentation size={16} /> },
            { key: 'questions' as CategoryKey, label: '实践题目与测验', count: counts.questions, icon: <Terminal size={16} /> },
          ].map((stat) => (
            <button
              key={stat.key}
              type="button"
              role="tab"
              aria-selected={category === stat.key}
              className={`ro-stat-card ${stat.highlight ? 'fav-stat' : ''} ${category === stat.key ? 'active' : ''}`}
              onClick={() => setCategory(stat.key)}
            >
              <span className="ro-stat-icon">{stat.icon}</span>
              <span className="ro-stat-meta">
                <strong>{stat.count}</strong>
                <small>{stat.label}</small>
              </span>
            </button>
          ))}
        </div>

        <div className="ro-course-pills" aria-label="按课程筛选">
          <button
            type="button"
            className={`ro-pill ${courseFilter === 'all' ? 'active' : ''}`}
            onClick={() => setCourseFilter('all')}
          >
            全部课程 <span>{counts.total}</span>
          </button>
          {(data?.courses || []).map((course) => {
            const cnt = counts.byCourse.get(String(course.id)) || 0;
            return (
              <button
                key={course.id}
                type="button"
                className={`ro-pill ${courseFilter === String(course.id) ? 'active' : ''}`}
                onClick={() => setCourseFilter(String(course.id))}
              >
                {course.name} <span>{cnt}</span>
              </button>
            );
          })}
          {(counts.byCourse.get('unassigned') || 0) > 0 && (
            <button
              type="button"
              className={`ro-pill ${courseFilter === 'unassigned' ? 'active' : ''}`}
              onClick={() => setCourseFilter('unassigned')}
            >
              独立未归属 <span>{counts.byCourse.get('unassigned')}</span>
            </button>
          )}
        </div>

        <div className="ro-toolbar">
          <label className="search-field ro-search">
            <Search size={14} />
            <input
              aria-label="搜索资源标题、课程或章节"
              placeholder="搜索标题、课程名、章节或关键词…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          <div className="ro-controls">
            <button
              type="button"
              className={`ro-chip-toggle ${only3D ? 'active' : ''}`}
              onClick={() => setOnly3D(!only3D)}
            >
              <Box size={13} />
              仅看 3D ({counts.count3D})
            </button>
            <label className="ro-select-wrap">
              <Filter size={13} />
              <select
                aria-label="按细分类型筛选"
                value={subTypeFilter}
                onChange={(e) => setSubTypeFilter(e.target.value)}
              >
                <option value="all">全部类型</option>
                <option value="simulation">交互/3D 演示</option>
                <option value="attack-defense-scene">攻防场景演示</option>
                <option value="slide-deck">讲授课件</option>
                <option value="interactive-lesson">互动课件</option>
                <option value="practice">实践题目</option>
                <option value="quiz">测验作业</option>
              </select>
            </label>
            <label className="ro-select-wrap">
              <select
                aria-label="按发布状态筛选"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
              >
                <option value="all">全部状态</option>
                <option value="published">已发布</option>
                <option value="draft">草稿/待发布</option>
              </select>
            </label>
            <div className="segmented" role="group" aria-label="分组模式">
              {[
                ['course', '按课程'],
                ['type', '按类型'],
                ['flat', '平铺'],
              ].map(([val, lbl]) => (
                <button
                  key={val}
                  type="button"
                  aria-pressed={groupMode === val}
                  onClick={() => setGroupMode(val as GroupMode)}
                >
                  {lbl}
                </button>
              ))}
            </div>
            <div className="segmented" role="group" aria-label="展示视图">
              <button
                type="button"
                aria-pressed={viewMode === 'grid'}
                onClick={() => setViewMode('grid')}
                title="卡片网格"
              >
                <LayoutGrid size={13} />
              </button>
              <button
                type="button"
                aria-pressed={viewMode === 'list'}
                onClick={() => setViewMode('list')}
                title="紧凑列表"
              >
                <List size={13} />
              </button>
            </div>
            <button
              type="button"
              className="ro-icon-refresh"
              onClick={() => void refresh(true)}
              disabled={loading}
              title="刷新资源列表"
              aria-label="刷新资源列表"
            >
              <RefreshCw size={13} className={loading ? 'spin' : ''} />
            </button>
          </div>
        </div>
      </header>

      {loadError && (
        <div className="notice error" role="alert">
          <span>{loadError}</span>
          <Button onClick={() => void refresh(true)}>重试</Button>
        </div>
      )}

      {loading && !data ? (
        <div className="ro-loading">
          <RefreshCw size={22} className="spin" />
          <p>正在汇总全部课程的演示、课件与实践题目…</p>
        </div>
      ) : !filtered.length ? (
        <Empty
          icon={category === 'favorites' ? <Star size={24} /> : <FolderOpen size={24} />}
          title={category === 'favorites' ? '收藏列表为空' : '没有符合条件的教学资源'}
        >
          <p>
            {category === 'favorites'
              ? '点击任意资源卡片右上角的星标即可加入收藏，或一键恢复系统预置的精选代表作。'
              : '可以清空搜索关键词或切换课程与类型筛选查看全部项目。'}
          </p>
          <div className="ro-empty-actions">
            {category === 'favorites' && seedFavorites.length > 0 && (
              <Button className="primary" onClick={() => resetFavorites(seedFavorites)}>
                <RotateCcw size={14} />
                恢复默认精选 ({seedFavorites.length})
              </Button>
            )}
            <Button
              onClick={() => {
                setCategory('all');
                setCourseFilter('all');
                setSubTypeFilter('all');
                setStatusFilter('all');
                setOnly3D(false);
                setQuery('');
              }}
            >
              查看全部资源
            </Button>
          </div>
        </Empty>
      ) : (
        <div className="ro-groups">
          {showPinnedFavorites && (
            <section className="ro-group ro-favorites-section" aria-label="精选收藏模块">
              <div className="ro-group-head">
                <button
                  type="button"
                  className="ro-group-toggle"
                  onClick={() =>
                    setCollapsed((prev) => ({
                      ...prev,
                      __pinned_favorites: !prev.__pinned_favorites,
                    }))
                  }
                  aria-expanded={!collapsed.__pinned_favorites}
                >
                  {collapsed.__pinned_favorites ? <ChevronRight size={16} /> : <ChevronDown size={16} />}
                  <Star size={15} className="ro-fav-head-icon" fill="currentColor" />
                  <h2>精选收藏</h2>
                  <span className="ro-group-count ro-fav-count">{favoriteItems.length}</span>
                </button>
                <div className="ro-fav-head-actions">
                  {!isDefaultFavorites && seedFavorites.length > 0 && (
                    <button
                      type="button"
                      className="ro-link-btn"
                      onClick={() => resetFavorites(seedFavorites)}
                    >
                      <RotateCcw size={12} />
                      恢复默认精选
                    </button>
                  )}
                </div>
              </div>
              {!collapsed.__pinned_favorites && (
                <div className={viewMode === 'list' ? 'ro-list' : 'ro-grid'}>
                  {favoriteItems.map((item) => renderCard(item, 'fav:'))}
                </div>
              )}
            </section>
          )}

          {grouped.map((group) => {
            const isCollapsed = !!collapsed[group.key];
            return (
              <section
                key={group.key}
                className={`ro-group ${category === 'favorites' ? 'ro-favorites-section' : ''}`}
              >
                <div className="ro-group-head">
                  <button
                    type="button"
                    className="ro-group-toggle"
                    onClick={() =>
                      setCollapsed((prev) => ({ ...prev, [group.key]: !prev[group.key] }))
                    }
                    aria-expanded={!isCollapsed}
                  >
                    {isCollapsed ? <ChevronRight size={16} /> : <ChevronDown size={16} />}
                    {category === 'favorites' && (
                      <Star size={16} className="ro-fav-head-icon" fill="currentColor" />
                    )}
                    <h2>{group.title}</h2>
                    <span className="ro-group-count">{group.items.length} 项</span>
                  </button>
                  <div className="ro-fav-head-actions">
                    {category === 'favorites' && !isDefaultFavorites && seedFavorites.length > 0 && (
                      <button
                        type="button"
                        className="ro-link-btn"
                        onClick={() => resetFavorites(seedFavorites)}
                      >
                        <RotateCcw size={12} />
                        恢复默认精选
                      </button>
                    )}
                    {group.courseRef && (
                      <a
                        className="ro-course-link"
                        href={`/teacher/courses?dojo=${encodeURIComponent(group.courseRef)}`}
                      >
                        进入课程管理
                        <ExternalLink size={12} />
                      </a>
                    )}
                  </div>
                </div>
                {!isCollapsed && (
                  <div className={viewMode === 'list' ? 'ro-list' : 'ro-grid'}>
                    {group.items.map((item) => renderCard(item))}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}
    </section>
  );
}
