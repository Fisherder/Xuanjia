import React, { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, FileCode2, Lock, Pencil, Terminal } from 'lucide-react';
import type { StreamingPatchSession } from '../../../core/store/canvas-engine';
import { MarkdownProse } from '../../stream/MarkdownProse';
import type {
  AnyRecord,
  CanvasSelectionAnchor,
  CanvasViewMode,
  EditableVirtualFile,
  PreviewLensMode,
} from '../../shared/v4-types';

export interface CodingPluginProps {
  artifact: AnyRecord;
  viewMode: CanvasViewMode;
  previewLens: PreviewLensMode;
  studentPreviewData: AnyRecord | null;
  virtualFiles: EditableVirtualFile[];
  activeFilePath: string;
  isReadonly: boolean;
  streamingPatch: StreamingPatchSession | null;
  onSelectFile: (path: string) => void;
  onChangeFileContent: (path: string, nextContent: string) => void;
  onSelectionDetected: (anchor: CanvasSelectionAnchor) => void;
}

export function SingleCapsuleFileCodeEditor({
  virtualFiles,
  activeFilePath,
  isReadonly,
  streamingPatch,
  badgeText,
  onSelectFile,
  onChangeFileContent,
  onSelectionDetected,
}: {
  virtualFiles: EditableVirtualFile[];
  activeFilePath: string;
  isReadonly: boolean;
  streamingPatch: StreamingPatchSession | null;
  badgeText?: string;
  onSelectFile: (path: string) => void;
  onChangeFileContent: (path: string, nextContent: string) => void;
  onSelectionDetected: (anchor: CanvasSelectionAnchor) => void;
}) {
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [directEditMode, setDirectEditMode] = useState(false);
  const dropdownRef = useRef<HTMLDivElement | null>(null);
  const surfaceRef = useRef<HTMLDivElement | null>(null);

  const activeFile =
    virtualFiles.find((f) => f.path === activeFilePath) || virtualFiles[0] || {
      path: 'safe_copy.c',
      label: 'safe_copy.c',
      language: 'c',
      content: '',
    };

  useEffect(() => {
    if (!dropdownOpen) return;
    const closeOutside = (e: Event) => {
      if (dropdownRef.current && !e.composedPath().includes(dropdownRef.current)) {
        setDropdownOpen(false);
      }
    };
    document.addEventListener('pointerdown', closeOutside, true);
    return () => document.removeEventListener('pointerdown', closeOutside, true);
  }, [dropdownOpen]);

  const handleDomLineSelection = () => {
    const surface = surfaceRef.current;
    if (!surface) return;
    const root = surface.getRootNode() as ShadowRoot | Document;
    const sel =
      (root as AnyRecord).getSelection?.() ||
      window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return;
    const range = sel.getRangeAt(0);
    const selectedText = sel.toString();
    if (!selectedText.trim()) return;

    const findLineNo = (node: Node | null): number | null => {
      let curr: Node | null = node;
      while (curr && curr !== surface) {
        if (curr instanceof HTMLElement && curr.dataset.lineNumber) {
          return Number(curr.dataset.lineNumber);
        }
        curr = curr.parentNode;
      }
      return null;
    };

    const startLine = findLineNo(range.startContainer) ?? 1;
    const endLine = findLineNo(range.endContainer) ?? startLine;
    const minLine = Math.min(startLine, endLine);
    const maxLine = Math.max(startLine, endLine);
    const lines = activeFile.content.split('\n');
    const rect = range.getBoundingClientRect();

    setTimeout(() => {
      onSelectionDetected({
        filePath: activeFile.path,
        startLine: minLine,
        endLine: maxLine,
        selectedText,
        prefixContext: lines.slice(Math.max(0, minLine - 4), minLine - 1),
        suffixContext: lines.slice(maxLine, maxLine + 3),
        rect: {
          top: rect.top,
          left: rect.left,
          bottom: rect.bottom,
          width: rect.width,
        },
      });
    }, 40);
  };

  const lines = activeFile.content.split('\n');
  const isPatchingThisFile = Boolean(streamingPatch && streamingPatch.filePath === activeFile.path);

  return (
    <div
      ref={surfaceRef}
      className="v4-code-surface"
      data-testid="canvas-code-editor"
      onMouseUp={handleDomLineSelection}
      onKeyUp={handleDomLineSelection}
    >
      <div className="v4-file-dropdown-bar" ref={dropdownRef}>
        <div style={{ position: 'relative' }}>
          <button
            type="button"
            className="v4-pill-btn"
            data-testid="canvas-file-capsule-dropdown"
            aria-haspopup="menu"
            aria-expanded={dropdownOpen}
            style={{ height: 30, fontSize: 12.5 }}
            onClick={() => setDropdownOpen((v) => !v)}
          >
            {activeFile.isPrivate ? (
              <Lock size={12} style={{ color: 'var(--cgpt-status-warn)' }} />
            ) : (
              <FileCode2 size={13} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
            )}
            <span>{activeFile.label}</span>
            <ChevronDown size={13} />
          </button>

          {dropdownOpen && (
            <div
              className="v4-popover-menu"
              role="menu"
              style={{ position: 'absolute', top: 34, left: 0, width: 256, maxHeight: 260, overflowY: 'auto' }}
            >
              {virtualFiles.map((vf) => (
                <button
                  key={vf.path}
                  type="button"
                  className="v4-menu-item"
                  role="menuitem"
                  onClick={() => {
                    setDropdownOpen(false);
                    onSelectFile(vf.path);
                  }}
                >
                  {vf.isPrivate ? (
                    <Lock size={13} style={{ color: 'var(--cgpt-status-warn)', flexShrink: 0 }} />
                  ) : (
                    <FileCode2 size={13} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                  )}
                  <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {vf.label}
                  </span>
                  {vf.isPrivate && (
                    <span style={{ fontSize: 10.5, color: 'var(--cgpt-status-warn)' }}>私有</span>
                  )}
                  {vf.path === activeFile.path && <Check size={13} />}
                </button>
              ))}
            </div>
          )}
        </div>

        {badgeText && (
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              height: 26,
              padding: '0 9px',
              borderRadius: 9999,
              background: 'var(--cgpt-bg-elevated)',
              border: '1px solid var(--cgpt-border-subtle)',
              fontSize: 11.5,
              color: 'var(--cgpt-text-secondary)',
            }}
          >
            {badgeText}
          </span>
        )}

        {!isReadonly && !isPatchingThisFile && (
          <button
            type="button"
            className={`v4-pill-btn ${directEditMode ? 'is-primary' : ''}`}
            style={{ height: 26, fontSize: 11.5, padding: '0 9px' }}
            onClick={() => setDirectEditMode((v) => !v)}
          >
            <Pencil size={11} />
            <span>{directEditMode ? '完成直编' : '直接编辑'}</span>
          </button>
        )}
      </div>

      {isPatchingThisFile && streamingPatch ? (
        <div style={{ position: 'relative', padding: '8px 0 80px' }}>
          {!streamingPatch.isComplete && <div className="v4-emerald-sweep-band" />}
          {streamingPatch.headLines.map((line, i) => (
            <div key={`h_${i}`} className="v4-code-line" data-line-number={i + 1}>
              <span className="v4-code-line-no">{i + 1}</span>
              <span>{line || ' '}</span>
            </div>
          ))}
          {streamingPatch.diffHunks.map((hunk) =>
            hunk.lines.map((line, idx) => (
              <div
                key={`${hunk.id}_${idx}`}
                className={`v4-code-line ${
                  hunk.type === 'add'
                    ? 'cgpt-diff-line-add'
                    : hunk.type === 'del'
                      ? 'cgpt-diff-line-del'
                      : ''
                }`}
                data-line-number={hunk.startLineNo + idx}
              >
                <span className="v4-code-line-no">
                  {hunk.type === 'add' ? '+' : hunk.type === 'del' ? '−' : hunk.startLineNo + idx}
                </span>
                <span>{line || ' '}</span>
              </div>
            )),
          )}
          {streamingPatch.tailLines.map((line, i) => {
            const lineNo =
              streamingPatch.headLines.length + streamingPatch.originalTargetLines.length + i + 1;
            return (
              <div key={`t_${i}`} className="v4-code-line" data-line-number={lineNo}>
                <span className="v4-code-line-no">{lineNo}</span>
                <span>{line || ' '}</span>
              </div>
            );
          })}
        </div>
      ) : directEditMode && !isReadonly ? (
        <textarea
          aria-label={`编辑源码 ${activeFile.label}`}
          spellCheck={false}
          value={activeFile.content}
          onChange={(e) => onChangeFileContent(activeFile.path, e.target.value)}
          style={{
            width: '100%',
            minHeight: 'calc(100% - 56px)',
            padding: '10px 20px 80px',
            border: 'none',
            background: 'transparent',
            color: 'var(--cgpt-text-primary)',
            font: '13.5px/1.55 var(--cgpt-font-mono)',
            resize: 'none',
            outline: 'none',
            boxSizing: 'border-box',
          }}
        />
      ) : (
        <div style={{ padding: '8px 0 80px' }}>
          {lines.map((line, idx) => (
            <div key={idx} className="v4-code-line" data-line-number={idx + 1}>
              <span className="v4-code-line-no">{idx + 1}</span>
              <span>{line || ' '}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function CodingPlugin({
  artifact,
  viewMode,
  previewLens,
  studentPreviewData,
  virtualFiles,
  activeFilePath,
  isReadonly,
  streamingPatch,
  onSelectFile,
  onChangeFileContent,
  onSelectionDetected,
}: CodingPluginProps) {
  if (viewMode === 'preview') {
    const rev = artifact?.revision?.content ?? artifact?.content ?? {};
    const statement =
      previewLens === 'student' && studentPreviewData?.statement
        ? String(studentPreviewData.statement)
        : String(
            rev?.statement ||
              rev?.description ||
              virtualFiles.find((f) => f.path === 'README.md')?.content ||
              '',
          );
    const refSolution = virtualFiles.find((f) => f.path.includes('privateSolution') || f.isPrivate);

    return (
      <div style={{ flex: 1, overflowY: 'auto', padding: '22px 28px 80px' }}>
        <div style={{ maxWidth: 680, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '12px 16px',
              borderRadius: 12,
              background: 'var(--cgpt-bg-sidebar)',
              border: '1px solid var(--cgpt-border-subtle)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13.5, fontWeight: 500 }}>
              <Terminal size={16} style={{ color: 'var(--cgpt-accent-brand)' }} />
              <span>学生 VS Code 编号工作区 · 标准命令契约</span>
            </div>
            <div style={{ display: 'flex', gap: 6 }}>
              <code style={{ padding: '2px 8px', borderRadius: 6, background: 'var(--cgpt-bg-elevated)', fontSize: 12 }}>
                make check
              </code>
              <code style={{ padding: '2px 8px', borderRadius: 6, background: 'var(--cgpt-bg-elevated)', fontSize: 12 }}>
                make submit
              </code>
            </div>
          </div>

          <MarkdownProse content={statement || `### ${artifact.title}\n\n请完成工作区中的安全编码实现并运行 \`make check\` 与 \`make submit\`。`} />

          {previewLens === 'teacher' && refSolution && (
            <div
              style={{
                padding: 14,
                borderRadius: 12,
                border: '1px solid var(--cgpt-border-default)',
                background: 'var(--cgpt-bg-sidebar)',
              }}
            >
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                👩‍🏫 教师透视 · 私有判题/参考实现（学生实机物理剥离）
              </div>
              <pre className="v4-code-pre" style={{ borderRadius: 8, background: 'var(--cgpt-code-bg)' }}>
                <code>{refSolution.content}</code>
              </pre>
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <SingleCapsuleFileCodeEditor
      virtualFiles={virtualFiles}
      activeFilePath={activeFilePath}
      isReadonly={isReadonly}
      streamingPatch={streamingPatch}
      badgeText="🔒 coding 规范 · make check / make submit"
      onSelectFile={onSelectFile}
      onChangeFileContent={onChangeFileContent}
      onSelectionDetected={onSelectionDetected}
    />
  );
}
