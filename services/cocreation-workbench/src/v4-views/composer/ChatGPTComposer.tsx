import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  ArrowUp,
  BookOpen,
  Clock,
  FileArchive,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Folder,
  LoaderCircle,
  Lock,
  Paperclip,
  PlayCircle,
  Plus,
  Upload,
  WandSparkles,
  WifiOff,
  X,
} from 'lucide-react';
import {
  detectComposerTrigger,
  ImeGuard,
  MAX_PENDING_TURNS,
  PASTE_ATTACHMENT_CHAR_THRESHOLD,
  stripTriggerToken,
  type DetectedPopoverTrigger,
} from '../../core/store/composer-machine';
import { api, CORE_TEACHING_SKILLS, id, useNormalizedShellState } from '../shared/store-bridge';
import {
  hasGradingStagedUploads,
  isArchiveUploadFilename,
  isGradingUploadCandidate,
  isSpreadsheetUploadFilename,
  resolveStagingUploadBadge,
} from '../shared/grade-sheet-utils';
import type {
  ActiveSkillCapsule,
  AnyRecord,
  ContextPill,
  PendingTurnItem,
  UploadCardItem,
} from '../shared/v4-types';
import { MentionSkillPopover } from './MentionSkillPopover';

export interface ChatGPTComposerProps {
  placeholder?: string;
  className?: string;
  isEmptyLanding?: boolean;
}

function CircularProgressRing({ progress = 30 }: { progress?: number }) {
  const clamped = Math.max(5, Math.min(100, progress));
  const r = 10;
  const c = 2 * Math.PI * r;
  const offset = c - (clamped / 100) * c;
  return (
    <svg width={24} height={24} viewBox="0 0 24 24" aria-hidden="true">
      <circle cx={12} cy={12} r={r} fill="none" stroke="var(--cgpt-border-default)" strokeWidth={2} />
      <circle
        cx={12}
        cy={12}
        r={r}
        fill="none"
        stroke="var(--cgpt-accent-brand)"
        strokeWidth={2}
        strokeDasharray={c}
        strokeDashoffset={offset}
        transform="rotate(-90 12 12)"
      />
    </svg>
  );
}

export function ChatGPTComposer({
  placeholder,
  className = '',
  isEmptyLanding = false,
}: ChatGPTComposerProps) {
  const {
    rawState,
    actions,
    projects,
    activeProject,
    activeThreadId,
    activeIntent,
    isStreaming,
    promptText,
    contextPills,
    activeSkill,
    uploads,
    pendingTurns,
    materials,
    skills,
    connectionHealth,
  } = useNormalizedShellState();

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const plusMenuRef = useRef<HTMLDivElement | null>(null);
  const imeGuardRef = useRef<ImeGuard>(new ImeGuard());
  const dragDepthRef = useRef(0);
  const popoverPickRef = useRef<{ count: number; pick: (idx: number) => void }>({
    count: 0,
    pick: () => {},
  });

  const [plusMenuOpen, setPlusMenuOpen] = useState(false);
  const [draggingOver, setDraggingOver] = useState(false);
  const [trigger, setTrigger] = useState<DetectedPopoverTrigger | null>(null);
  const [popoverIndex, setPopoverIndex] = useState(0);
  const [editingPendingJobId, setEditingPendingJobId] = useState<string | null>(null);
  const [editingPendingText, setEditingPendingText] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);

  const isMobileTouch = rawState?.viewportTier === 'mobile';

  const effectivePlaceholder =
    activeIntent === 'grading'
      ? '拖入学生作业压缩包或成绩表，直接告诉我你的批改要求…'
      : placeholder ||
        (activeProject
          ? `在「${activeProject.name}」中新建对话、设计课件或编写实训题…`
          : '输入教学目标，输入 / 调用教学技能，或 @ 引用课程与资料…');

  const syncTextareaHeight = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const next = Math.min(220, Math.max(44, el.scrollHeight));
    el.style.height = `${next}px`;
  }, []);

  useLayoutEffect(() => {
    syncTextareaHeight();
  }, [promptText, syncTextareaHeight]);

  useEffect(() => {
    const handleFocusEvent = () => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus({ preventScroll: true });
      el.setSelectionRange(el.value.length, el.value.length);
    };
    window.addEventListener('workbench-focus-composer', handleFocusEvent);
    return () => window.removeEventListener('workbench-focus-composer', handleFocusEvent);
  }, []);

  useEffect(() => {
    if (!plusMenuOpen) return;
    const closeOutside = (event: Event) => {
      if (plusMenuRef.current && !event.composedPath().includes(plusMenuRef.current)) {
        setPlusMenuOpen(false);
      }
    };
    const closeEsc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setPlusMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', closeOutside, true);
    document.addEventListener('keydown', closeEsc, true);
    return () => {
      document.removeEventListener('pointerdown', closeOutside, true);
      document.removeEventListener('keydown', closeEsc, true);
    };
  }, [plusMenuOpen]);

  const handleUploadFiles = useCallback(
    async (fileList: File[]) => {
      if (!fileList.length) return;
      setLocalError(null);
      for (const file of fileList) {
        if (typeof actions.uploadFile === 'function') {
          await actions.uploadFile(file, activeProject?.dojoId ?? null);
          continue;
        }
        const isGradingCandidate = isGradingUploadCandidate(file.name);
        const isArchive = isArchiveUploadFilename(file.name);
        if (isGradingCandidate) {
          const tempId = `grade_up_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
          actions.addUploadCard?.({
            id: tempId,
            name: file.name,
            size: file.size,
            mimeType: file.type,
            progress: 35,
            state: 'uploading',
            isArchive,
          });
          try {
            const form = new FormData();
            form.append('file', file);
            if (activeProject?.dojoId) form.append('dojoId', String(activeProject.dojoId));
            if (activeThreadId) form.append('threadId', String(activeThreadId));
            const staged = await api<AnyRecord>('/grading/uploads/stage', {
              method: 'POST',
              body: form,
            });
            const badge = resolveStagingUploadBadge(staged, file.name);
            if (badge.kind === 'ctf_package') {
              const inspected =
                typeof actions.inspectArchive === 'function'
                  ? await actions.inspectArchive(file)
                  : await api<AnyRecord>('/materials/archive-inspect', { method: 'POST', body: form });
              const tree: string[] = Array.isArray(inspected?.files)
                ? inspected.files.map((f: AnyRecord) => String(f.path || f))
                : Array.isArray(inspected?.tree)
                  ? inspected.tree
                  : [];
              actions.updateUploadCard?.(tempId, {
                materialId: staged?.materialId ? String(staged.materialId) : undefined,
                state: 'ready',
                progress: 100,
                isArchive: true,
                gradingKind: 'ctf_package',
                archiveTree: tree,
                archivePackage: inspected?.package || inspected,
              });
            } else {
              actions.updateUploadCard?.(tempId, {
                materialId: staged?.materialId ? String(staged.materialId) : undefined,
                state: 'ready',
                progress: 100,
                isArchive: isArchive || badge.kind === 'student_submissions_archive',
                gradingKind: badge.kind || undefined,
                summaryLabel: badge.summaryLabel,
                studentCount: badge.studentCount,
                unitCount: badge.unitCount,
                inferredAssignmentKey: staged?.inferredAssignmentKey
                  ? String(staged.inferredAssignmentKey)
                  : undefined,
              });
            }
          } catch (err) {
            actions.updateUploadCard?.(tempId, {
              state: 'error',
              error: err instanceof Error ? err.message : '文件解析失败',
            });
          }
        } else {
          const tempId = `up_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
          const thumbnailUrl = file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined;
          actions.addUploadCard?.({
            id: tempId,
            name: file.name,
            size: file.size,
            mimeType: file.type,
            progress: 25,
            state: 'uploading',
            thumbnailUrl,
          });
          try {
            const form = new FormData();
            form.append('file', file);
            form.append('title', file.name.replace(/\.[^.]+$/, '') || file.name);
            form.append('stageOnly', '1');
            if (activeProject?.dojoId) form.append('dojoId', String(activeProject.dojoId));
            const res = await api<AnyRecord>('/materials', { method: 'POST', body: form });
            const mat = res?.material || res;
            actions.updateUploadCard?.(tempId, {
              materialId: mat?.id ? String(mat.id) : undefined,
              state: 'indexing',
              progress: 100,
            });
          } catch (err) {
            actions.updateUploadCard?.(tempId, {
              state: 'error',
              error: err instanceof Error ? err.message : '上传失败',
            });
          }
        }
      }
    },
    [actions, activeProject?.dojoId, activeThreadId],
  );

  useEffect(() => {
    const onDragEnter = (event: DragEvent) => {
      if (!event.dataTransfer?.types?.includes('Files')) return;
      event.preventDefault();
      dragDepthRef.current += 1;
      setDraggingOver(true);
    };
    const onDragOver = (event: DragEvent) => {
      if (!event.dataTransfer?.types?.includes('Files')) return;
      event.preventDefault();
    };
    const onDragLeave = (event: DragEvent) => {
      if (!event.dataTransfer?.types?.includes('Files')) return;
      dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
      if (dragDepthRef.current === 0) setDraggingOver(false);
    };
    const onDrop = (event: DragEvent) => {
      if (!event.dataTransfer?.files?.length) return;
      event.preventDefault();
      dragDepthRef.current = 0;
      setDraggingOver(false);
      void handleUploadFiles([...event.dataTransfer.files]);
    };

    window.addEventListener('dragenter', onDragEnter);
    window.addEventListener('dragover', onDragOver);
    window.addEventListener('dragleave', onDragLeave);
    window.addEventListener('drop', onDrop);
    return () => {
      window.removeEventListener('dragenter', onDragEnter);
      window.removeEventListener('dragover', onDragOver);
      window.removeEventListener('dragleave', onDragLeave);
      window.removeEventListener('drop', onDrop);
    };
  }, [handleUploadFiles]);

  const handleTextChange = (nextValue: string, cursorPos: number) => {
    actions.setPromptText?.(nextValue);
    const detected = detectComposerTrigger(nextValue, cursorPos);
    setTrigger(detected);
    setPopoverIndex(0);
  };

  const handleSelectMention = useCallback(
    (pill: ContextPill) => {
      if (trigger) {
        const cleaned = stripTriggerToken(promptText, trigger.triggerStart, trigger.triggerEnd);
        actions.setPromptText?.(cleaned);
      }
      setTrigger(null);
      actions.addContextPill?.(pill);
      textareaRef.current?.focus({ preventScroll: true });
    },
    [trigger, promptText, actions],
  );

  const handleSelectSkill = useCallback(
    (skill: ActiveSkillCapsule) => {
      if (trigger) {
        const cleaned = stripTriggerToken(promptText, trigger.triggerStart, trigger.triggerEnd);
        actions.setPromptText?.(cleaned);
      }
      setTrigger(null);
      actions.setActiveSkill?.(skill);
      textareaRef.current?.focus({ preventScroll: true });
    },
    [trigger, promptText, actions],
  );

  const canSend =
    !isStreaming &&
    (promptText.trim().length > 0 ||
      uploads.some((u) => u.state !== 'error') ||
      contextPills.some((p) => p.kind === 'material' || p.kind === 'library-item'));

  const handleSubmit = async (queueDuringStream = false) => {
    setLocalError(null);
    const trimmed = promptText.trim();

    if (isStreaming) {
      if (!queueDuringStream || !trimmed) return;
      if (pendingTurns.length >= MAX_PENDING_TURNS) {
        setLocalError(`待发补充队列已满（上限 ${MAX_PENDING_TURNS} 条），请等待或撤回旧项。`);
        return;
      }
      if (typeof actions.enqueuePendingTurn === 'function') {
        await actions.enqueuePendingTurn(trimmed);
      }
      return;
    }

    if (!canSend) return;
    setTrigger(null);
    const defaultPrompt = hasGradingStagedUploads(uploads)
      ? '请查看我上传的学生作业包或成绩表，并协助批改。'
      : '请结合我附带的资料与上下文开始共创。';
    await actions.sendTurn?.({
      content: trimmed || defaultPrompt,
      contextPills,
      activeSkill,
      uploads,
      dojoId: activeProject?.dojoId ?? null,
    });
  };

  const handleStop = () => {
    void actions.stopGeneration?.();
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (trigger) {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        const total = popoverPickRef.current.count;
        if (total > 0) setPopoverIndex((i) => (i + 1) % total);
        return;
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault();
        const total = popoverPickRef.current.count;
        if (total > 0) setPopoverIndex((i) => (i - 1 + total) % total);
        return;
      }
      if (event.key === 'Tab' || (event.key === 'Enter' && !imeGuardRef.current.shouldBlockSubmitKey(event))) {
        event.preventDefault();
        popoverPickRef.current.pick(popoverIndex);
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setTrigger(null);
        return;
      }
    }

    if (event.key === 'Backspace' && promptText === '' && activeSkill) {
      event.preventDefault();
      actions.setActiveSkill?.(null);
      return;
    }

    if (event.key === 'Enter') {
      if (imeGuardRef.current.shouldBlockSubmitKey(event)) {
        return;
      }
      if (event.shiftKey) {
        return;
      }
      if (isStreaming && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        void handleSubmit(true);
        return;
      }
      if (isMobileTouch && !event.metaKey && !event.ctrlKey) {
        return;
      }
      if (!isStreaming) {
        event.preventDefault();
        void handleSubmit(false);
      }
    }
  };

  const handlePaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = event.clipboardData?.items;
    if (items) {
      const imageFiles: File[] = [];
      for (const item of Array.from(items)) {
        if (item.type.startsWith('image/')) {
          const blob = item.getAsFile();
          if (blob) {
            const stamp = new Date().toISOString().replace(/[-:T.]/g, '').slice(0, 14);
            imageFiles.push(new File([blob], `paste-${stamp}.png`, { type: blob.type || 'image/png' }));
          }
        }
      }
      if (imageFiles.length > 0) {
        event.preventDefault();
        void handleUploadFiles(imageFiles);
        return;
      }
    }

    const pastedText = event.clipboardData?.getData('text/plain') || '';
    const lineCount = pastedText.split('\n').length;
    if (pastedText.length >= PASTE_ATTACHMENT_CHAR_THRESHOLD || lineCount > 150) {
      event.preventDefault();
      const file = new File([pastedText], `粘贴的文本片段 (${lineCount} 行).txt`, {
        type: 'text/plain;charset=utf-8',
      });
      const tempId = `paste_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
      const ac = new AbortController();
      actions.addUploadCard?.({
        id: tempId,
        name: file.name,
        size: file.size,
        mimeType: 'text/plain',
        progress: 35,
        state: 'uploading',
        pastedFullText: pastedText,
        abort: () => ac.abort(),
      });
      const form = new FormData();
      form.append('file', file);
      form.append('title', file.name.replace(/\.[^.]+$/, ''));
      form.append('stageOnly', '1');
      if (activeProject?.dojoId) form.append('dojoId', String(activeProject.dojoId));
      void api<AnyRecord>('/materials', { method: 'POST', body: form, signal: ac.signal })
        .then((res) => {
          const mat = res?.material || res;
          actions.updateUploadCard?.(tempId, {
            materialId: mat?.id ? String(mat.id) : undefined,
            state: 'indexing',
            progress: 100,
          });
        })
        .catch((err) => {
          if (ac.signal.aborted) return;
          actions.updateUploadCard?.(tempId, {
            state: 'error',
            error: err instanceof Error ? err.message : '粘贴附件上传失败',
          });
        });
    }
  };

  const handleSavePendingEdit = async (turn: PendingTurnItem) => {
    const trimmed = editingPendingText.trim();
    setEditingPendingJobId(null);
    if (!trimmed || trimmed === turn.content) return;
    if (typeof actions.updatePendingTurn === 'function') {
      await actions.updatePendingTurn(turn.jobId, trimmed, turn.revision);
    } else {
      await api(`/jobs/${id(turn.jobId)}/input`, {
        method: 'PATCH',
        body: { content: trimmed, expectedRevision: turn.revision },
      }).catch(() => {});
    }
  };

  const handleWithdrawPending = async (jobId: string) => {
    if (typeof actions.withdrawPendingTurn === 'function') {
      await actions.withdrawPendingTurn(jobId);
    } else {
      await api(`/jobs/${id(jobId)}`, { method: 'DELETE' }).catch(() => {});
    }
  };

  const hasTopRail = uploads.length > 0 || contextPills.length > 0 || pendingTurns.length > 0;

  return (
    <div className={`v4-composer-dock ${className}`.trim()} data-testid="chatgpt-composer-dock">
      {connectionHealth === 'reconnecting' && (
        <div
          role="status"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 6,
            height: 28,
            marginBottom: 6,
            borderRadius: 9999,
            background: 'rgba(181, 71, 8, 0.1)',
            color: 'var(--cgpt-status-warn)',
            fontSize: 12.5,
          }}
        >
          <WifiOff size={13} />
          <span>网络连接波动，正在携带断点游标无缝恢复实时流…</span>
        </div>
      )}

      {localError && (
        <div
          role="alert"
          style={{
            marginBottom: 6,
            padding: '6px 12px',
            borderRadius: 10,
            background: 'rgba(217, 45, 32, 0.08)',
            color: 'var(--cgpt-status-danger)',
            fontSize: 12.5,
          }}
        >
          {localError}
        </div>
      )}

      <div style={{ position: 'relative' }}>
        {trigger && (
          <MentionSkillPopover
            mode={trigger.kind}
            query={trigger.query}
            activeIndex={popoverIndex}
            projects={projects}
            activeProject={activeProject}
            materials={materials}
            installedSkills={skills}
            onHoverIndex={setPopoverIndex}
            onSelectMention={handleSelectMention}
            onSelectSkill={handleSelectSkill}
            onItemsCountChange={(count, pick) => {
              popoverPickRef.current = { count, pick };
            }}
          />
        )}

        <div className="v4-composer-pod" data-testid="chatgpt-composer-pod">
          {hasTopRail && (
            <div className="v4-composer-top-rail" data-testid="composer-top-rail">
              {uploads.map((upload) =>
                upload.thumbnailUrl ? (
                  <div
                    key={upload.id}
                    style={{
                      position: 'relative',
                      width: 56,
                      height: 56,
                      borderRadius: 10,
                      overflow: 'hidden',
                      border: '1px solid var(--cgpt-border-default)',
                      flexShrink: 0,
                    }}
                  >
                    <img
                      src={upload.thumbnailUrl}
                      alt={upload.name}
                      style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                    />
                    <button
                      type="button"
                      aria-label={`移除 ${upload.name}`}
                      onClick={() => {
                        upload.abort?.();
                        actions.removeUploadCard?.(upload.id);
                      }}
                      style={{
                        position: 'absolute',
                        top: 2,
                        right: 2,
                        width: 18,
                        height: 18,
                        borderRadius: 9999,
                        border: 'none',
                        background: 'rgba(0,0,0,0.65)',
                        color: '#fff',
                        display: 'inline-flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        cursor: 'pointer',
                      }}
                    >
                      <X size={11} />
                    </button>
                  </div>
                ) : (
                  <div
                    key={upload.id}
                    className="v4-upload-card"
                    data-testid="composer-upload-chip"
                    data-grading-kind={upload.gradingKind || undefined}
                    style={upload.summaryLabel ? { maxWidth: 268 } : undefined}
                  >
                    <div style={{ flexShrink: 0 }}>
                      {upload.state === 'uploading' ? (
                        <CircularProgressRing progress={upload.progress} />
                      ) : upload.gradingKind === 'gradebook_sheet' || isSpreadsheetUploadFilename(upload.name) ? (
                        <FileSpreadsheet size={18} style={{ color: 'var(--cgpt-accent-brand)' }} />
                      ) : upload.isArchive || upload.gradingKind === 'student_submissions_archive' ? (
                        <FileArchive size={18} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                      ) : /\.(c|h|cpp|py|sh|js|ts|rs|go)$/i.test(upload.name) ? (
                        <FileCode2 size={18} style={{ color: 'var(--cgpt-accent-brand)' }} />
                      ) : (
                        <FileText size={18} style={{ color: 'var(--cgpt-text-secondary)' }} />
                      )}
                    </div>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div
                        title={upload.name}
                        style={{
                          fontSize: 12.5,
                          fontWeight: 500,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {upload.name}
                      </div>
                      <div
                        style={{
                          fontSize: 11,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          color:
                            upload.state === 'error'
                              ? 'var(--cgpt-status-danger)'
                              : upload.gradingKind === 'student_submissions_archive' ||
                                  upload.gradingKind === 'gradebook_sheet'
                                ? 'var(--cgpt-accent-brand)'
                                : 'var(--cgpt-text-tertiary)',
                        }}
                      >
                        {upload.state === 'uploading'
                          ? `上传中 ${upload.progress ?? 0}%`
                          : upload.state === 'indexing'
                            ? '后台解析中（可直接发问）'
                            : upload.state === 'error'
                              ? upload.error || '上传失败'
                              : upload.summaryLabel
                                ? upload.summaryLabel
                                : upload.archiveTree?.length
                                  ? `已拆解 ${upload.archiveTree.length} 个文件`
                                  : '已就绪'}
                      </div>
                    </div>
                    {upload.pastedFullText && (
                      <button
                        type="button"
                        title="展开回输入框"
                        style={{
                          border: 'none',
                          background: 'transparent',
                          color: 'var(--cgpt-tool-pill-fg)',
                          fontSize: 11,
                          cursor: 'pointer',
                          padding: 0,
                          flexShrink: 0,
                        }}
                        onClick={() => {
                          actions.setPromptText?.(
                            `${promptText}${promptText ? '\n' : ''}${upload.pastedFullText}`,
                          );
                          actions.removeUploadCard?.(upload.id);
                        }}
                      >
                        展开
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label={`移除 ${upload.name}`}
                      onClick={() => {
                        upload.abort?.();
                        actions.removeUploadCard?.(upload.id);
                      }}
                      style={{
                        border: 'none',
                        background: 'transparent',
                        color: 'var(--cgpt-text-tertiary)',
                        cursor: 'pointer',
                        padding: 2,
                        display: 'inline-flex',
                      }}
                    >
                      <X size={13} />
                    </button>
                  </div>
                ),
              )}

              {contextPills.map((pill) => (
                <div
                  key={`${pill.kind}:${pill.id}`}
                  className="v4-context-pill"
                  data-testid={`context-pill-${pill.kind}`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      if (pill.kind === 'material' || pill.kind === 'library-item') {
                        actions.openCanvas?.({
                          kind: 'material',
                          material: {
                            kind: pill.kind === 'library-item' ? 'library' : 'material',
                            id: pill.id,
                            title: pill.label,
                            raw: pill.raw,
                          },
                        });
                      }
                    }}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 5,
                      border: 'none',
                      background: 'transparent',
                      color: 'inherit',
                      font: 'inherit',
                      padding: 0,
                      cursor: pill.kind === 'material' || pill.kind === 'library-item' ? 'pointer' : 'default',
                    }}
                  >
                    {pill.kind === 'standard' ? (
                      <Lock size={12} style={{ color: 'var(--cgpt-status-warn)' }} />
                    ) : pill.kind === 'library-item' ? (
                      <BookOpen size={12} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                    ) : pill.kind === 'course' || pill.kind === 'module' ? (
                      <Folder size={12} style={{ color: 'var(--cgpt-accent-brand)' }} />
                    ) : (
                      <Paperclip size={12} style={{ color: 'var(--cgpt-text-secondary)' }} />
                    )}
                    <span>{pill.label}</span>
                    {pill.kind === 'library-item' && (
                      <span style={{ fontSize: 10.5, color: 'var(--cgpt-tool-pill-fg)' }}>素材库</span>
                    )}
                  </button>
                  <button
                    type="button"
                    aria-label={`移除引用 ${pill.label}`}
                    onClick={() => actions.removeContextPill?.(pill.kind, pill.id)}
                    style={{
                      border: 'none',
                      background: 'transparent',
                      color: 'var(--cgpt-text-tertiary)',
                      cursor: 'pointer',
                      padding: 0,
                      display: 'inline-flex',
                    }}
                  >
                    <X size={12} />
                  </button>
                </div>
              ))}

              {pendingTurns.slice(0, MAX_PENDING_TURNS).map((turn) => (
                <div
                  key={turn.jobId}
                  className="v4-context-pill"
                  data-testid="pending-turn-pill"
                  style={{ borderColor: 'var(--cgpt-tool-pill-fg)', background: 'var(--cgpt-tool-pill-bg)' }}
                >
                  <Clock size={12} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                  {editingPendingJobId === turn.jobId ? (
                    <input
                      type="text"
                      value={editingPendingText}
                      autoFocus
                      onChange={(e) => setEditingPendingText(e.target.value)}
                      onBlur={() => void handleSavePendingEdit(turn)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          void handleSavePendingEdit(turn);
                        } else if (e.key === 'Escape') {
                          e.preventDefault();
                          setEditingPendingJobId(null);
                        }
                      }}
                      style={{
                        width: 140,
                        border: 'none',
                        background: 'transparent',
                        color: 'var(--cgpt-text-primary)',
                        fontSize: 12,
                        outline: 'none',
                      }}
                    />
                  ) : (
                    <button
                      type="button"
                      title="点击原地修改待发补充"
                      onClick={() => {
                        setEditingPendingJobId(turn.jobId);
                        setEditingPendingText(turn.content);
                      }}
                      style={{
                        border: 'none',
                        background: 'transparent',
                        color: 'var(--cgpt-tool-pill-fg)',
                        font: '500 12px var(--cgpt-font-sans)',
                        maxWidth: 160,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        cursor: 'pointer',
                        padding: 0,
                      }}
                    >
                      待发：{turn.content}
                    </button>
                  )}
                  <button
                    type="button"
                    aria-label="撤回待发补充"
                    onClick={() => void handleWithdrawPending(turn.jobId)}
                    style={{
                      border: 'none',
                      background: 'transparent',
                      color: 'var(--cgpt-tool-pill-fg)',
                      cursor: 'pointer',
                      padding: 0,
                      display: 'inline-flex',
                    }}
                  >
                    <X size={12} />
                  </button>
                </div>
              ))}
            </div>
          )}

          <textarea
            ref={textareaRef}
            id="workbench-prompt"
            className="v4-composer-textarea"
            aria-label="向玄甲 AI 共创助手输入要求"
            placeholder={effectivePlaceholder}
            rows={1}
            value={promptText}
            onCompositionStart={imeGuardRef.current.onCompositionStart}
            onCompositionEnd={imeGuardRef.current.onCompositionEnd}
            onChange={(e) => handleTextChange(e.target.value, e.target.selectionStart ?? e.target.value.length)}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
          />

          <div className="v4-composer-bottom-bar">
            <div className="v4-composer-left-tools">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                hidden
                accept=".pdf,.ppt,.pptx,.doc,.docx,.md,.txt,.xls,.xlsx,.csv,.json,.ipynb,.png,.jpg,.jpeg,.webp,.gif,.c,.h,.cpp,.hpp,.py,.rs,.go,.js,.ts,.sh,.sql,.yaml,.yml,.zip,.tar.gz,.tgz,.7z,.rar,Makefile,Dockerfile"
                onChange={(e) => {
                  const list = e.target.files ? [...e.target.files] : [];
                  e.target.value = '';
                  if (list.length) void handleUploadFiles(list);
                }}
              />

              <div ref={plusMenuRef} style={{ position: 'relative' }}>
                <button
                  type="button"
                  className="v4-icon-btn"
                  data-testid="composer-plus-btn"
                  style={{ width: 32, height: 32, borderRadius: 9999 }}
                  aria-label="添加附件、引用或技能"
                  aria-haspopup="menu"
                  aria-expanded={plusMenuOpen}
                  onClick={() => setPlusMenuOpen((v) => !v)}
                >
                  <Plus size={18} />
                </button>

                {plusMenuOpen && (
                  <div
                    className="v4-popover-menu"
                    role="menu"
                    style={{ position: 'absolute', bottom: 38, left: 0, width: 244 }}
                  >
                    <button
                      type="button"
                      className="v4-menu-item"
                      role="menuitem"
                      onClick={() => {
                        setPlusMenuOpen(false);
                        fileInputRef.current?.click();
                      }}
                    >
                      <Upload size={15} />
                      <span>上传作业包 / 成绩表 / 教学资料</span>
                    </button>
                    <button
                      type="button"
                      className="v4-menu-item"
                      role="menuitem"
                      onClick={() => {
                        setPlusMenuOpen(false);
                        const next = promptText ? `${promptText} @` : '@';
                        handleTextChange(next, next.length);
                        textareaRef.current?.focus();
                      }}
                    >
                      <BookOpen size={15} />
                      <span>引用课程资料与跨课素材 (@)</span>
                    </button>
                    <button
                      type="button"
                      className="v4-menu-item"
                      role="menuitem"
                      onClick={() => {
                        setPlusMenuOpen(false);
                        const demoSkill = CORE_TEACHING_SKILLS.find((s) => s.id === 'simulation');
                        if (demoSkill) {
                          actions.setActiveSkill?.(demoSkill);
                          if (!promptText.trim()) {
                            actions.setPromptText?.('请制作一个可交互的三维/动态教学演示，主题：');
                          }
                        }
                        textareaRef.current?.focus();
                      }}
                    >
                      <PlayCircle size={15} style={{ color: 'var(--cgpt-accent-brand)' }} />
                      <span>制作互动演示 / 3D 仿真</span>
                    </button>
                    <button
                      type="button"
                      className="v4-menu-item"
                      role="menuitem"
                      onClick={() => {
                        setPlusMenuOpen(false);
                        const next = promptText ? `${promptText} /` : '/';
                        handleTextChange(next, next.length);
                        textareaRef.current?.focus();
                      }}
                    >
                      <WandSparkles size={15} />
                      <span>启用教学技能 (/)</span>
                    </button>
                  </div>
                )}
              </div>

              {activeSkill ? (
                <button
                  type="button"
                  className="v4-tool-pill-active"
                  data-testid="composer-active-skill-pill"
                  title="点击取消当前教学技能（输入框为空按 Backspace 亦可移除）"
                  onClick={() => actions.setActiveSkill?.(null)}
                >
                  <span>{activeSkill.label}</span>
                  <X size={12} />
                </button>
              ) : (
                <button
                  type="button"
                  className="v4-composer-quick-demo-btn"
                  data-testid="composer-quick-demo-btn"
                  title="一键进入互动演示 / 3D 仿真制作模式"
                  onClick={() => {
                    const demoSkill = CORE_TEACHING_SKILLS.find((s) => s.id === 'simulation');
                    if (demoSkill) {
                      actions.setActiveSkill?.(demoSkill);
                      if (!promptText.trim()) {
                        actions.setPromptText?.('请制作一个可交互的三维/动态教学演示，主题：');
                      }
                    }
                    textareaRef.current?.focus();
                  }}
                >
                  <PlayCircle size={13.5} style={{ color: 'var(--cgpt-accent-brand)' }} />
                  <span>互动演示</span>
                </button>
              )}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              {isStreaming && promptText.trim() && (
                <button
                  type="button"
                  className="v4-pill-btn"
                  style={{ height: 28, fontSize: 12, padding: '0 10px' }}
                  title="在当前生成结束后自动追发（⌘/Ctrl+Enter）"
                  onClick={() => void handleSubmit(true)}
                >
                  <span>排队补充</span>
                </button>
              )}

              {isStreaming ? (
                <button
                  type="button"
                  className="v4-send-circle-btn"
                  data-testid="composer-stop-btn"
                  aria-label="停止生成"
                  title="停止生成（保留已输出内容）"
                  onClick={handleStop}
                >
                  <span className="v4-stop-square" aria-hidden="true" />
                </button>
              ) : (
                <button
                  type="button"
                  className="v4-send-circle-btn"
                  data-testid="composer-send-btn"
                  aria-label="发送消息"
                  title="发送（Enter）"
                  disabled={!canSend}
                  onClick={() => void handleSubmit(false)}
                >
                  <ArrowUp size={17} />
                </button>
              )}
            </div>
          </div>
        </div>
      </div>

      {!isEmptyLanding && (
        <div
          style={{
            marginTop: 6,
            textAlign: 'center',
            fontSize: 11.5,
            color: 'var(--cgpt-text-tertiary)',
          }}
        >
          AI 生成内容请在发布前复核
        </div>
      )}

      {draggingOver && (
        <div className="v4-dropzone-scrim" data-testid="composer-dropzone-overlay">
          <div className="v4-dropzone-card">
            <Upload size={28} style={{ color: 'var(--cgpt-accent-brand)', marginBottom: 8 }} />
            <div style={{ fontSize: 16, fontWeight: 600 }}>松开鼠标即可添加到当前对话</div>
            <div style={{ marginTop: 4, fontSize: 13, color: 'var(--cgpt-text-secondary)' }}>
              支持学生作业压缩包 (.zip / .tar.gz / .7z / .rar)、成绩表 (.xls / .xlsx / .csv) 及讲义源码
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
