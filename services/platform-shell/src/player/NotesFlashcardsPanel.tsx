import React, { useEffect, useState } from 'react';
import { Bookmark, Layers, Plus, Trash2 } from 'lucide-react';
import {
  buildXjHash,
  computeSm2NextReview,
  locateAndPulseAnchor,
  parseXjHash,
  type Sm2Quality,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { apiJson } from '../shared/runtime.ts';

export interface CourseNoteItem {
  id: string;
  anchorRef?: string;
  quotedText?: string;
  noteMarkdown: string;
  isFlashcard?: boolean;
  srsEaseFactor?: number;
  srsNextReviewAt?: string;
  repetitions?: number;
  intervalDays?: number;
}

export interface NotesFlashcardsPanelProps {
  dojoRef: string;
  moduleIndex: number;
  itemId: string;
  draftNote?: { quotedText: string; anchorRef: string; isFlashcard: boolean } | null;
  onClearDraft?: () => void;
}

export function NotesFlashcardsPanel({
  dojoRef,
  moduleIndex,
  itemId,
  draftNote,
  onClearDraft,
}: NotesFlashcardsPanelProps) {
  const [notes, setNotes] = useState<CourseNoteItem[]>([]);
  const [mode, setMode] = useState<'notes' | 'flashcards'>('notes');
  const [markdown, setMarkdown] = useState('');
  const [asFlashcard, setAsFlashcard] = useState(false);
  const [reviewIdx, setReviewIdx] = useState(0);
  const [revealed, setRevealed] = useState(false);

  const loadNotes = async () => {
    const res = await apiJson<any>(
      `/pwncollege_api/v1/learning/notes?dojo=${encodeURIComponent(dojoRef)}&moduleIndex=${moduleIndex}&itemId=${encodeURIComponent(itemId)}`,
    );
    if (res.ok && res.data) {
      const list = res.data.data?.notes || res.data.notes || [];
      if (Array.isArray(list)) setNotes(list);
    }
  };

  useEffect(() => {
    void loadNotes();
  }, [dojoRef, moduleIndex, itemId]);

  useEffect(() => {
    if (draftNote) {
      setAsFlashcard(draftNote.isFlashcard);
      if (draftNote.isFlashcard && !markdown) {
        setMarkdown(`关键点：${draftNote.quotedText.slice(0, 160)}`);
      }
    }
  }, [draftNote]);

  const handleCreate = async () => {
    const bodyText = markdown.trim();
    if (!bodyText) return;
    const payload = {
      dojo: dojoRef,
      moduleIndex,
      itemId,
      anchorRef: draftNote?.anchorRef || `item:${itemId}`,
      quotedText: draftNote?.quotedText || '',
      noteMarkdown: bodyText,
      isFlashcard: asFlashcard,
    };
    const res = await apiJson<any>('/pwncollege_api/v1/learning/notes', { method: 'POST', body: payload });
    const created: CourseNoteItem = res.data?.data?.note ||
      res.data?.note || {
        id: `local-${Date.now()}`,
        anchorRef: payload.anchorRef,
        quotedText: payload.quotedText,
        noteMarkdown: bodyText,
        isFlashcard: asFlashcard,
        srsEaseFactor: 2.5,
      };
    setNotes((prev) => [created, ...prev]);
    setMarkdown('');
    setAsFlashcard(false);
    onClearDraft?.();
  };

  const handleDelete = async (noteId: string) => {
    setNotes((prev) => prev.filter((n) => n.id !== noteId));
    await apiJson(`/pwncollege_api/v1/learning/notes/${encodeURIComponent(noteId)}`, { method: 'DELETE' });
  };

  const jumpToAnchor = (anchorRef?: string) => {
    if (!anchorRef) return;
    const hash = anchorRef.startsWith('#xj:')
      ? anchorRef
      : anchorRef.startsWith('slide:')
        ? buildXjHash({ slide: Number(anchorRef.slice(6)) })
        : anchorRef.startsWith('heading:')
          ? buildXjHash({ heading: anchorRef.slice(8) })
          : buildXjHash({ item: anchorRef });
    const parsed = parseXjHash(hash);
    if (parsed) locateAndPulseAnchor(parsed);
  };

  const flashcards = notes.filter((n) => n.isFlashcard);
  const currentCard = flashcards[reviewIdx % Math.max(1, flashcards.length)];

  const handleReview = async (quality: Sm2Quality) => {
    if (!currentCard) return;
    const computed = computeSm2NextReview(
      {
        intervalDays: currentCard.intervalDays ?? 1,
        repetitions: currentCard.repetitions ?? 0,
        easeFactor: currentCard.srsEaseFactor ?? 2.5,
      },
      quality,
    );
    setNotes((prev) =>
      prev.map((n) =>
        n.id === currentCard.id
          ? {
              ...n,
              intervalDays: computed.intervalDays,
              repetitions: computed.repetitions,
              srsEaseFactor: computed.easeFactor,
              srsNextReviewAt: computed.nextReviewAt,
            }
          : n,
      ),
    );
    await apiJson(`/pwncollege_api/v1/learning/notes/${encodeURIComponent(currentCard.id)}/review`, {
      method: 'POST',
      body: { quality },
    });
    setRevealed(false);
    setReviewIdx((idx) => idx + 1);
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div style={{ padding: '10px 14px', borderBottom: '1px solid var(--cgpt-border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div className="xj-segmented">
          <button
            type="button"
            className={`xj-segmented-item${mode === 'notes' ? ' is-active' : ''}`}
            aria-selected={mode === 'notes'}
            onClick={() => setMode('notes')}
          >
            <Bookmark size={13} />
            随堂笔记 ({notes.length})
          </button>
          <button
            type="button"
            className={`xj-segmented-item${mode === 'flashcards' ? ' is-active' : ''}`}
            aria-selected={mode === 'flashcards'}
            onClick={() => {
              setMode('flashcards');
              setRevealed(false);
            }}
          >
            <Layers size={13} />
            SM-2 闪卡 ({flashcards.length})
          </button>
        </div>
      </div>

      {mode === 'notes' ? (
        <>
          <div style={{ padding: 12, borderBottom: '1px solid var(--cgpt-border-subtle)', display: 'flex', flexDirection: 'column', gap: 8 }}>
            {draftNote?.quotedText && (
              <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-secondary)', borderLeft: '2px solid var(--cgpt-accent-brand)', paddingLeft: 8 }}>
                “{draftNote.quotedText.slice(0, 140)}”
              </div>
            )}
            <textarea
              className="xj-input"
              rows={2}
              value={markdown}
              onChange={(e) => setMarkdown(e.target.value)}
              placeholder="记录本节笔记或复习要点（自动绑定 #xj: 锚点）…"
              style={{ height: 'auto', padding: '8px 10px' }}
            />
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13, color: 'var(--cgpt-text-secondary)', cursor: 'pointer' }}>
                <input type="checkbox" checked={asFlashcard} onChange={(e) => setAsFlashcard(e.target.checked)} />
                同时加入 SM-2 闪卡
              </label>
              <button type="button" className="xj-btn xj-btn-primary xj-btn-sm" disabled={!markdown.trim()} onClick={() => void handleCreate()}>
                <Plus size={14} />
                保存
              </button>
            </div>
          </div>

          <div style={{ flex: 1, overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
            {notes.length === 0 && (
              <div style={{ fontSize: 13.5, color: 'var(--cgpt-text-tertiary)', textAlign: 'center', padding: 20 }}>
                暂无随堂笔记，可在讲义中划选段落点击「记笔记」。
              </div>
            )}
            {notes.map((note) => (
              <div key={note.id} className="xj-card" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
                {note.quotedText && (
                  <button
                    type="button"
                    style={{ border: 0, background: 'transparent', padding: 0, textAlign: 'left', color: 'var(--cgpt-accent-brand)', fontSize: 12.5, cursor: 'pointer' }}
                    onClick={() => jumpToAnchor(note.anchorRef)}
                  >
                    ↪ “{note.quotedText.slice(0, 100)}”
                  </button>
                )}
                <div style={{ fontSize: 14, whiteSpace: 'pre-wrap' }}>{note.noteMarkdown}</div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 12, color: 'var(--cgpt-text-tertiary)' }}>
                  <span>{note.isFlashcard ? '⚡ 已纳入闪卡复习' : note.anchorRef || '本节锚点'}</span>
                  <button type="button" className="xj-icon-btn" style={{ width: 28, height: 28 }} aria-label="删除笔记" onClick={() => void handleDelete(note.id)}>
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </>
      ) : (
        <div style={{ flex: 1, padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
          {!currentCard ? (
            <div style={{ textAlign: 'center', color: 'var(--cgpt-text-tertiary)', fontSize: 14, paddingTop: 24 }}>
              本节还没有闪卡，划选讲义点击「⚡ 生成闪卡」即可开始间隔重复记忆。
            </div>
          ) : (
            <div className="xj-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div style={{ fontSize: 12.5, color: 'var(--cgpt-text-tertiary)' }}>
                闪卡 {(reviewIdx % flashcards.length) + 1} / {flashcards.length}
              </div>
              <div style={{ fontSize: 15, fontWeight: 600 }}>
                {currentCard.quotedText || '回忆以下笔记要点：'}
              </div>
              {revealed ? (
                <>
                  <div style={{ padding: 12, borderRadius: 10, background: 'var(--cgpt-bg-sidebar)', fontSize: 14, whiteSpace: 'pre-wrap' }}>
                    {currentCard.noteMarkdown}
                  </div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 6 }}>
                    {[
                      [1, '重来'],
                      [3, '困难'],
                      [4, '良好'],
                      [5, '轻松'],
                    ].map(([q, label]) => (
                      <button
                        key={String(q)}
                        type="button"
                        className="xj-btn xj-btn-secondary xj-btn-sm"
                        onClick={() => void handleReview(q as Sm2Quality)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </>
              ) : (
                <button type="button" className="xj-btn xj-btn-primary" onClick={() => setRevealed(true)}>
                  显示答案
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
