import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  BarChart3,
  BookOpen,
  Cpu,
  FileText,
  Folder,
  Layers,
  Lock,
  Puzzle,
  WandSparkles,
} from 'lucide-react';
import { filterSkillCapsules } from '../../core/store/composer-machine';
import { api, ApiError } from '../shared/store-bridge';
import type {
  ActiveSkillCapsule,
  AnyRecord,
  ContextPill,
  CourseProjectItem,
} from '../shared/v4-types';

export interface MentionSkillPopoverProps {
  mode: 'mention' | 'skill';
  query: string;
  activeIndex: number;
  projects: CourseProjectItem[];
  activeProject: CourseProjectItem | null;
  materials: AnyRecord[];
  installedSkills: AnyRecord[];
  onHoverIndex: (index: number) => void;
  onSelectMention: (pill: ContextPill) => void;
  onSelectSkill: (skill: ActiveSkillCapsule) => void;
  onItemsCountChange?: (count: number, pickByIndex: (idx: number) => void) => void;
}

const RUNTIME_ENV_PILLS: ContextPill[] = [
  { kind: 'environment', id: 'linux', label: 'Linux 实训容器', sublabel: 'Ubuntu / gcc / gdb / Python' },
  { kind: 'environment', id: 'windows', label: 'Windows 11 实训环境', sublabel: '桌面与 PowerShell' },
  { kind: 'environment', id: 'windows2000', label: 'Windows 2000 (OllyDbg)', sublabel: '经典 32 位逆向调试桌面' },
];

function pillGlyph(kind: ContextPill['kind']) {
  switch (kind) {
    case 'course':
    case 'module':
      return <Folder size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    case 'library-item':
      return <BookOpen size={14} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />;
    case 'material':
      return <FileText size={14} style={{ color: 'var(--cgpt-text-secondary)' }} />;
    case 'standard':
      return <Lock size={14} style={{ color: 'var(--cgpt-status-warn)' }} />;
    case 'analytics':
      return <BarChart3 size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />;
    case 'environment':
      return <Cpu size={14} style={{ color: 'var(--cgpt-text-secondary)' }} />;
    default:
      return <Puzzle size={14} style={{ color: 'var(--cgpt-text-secondary)' }} />;
  }
}

function pillKindTag(kind: ContextPill['kind']): string {
  switch (kind) {
    case 'course':
      return '课程';
    case 'module':
      return '章节';
    case 'material':
      return '课程资料';
    case 'library-item':
      return '跨课素材';
    case 'standard':
      return '锁定规范';
    case 'analytics':
      return '学情快照';
    case 'environment':
      return '运行环境';
    case 'challenge':
    case 'artifact':
      return '已有题目';
    default:
      return '上下文';
  }
}

export function MentionSkillPopover({
  mode,
  query,
  activeIndex,
  projects,
  activeProject,
  materials,
  installedSkills,
  onHoverIndex,
  onSelectMention,
  onSelectSkill,
  onItemsCountChange,
}: MentionSkillPopoverProps) {
  const [remoteMentions, setRemoteMentions] = useState<ContextPill[]>([]);
  const [materialAnchors, setMaterialAnchors] = useState<ContextPill[]>([]);
  const [skillCatalogError, setSkillCatalogError] = useState<string | null>(null);
  const [catalogSkills, setCatalogSkills] = useState<AnyRecord[]>(installedSkills);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setCatalogSkills(installedSkills);
  }, [installedSkills]);

  useEffect(() => {
    if (mode !== 'skill') return;
    if (catalogSkills.length > 0) return;
    const ac = new AbortController();
    api<AnyRecord>('/agent-skills', { signal: ac.signal })
      .then((res) => {
        if (ac.signal.aborted) return;
        setSkillCatalogError(null);
        const merged = [
          ...(Array.isArray(res?.skills) ? res.skills : []),
          ...(Array.isArray(res?.builtinCatalog) ? res.builtinCatalog : []),
        ];
        if (merged.length > 0) setCatalogSkills(merged);
      })
      .catch((err) => {
        if (ac.signal.aborted) return;
        if (err instanceof ApiError && (err.status === 503 || err.code === 'SKILL_CATALOG_UNAVAILABLE')) {
          setSkillCatalogError('技能目录服务暂不可用（503 SKILL_CATALOG_UNAVAILABLE），已暂停自定义技能加载以防串用。');
        }
      });
    return () => ac.abort();
  }, [mode, catalogSkills.length]);

  useEffect(() => {
    if (mode !== 'mention') return;
    const ac = new AbortController();
    const timer = setTimeout(() => {
      const qs = new URLSearchParams({ q: query.trim() });
      if (activeProject?.referenceId) qs.set('dojo', activeProject.referenceId);
      api<AnyRecord>(`/entities/suggest?${qs.toString()}`, { signal: ac.signal })
        .then((res) => {
          if (ac.signal.aborted) return;
          const items: AnyRecord[] = Array.isArray(res?.entities)
            ? res.entities
            : Array.isArray(res?.items)
              ? res.items
              : [];
          setRemoteMentions(
            items.map((item) => ({
              kind: item.kind || (item.type === 'library-item' ? 'library-item' : 'material'),
              id: String(item.id),
              label: String(item.label || item.title || item.name || item.id),
              sublabel: item.sublabel || item.description,
              dojoId: typeof item.dojoId === 'number' ? item.dojoId : undefined,
              dojoRef: item.dojoRef,
              moduleIndex: typeof item.moduleIndex === 'number' ? item.moduleIndex : undefined,
              version: typeof item.version === 'number' ? item.version : undefined,
              locked: Boolean(item.locked),
              raw: item,
            })),
          );
        })
        .catch(() => {
          if (!ac.signal.aborted) setRemoteMentions([]);
        });
    }, 110);

    return () => {
      clearTimeout(timer);
      ac.abort();
    };
  }, [mode, query, activeProject?.referenceId]);

  useEffect(() => {
    if (mode !== 'mention') return;
    const firstMaterial = materials[0];
    if (!firstMaterial?.id) {
      setMaterialAnchors([]);
      return;
    }
    const ac = new AbortController();
    api<AnyRecord>(`/teaching/grading/materials/${encodeURIComponent(String(firstMaterial.id))}/anchors`, {
      signal: ac.signal,
    })
      .then((res) => {
        if (ac.signal.aborted) return;
        const list: AnyRecord[] = Array.isArray(res?.anchors)
          ? res.anchors
          : Array.isArray(res?.data?.anchors)
            ? res.data.anchors
            : [];
        setMaterialAnchors(
          list.slice(0, 12).map((anc) => {
            const pageNum = Number(anc.pageNumber ?? anc.page_number ?? 1);
            const locatorKey = String(
              anc.locatorKey || anc.locator_key || `mat_${firstMaterial.id}:p${pageNum}:c1`,
            );
            const matTitle = String(
              anc.materialTitle || anc.material_title || firstMaterial.title || '课程讲义',
            );
            return {
              kind: 'material' as const,
              id: String(anc.anchorId || anc.anchor_id || locatorKey),
              label: `讲义#${pageNum} · ${matTitle}`,
              sublabel: `#${locatorKey}${anc.sectionHeading || anc.section_heading ? ` · ${anc.sectionHeading || anc.section_heading}` : ''}`,
              raw: {
                ...anc,
                anchorId: anc.anchorId || anc.anchor_id || locatorKey,
                locatorKey,
                pageNumber: pageNum,
                materialId: String(firstMaterial.id),
              },
            };
          }),
        );
      })
      .catch(() => {
        if (!ac.signal.aborted) setMaterialAnchors([]);
      });
    return () => ac.abort();
  }, [mode, materials]);

  const skillItems = useMemo(() => {
    if (mode !== 'skill') return [];
    return filterSkillCapsules(query, catalogSkills);
  }, [mode, query, catalogSkills]);

  const mentionItems = useMemo(() => {
    if (mode !== 'mention') return [];
    const q = query.trim().toLowerCase();
    const local: ContextPill[] = [];

    for (const p of projects) {
      local.push({
        kind: 'course',
        id: String(p.dojoId),
        label: p.name,
        sublabel: `课程项目 · ${p.modules.length} 章`,
        dojoId: p.dojoId,
        dojoRef: p.referenceId,
      });
      if (!activeProject || activeProject.dojoId === p.dojoId) {
        for (const m of p.modules) {
          local.push({
            kind: 'module',
            id: `${p.dojoId}:${m.moduleIndex}`,
            label: `${p.name} / ${m.name}`,
            sublabel: `第 ${m.moduleIndex + 1} 章`,
            dojoId: p.dojoId,
            dojoRef: p.referenceId,
            moduleIndex: m.moduleIndex,
          });
        }
      }
    }

    for (const mat of materials) {
      local.push({
        kind: 'material',
        id: String(mat.id),
        label: String(mat.title || mat.filename || mat.id),
        sublabel: mat.filename ? String(mat.filename) : '课程资料',
        dojoId: mat.dojoId != null ? Number(mat.dojoId) : undefined,
        raw: mat,
      });
    }

    if (activeProject) {
      for (const layer of activeProject.lockedStandards) {
        local.push({
          kind: 'standard',
          id: layer.id,
          label: `${layer.title} v${layer.version}`,
          sublabel: '平台锁定出题规范',
          dojoId: activeProject.dojoId,
          locked: true,
        });
      }
      local.push({
        kind: 'analytics',
        id: `analytics_${activeProject.dojoId}`,
        label: `${activeProject.name} 班级学情快照`,
        sublabel: '注入高频失分点与通过率分布',
        dojoId: activeProject.dojoId,
      });
    }

    const pageAnchorMatch = /^(?:讲义|课件|p)?#?p?(\d{1,4})$/i.exec(query.trim());
    if (pageAnchorMatch) {
      const pageNum = Number(pageAnchorMatch[1]);
      const baseMat = materials[0];
      const matId = baseMat?.id ? String(baseMat.id) : 'active';
      const matTitle = baseMat?.title ? String(baseMat.title) : '当前课程讲义';
      local.unshift({
        kind: 'material',
        id: `mat_${matId}:p${pageNum}:c1`,
        label: `讲义#P${pageNum} · ${matTitle}`,
        sublabel: `精确页码切片锚点 (#mat_${matId}:p${pageNum}:c1)`,
        raw: {
          locatorKey: `mat_${matId}:p${pageNum}:c1`,
          pageNumber: pageNum,
          materialId: matId,
          materialTitle: matTitle,
        },
      });
    } else if (!q || '讲义#页码'.includes(q) || q.includes('讲义') || q.includes('#')) {
      const baseMat = materials[0];
      const matId = baseMat?.id ? String(baseMat.id) : '42';
      const matTitle = baseMat?.title ? String(baseMat.title) : '课程讲义';
      local.unshift({
        kind: 'material',
        id: `mat_${matId}:p24:c1`,
        label: `讲义#P24 · ${matTitle}`,
        sublabel: `输入 @讲义#页码 快速插入精确页码切片 (#mat_${matId}:p24:c1)`,
        raw: {
          locatorKey: `mat_${matId}:p24:c1`,
          pageNumber: 24,
          materialId: matId,
          materialTitle: matTitle,
        },
      });
    }

    local.push(...RUNTIME_ENV_PILLS);

    const seen = new Set<string>();
    const combined: ContextPill[] = [];
    for (const item of [...materialAnchors, ...remoteMentions, ...local]) {
      const dedupeKey = `${item.kind}:${item.id}`;
      if (seen.has(dedupeKey)) continue;
      if (
        q &&
        !`${item.label} ${item.sublabel || ''} ${pillKindTag(item.kind)}`
          .toLowerCase()
          .includes(q)
      ) {
        continue;
      }
      seen.add(dedupeKey);
      combined.push(item);
      if (combined.length >= 24) break;
    }
    return combined;
  }, [mode, query, projects, activeProject, materials, remoteMentions, materialAnchors]);

  const count = mode === 'skill' ? skillItems.length : mentionItems.length;

  useEffect(() => {
    onItemsCountChange?.(count, (idx) => {
      if (mode === 'skill') {
        const picked = skillItems[idx];
        if (picked) onSelectSkill(picked);
      } else {
        const picked = mentionItems[idx];
        if (picked) onSelectMention(picked);
      }
    });
  }, [count, mode, skillItems, mentionItems, onItemsCountChange, onSelectMention, onSelectSkill]);

  useEffect(() => {
    const el = listRef.current?.querySelector<HTMLElement>(`[data-option-index="${activeIndex}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex]);

  return (
    <div
      className="v4-popover-menu"
      data-testid="mention-skill-popover"
      data-popover-mode={mode}
      role="listbox"
      aria-label={mode === 'skill' ? '选择教学技能' : '引用课程实体上下文'}
      style={{
        position: 'absolute',
        left: 0,
        bottom: 'calc(100% + 8px)',
        width: 'min(380px, 92vw)',
        maxHeight: 280,
        overflowY: 'auto',
      }}
      ref={listRef}
    >
      <div data-testid={mode === 'skill' ? 'composer-skill-popover' : 'composer-mention-popover'}>
      <div
        style={{
          padding: '4px 10px 6px',
          fontSize: 11.5,
          fontWeight: 500,
          color: 'var(--cgpt-text-tertiary)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <span>{mode === 'skill' ? '教学技能指令 (/)' : '引用六维上下文 (@)'}</span>
        <span>↑↓ 选择 · Enter 确认 · Esc 关闭</span>
      </div>

      {mode === 'skill' && skillCatalogError && (
        <div
          role="alert"
          style={{
            display: 'flex',
            alignItems: 'flex-start',
            gap: 6,
            margin: '0 4px 6px',
            padding: '6px 8px',
            borderRadius: 8,
            background: 'rgba(181, 71, 8, 0.1)',
            color: 'var(--cgpt-status-warn)',
            fontSize: 12,
          }}
        >
          <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 1 }} />
          <span>{skillCatalogError}</span>
        </div>
      )}

      {mode === 'skill' ? (
        skillItems.length > 0 ? (
          skillItems.map((skill, idx) => (
            <button
              key={skill.id}
              type="button"
              role="option"
              aria-selected={idx === activeIndex}
              data-option-index={idx}
              className="v4-menu-item"
              style={{
                background: idx === activeIndex ? 'var(--cgpt-bg-hover)' : undefined,
              }}
              onMouseEnter={() => onHoverIndex(idx)}
              onMouseDown={(e) => {
                e.preventDefault();
                onSelectSkill(skill);
              }}
            >
              <WandSparkles size={14} style={{ color: 'var(--cgpt-tool-pill-fg)', flexShrink: 0 }} />
              <span style={{ fontWeight: 600, color: 'var(--cgpt-tool-pill-fg)' }}>
                /{skill.slash.replace(/^\//, '')}
              </span>
              <span
                style={{
                  flex: 1,
                  color: 'var(--cgpt-text-secondary)',
                  fontSize: 12.5,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {skill.label}
              </span>
              {skill.isCustom && (
                <span style={{ fontSize: 11, color: 'var(--cgpt-text-tertiary)' }}>自定义</span>
              )}
            </button>
          ))
        ) : (
          <div style={{ padding: '12px 10px', fontSize: 12.5, color: 'var(--cgpt-text-tertiary)' }}>
            未找到匹配的教学技能
          </div>
        )
      ) : mentionItems.length > 0 ? (
        mentionItems.map((pill, idx) => (
          <button
            key={`${pill.kind}:${pill.id}`}
            type="button"
            role="option"
            aria-selected={idx === activeIndex}
            data-option-index={idx}
            className="v4-menu-item"
            style={{
              background: idx === activeIndex ? 'var(--cgpt-bg-hover)' : undefined,
            }}
            onMouseEnter={() => onHoverIndex(idx)}
            onMouseDown={(e) => {
              e.preventDefault();
              onSelectMention(pill);
            }}
          >
            {pillGlyph(pill.kind)}
            <div style={{ flex: 1, minWidth: 0 }}>
              <div
                style={{
                  fontSize: 13,
                  fontWeight: 500,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {pill.label}
              </div>
              {pill.sublabel && (
                <div
                  style={{
                    fontSize: 11.5,
                    color: 'var(--cgpt-text-tertiary)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {pill.sublabel}
                </div>
              )}
            </div>
            <span
              style={{
                fontSize: 11,
                padding: '1px 6px',
                borderRadius: 9999,
                background: 'var(--cgpt-bg-composer)',
                color: 'var(--cgpt-text-secondary)',
                flexShrink: 0,
              }}
            >
              {pillKindTag(pill.kind)}
            </span>
          </button>
        ))
      ) : (
        <div style={{ padding: '12px 10px', fontSize: 12.5, color: 'var(--cgpt-text-tertiary)' }}>
          未找到匹配的课程、资料、规范或环境
        </div>
      )}
      </div>
    </div>
  );
}
