import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CalendarClock,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Folder,
  LoaderCircle,
  Lock,
  Plus,
  ShieldCheck,
} from 'lucide-react';
import { isArtifactAutoVerified } from '../../core/store/canvas-engine';
import type {
  AnyRecord,
  CourseProjectItem,
  PublishScheduleOptions,
  SandboxVerifyReportView,
} from '../shared/v4-types';

export interface PublishPopoverProps {
  artifact: AnyRecord;
  projects: CourseProjectItem[];
  activeProject: CourseProjectItem | null;
  verifyReport: SandboxVerifyReportView | null;
  onPublish: (params: {
    dojoId: number;
    moduleIndex: number | null;
    newModuleName?: string;
    schedule?: PublishScheduleOptions & { instructions?: string; saveAsNew?: boolean };
  }) => Promise<void>;
  onClose: () => void;
}

const ANSWER_POLICIES: Array<{
  value: NonNullable<PublishScheduleOptions['answerVisibility']>;
  label: string;
}> = [
  { value: 'AFTER_SUBMISSION', label: '提交后可见' },
  { value: 'AFTER_DUE', label: '截止后可见' },
  { value: 'NEVER', label: '不公布答案' },
  { value: 'IMMEDIATE', label: '作答时可见' },
];

export function PublishPopover({
  artifact,
  projects,
  activeProject,
  verifyReport,
  onPublish,
  onClose,
}: PublishPopoverProps) {
  const initialDojoId =
    artifact?.dojoId != null
      ? Number(artifact.dojoId)
      : activeProject?.dojoId ?? projects[0]?.dojoId ?? null;

  const [selectedDojoId, setSelectedDojoId] = useState<number | null>(initialDojoId);
  const [courseMenuOpen, setCourseMenuOpen] = useState(false);
  const [selectedModuleIndex, setSelectedModuleIndex] = useState<number | null>(
    artifact?.moduleIndex != null ? Number(artifact.moduleIndex) : 0,
  );
  const [creatingModule, setCreatingModule] = useState(false);
  const [newModuleName, setNewModuleName] = useState('');

  const isQuizOrAssignment = ['quiz', 'assessment'].includes(String(artifact?.type || ''));
  const hasExistingSubmissions = Boolean(
    artifact?.hasExistingSubmissions || artifact?.assignment?.hasSubmissions || artifact?.capabilities?.lockedQuestions,
  );

  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [availableFrom, setAvailableFrom] = useState<string>(artifact?.assignment?.availableFrom || '');
  const [dueAt, setDueAt] = useState<string>(artifact?.assignment?.dueAt || '');
  const [answerVisibility, setAnswerVisibility] = useState<
    NonNullable<PublishScheduleOptions['answerVisibility']>
  >(artifact?.assignment?.answerVisibility || 'AFTER_SUBMISSION');
  const [instructions, setInstructions] = useState<string>(artifact?.assignment?.instructions || '');

  const [publishing, setPublishing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [publishedLink, setPublishedLink] = useState<string | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const closeOutside = (event: Event) => {
      if (popoverRef.current && !event.composedPath().includes(popoverRef.current)) {
        onClose();
      }
    };
    const closeEsc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    document.addEventListener('pointerdown', closeOutside, true);
    document.addEventListener('keydown', closeEsc, true);
    return () => {
      document.removeEventListener('pointerdown', closeOutside, true);
      document.removeEventListener('keydown', closeEsc, true);
    };
  }, [onClose]);

  const selectedCourse = useMemo(
    () => projects.find((p) => p.dojoId === selectedDojoId) || null,
    [projects, selectedDojoId],
  );

  const autoVerified = isArtifactAutoVerified(artifact);
  const verifyStatus = verifyReport?.status || 'IDLE';
  const isBlocked =
    verifyStatus === 'BLOCK' ||
    String(artifact?.autoValidation?.status || artifact?.revision?.autoValidation?.status || '').toUpperCase() === 'BLOCK';

  const handleConfirm = async (moduleIndexOverride?: number | null, saveAsNew = false) => {
    if (selectedDojoId === null || publishing || isBlocked) return;
    const modIdx = moduleIndexOverride !== undefined ? moduleIndexOverride : selectedModuleIndex;
    setPublishing(true);
    setErrorMsg(null);
    try {
      await onPublish({
        dojoId: selectedDojoId,
        moduleIndex: creatingModule ? null : modIdx,
        newModuleName: creatingModule ? newModuleName.trim() || '新建教学章节' : undefined,
        schedule: isQuizOrAssignment
          ? {
              availableFrom: availableFrom || null,
              dueAt: dueAt || null,
              answerVisibility,
              hasExistingSubmissions,
              instructions: instructions.trim() || undefined,
              saveAsNew,
            }
          : undefined,
      });
      if (selectedCourse?.referenceId) {
        setPublishedLink(`/${encodeURIComponent(selectedCourse.referenceId)}`);
      } else {
        onClose();
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '发布未完成，请稍后重试');
    } finally {
      setPublishing(false);
    }
  };

  return (
    <div
      ref={popoverRef}
      className="v4-popover-menu"
      data-testid="canvas-publish-popover"
      role="dialog"
      aria-label="发布到课程章节"
      style={{
        position: 'absolute',
        top: 50,
        right: 12,
        width: 332,
        padding: 14,
        zIndex: 40,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
        <strong style={{ fontSize: 14.5 }}>发布到课程章节</strong>
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
            fontSize: 11.5,
            padding: '2px 8px',
            borderRadius: 9999,
            background: isBlocked
              ? 'rgba(217, 45, 32, 0.1)'
              : 'rgba(16, 163, 127, 0.12)',
            color: isBlocked
              ? 'var(--cgpt-status-danger)'
              : 'var(--cgpt-accent-brand)',
          }}
        >
          {isBlocked ? (
            <>
              <AlertTriangle size={12} />
              <span>锁定规范阻断</span>
            </>
          ) : autoVerified ? (
            <>
              <ShieldCheck size={12} />
              <span>已自动校验</span>
            </>
          ) : (
            <>
              <CheckCircle2 size={12} />
              <span>内容就绪</span>
            </>
          )}
        </span>
      </div>

      {publishedLink ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '8px 0' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--cgpt-accent-brand)', fontWeight: 600 }}>
            <CheckCircle2 size={16} />
            <span>已成功发布至「{selectedCourse?.name}」</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <a
              className="v4-pill-btn"
              href={publishedLink}
              target="_blank"
              rel="noopener noreferrer"
              style={{ textDecoration: 'none' }}
            >
              <span>查看学生端</span>
              <ExternalLink size={12} />
            </a>
            <button type="button" className="v4-pill-btn is-primary" onClick={onClose}>
              完成
            </button>
          </div>
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div>
            <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)', marginBottom: 4 }}>目标课程</div>
            <div style={{ position: 'relative' }}>
              <button
                type="button"
                className="v4-pill-btn"
                style={{ width: '100%', justifyContent: 'space-between', borderRadius: 10, height: 36 }}
                onClick={() => setCourseMenuOpen((v) => !v)}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, overflow: 'hidden' }}>
                  <Folder size={14} style={{ color: selectedCourse?.iconColor || 'var(--cgpt-accent-brand)' }} />
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {selectedCourse?.name || '选择归属课程'}
                  </span>
                </span>
                <ChevronDown size={14} />
              </button>
              {courseMenuOpen && (
                <div
                  className="v4-popover-menu"
                  style={{ position: 'absolute', top: 40, left: 0, right: 0, maxHeight: 160, overflowY: 'auto' }}
                >
                  {projects.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      className="v4-menu-item"
                      onClick={() => {
                        setSelectedDojoId(p.dojoId);
                        setSelectedModuleIndex(p.modules[0]?.moduleIndex ?? 0);
                        setCourseMenuOpen(false);
                      }}
                    >
                      <Folder size={13} style={{ color: p.iconColor }} />
                      <span style={{ flex: 1 }}>{p.name}</span>
                      {p.dojoId === selectedDojoId && <Check size={13} />}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div>
            <div style={{ fontSize: 12, color: 'var(--cgpt-text-secondary)', marginBottom: 4 }}>目标章节</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 150, overflowY: 'auto' }}>
              {(selectedCourse?.modules || [{ moduleIndex: 0, id: 'default', name: '第 1 章（默认章节）' }]).map((mod) => {
                const active = !creatingModule && selectedModuleIndex === mod.moduleIndex;
                return (
                  <button
                    key={mod.id}
                    type="button"
                    data-testid={`publish-confirm-module-${mod.moduleIndex}`}
                    className="v4-menu-item"
                    style={{
                      minHeight: 32,
                      border: `1px solid ${active ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-border-subtle)'}`,
                      background: active ? 'rgba(16, 163, 127, 0.08)' : 'transparent',
                    }}
                    onClick={() => {
                      setCreatingModule(false);
                      setSelectedModuleIndex(mod.moduleIndex);
                    }}
                  >
                    <span style={{ flex: 1 }}>{mod.name}</span>
                    {active && <Check size={13} style={{ color: 'var(--cgpt-accent-brand)' }} />}
                  </button>
                );
              })}

              <button
                type="button"
                className="v4-menu-item"
                style={{ minHeight: 30, fontSize: 12.5, color: 'var(--cgpt-tool-pill-fg)' }}
                onClick={() => setCreatingModule((v) => !v)}
              >
                <Plus size={13} />
                <span>新建章节并发布</span>
              </button>

              {creatingModule && (
                <input
                  type="text"
                  placeholder="输入新章节名称…"
                  value={newModuleName}
                  onChange={(e) => setNewModuleName(e.target.value)}
                  style={{
                    height: 32,
                    padding: '0 10px',
                    borderRadius: 8,
                    border: '1px solid var(--cgpt-border-default)',
                    background: 'var(--cgpt-bg-primary)',
                    color: 'var(--cgpt-text-primary)',
                    fontSize: 13,
                  }}
                />
              )}
            </div>
          </div>

          {isQuizOrAssignment && (
            <div
              style={{
                borderRadius: 10,
                border: '1px solid var(--cgpt-border-subtle)',
                padding: '8px 10px',
                background: 'var(--cgpt-bg-sidebar)',
              }}
            >
              <button
                type="button"
                onClick={() => setScheduleOpen((v) => !v)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  width: '100%',
                  border: 'none',
                  background: 'transparent',
                  color: 'var(--cgpt-text-primary)',
                  fontSize: 12.5,
                  fontWeight: 500,
                  cursor: 'pointer',
                  padding: 0,
                }}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <CalendarClock size={14} />
                  <span>排期与答案策略</span>
                </span>
                {scheduleOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </button>

              {scheduleOpen && (
                <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {hasExistingSubmissions && (
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: 6,
                        padding: '6px 8px',
                        borderRadius: 8,
                        background: 'rgba(181, 71, 8, 0.1)',
                        color: 'var(--cgpt-status-warn)',
                        fontSize: 11.5,
                      }}
                    >
                      <Lock size={13} style={{ flexShrink: 0, marginTop: 1 }} />
                      <span>已有学生开始作答，仅可更新排期与说明，不可替换题目与标准答案。</span>
                    </div>
                  )}

                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                    <label style={{ fontSize: 11.5, color: 'var(--cgpt-text-secondary)' }}>
                      开始时间
                      <input
                        type="datetime-local"
                        value={availableFrom}
                        onChange={(e) => setAvailableFrom(e.target.value)}
                        style={{
                          width: '100%',
                          marginTop: 2,
                          height: 28,
                          borderRadius: 6,
                          border: '1px solid var(--cgpt-border-default)',
                          background: 'var(--cgpt-bg-primary)',
                          color: 'var(--cgpt-text-primary)',
                          fontSize: 11.5,
                          boxSizing: 'border-box',
                        }}
                      />
                    </label>
                    <label style={{ fontSize: 11.5, color: 'var(--cgpt-text-secondary)' }}>
                      截止时间
                      <input
                        type="datetime-local"
                        value={dueAt}
                        onChange={(e) => setDueAt(e.target.value)}
                        style={{
                          width: '100%',
                          marginTop: 2,
                          height: 28,
                          borderRadius: 6,
                          border: '1px solid var(--cgpt-border-default)',
                          background: 'var(--cgpt-bg-primary)',
                          color: 'var(--cgpt-text-primary)',
                          fontSize: 11.5,
                          boxSizing: 'border-box',
                        }}
                      />
                    </label>
                  </div>

                  <div>
                    <div style={{ fontSize: 11.5, color: 'var(--cgpt-text-secondary)', marginBottom: 4 }}>
                      参考答案可见策略
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                      {ANSWER_POLICIES.map((pol) => (
                        <button
                          key={pol.value}
                          type="button"
                          className={`v4-pill-btn ${answerVisibility === pol.value ? 'is-primary' : ''}`}
                          style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                          onClick={() => setAnswerVisibility(pol.value)}
                        >
                          {pol.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <input
                    type="text"
                    placeholder="补充作答说明（可选）…"
                    value={instructions}
                    onChange={(e) => setInstructions(e.target.value)}
                    style={{
                      height: 30,
                      padding: '0 8px',
                      borderRadius: 8,
                      border: '1px solid var(--cgpt-border-default)',
                      background: 'var(--cgpt-bg-primary)',
                      color: 'var(--cgpt-text-primary)',
                      fontSize: 12,
                    }}
                  />
                </div>
              )}
            </div>
          )}

          {errorMsg && (
            <div role="alert" style={{ fontSize: 12, color: 'var(--cgpt-status-danger)' }}>
              {errorMsg}
            </div>
          )}

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 6, marginTop: 4 }}>
            {isQuizOrAssignment && hasExistingSubmissions && (
              <button
                type="button"
                className="v4-pill-btn"
                style={{ height: 30, fontSize: 12 }}
                disabled={publishing || selectedDojoId === null}
                onClick={() => void handleConfirm(undefined, true)}
              >
                另存为新测验
              </button>
            )}
            <button
              type="button"
              className="v4-pill-btn is-primary"
              data-testid="publish-confirm-submit-btn"
              disabled={publishing || selectedDojoId === null || isBlocked}
              onClick={() => void handleConfirm()}
            >
              {publishing && <LoaderCircle size={13} className="v4-spin" />}
              <span>{hasExistingSubmissions ? '更新排期' : '确认发布'}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
