import { useEffect, useMemo, useRef, useState } from 'react';
import { diffLines } from 'diff';
import {
  Eye,
  FileText,
  X,
  ExternalLink,
  Play,
  Search,
  RotateCcw,
  ArrowLeft,
  ArrowUp,
  Maximize2,
  Minimize2,
  MousePointer2,
  RefreshCw,
  LoaderCircle,
  Copy,
  Check,
  Download,
  Star,
} from 'lucide-react';
import { useWorkbench } from '../core/context';
import { api, id } from '../core/api';
import { useFavorites } from '../core/favorites';
import { isGeneratedCourseware } from '../core/teaching-projects';
import { dateLabel, type Artifact, type Data, typeLabels } from '../core/types';
import { Button, IconButton, Empty, Status, Dialog } from '../components/ui';

const singlePageNotes = String.raw`第\s*[1-9]\d{0,2}\s*页(?:的)?\s*(?:原有|原|旧|现有)?(?:讲者备注|演讲备注|演讲稿|讲稿)`;
const editNotes = '(?:改写|重写|重新撰写|重新写|补写|润色|缩短|缩减|改短|精简|压缩|浓缩|简化|校对|修改|修订|优化|调整)';
const notesInstruction = new RegExp(
  String.raw`^\s*(?:请\s*)?(?:只|仅)?\s*(?:根据本页(?:可见文字|内容)\s*)?` +
    String.raw`(?:${editNotes}\s*${singlePageNotes}|(?:把|将)?\s*${singlePageNotes}\s*(?:请\s*)?(?:${editNotes}|改成|改为))`,
);

function contentSource(artifact: Artifact): string {
  const content = artifact.revision?.content;
  if (typeof content === 'string') return content;
  return JSON.stringify(content || {}, null, 2);
}
function artifactDownloadExt(artifact: Artifact, source: string): string {
  const trimmed = source.trimStart().toLowerCase();
  if (trimmed.startsWith('<!doctype html') || trimmed.startsWith('<html') || trimmed.startsWith('<div')) {
    return 'html';
  }
  return typeof artifact.revision?.content === 'string' ? 'txt' : 'json';
}
function Diff({ before, after }: { before: string; after: string }) {
  const changes = useMemo(() => diffLines(before, after, { timeout: 500 }), [before, after]);
  return (
    <div className="diff-view">
      {changes ? (
        changes.map((part, index) => (
          <pre
            key={index}
            className={part.added ? 'diff-added' : part.removed ? 'diff-removed' : 'diff-same'}
          >
            <span aria-hidden="true">{part.added ? '+' : part.removed ? '−' : ' '}</span>
            <code>{part.value}</code>
          </pre>
        ))
      ) : (
        <div className="diff-large">
          <p>文件较大，请对照两版完整源码。</p>
          <pre>{before}</pre>
          <pre>{after}</pre>
        </div>
      )}
    </div>
  );
}
type PanelChromeProps = {
  standalone?: boolean;
  expanded?: boolean;
  onExpand?: () => void;
  onClose?: () => void;
};

function ArtifactWorkspace({
  artifact,
  standalone,
  expanded,
  onExpand,
  onClose,
}: { artifact: Artifact } & PanelChromeProps) {
  const { state, controller: c } = useWorkbench();
  const [tab, setTab] = useState<'preview' | 'source' | 'history'>('preview');
  const [instruction, setInstruction] = useState('');
  const [originalNotesConsent, setOriginalNotesConsent] = useState('');
  const [selection, setSelection] = useState<{ start: number; end: number; text: string } | null>(
    null,
  );
  const [revision, setRevision] = useState<Data | null>(null);
  const [restoring, setRestoring] = useState<number | null>(null);
  const [launching, setLaunching] = useState(false);
  const [frameError, setFrameError] = useState(false);
  const [copied, setCopied] = useState(false);
  const { favoriteSet, toggleFavoriteKey } = useFavorites(c.storage);
  const isFav = favoriteSet.has(artifact.id);
  const source = contentSource(artifact);
  const handleCopySource = () => {
    void navigator.clipboard?.writeText(source).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  };
  const handleDownloadSource = () => {
    const ext = artifactDownloadExt(artifact, source);
    const mime = ext === 'html' ? 'text/html;charset=utf-8' : 'application/json;charset=utf-8';
    const blob = new Blob([source], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${(artifact.title || artifact.id).replace(/[\\/:*?"<>|]+/g, '_')}.${ext}`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const nativeCourseware = isGeneratedCourseware(artifact);
  const notesRequest = artifact.type === 'slide-deck' && artifact.status === 'PUBLISHED'
    && notesInstruction.test(instruction);
  const consentKey = JSON.stringify([artifact.id, artifact.currentRevision, instruction]);
  const useOriginalNotes = notesRequest && !selection && originalNotesConsent === consentKey;
  const pageRequestWithSelection = selection && artifact.type === 'slide-deck' && (
    notesRequest || /^(?:请\s*)?(?:(?:只|仅)\s*)?(?:调整|修改|更改|优化|统一|重新设计)[^：:\n]*(?:版式|布局|排版)\s*[:：]/.test(instruction.trim()) ||
    /^(?:请\s*)?(?:只|仅)\s*(?:修改|调整|润色)[^：:\n]*页\s*(?:的\s*)?(?:文字|文案|措辞)\s*[:：]/.test(instruction.trim())
  );
  const codeRef = useRef<HTMLTextAreaElement>(null);
  const preview = state.previews[artifact.id];
  const launch = async () => {
    setLaunching(true);
    setFrameError(false);
    try {
      await c.launchPreview(artifact);
    } catch (error) {
      c.error(error);
      setFrameError(true);
    } finally {
      setLaunching(false);
    }
  };
  useEffect(() => {
    setSelection(null);
    setRevision(null);
    setOriginalNotesConsent('');
  }, [artifact.id, artifact.currentRevision]);
  useEffect(() => {
    const element = codeRef.current;
    if (!element || tab !== 'source') return;
    const readSelection = () => {
      const start = element.selectionStart,
        end = element.selectionEnd;
      if (end > start) {
        setOriginalNotesConsent('');
        setSelection({
          start: source.slice(0, start).split('\n').length,
          end: source.slice(0, end).split('\n').length,
          text: source.slice(start, end),
        });
      }
    };
    element.addEventListener('select', readSelection);
    element.addEventListener('pointerup', readSelection);
    element.addEventListener('keyup', readSelection);
    return () => {
      element.removeEventListener('select', readSelection);
      element.removeEventListener('pointerup', readSelection);
      element.removeEventListener('keyup', readSelection);
    };
  }, [tab, source]);
  const generating =
    artifact.status === 'GENERATING' ||
    state.jobs.some(
      (job) => job.result?.artifactId === artifact.id && ['QUEUED', 'RUNNING'].includes(job.status),
    );
  return (
    <div className="artifact-workspace">
      <header className="artifact-bar">
        <div className="artifact-bar-left">
          {!standalone && (
            <IconButton
              label="返回成品库"
              onClick={() => c.patch({ selectedArtifact: null })}
            >
              <ArrowLeft size={15} />
            </IconButton>
          )}
          <strong title={artifact.title}>{artifact.title}</strong>
          <span className="artifact-ver">V{artifact.currentRevision}</span>
          {artifact.status !== 'PUBLISHED' && <Status status={artifact.status} />}
        </div>
        <div className="artifact-bar-right">
          <div className="artifact-bar-tabs" role="tablist" aria-label="成品视图">
            {(
              [
                { key: 'preview', label: '预览' },
                { key: 'source', label: artifact.type === 'learning-flow' ? '规格' : '源码' },
                { key: 'history', label: '版本' },
              ] as const
            ).map((item) => (
              <button
                role="tab"
                key={item.key}
                aria-selected={tab === item.key}
                onClick={() => setTab(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
          <IconButton
            label={isFav ? '取消收藏' : '加入精选收藏'}
            className={isFav ? 'fav-active-btn' : ''}
            aria-pressed={isFav}
            onClick={() => toggleFavoriteKey(artifact.id)}
          >
            <Star size={14} fill={isFav ? 'currentColor' : 'none'} />
          </IconButton>
          {tab === 'preview' && (
            <IconButton
              label="重新加载预览"
              disabled={launching || generating}
              onClick={() => void launch()}
            >
              <RefreshCw size={13} />
            </IconButton>
          )}
          <a
            className="button icon-button"
            href={`/teacher/artifacts/${id(artifact.id)}`}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="在完整页面打开"
            title="在完整页面打开"
          >
            <ExternalLink size={14} />
          </a>
          {standalone && onExpand && (
            <IconButton
              className="desktop-only"
              label={expanded ? '恢复分栏' : '放大工作区'}
              onClick={onExpand}
            >
              {expanded ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
            </IconButton>
          )}
          {standalone && onClose && (
            <IconButton label="关闭预览" onClick={onClose}>
              <X size={15} />
            </IconButton>
          )}
        </div>
      </header>
      <div className="artifact-content">
        <div className="preview-area vp-full" hidden={tab !== 'preview'}>
          {preview && !frameError ? (
            <iframe
              title={`交互预览：${artifact.title}`}
              src={preview}
              allow="fullscreen; clipboard-write"
              referrerPolicy="same-origin"
            />
          ) : (
            <Empty
              icon={<Eye size={28} />}
              title={
                generating ? '成品正在生成' : frameError ? '预览未能加载' : '在这里直接体验成品'
              }
            >
              <p>
                {generating
                  ? '原版本会保留，完成后可以继续审阅。'
                  : nativeCourseware ? '打开课件工作室进行编辑或分步演示。'
                    : '课件、交互演示与三维场景会在工作区中打开。'}
              </p>
              <Button
                className="primary"
                disabled={launching || generating}
                onClick={() => void launch()}
              >
                {launching ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}
                {launching ? '正在连接预览' : '打开交互预览'}
              </Button>
            </Empty>
          )}
        </div>
        {tab === 'source' && (
          <div className="source-area">
            <div className="source-hint">
              <MousePointer2 size={14} />
              <span>选中源码可局部修改</span>
              <div className="source-hint-actions">
                <IconButton label={copied ? '已复制源码' : '复制源码'} onClick={handleCopySource}>
                  {copied ? <Check size={14} /> : <Copy size={14} />}
                </IconButton>
                <IconButton label="下载源码" onClick={handleDownloadSource}>
                  <Download size={14} />
                </IconButton>
              </div>
            </div>
            <textarea
              ref={codeRef}
              className="source-editor"
              readOnly
              aria-label="成品完整源码"
              spellCheck={false}
              value={source}
              onSelect={(event) => {
                const { selectionStart: start, selectionEnd: end } = event.currentTarget;
                if (end > start)
                  setSelection({
                    start: source.slice(0, start).split('\n').length,
                    end: source.slice(0, end).split('\n').length,
                    text: source.slice(start, end),
                  });
              }}
            />
          </div>
        )}
        {tab === 'history' && (
          <div className="history-area">
            {(artifact.history || []).map((row: Data) => (
              <div className="revision-row" key={row.revision}>
                <span className="revision-badge">V{row.revision}</span>
                <div>
                  <strong>
                    {row.revision === artifact.currentRevision
                      ? '当前版本'
                      : row.instruction || '历史版本'}
                  </strong>
                  <small>
                    {dateLabel(row.created)} {row.author}
                  </small>
                </div>
                <Button
                  onClick={() =>
                    void api(`/artifacts/${id(artifact.id)}/revisions/${row.revision}`)
                      .then((data) => setRevision(data.revision))
                      .catch(c.error)
                  }
                >
                  比较
                </Button>
                {row.revision !== artifact.currentRevision && artifact.capabilities?.edit && (
                  <IconButton
                    label={`恢复版本 ${row.revision}`}
                    onClick={() => setRestoring(row.revision)}
                  >
                    <RotateCcw size={14} />
                  </IconButton>
                )}
              </div>
            ))}
            {revision && (
              <section className="revision-compare">
                <header>
                  <strong>
                    V{revision.revision} → V{artifact.currentRevision}
                  </strong>
                  <IconButton label="关闭差异" onClick={() => setRevision(null)}>
                    <X size={14} />
                  </IconButton>
                </header>
                <Diff
                  before={
                    typeof revision.content === 'string'
                      ? revision.content
                      : JSON.stringify(revision.content, null, 2)
                  }
                  after={source}
                />
              </section>
            )}
          </div>
        )}
      </div>
      {artifact.type === 'learning-flow' && <div className="source-hint">教学说明、审核发布和学生证据可在预览内的“内容与审核”中处理。</div>}
      {artifact.capabilities?.edit && !nativeCourseware && artifact.type !== 'learning-flow' && (
        <form
          className="revision-composer"
          onSubmit={(event) => {
            event.preventDefault();
            if (pageRequestWithSelection) return;
            const request = selection
              ? `${instruction}\n\n仅修改当前版本 V${artifact.currentRevision} 中所选范围（源码第 ${selection.start}–${selection.end} 行），保留其余内容与交互：\n${selection.text}`
              : instruction;
            setOriginalNotesConsent('');
            void c.run(async () => {
              await c.revise(artifact, request, useOriginalNotes);
              setInstruction('');
              setSelection(null);
            });
          }}
        >
          {selection && (
            <div className="revision-context">
              <span className="chip">
                已选第 {selection.start}–{selection.end} 行
                <IconButton label="取消源码选区" onClick={() => setSelection(null)}>
                  <X size={12} />
                </IconButton>
              </span>
            </div>
          )}
          <div className="revision-input">
            <textarea
              aria-label="局部修改要求"
              placeholder={artifact.type === 'slide-deck'
                ? '输入按页修改要求（保存为新版本）…'
                : '输入局部修改要求（保存为新版本）…'}
              rows={1}
              value={instruction}
              onChange={(event) => {
                setOriginalNotesConsent('');
                setInstruction(event.target.value);
              }}
            />
            <button
              className="button send-button"
              aria-label="提交局部修改"
              disabled={!instruction.trim() || state.busy || generating || Boolean(pageRequestWithSelection)}
            >
              <ArrowUp size={16} />
            </button>
          </div>
          {notesRequest && !selection && (
            <label className="source-hint">
              <input
                type="checkbox"
                checked={useOriginalNotes}
                onChange={(event) => setOriginalNotesConsent(event.target.checked ? consentKey : '')}
              />
              将指定页的原讲稿用于本次润色。勾选后，该页原稿会发给本课程配置的外部模型，请确认只含可分享的教学文字。
              未勾选时可根据本页可见文字重写讲稿。
            </label>
          )}
          {pageRequestWithSelection && <small role="status">请先取消源码选区，再提交按页修改。</small>}
        </form>
      )}
      {restoring !== null && (
        <Dialog title={`恢复版本 V${restoring}`} onClose={() => setRestoring(null)}>
          <div className="dialog-body">
            <p>从所选版本创建新草稿。当前版本和历史记录都会保留。</p>
          </div>
          <div className="dialog-actions">
            <Button onClick={() => setRestoring(null)}>取消</Button>
            <Button
              className="primary"
              disabled={state.busy}
              onClick={() =>
                void c.run(async () => {
                  await c.restore(artifact, restoring);
                  setRestoring(null);
                })
              }
            >
              创建新草稿
            </Button>
          </div>
        </Dialog>
      )}
    </div>
  );
}
export function ArtifactPanel({ standalone, expanded, onExpand, onClose }: PanelChromeProps = {}) {
  const { state, controller: c } = useWorkbench();
  const [query, setQuery] = useState('');
  const artifact = state.selectedArtifact ? state.artifactDetails[state.selectedArtifact] : null;
  return (
    <div className="artifact-panel">
      {!standalone && !state.selectedArtifact && state.openArtifacts.length > 0 && (
        <div className="artifact-tabs" role="tablist" aria-label="打开的成品">
          <button
            role="tab"
            aria-selected={!state.selectedArtifact}
            onClick={() => c.patch({ selectedArtifact: null })}
          >
            <FileText size={14} />
            成品库
          </button>
          {state.openArtifacts.map((artifactId) => (
            <div className={state.selectedArtifact === artifactId ? 'active' : ''} key={artifactId}>
              <button
                role="tab"
                aria-selected={state.selectedArtifact === artifactId}
                onClick={() => c.patch({ selectedArtifact: artifactId })}
              >
                {state.artifactDetails[artifactId]?.title || '读取中…'}
              </button>
              <IconButton
                label={`关闭成品 ${state.artifactDetails[artifactId]?.title || ''}`}
                onClick={() => c.closeArtifact(artifactId)}
              >
                <X size={12} />
              </IconButton>
            </div>
          ))}
        </div>
      )}
      {state.selectedArtifact ? (
        artifact ? (
          <ArtifactWorkspace
            key={artifact.id}
            artifact={artifact}
            standalone={standalone}
            expanded={expanded}
            onExpand={onExpand}
            onClose={onClose}
          />
        ) : (
          <Empty title="正在读取成品…" />
        )
      ) : (
        <div className="artifact-library">
          <label className="search-field">
            <Search size={15} />
            <input
              aria-label="搜索成品"
              placeholder="搜索成品…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          <div className="panel-scroll">
            {state.artifacts
              .filter((item) => !query || item.title.toLowerCase().includes(query.toLowerCase()))
              .map((item) => (
                <button
                  className="artifact-list-row"
                  key={item.id}
                  onClick={() => void c.openArtifact(item.id).catch(c.error)}
                >
                  <span className="file-icon">
                    <FileText size={20} />
                  </span>
                  <span>
                    <strong>{item.title}</strong>
                    <small>
                      {typeLabels[item.type] || item.type} · V{item.currentRevision}
                    </small>
                  </span>
                  <Status status={item.status} />
                </button>
              ))}
            {!state.artifacts.length && (
              <Empty icon={<FileText size={28} />} title="你的教学成品工作区">
                <p>生成完成后，在这里预览、比较版本和继续修改。</p>
              </Empty>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
