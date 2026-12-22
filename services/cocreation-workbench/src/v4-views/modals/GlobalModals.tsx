import React, { useState } from 'react';
import { LoaderCircle, RotateCcw } from 'lucide-react';
import { useFocusTrap } from '../shared/focus-trap';
import { useNormalizedShellState } from '../shared/store-bridge';
import { V4ViewsStyleInjector } from '../shared/v4-styles';
import { CommandKSearchModal } from './CommandKSearchModal';
import { LibraryGalleryModal } from './LibraryGalleryModal';
import { SettingsModal } from './SettingsModal';

function DeleteThreadConfirmModal({
  threadId,
  title,
  onCancel,
  onConfirm,
}: {
  threadId: string;
  title: string;
  onCancel: () => void;
  onConfirm: (threadId: string) => Promise<void>;
}) {
  const [deleting, setDeleting] = useState(false);
  const trapRef = useFocusTrap(true, onCancel);

  const handleConfirm = async () => {
    if (deleting) return;
    setDeleting(true);
    try {
      await onConfirm(threadId);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div
      className="v4-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="删除对话确认"
      style={{ alignItems: 'center', paddingTop: 24 }}
      onClick={(e) => {
        if (e.target === e.currentTarget && !deleting) onCancel();
      }}
    >
      <div
        ref={trapRef}
        className="v4-modal-card"
        data-testid="delete-thread-confirm-modal"
        style={{ maxWidth: 420, padding: 20, gap: 14 }}
      >
        <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>删除对话？</h2>
        <p style={{ margin: 0, fontSize: 14, lineHeight: 1.55, color: 'var(--cgpt-text-secondary)' }}>
          将永久删除「{title}」及其全部消息分支，此操作不可恢复。
        </p>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
          <button type="button" className="v4-pill-btn" disabled={deleting} onClick={onCancel}>
            取消
          </button>
          <button
            type="button"
            className="v4-pill-btn is-danger"
            data-autofocus="true"
            data-testid="confirm-delete-thread-btn"
            disabled={deleting}
            onClick={() => void handleConfirm()}
          >
            {deleting && <LoaderCircle size={13} className="v4-spin" />}
            <span>删除</span>
          </button>
        </div>
      </div>
    </div>
  );
}

export function GlobalModals() {
  const { rawState, actions, activeModal, archiveToast } = useNormalizedShellState();

  const closeModal = () => {
    actions.closeModal?.();
  };

  const rawDelete = rawState?.deleteConfirmThread || rawState?.pendingDeleteThread || rawState?.modalPayload;
  const pendingDelete = rawDelete
    ? {
        threadId: String(rawDelete.threadId || rawDelete.id || ''),
        title: String(rawDelete.title || '新对话'),
      }
    : null;

  return (
    <>
      <V4ViewsStyleInjector />

      {activeModal === 'search' && <CommandKSearchModal onClose={closeModal} />}
      {activeModal === 'library' && <LibraryGalleryModal onClose={closeModal} />}
      {activeModal === 'settings' && <SettingsModal onClose={closeModal} />}

      {activeModal === 'delete-thread' && pendingDelete?.threadId && (
        <DeleteThreadConfirmModal
          threadId={String(pendingDelete.threadId)}
          title={String(pendingDelete.title || '新对话')}
          onCancel={closeModal}
          onConfirm={async (tid) => {
            await actions.deleteThread?.(tid);
            closeModal();
          }}
        />
      )}

      {archiveToast && (
        <div className="v4-toast-bottom" role="status" data-testid="archive-undo-toast">
          <span>对话已归档</span>
          <button
            type="button"
            onClick={() => void actions.undoArchiveThread?.(archiveToast.threadId)}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              border: 'none',
              background: 'transparent',
              color: 'var(--cgpt-accent-brand)',
              fontWeight: 600,
              fontSize: 13.5,
              cursor: 'pointer',
              padding: 0,
            }}
          >
            <RotateCcw size={13} />
            <span>撤销</span>
          </button>
        </div>
      )}
    </>
  );
}
