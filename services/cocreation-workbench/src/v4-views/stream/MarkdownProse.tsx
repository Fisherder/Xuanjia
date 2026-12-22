import React, { memo, useEffect, useMemo, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Check, Copy, ExternalLink } from 'lucide-react';
import { safeLink } from '../shared/store-bridge';
import type { AnyRecord } from '../shared/v4-types';

function fnv1aHash(input: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < input.length; i++) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(36);
}

export function splitCommittedMarkdownBlocks(content: string): {
  committedBlocks: Array<{ key: string; text: string }>;
  liveTailBlock: string;
} {
  if (!content) return { committedBlocks: [], liveTailBlock: '' };
  const lines = content.split('\n');
  const blocks: string[] = [];
  let current: string[] = [];
  let activeFence: string | null = null;
  let inDisplayMath = false;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!inDisplayMath) {
      const fenceMatch = /^(```+|~~~+)/.exec(trimmed);
      if (fenceMatch) {
        const marker = fenceMatch[1][0];
        if (!activeFence) {
          activeFence = marker;
        } else if (activeFence === marker && trimmed.replace(new RegExp(`^${marker}+`), '').trim() === '') {
          activeFence = null;
        }
      }
    }

    if (!activeFence) {
      if (trimmed === '$$' || trimmed === '\\[' || trimmed === '\\]') {
        inDisplayMath = !inDisplayMath;
      } else if (trimmed.startsWith('$$') && trimmed.endsWith('$$') && trimmed.length > 4) {
        inDisplayMath = false;
      }
    }

    if (!activeFence && !inDisplayMath && trimmed === '' && current.length > 0) {
      blocks.push(current.join('\n'));
      current = [];
    } else {
      current.push(line);
    }
  }

  const tail = current.join('\n');
  if (!blocks.length) {
    return { committedBlocks: [], liveTailBlock: tail };
  }

  const committedBlocks = blocks.map((text, idx) => ({
    key: `${idx}_${fnv1aHash(text)}`,
    text,
  }));
  return { committedBlocks, liveTailBlock: tail };
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

const CODE_TOKEN_RE =
  /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/)|(&quot;(?:\\.|[^&])*?&quot;|&#39;(?:\\.|[^&])*?&#39;|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(const|let|var|function|return|if|else|for|while|switch|case|break|import|export|from|def|class|async|await|try|except|finally|struct|void|int|char|size_t|unsigned|static|include|FROM|RUN|COPY|WORKDIR|CMD|ENTRYPOINT|SELECT|INSERT|UPDATE|DELETE|WHERE|CREATE|TABLE)\b/g;

function highlightCodeAsyncTokens(code: string, lang: string): string {
  const safe = escapeHtml(code);
  const lower = lang.toLowerCase();
  if (!lower || lower === 'text' || lower === 'plain') return safe;

  return safe.replace(CODE_TOKEN_RE, (match, comment, str, kw) => {
    if (comment) {
      return `<span style="color:var(--cgpt-text-tertiary);font-style:italic">${comment}</span>`;
    }
    if (str) {
      return `<span style="color:var(--cgpt-accent-brand)">${str}</span>`;
    }
    if (kw) {
      return `<span style="color:var(--cgpt-tool-pill-fg);font-weight:500">${kw}</span>`;
    }
    return match;
  });
}

function renderKatexHtml(expr: string, displayMode: boolean): string | null {
  const katex = (typeof window !== 'undefined' ? (window as AnyRecord).katex : undefined) as
    | { renderToString?: (tex: string, opts: AnyRecord) => string }
    | undefined;
  if (!katex?.renderToString) return null;
  try {
    return katex.renderToString(expr.trim(), {
      displayMode,
      throwOnError: false,
      strict: false,
    });
  } catch {
    return null;
  }
}

function CodeFenceBlock({
  language,
  code,
  isCommitted,
  onEditInCanvas,
}: {
  language: string;
  code: string;
  isCommitted: boolean;
  onEditInCanvas?: (code: string, language: string) => void;
}) {
  const [copied, setCopied] = useState(false);
  const [highlightedHtml, setHighlightedHtml] = useState<string | null>(null);

  useEffect(() => {
    if (!isCommitted || code.length > 40_000) {
      setHighlightedHtml(null);
      return;
    }
    let cancelled = false;
    const run = () => {
      if (!cancelled) {
        setHighlightedHtml(highlightCodeAsyncTokens(code, language));
      }
    };
    const ric = (window as AnyRecord).requestIdleCallback as
      | ((cb: () => void, opts?: { timeout: number }) => number)
      | undefined;
    const cic = (window as AnyRecord).cancelIdleCallback as ((id: number) => void) | undefined;
    if (ric) {
      const handle = ric(run, { timeout: 120 });
      return () => {
        cancelled = true;
        cic?.(handle);
      };
    }
    const timer = setTimeout(run, 16);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [code, language, isCommitted]);

  const handleCopy = () => {
    void navigator.clipboard?.writeText(code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  return (
    <div className="v4-code-fence">
      <div className="v4-code-sticky-bar">
        <span style={{ textTransform: 'lowercase' }}>{language || 'text'}</span>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <button
            type="button"
            onClick={handleCopy}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              border: 'none',
              background: 'transparent',
              color: 'inherit',
              font: 'inherit',
              cursor: 'pointer',
              padding: '2px 4px',
            }}
          >
            {copied ? <Check size={13} /> : <Copy size={13} />}
            <span>{copied ? 'Copied' : 'Copy code'}</span>
          </button>
          {onEditInCanvas && (
            <button
              type="button"
              onClick={() => onEditInCanvas(code, language)}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                border: 'none',
                background: 'transparent',
                color: 'inherit',
                font: 'inherit',
                cursor: 'pointer',
                padding: '2px 4px',
              }}
            >
              <ExternalLink size={13} />
              <span>Edit in Canvas</span>
            </button>
          )}
        </div>
      </div>
      <pre className="v4-code-pre">
        {highlightedHtml ? (
          <code dangerouslySetInnerHTML={{ __html: highlightedHtml }} />
        ) : (
          <code>{code}</code>
        )}
      </pre>
    </div>
  );
}

function TableScroller({ children }: { children?: React.ReactNode }) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [copied, setCopied] = useState(false);

  const handleCopyTable = () => {
    const table = wrapRef.current?.querySelector('table');
    if (!table) return;
    const rows = Array.from(table.querySelectorAll('tr')).map((tr) =>
      Array.from(tr.querySelectorAll('th,td'))
        .map((cell) => (cell.textContent || '').trim())
        .join('\t'),
    );
    void navigator.clipboard?.writeText(rows.join('\n')).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  };

  return (
    <div className="v4-table-scroller" ref={wrapRef}>
      <button
        type="button"
        onClick={handleCopyTable}
        title="复制表格"
        aria-label="复制表格"
        style={{
          position: 'absolute',
          top: 6,
          right: 6,
          display: 'inline-flex',
          alignItems: 'center',
          gap: 4,
          height: 24,
          padding: '0 8px',
          borderRadius: 6,
          border: '1px solid var(--cgpt-border-subtle)',
          background: 'var(--cgpt-bg-elevated)',
          color: 'var(--cgpt-text-secondary)',
          fontSize: 11.5,
          cursor: 'pointer',
        }}
      >
        {copied ? <Check size={12} /> : <Copy size={12} />}
        <span>{copied ? '已复制' : '复制表格'}</span>
      </button>
      <table>{children}</table>
    </div>
  );
}

function MathBlock({ tex }: { tex: string }) {
  const html = useMemo(() => renderKatexHtml(tex, true), [tex]);
  if (html) {
    return (
      <div
        className="cgpt-math-scroller"
        style={{ overflowX: 'auto', margin: '12px 0', textAlign: 'center' }}
        dangerouslySetInnerHTML={{ __html: html }}
      />
    );
  }
  return (
    <pre className="v4-code-pre" style={{ borderRadius: 10, background: 'var(--cgpt-code-bg)' }}>
      <code>{tex}</code>
    </pre>
  );
}

interface MarkdownChunkProps {
  text: string;
  isCommitted: boolean;
  onLinkClick?: (href: string, event: React.MouseEvent<HTMLAnchorElement>) => void;
  onEditInCanvas?: (code: string, language: string) => void;
}

const MarkdownChunk = memo(function MarkdownChunk({
  text,
  isCommitted,
  onLinkClick,
  onEditInCanvas,
}: MarkdownChunkProps) {
  const trimmed = text.trim();
  if (
    (trimmed.startsWith('$$') && trimmed.endsWith('$$') && trimmed.length > 4) ||
    (trimmed.startsWith('\\[') && trimmed.endsWith('\\]') && trimmed.length > 4)
  ) {
    const inner = trimmed.startsWith('$$') ? trimmed.slice(2, -2) : trimmed.slice(2, -2);
    return <MathBlock tex={inner} />;
  }

  return (
    <Markdown
      remarkPlugins={[remarkGfm]}
      skipHtml
      components={{
        pre: ({ children }) => <>{children}</>,
        code: ({ className, children }) => {
          const langMatch = /language-([\w+-]+)/.exec(className || '');
          const rawText = String(children ?? '').replace(/\n$/, '');
          const isBlock = Boolean(langMatch) || rawText.includes('\n');
          if (isBlock) {
            const lang = langMatch ? langMatch[1] : 'text';
            if (lang === 'math' || lang === 'latex' || lang === 'katex') {
              return <MathBlock tex={rawText} />;
            }
            return (
              <CodeFenceBlock
                language={lang}
                code={rawText}
                isCommitted={isCommitted}
                onEditInCanvas={onEditInCanvas}
              />
            );
          }
          if (rawText.startsWith('$') && rawText.endsWith('$') && rawText.length > 2) {
            const inlineHtml = renderKatexHtml(rawText.slice(1, -1), false);
            if (inlineHtml) {
              return <span dangerouslySetInnerHTML={{ __html: inlineHtml }} />;
            }
          }
          return <code>{children}</code>;
        },
        table: ({ children }) => <TableScroller>{children}</TableScroller>,
        a: ({ href, children }) => {
          const safe = safeLink(href);
          return (
            <a
              href={safe}
              target="_blank"
              rel="noopener noreferrer"
              style={{ color: 'var(--cgpt-tool-pill-fg)', textDecoration: 'underline', textUnderlineOffset: 2 }}
              onClick={(event) => {
                if (href && onLinkClick) onLinkClick(href, event);
              }}
            >
              {children}
            </a>
          );
        },
      }}
    >
      {text}
    </Markdown>
  );
});

export interface MarkdownProseProps {
  content: string;
  isStreaming?: boolean;
  onLinkClick?: (href: string, event: React.MouseEvent<HTMLAnchorElement>) => void;
  onEditInCanvas?: (code: string, language: string) => void;
}

export function MarkdownProse({
  content,
  isStreaming = false,
  onLinkClick,
  onEditInCanvas,
}: MarkdownProseProps) {
  const { committedBlocks, liveTailBlock } = useMemo(
    () => splitCommittedMarkdownBlocks(content),
    [content],
  );

  return (
    <div className="v4-prose cgpt-prose">
      {committedBlocks.map((block) => (
        <MarkdownChunk
          key={block.key}
          text={block.text}
          isCommitted={true}
          onLinkClick={onLinkClick}
          onEditInCanvas={onEditInCanvas}
        />
      ))}
      {liveTailBlock && (
        <MarkdownChunk
          text={liveTailBlock}
          isCommitted={!isStreaming}
          onLinkClick={onLinkClick}
          onEditInCanvas={onEditInCanvas}
        />
      )}
    </div>
  );
}
