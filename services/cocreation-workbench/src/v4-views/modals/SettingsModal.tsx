import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  Check,
  Download,
  ExternalLink,
  Keyboard,
  LoaderCircle,
  Monitor,
  Moon,
  Plus,
  RotateCcw,
  Sun,
  Trash2,
  WandSparkles,
  X,
} from 'lucide-react';
import { useFocusTrap } from '../shared/focus-trap';
import {
  api,
  ApiError,
  formatRelativeTime,
  id,
  request,
  useNormalizedShellState,
} from '../shared/store-bridge';
import type {
  AnyRecord,
  SettingsModalTab,
  ShortcutActionId,
  ThemeAppearance,
} from '../shared/v4-types';

const SHORTCUT_DEFINITIONS: Array<{
  id: ShortcutActionId;
  label: string;
  defaultKeys: string[];
}> = [
  { id: 'search', label: '全局全文搜索对话', defaultKeys: ['⌘K / Ctrl+K'] },
  { id: 'newChat', label: '新建对话', defaultKeys: ['⌘⇧O / Ctrl+Shift+O', 'Alt+N'] },
  { id: 'toggleSidebar', label: '折叠 / 展开左侧栏', defaultKeys: ['⌘⇧S / Ctrl+Shift+S'] },
  { id: 'toggleCanvas', label: '打开 / 关闭右侧画布', defaultKeys: ['⌘⇧\\ / Ctrl+Shift+\\'] },
  { id: 'focusComposer', label: '聚焦底部输入舱', defaultKeys: ['⇧Esc / Shift+Esc'] },
  { id: 'copyLatestReply', label: '复制最新 AI 回复', defaultKeys: ['⌘⇧C / Ctrl+Shift+C'] },
  { id: 'copyLatestCode', label: '复制最新代码块', defaultKeys: ['⌘⇧; / Ctrl+Shift+;'] },
  { id: 'nextDiffHunk', label: '画布 Diff 下一变更块', defaultKeys: ['⌥↓ / Alt+↓', 'F7'] },
  { id: 'prevDiffHunk', label: '画布 Diff 上一变更块', defaultKeys: ['⌥↑ / Alt+↑', 'Shift+F7'] },
  { id: 'openShortcuts', label: '打开快捷键设置', defaultKeys: ['⌘/ / Ctrl+/'] },
];

const DEFAULT_SKILL_MD = `---
name: my-teaching-skill
description: 自定义课堂安全教学辅导技能
user-invocable: true
model-invocable: true
---

# 教学目标与执行规范
1. 结合课程实际难度，提供结构化案例与课堂互动问题。
2. 严禁泄露标准答案与私有判题脚本。
`;

export function SettingsModal({ onClose }: { onClose: () => void }) {
  const { rawState, actions } = useNormalizedShellState();
  const [tab, setTab] = useState<SettingsModalTab>(
    rawState?.settingsTab || rawState?.settingsInitialTab || 'appearance',
  );

  const [appearance, setAppearance] = useState<ThemeAppearance>(
    (document.documentElement.dataset.aiseceduAppearance as ThemeAppearance) ||
      (document.documentElement.dataset.aiseceduTheme as ThemeAppearance) ||
      'light',
  );
  const [reducedMotion, setReducedMotion] = useState<boolean>(
    document.documentElement.dataset.aiseceduMotion === 'reduced',
  );
  const [savingTheme, setSavingTheme] = useState(false);

  const [customShortcuts, setCustomShortcuts] = useState<Record<string, string>>(() => {
    const raw = (rawState?.shortcuts as Record<string, string | string[]>) || {};
    const flat: Record<string, string> = {};
    for (const [k, v] of Object.entries(raw)) {
      if (Array.isArray(v) && v.length > 0) flat[k] = v.join(' · ');
      else if (typeof v === 'string' && v.trim()) flat[k] = v;
    }
    return flat;
  });
  const [recordingAction, setRecordingAction] = useState<ShortcutActionId | null>(null);
  const [savingShortcuts, setSavingShortcuts] = useState(false);

  const [mySkills, setMySkills] = useState<AnyRecord[]>([]);
  const [builtinCatalog, setBuiltinCatalog] = useState<AnyRecord[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillsError, setSkillsError] = useState<string | null>(null);
  const [editingSkillName, setEditingSkillName] = useState<string | null>(null);
  const [skillMarkdown, setSkillMarkdown] = useState(DEFAULT_SKILL_MD);
  const [creatingNewSkill, setCreatingNewSkill] = useState(false);
  const [skillBusy, setSkillBusy] = useState(false);

  const [archivedThreads, setArchivedThreads] = useState<AnyRecord[]>([]);
  const [archivedQuery, setArchivedQuery] = useState('');
  const [archivedLoading, setArchivedLoading] = useState(false);
  const [confirmPurgeId, setConfirmPurgeId] = useState<string | null>(null);

  const trapRef = useFocusTrap(true, onClose);

  const loadSkills = useCallback(async () => {
    setSkillsLoading(true);
    setSkillsError(null);
    try {
      const [mineRes, catRes] = await Promise.all([
        api<AnyRecord>('/agent-skills'),
        api<AnyRecord>('/agent-skills/catalog').catch(() => ({ catalog: [] })),
      ]);
      setMySkills(Array.isArray(mineRes?.skills) ? mineRes.skills : []);
      setBuiltinCatalog(
        Array.isArray(catRes?.catalog)
          ? catRes.catalog
          : Array.isArray(mineRes?.builtinCatalog)
            ? mineRes.builtinCatalog
            : [],
      );
    } catch (err) {
      if (err instanceof ApiError && (err.status === 503 || err.code === 'SKILL_CATALOG_UNAVAILABLE')) {
        setSkillsError('技能目录服务暂不可用（503 SKILL_CATALOG_UNAVAILABLE），已启用保守阻断模式。');
      } else {
        setSkillsError(err instanceof Error ? err.message : '无法加载个人教学技能列表。');
      }
    } finally {
      setSkillsLoading(false);
    }
  }, []);

  const loadArchived = useCallback(async (q = '') => {
    setArchivedLoading(true);
    try {
      const qs = new URLSearchParams({ view: 'archived' });
      if (q.trim()) qs.set('q', q.trim());
      const res = await api<AnyRecord>(`/threads?${qs.toString()}`);
      setArchivedThreads(Array.isArray(res?.threads) ? res.threads : []);
    } catch {
      setArchivedThreads([]);
    } finally {
      setArchivedLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab === 'skills') void loadSkills();
    if (tab === 'archived') void loadArchived(archivedQuery);
  }, [tab, loadSkills, loadArchived, archivedQuery]);

  useEffect(() => {
    if (!recordingAction) return;
    const onKeyDown = (event: KeyboardEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (event.key === 'Escape') {
        setRecordingAction(null);
        return;
      }
      if (['Meta', 'Control', 'Shift', 'Alt'].includes(event.key)) return;
      const parts: string[] = [];
      if (event.metaKey) parts.push('⌘');
      if (event.ctrlKey) parts.push('Ctrl');
      if (event.altKey) parts.push('Alt');
      if (event.shiftKey) parts.push('Shift');
      parts.push(event.key.length === 1 ? event.key.toUpperCase() : event.key);
      const combo = parts.join('+');
      setCustomShortcuts((prev) => ({ ...prev, [recordingAction]: combo }));
      setRecordingAction(null);
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [recordingAction]);

  const handleApplyAppearance = async (nextAppearance: ThemeAppearance, nextReduced: boolean) => {
    setAppearance(nextAppearance);
    setReducedMotion(nextReduced);
    setSavingTheme(true);
    try {
      if (typeof actions.updateTheme === 'function') {
        await actions.updateTheme(nextAppearance, nextReduced ? 'reduced' : 'full');
      } else {
        const resolved =
          nextAppearance === 'system'
            ? window.matchMedia?.('(prefers-color-scheme: dark)').matches
              ? 'dark'
              : 'light'
            : nextAppearance;
        document.documentElement.dataset.aiseceduAppearance = nextAppearance;
        document.documentElement.dataset.aiseceduTheme = resolved;
        document.documentElement.dataset.aiseceduMotion = nextReduced ? 'reduced' : 'full';
        window.AISecEduUI?.applyAppearance?.(nextAppearance, resolved === 'dark' ? 'midnight' : 'academy', true);
        await request('/users/settings', {
          method: 'PATCH',
          body: {
            appearance: nextAppearance,
            reducedMotion: nextReduced,
          },
        }).catch(() => {});
      }
    } finally {
      setSavingTheme(false);
    }
  };

  const handleSaveShortcuts = async (nextMap: Record<string, string>) => {
    setSavingShortcuts(true);
    try {
      if (typeof actions.updateShortcuts === 'function') {
        await actions.updateShortcuts(nextMap);
      } else {
        await request('/users/settings', {
          method: 'PATCH',
          body: { shortcuts: nextMap },
        });
      }
    } finally {
      setSavingShortcuts(false);
    }
  };

  const handleOpenEditSkill = async (name: string) => {
    setSkillBusy(true);
    setSkillsError(null);
    try {
      const res = await api<AnyRecord>(`/agent-skills/${id(name)}`);
      const sk = res?.skill || res;
      const md =
        sk?.skillMarkdown ||
        `---\nname: ${sk.name}\ndescription: ${sk.description || ''}\nuser-invocable: ${sk.userInvocable !== false}\nmodel-invocable: ${sk.modelInvocable !== false}\n---\n\n${sk.instructions || ''}`;
      setSkillMarkdown(md);
      setEditingSkillName(name);
      setCreatingNewSkill(false);
    } catch (err) {
      setSkillsError(err instanceof Error ? err.message : '读取技能失败');
    } finally {
      setSkillBusy(false);
    }
  };

  const handleSaveSkill = async () => {
    if (!skillMarkdown.trim() || skillBusy) return;
    setSkillBusy(true);
    setSkillsError(null);
    try {
      if (creatingNewSkill) {
        await api('/agent-skills', {
          method: 'POST',
          body: { skillMarkdown },
        });
      } else if (editingSkillName) {
        await api(`/agent-skills/${id(editingSkillName)}`, {
          method: 'PATCH',
          body: { skillMarkdown },
        });
      }
      setEditingSkillName(null);
      setCreatingNewSkill(false);
      await loadSkills();
    } catch (err) {
      setSkillsError(err instanceof Error ? err.message : '保存 SKILL.md 失败');
    } finally {
      setSkillBusy(false);
    }
  };

  const handleToggleSkillFlag = async (
    skill: AnyRecord,
    field: 'enabled' | 'userInvocable' | 'modelInvocable',
  ) => {
    const name = String(skill.name);
    const nextVal = !(skill[field] !== false);
    await api(`/agent-skills/${id(name)}`, {
      method: 'PATCH',
      body: { [field]: nextVal },
    }).catch(() => {});
    await loadSkills();
  };

  const handleImportBuiltin = async (name: string) => {
    setSkillBusy(true);
    setSkillsError(null);
    try {
      await api('/agent-skills/import', { method: 'POST', body: { name } });
      await loadSkills();
    } catch (err) {
      setSkillsError(err instanceof Error ? err.message : '导入内置技能失败');
    } finally {
      setSkillBusy(false);
    }
  };

  const handleDeleteSkill = async (name: string) => {
    setSkillBusy(true);
    try {
      await api(`/agent-skills/${id(name)}`, { method: 'DELETE' });
      await loadSkills();
    } finally {
      setSkillBusy(false);
    }
  };

  const handleRestoreArchived = async (threadId: string) => {
    if (typeof actions.unarchiveThread === 'function') {
      await actions.unarchiveThread(threadId);
    } else {
      await api(`/threads/${id(threadId)}`, { method: 'PATCH', body: { archived: false } });
    }
    setArchivedThreads((prev) => prev.filter((t) => String(t.id) !== threadId));
  };

  const handlePurgeArchived = async (threadId: string) => {
    await api(`/threads/${id(threadId)}`, { method: 'DELETE', body: { confirmed: true } });
    setConfirmPurgeId(null);
    setArchivedThreads((prev) => prev.filter((t) => String(t.id) !== threadId));
  };

  const skillBytes = new Blob([skillMarkdown]).size;

  return (
    <div
      className="v4-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="工作台设置"
      style={{ paddingTop: '10vh' }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div ref={trapRef} className="v4-modal-card v4-settings-card" data-testid="settings-modal">
        <nav
          aria-label="设置分类"
          style={{
            width: 196,
            padding: '14px 10px',
            borderRight: '1px solid var(--cgpt-border-subtle)',
            background: 'var(--cgpt-bg-sidebar)',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            flexShrink: 0,
            boxSizing: 'border-box',
          }}
        >
          <div style={{ padding: '4px 10px 10px', fontSize: 15, fontWeight: 600 }}>设置</div>
          {(
            [
              { id: 'appearance', label: '外观主题', Icon: Sun },
              { id: 'shortcuts', label: '快捷键定制', Icon: Keyboard },
              { id: 'skills', label: '个人教学技能', Icon: WandSparkles },
              { id: 'archived', label: '已归档对话', Icon: Archive },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              data-testid={`settings-tab-${item.id}`}
              className="v4-menu-item"
              style={{
                background: tab === item.id ? 'var(--cgpt-bg-active)' : undefined,
                fontWeight: tab === item.id ? 600 : 400,
              }}
              onClick={() => setTab(item.id)}
            >
              <item.Icon size={15} />
              <span>{item.label}</span>
            </button>
          ))}

          <div style={{ marginTop: 'auto', paddingTop: 10, borderTop: '1px solid var(--cgpt-border-subtle)' }}>
            <a className="v4-menu-item" href="/settings" style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
              <ExternalLink size={13} />
              <span>完整账户与 SSH 设置</span>
            </a>
          </div>
        </nav>

        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '14px 20px',
              borderBottom: '1px solid var(--cgpt-border-subtle)',
            }}
          >
            <strong style={{ fontSize: 15 }}>
              {tab === 'appearance'
                ? '外观主题'
                : tab === 'shortcuts'
                  ? '快捷键定制（与 /settings 实时同步）'
                  : tab === 'skills'
                    ? '个人教学技能 (TeachingAgentSkills · SKILL.md)'
                    : '已归档对话'}
            </strong>
            <button type="button" className="v4-icon-btn" aria-label="关闭设置" onClick={onClose}>
              <X size={18} />
            </button>
          </div>

          <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px' }}>
            {tab === 'appearance' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
                <div>
                  <div style={{ fontSize: 13.5, fontWeight: 500, marginBottom: 10 }}>主题模式</div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10 }}>
                    {(
                      [
                        { value: 'light', label: '浅色', Icon: Sun },
                        { value: 'dark', label: '深色', Icon: Moon },
                        { value: 'system', label: '跟随系统', Icon: Monitor },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        disabled={savingTheme}
                        onClick={() => void handleApplyAppearance(opt.value, reducedMotion)}
                        style={{
                          display: 'flex',
                          flexDirection: 'column',
                          alignItems: 'center',
                          gap: 8,
                          padding: '16px 12px',
                          borderRadius: 12,
                          border: `1.5px solid ${
                            appearance === opt.value ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-border-default)'
                          }`,
                          background: appearance === opt.value ? 'rgba(16, 163, 127, 0.08)' : 'var(--cgpt-bg-primary)',
                          color: 'var(--cgpt-text-primary)',
                          cursor: 'pointer',
                        }}
                      >
                        <opt.Icon size={20} />
                        <span style={{ fontSize: 13.5, fontWeight: 500 }}>{opt.label}</span>
                      </button>
                    ))}
                  </div>
                </div>

                <label
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '12px 14px',
                    borderRadius: 12,
                    border: '1px solid var(--cgpt-border-subtle)',
                    cursor: 'pointer',
                  }}
                >
                  <div>
                    <div style={{ fontSize: 13.5, fontWeight: 500 }}>减少动态效果 (Reduced Motion)</div>
                    <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)' }}>
                      关闭弹簧位移与扫光动画，仅保留极简透明渐变
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={reducedMotion}
                    onChange={(e) => void handleApplyAppearance(appearance, e.target.checked)}
                  />
                </label>
              </div>
            )}

            {tab === 'shortcuts' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                  <span style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                    点击右侧键帽可录制自定义快捷键，修改自动跨标签页同步
                  </span>
                  <button
                    type="button"
                    className="v4-pill-btn"
                    style={{ height: 28, fontSize: 12 }}
                    disabled={savingShortcuts}
                    onClick={() => {
                      setCustomShortcuts({});
                      void handleSaveShortcuts({});
                    }}
                  >
                    <RotateCcw size={12} />
                    <span>恢复默认</span>
                  </button>
                </div>

                {SHORTCUT_DEFINITIONS.map((def) => {
                  const isRecording = recordingAction === def.id;
                  const binding = customShortcuts[def.id] || def.defaultKeys.join(' · ');
                  return (
                    <div
                      key={def.id}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        padding: '8px 10px',
                        borderRadius: 10,
                        border: '1px solid var(--cgpt-border-subtle)',
                      }}
                    >
                      <span style={{ fontSize: 13.5 }}>{def.label}</span>
                      <button
                        type="button"
                        className={`v4-pill-btn ${isRecording ? 'is-primary' : ''}`}
                        style={{ height: 26, fontSize: 12, fontFamily: 'var(--cgpt-font-mono)' }}
                        onClick={() => setRecordingAction(isRecording ? null : def.id)}
                      >
                        {isRecording ? '请按下组合键…' : binding}
                      </button>
                    </div>
                  );
                })}

                <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 6 }}>
                  <button
                    type="button"
                    className="v4-pill-btn is-primary"
                    disabled={savingShortcuts}
                    onClick={() => void handleSaveShortcuts(customShortcuts)}
                  >
                    {savingShortcuts ? <LoaderCircle size={12} className="v4-spin" /> : <Check size={13} />}
                    <span>保存快捷键配置</span>
                  </button>
                </div>
              </div>
            )}

            {tab === 'skills' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                {skillsError && (
                  <div
                    role="alert"
                    style={{
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 8,
                      padding: '10px 12px',
                      borderRadius: 10,
                      background: 'rgba(181, 71, 8, 0.1)',
                      color: 'var(--cgpt-status-warn)',
                      fontSize: 12.5,
                    }}
                  >
                    <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                    <span>{skillsError}</span>
                  </div>
                )}

                {creatingNewSkill || editingSkillName ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <strong style={{ fontSize: 13.5 }}>
                        {creatingNewSkill ? '新建个人教学技能 (SKILL.md)' : `编辑技能：${editingSkillName}`}
                      </strong>
                      <span style={{ fontSize: 11.5, color: skillBytes > 96_000 ? 'var(--cgpt-status-danger)' : 'var(--cgpt-text-tertiary)' }}>
                        {(skillBytes / 1024).toFixed(1)} KB / 96 KB
                      </span>
                    </div>
                    <textarea
                      rows={12}
                      value={skillMarkdown}
                      onChange={(e) => setSkillMarkdown(e.target.value)}
                      style={{
                        width: '100%',
                        padding: 12,
                        borderRadius: 10,
                        border: '1px solid var(--cgpt-border-default)',
                        background: 'var(--cgpt-code-bg)',
                        color: 'var(--cgpt-text-primary)',
                        font: '12.5px/1.55 var(--cgpt-font-mono)',
                        boxSizing: 'border-box',
                      }}
                    />
                    <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                      <button
                        type="button"
                        className="v4-pill-btn"
                        onClick={() => {
                          setCreatingNewSkill(false);
                          setEditingSkillName(null);
                        }}
                      >
                        返回列表
                      </button>
                      <button
                        type="button"
                        className="v4-pill-btn is-primary"
                        disabled={skillBusy || skillBytes > 96_000}
                        onClick={() => void handleSaveSkill()}
                      >
                        {skillBusy && <LoaderCircle size={12} className="v4-spin" />}
                        <span>保存 SKILL.md</span>
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <span style={{ fontSize: 13, fontWeight: 600 }}>已安装个人技能（{mySkills.length}）</span>
                      <button
                        type="button"
                        className="v4-pill-btn is-primary"
                        style={{ height: 28, fontSize: 12 }}
                        onClick={() => {
                          setSkillMarkdown(DEFAULT_SKILL_MD);
                          setCreatingNewSkill(true);
                          setEditingSkillName(null);
                        }}
                      >
                        <Plus size={13} />
                        <span>新建 SKILL.md</span>
                      </button>
                    </div>

                    {skillsLoading ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, color: 'var(--cgpt-text-secondary)' }}>
                        <LoaderCircle size={14} className="v4-spin" />
                        <span>加载技能目录…</span>
                      </div>
                    ) : (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                        {mySkills.map((sk) => (
                          <div
                            key={sk.name}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 10,
                              padding: '10px 12px',
                              borderRadius: 10,
                              border: '1px solid var(--cgpt-border-subtle)',
                            }}
                          >
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <div style={{ fontSize: 13.5, fontWeight: 600 }}>/{sk.name}</div>
                              <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)', marginTop: 2 }}>
                                {sk.description || '自定义教学技能'}
                              </div>
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                              <button
                                type="button"
                                className={`v4-pill-btn ${sk.enabled !== false ? 'is-primary' : ''}`}
                                style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                                onClick={() => void handleToggleSkillFlag(sk, 'enabled')}
                              >
                                {sk.enabled !== false ? '已启用' : '已停用'}
                              </button>
                              <button
                                type="button"
                                className="v4-pill-btn"
                                style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                                onClick={() => void handleOpenEditSkill(String(sk.name))}
                              >
                                编辑
                              </button>
                              <button
                                type="button"
                                className="v4-icon-btn"
                                style={{ minWidth: 26, minHeight: 26 }}
                                aria-label={`删除技能 ${sk.name}`}
                                onClick={() => void handleDeleteSkill(String(sk.name))}
                              >
                                <Trash2 size={13} />
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {builtinCatalog.length > 0 && (
                      <div style={{ marginTop: 8 }}>
                        <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                          内置教学技能库（一键导入定制 · {builtinCatalog.length} 项）
                        </div>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                          {builtinCatalog.slice(0, 34).map((item) => (
                            <div
                              key={item.name}
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'space-between',
                                gap: 10,
                                padding: '8px 12px',
                                borderRadius: 10,
                                background: 'var(--cgpt-bg-sidebar)',
                              }}
                            >
                              <div style={{ minWidth: 0, flex: 1 }}>
                                <div style={{ fontSize: 13, fontWeight: 500 }}>/{item.name}</div>
                                <div style={{ fontSize: 11.5, color: 'var(--cgpt-text-secondary)' }}>
                                  {item.description || ''}
                                </div>
                              </div>
                              <button
                                type="button"
                                className="v4-pill-btn"
                                style={{ height: 26, fontSize: 11.5 }}
                                disabled={Boolean(item.installed) || skillBusy}
                                onClick={() => void handleImportBuiltin(String(item.name))}
                              >
                                <Download size={12} />
                                <span>{item.installed ? '已导入' : '导入'}</span>
                              </button>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            )}

            {tab === 'archived' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <input
                  type="text"
                  placeholder="筛选已归档对话…"
                  value={archivedQuery}
                  onChange={(e) => setArchivedQuery(e.target.value)}
                  style={{
                    height: 34,
                    padding: '0 12px',
                    borderRadius: 9999,
                    border: '1px solid var(--cgpt-border-default)',
                    background: 'var(--cgpt-bg-composer)',
                    color: 'var(--cgpt-text-primary)',
                    fontSize: 13,
                  }}
                />
                {archivedLoading ? (
                  <div style={{ fontSize: 13, color: 'var(--cgpt-text-secondary)' }}>加载已归档对话…</div>
                ) : archivedThreads.length === 0 ? (
                  <div style={{ padding: '24px 0', textAlign: 'center', fontSize: 13, color: 'var(--cgpt-text-tertiary)' }}>
                    暂无已归档对话
                  </div>
                ) : (
                  archivedThreads.map((t) => {
                    const tid = String(t.id);
                    const confirming = confirmPurgeId === tid;
                    return (
                      <div
                        key={tid}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 10,
                          padding: '10px 12px',
                          borderRadius: 10,
                          border: '1px solid var(--cgpt-border-subtle)',
                        }}
                      >
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div style={{ fontSize: 13.5, fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {t.title || '未命名对话'}
                          </div>
                          <div style={{ fontSize: 11.5, color: 'var(--cgpt-text-tertiary)' }}>
                            {formatRelativeTime(t.archivedAt || t.updated)}
                          </div>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <button
                            type="button"
                            className="v4-pill-btn"
                            style={{ height: 26, fontSize: 12 }}
                            onClick={() => void handleRestoreArchived(tid)}
                          >
                            <RotateCcw size={12} />
                            <span>恢复</span>
                          </button>
                          {confirming ? (
                            <button
                              type="button"
                              className="v4-pill-btn is-danger"
                              style={{ height: 26, fontSize: 12 }}
                              onClick={() => void handlePurgeArchived(tid)}
                            >
                              确认永久删除
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="v4-icon-btn"
                              style={{ color: 'var(--cgpt-status-danger)' }}
                              aria-label="永久删除对话"
                              onClick={() => setConfirmPurgeId(tid)}
                            >
                              <Trash2 size={14} />
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
