import React from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Copy,
  Eye,
  GraduationCap,
  Keyboard,
  LogOut,
  Settings,
  Shield,
  Sparkles,
  User,
  X,
} from 'lucide-react';
import {
  buildXjHash,
  readMirrorOrigin,
  type ShellSpaceId,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';
import type { ShellBootstrap, ToastItem } from '../shared/runtime.ts';

const SPACE_LABELS: Record<ShellSpaceId, string> = {
  portal: '公开门户',
  learn: '学习空间',
  teach: '教学与共创',
  govern: '平台治理',
};

const COMPACT_SPACE_LABELS: Record<ShellSpaceId, string> = {
  portal: '门户',
  learn: '学习',
  teach: '教学',
  govern: '治理',
};

export function AccountPopoverMenu({
  popoverRef,
  bootstrap,
  previewStudent,
  onOpenShortcuts,
  onTogglePreview,
}: {
  popoverRef: React.RefObject<HTMLDivElement | null>;
  bootstrap: ShellBootstrap;
  previewStudent: boolean;
  onOpenShortcuts: () => void;
  onTogglePreview: () => void;
}) {
  const compactSpaces = bootstrap.availableSpaces.length >= 3;
  return (
    <div
      ref={popoverRef}
      className="xj-popover"
      role="menu"
      aria-label="账户与空间切换"
      style={{ bottom: 'calc(100% + 6px)', left: 8, width: 256 }}
    >
      {bootstrap.availableSpaces.length > 1 && (
        <div style={{ padding: '6px 6px 8px' }}>
          <div style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)', marginBottom: 6, paddingInline: 4 }}>
            空间切换
          </div>
          <div className="xj-segmented" style={{ width: '100%' }}>
            {bootstrap.availableSpaces.map((sp) => {
              const active = sp.id === bootstrap.space;
              const fullLabel = SPACE_LABELS[sp.id] || sp.label;
              const displayLabel = compactSpaces ? (COMPACT_SPACE_LABELS[sp.id] || fullLabel) : fullLabel;
              return (
                <a
                  key={sp.id}
                  href={sp.href}
                  className={`xj-segmented-item${active ? ' is-active' : ''}`}
                  aria-selected={active}
                  aria-label={fullLabel}
                  title={fullLabel}
                  style={{ flex: 1, minWidth: 0, paddingInline: compactSpaces ? 4 : 6 }}
                  onClick={() => {
                    try {
                      sessionStorage.setItem('xj:nav-intent', 'space');
                      sessionStorage.setItem(`xj:last-route:${bootstrap.space}`, window.location.pathname + window.location.search);
                    } catch {
                      return;
                    }
                  }}
                >
                  {sp.id === 'learn' ? (
                    <GraduationCap size={13} />
                  ) : sp.id === 'teach' ? (
                    <Sparkles size={13} />
                  ) : (
                    <Shield size={13} />
                  )}
                  <span>{displayLabel}</span>
                </a>
              );
            })}
          </div>
        </div>
      )}

      <div className="xj-menu-divider" />
      <a className="xj-menu-item" href="/hacker/" role="menuitem">
        <User size={15} />
        <span>个人档案与作品集</span>
      </a>
      <a className="xj-menu-item" href="/settings" role="menuitem">
        <Settings size={15} />
        <span>设置与外观</span>
      </a>
      <button type="button" className="xj-menu-item" role="menuitem" onClick={onOpenShortcuts}>
        <Keyboard size={15} />
        <span style={{ flex: 1 }}>快捷键速查</span>
        <span className="xj-kbd">⌘/</span>
      </button>
      {(bootstrap.isTeacher || bootstrap.isAdmin) && previewStudent && (
        <button type="button" className="xj-menu-item" role="menuitem" onClick={onTogglePreview}>
          <Eye size={15} />
          <span style={{ flex: 1 }}>退出学生预览</span>
          <Check size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
        </button>
      )}
      <div className="xj-menu-divider" />
      <a className="xj-menu-item is-danger" href="/logout" role="menuitem">
        <LogOut size={15} />
        <span>退出登录</span>
      </a>
    </div>
  );
}

export function ContextTitlePopover({
  popoverRef,
  bootstrap,
  onCopied,
  onClose,
}: {
  popoverRef: React.RefObject<HTMLDivElement | null>;
  bootstrap: ShellBootstrap;
  onCopied: () => void;
  onClose: () => void;
}) {
  return (
    <div
      ref={popoverRef}
      className="xj-popover"
      role="menu"
      style={{ top: 'calc(100% + 4px)', left: 0, width: 260 }}
    >
      {bootstrap.dojoRef && (
        <a className="xj-menu-item" href={`/${encodeURIComponent(bootstrap.dojoRef)}`}>
          <span>返回课程主页</span>
        </a>
      )}
      <a className="xj-menu-item" href={bootstrap.space === 'teach' ? '/teacher/courses' : '/dojos'}>
        <span>{bootstrap.space === 'teach' ? '返回课程中心' : '浏览全部课程'}</span>
      </a>
      <div className="xj-menu-divider" />
      <button
        type="button"
        className="xj-menu-item"
        onClick={() => {
          const anchor = buildXjHash({ heading: bootstrap.moduleId || 'top' });
          const shareUrl = `${window.location.origin}${window.location.pathname}${window.location.search}${anchor}`;
          navigator.clipboard?.writeText(shareUrl).then(onCopied).catch(() => {});
          onClose();
        }}
      >
        <Copy size={14} />
        <span>复制页面链接</span>
      </button>
    </div>
  );
}

export function AmberPreviewRibbon({
  active,
  scopeMismatch,
  onExitStay,
  onExitReturn,
}: {
  active: boolean;
  scopeMismatch: boolean;
  onExitStay: () => void;
  onExitReturn: () => void;
}) {
  if (!active && !scopeMismatch) return null;
  const origin = readMirrorOrigin();
  const currentPath = `${window.location.pathname}${window.location.search}`;
  const hasOriginReturn = Boolean(origin?.returnHref && origin.returnHref !== currentPath);

  return (
    <div className="xj-preview-ribbon" data-testid="student-preview-ribbon" role="status" aria-live="polite">
      <div className="xj-preview-ribbon-copy">
        {scopeMismatch ? <AlertTriangle size={14} /> : <Eye size={14} />}
        <span>
          {scopeMismatch
            ? '学生镜像预览正在生效（当前位于教研/治理域，写操作已隔离保护，退出预览即可继续保存）'
            : '学生镜像预览中（当前身份：普通学生 · 所有提交仅仿真不落库）'}
        </span>
      </div>
      <div className="xj-preview-ribbon-actions">
        {hasOriginReturn && !scopeMismatch && (
          <button
            type="button"
            className="xj-btn xj-btn-ghost xj-btn-sm"
            data-testid="preview-exit-return-btn"
            onClick={onExitReturn}
          >
            <ArrowLeft size={13} />
            <span>返回{origin?.originTitle ? ` ${origin.originTitle}` : '原页面'}</span>
          </button>
        )}
        <button
          type="button"
          className="xj-btn xj-btn-secondary xj-btn-sm"
          data-testid="preview-exit-btn"
          onClick={onExitStay}
        >
          {scopeMismatch ? '退出预览继续操作' : '退出预览'}
        </button>
      </div>
    </div>
  );
}

export function ShortcutsReferenceModal({ onClose }: { onClose: () => void }) {
  return (
    <div
      className="xj-modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="xj-dialog" role="dialog" aria-modal="true" aria-label="全站快捷键速查">
        <div className="xj-dialog-header">
          <strong style={{ fontSize: 15.5 }}>全站统一快捷键</strong>
          <button type="button" className="xj-icon-btn xj-icon-btn-sm" aria-label="关闭" onClick={onClose}>
            <X size={15} />
          </button>
        </div>
        <div className="xj-dialog-body" style={{ gap: 8 }}>
          {[
            ['唤起 / 关闭全站命令中枢', '⌘ K'],
            ['折叠 / 展开左侧导航脊柱', '⌘ ⇧ S'],
            ['开关右侧分栏抽屉 (S3 Dock)', '⌘ ⇧ \\'],
            ['空间切换（学习 / 教学 / 治理）', '⌘ ⇧ 1 / 2 / 3'],
            ['教师 ↔ 学生镜像预览', '⌘ ⇧ P'],
            ['表格游标 / 打开详情 / 勾选 / 搜索', 'j k / Enter / x / /'],
            ['唤起学生端 AI 助教', '⌘ J'],
            ['上一节 / 下一节（非输入态）', '[  /  ]'],
            ['标记本节完成并进入下一节', '⌘ ⇧ Enter'],
            ['终端 / VNC 焦点逃生', '⇧ Esc'],
          ].map(([label, keys]) => (
            <div
              key={label}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                paddingBlock: 4,
                borderBottom: '1px solid var(--cgpt-border-subtle)',
              }}
            >
              <span style={{ color: 'var(--cgpt-text-secondary)' }}>{label}</span>
              <span className="xj-kbd">{keys}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function ToastStack({
  toasts,
  onDismiss,
  onPause,
  onResume,
}: {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
  onPause?: (id: string) => void;
  onResume?: (id: string) => void;
}) {
  if (toasts.length === 0) return null;
  return (
    <div className="xj-toast-stack" role="status" aria-live="polite">
      {toasts.map((item) => (
        <div
          key={item.id}
          className="xj-toast"
          data-variant={item.variant}
          role={item.variant === 'error' ? 'alert' : 'status'}
          onMouseEnter={() => onPause?.(item.id)}
          onMouseLeave={() => onResume?.(item.id)}
        >
          <span>{item.message}</span>
          {item.onUndo && (
            <button
              type="button"
              style={{
                border: 0,
                background: 'transparent',
                color: 'var(--cgpt-accent-brand)',
                fontWeight: 600,
                cursor: 'pointer',
                padding: '0 2px',
              }}
              onClick={() => {
                item.onUndo?.();
                onDismiss(item.id);
              }}
            >
              {item.undoLabel || '撤销'}
            </button>
          )}
          {item.closeable && (
            <button
              type="button"
              className="xj-toast-close"
              aria-label="关闭提示"
              onClick={() => onDismiss(item.id)}
            >
              <X size={14} />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}
