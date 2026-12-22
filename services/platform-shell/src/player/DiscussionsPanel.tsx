import React, { useEffect, useState } from 'react';
import { MessageSquare, Pin, Send } from 'lucide-react';
import { apiJson } from '../shared/runtime.ts';

interface DiscussionItem {
  id: string;
  authorName?: string;
  authorRole?: string;
  bodyMarkdown: string;
  isPinnedByTeacher?: boolean;
  upvotesCount?: number;
  createdAt?: string;
}

export interface DiscussionsPanelProps {
  dojoRef: string;
  moduleIndex: number;
  itemId: string;
}

export function DiscussionsPanel({ dojoRef, moduleIndex, itemId }: DiscussionsPanelProps) {
  const [posts, setPosts] = useState<DiscussionItem[]>([]);
  const [draft, setDraft] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  useEffect(() => {
    void (async () => {
      const res = await apiJson<any>(
        `/pwncollege_api/v1/learning/discussions?dojo=${encodeURIComponent(dojoRef)}&moduleIndex=${moduleIndex}&itemId=${encodeURIComponent(itemId)}`,
      );
      if (res.ok && res.data) {
        const list = res.data.data?.discussions || res.data.discussions || [];
        if (Array.isArray(list)) setPosts(list);
      }
    })();
  }, [dojoRef, moduleIndex, itemId]);

  const handleSubmit = async () => {
    const text = draft.trim();
    if (!text) return;
    setErrorMsg('');
    const res = await apiJson<any>('/pwncollege_api/v1/learning/discussions', {
      method: 'POST',
      body: { dojo: dojoRef, moduleIndex, itemId, bodyMarkdown: text },
    });
    if (!res.ok) {
      setErrorMsg(res.data?.error || '发送失败：讨论区禁止发布 Flag 或完整 exploit。');
      return;
    }
    const created: DiscussionItem = res.data?.data?.discussion ||
      res.data?.discussion || {
        id: `d-${Date.now()}`,
        authorName: '我',
        bodyMarkdown: text,
      };
    setPosts((prev) => [created, ...prev]);
    setDraft('');
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div style={{ flex: 1, overflowY: 'auto', padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
        {posts.length === 0 && (
          <div style={{ textAlign: 'center', fontSize: 13.5, color: 'var(--cgpt-text-tertiary)', padding: 20 }}>
            <MessageSquare size={18} style={{ marginBottom: 6 }} />
            <div>本节暂无问答，欢迎提出概念或排错思路疑问（禁止发布 Flag）。</div>
          </div>
        )}
        {posts.map((post) => (
          <div key={post.id} className="xj-card" style={{ padding: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6, fontSize: 12.5 }}>
              <span style={{ fontWeight: 600 }}>{post.authorName || '同学'}</span>
              {post.isPinnedByTeacher && (
                <span className="xj-pill" style={{ height: 22, color: 'var(--cgpt-accent-brand)' }}>
                  <Pin size={11} />
                  教师认证 FAQ
                </span>
              )}
            </div>
            <div style={{ fontSize: 14, whiteSpace: 'pre-wrap' }}>{post.bodyMarkdown}</div>
          </div>
        ))}
      </div>

      <div style={{ padding: 12, borderTop: '1px solid var(--cgpt-border-subtle)', display: 'flex', flexDirection: 'column', gap: 6 }}>
        {errorMsg && <div style={{ fontSize: 12.5, color: 'var(--cgpt-status-danger)' }}>{errorMsg}</div>}
        <div style={{ display: 'flex', gap: 8 }}>
          <input
            type="text"
            className="xj-input"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.nativeEvent.isComposing) void handleSubmit();
            }}
            placeholder="在本节发起上下文提问…"
          />
          <button type="button" className="xj-btn xj-btn-primary" disabled={!draft.trim()} onClick={() => void handleSubmit()}>
            <Send size={14} />
          </button>
        </div>
      </div>
    </div>
  );
}
