import React from 'react';
import { HelpCircle, Monitor, Play, ShieldCheck, Terminal } from 'lucide-react';
import type { StreamingPatchSession } from '../../../core/store/canvas-engine';
import { MarkdownProse } from '../../stream/MarkdownProse';
import type {
  AnyRecord,
  CanvasSelectionAnchor,
  CanvasViewMode,
  EditableVirtualFile,
  PreviewLensMode,
} from '../../shared/v4-types';
import { SingleCapsuleFileCodeEditor } from './CodingPlugin';

export interface ContainerLabPluginProps {
  artifact: AnyRecord;
  viewMode: CanvasViewMode;
  previewLens: PreviewLensMode;
  previewUrl: string | null;
  studentPreviewData: AnyRecord | null;
  virtualFiles: EditableVirtualFile[];
  activeFilePath: string;
  isReadonly: boolean;
  streamingPatch: StreamingPatchSession | null;
  onSelectFile: (path: string) => void;
  onChangeFileContent: (path: string, nextContent: string) => void;
  onSelectionDetected: (anchor: CanvasSelectionAnchor) => void;
  onLaunchPreview: () => void;
}

function runtimeProfileMeta(artifact: AnyRecord): { kind: 'win2k' | 'win11' | 'linux'; label: string } {
  const rev = artifact?.revision?.content ?? artifact?.content ?? {};
  const env = String(
    rev?.runtimeEnvironment || rev?.runtimeContract?.profile || artifact?.runtimeEnvironment || 'linux',
  ).toLowerCase();
  if (env === 'windows2000') return { kind: 'win2k', label: 'Windows 2000 (OllyDbg)' };
  if (env === 'windows') return { kind: 'win11', label: 'Windows 11 桌面容器' };
  return { kind: 'linux', label: 'Linux Docker/Kata 隔离靶机' };
}

export function ContainerLabPlugin({
  artifact,
  viewMode,
  previewLens,
  previewUrl,
  studentPreviewData,
  virtualFiles,
  activeFilePath,
  isReadonly,
  streamingPatch,
  onSelectFile,
  onChangeFileContent,
  onSelectionDetected,
  onLaunchPreview,
}: ContainerLabPluginProps) {
  if (viewMode === 'preview') {
    if (previewUrl) {
      return (
        <iframe
          className="cgpt-preview-frame"
          title={`实训仿真预览：${artifact.title}`}
          src={previewUrl}
          allow="fullscreen; clipboard-write"
          referrerPolicy="same-origin"
          style={{ width: '100%', flex: 1, border: 'none', background: '#fff' }}
        />
      );
    }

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
    const hints: string[] = Array.isArray(studentPreviewData?.publicHints)
      ? studentPreviewData.publicHints
      : Array.isArray(rev?.publicHints)
        ? rev.publicHints
        : [];
    const exploitFile = virtualFiles.find((f) => f.isPrivate);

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
              {runtimeProfileMeta(artifact).kind === 'linux' ? (
                <Terminal size={16} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
              ) : (
                <Monitor size={16} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
              )}
              <span>{runtimeProfileMeta(artifact).label}</span>
            </div>
            <button type="button" className="v4-pill-btn" style={{ height: 28, fontSize: 12 }} onClick={onLaunchPreview}>
              <Play size={12} />
              <span>启动交互预览</span>
            </button>
          </div>

          <MarkdownProse content={statement || `### ${artifact.title}\n\n在隔离实训容器中完成目标分析与漏洞验证，捕获动态 Flag。`} />

          {hints.length > 0 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, fontWeight: 600 }}>
                <HelpCircle size={14} style={{ color: 'var(--cgpt-tool-pill-fg)' }} />
                <span>公开渐进提示（L1–L{hints.length}）</span>
              </div>
              {hints.map((hint, idx) => (
                <details
                  key={idx}
                  style={{
                    padding: '8px 12px',
                    borderRadius: 10,
                    border: '1px solid var(--cgpt-border-subtle)',
                    background: 'var(--cgpt-bg-elevated)',
                    fontSize: 13,
                  }}
                >
                  <summary style={{ cursor: 'pointer', fontWeight: 500 }}>第 {idx + 1} 级提示</summary>
                  <p style={{ margin: '6px 0 0', color: 'var(--cgpt-text-secondary)' }}>{hint}</p>
                </details>
              ))}
            </div>
          )}

          {previewLens === 'teacher' && exploitFile && (
            <div
              style={{
                padding: 14,
                borderRadius: 12,
                border: '1px solid var(--cgpt-border-default)',
                background: 'var(--cgpt-bg-sidebar)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                <ShieldCheck size={14} strokeWidth={1.75} style={{ color: 'var(--cgpt-accent-brand)' }} />
                <span>教师透视 · 私有判题器/利用解（学生实机物理隔离）</span>
              </div>
              <pre className="v4-code-pre" style={{ borderRadius: 8, background: 'var(--cgpt-code-bg)' }}>
                <code>{exploitFile.content}</code>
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
      badgeText={runtimeProfileMeta(artifact).label}
      onSelectFile={onSelectFile}
      onChangeFileContent={onChangeFileContent}
      onSelectionDetected={onSelectionDetected}
    />
  );
}
