import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Check,
  Copy,
  Crosshair,
  FolderOpen,
  Globe,
  Keyboard,
  Play,
  Terminal,
  Zap,
} from 'lucide-react';
import { ESCAPE_LEVEL } from '../../../../packages/xuanjia-ui-kernel/index.ts';
import { confirmPopover, escStack } from '../shared/runtime.ts';

export type ProseEntityKind =
  | 'windows-path'
  | 'posix-path'
  | 'command'
  | 'address'
  | 'type-text'
  | 'url';

export type ProseInjectAction =
  | 'clipboard'
  | 'exec'
  | 'exec-interrupt'
  | 'open-dir'
  | 'type-text'
  | 'debugger-goto'
  | 'open-url';

export interface DetectedProseEntity {
  kind: ProseEntityKind;
  value: string;
  explicitDirective?: string;
  highRisk: boolean;
}

const WINDOWS_PATH_RE = /^[A-Za-z]:\\[^\s"'<>|]{2,}$/;
const POSIX_PATH_RE =
  /^\/(?:challenge|home|opt|usr|etc|var|tmp|root|workspace|srv|run|app|bin|lib)(?:\/[^\s"'<>|]*)?$/;
const HEX_ADDR_RE = /^0x[0-9a-fA-F]{4,16}$/;
const LOCAL_URL_RE =
  /^https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|10\.\d+\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+|192\.168\.\d+\.\d+|[\w.-]+\.local)(?::\d{1,5})?(?:\/[^\s"'<>]*)?$/i;

const COMMAND_PREFIX_RE =
  /^(?:sudo\s+)?(?:\.\/|\.\\|check\.cmd\b|verify\.sh\b|python3?\b|gdb\b|pwndbg\b|objdump\b|readelf\b|gcc\b|g\+\+\b|clang\b|make\b|cmake\b|cd\s+|ls(?:\s|$)|cat\s+|chmod\s+|chown\s+|strings\s+|nm\s+|ltrace\s+|strace\s+|nc\s+|netcat\s+|curl\s+|wget\s+|ssh\s+|scp\s+|tar\s+|unzip\s+|file\s+|xxd\s+|hexdump\s+|r2\s+|radare2\s+|pwn\s+|git\s+|pip3?\s+|npm\s+|node\s+|dir\b|type\s+|findstr\s+|powershell\b|cmd(?:\.exe)?\b|ollydbg\b|x64dbg\b)/i;

const HIGH_RISK_COMMAND_RE =
  /(?:\brm\s+-[a-zA-Z]*r[a-zA-Z]*f\b|\brm\s+-[a-zA-Z]*f[a-zA-Z]*r\b|\brm\s+-rf\s+\/|\bformat\s+[a-zA-Z]:|\bdel\s+(?:\/[a-zA-Z]+\s+)*\/[sqf]\b|\brd\s+\/s\b|\bmkfs(?:\.[a-z0-9]+)?\b|\bdd\s+if=|\bshutdown\b|\breboot\b|:\(\)\s*\{)/i;

const EXPLICIT_DIRECTIVE_RE = /^\{\{\s*(exec\s+interrupt|exec|open-dir|path|addr|type|url|copy)\s*\}\}/i;

export function isHighRiskCommand(raw: string): boolean {
  return HIGH_RISK_COMMAND_RE.test(raw.trim());
}

export function detectExecutableEntity(
  rawText: string,
  explicitDirective?: string,
  isCodeBlock = false,
): DetectedProseEntity | null {
  const value = rawText.trim();
  if (!value || value.length > 2048) return null;

  const dir = explicitDirective?.trim().toLowerCase();
  if (dir === 'open-dir') {
    return {
      kind: WINDOWS_PATH_RE.test(value) ? 'windows-path' : 'posix-path',
      value,
      explicitDirective: dir,
      highRisk: false,
    };
  }
  if (dir === 'path') {
    return {
      kind: WINDOWS_PATH_RE.test(value) ? 'windows-path' : 'posix-path',
      value,
      explicitDirective: dir,
      highRisk: false,
    };
  }
  if (dir === 'addr') {
    return { kind: 'address', value, explicitDirective: dir, highRisk: false };
  }
  if (dir === 'type') {
    return { kind: 'type-text', value, explicitDirective: dir, highRisk: isHighRiskCommand(value) };
  }
  if (dir === 'url') {
    return { kind: 'url', value, explicitDirective: dir, highRisk: false };
  }
  if (dir === 'exec' || dir === 'exec interrupt' || dir === 'copy') {
    return { kind: 'command', value, explicitDirective: dir, highRisk: isHighRiskCommand(value) };
  }

  if (HEX_ADDR_RE.test(value)) {
    return { kind: 'address', value, highRisk: false };
  }
  if (WINDOWS_PATH_RE.test(value)) {
    return { kind: 'windows-path', value, highRisk: false };
  }
  if (POSIX_PATH_RE.test(value)) {
    return { kind: 'posix-path', value, highRisk: false };
  }
  if (LOCAL_URL_RE.test(value)) {
    return { kind: 'url', value, highRisk: false };
  }
  if (COMMAND_PREFIX_RE.test(value) || (isCodeBlock && value.split('\n').length <= 6 && !value.includes('<html'))) {
    return { kind: 'command', value, highRisk: isHighRiskCommand(value) };
  }
  return null;
}

interface ActionSpec {
  id: ProseInjectAction;
  label: string;
  icon: React.ComponentType<{ size?: number; strokeWidth?: number }>;
  payloadTransform?: (value: string, kind: ProseEntityKind) => string;
}

function getActionsForEntity(entity: DetectedProseEntity, isHighStakesExam: boolean): ActionSpec[] {
  if (entity.kind === 'windows-path') {
    return [
      { id: 'clipboard', label: '剪贴板', icon: Copy },
      { id: 'open-dir', label: '桌面打开目录', icon: FolderOpen },
      {
        id: 'exec',
        label: '终端 cd',
        icon: Terminal,
        payloadTransform: (v) => `cd /d "${v}"`,
      },
    ];
  }
  if (entity.kind === 'posix-path') {
    return [
      { id: 'clipboard', label: '剪贴板', icon: Copy },
      { id: 'open-dir', label: '文件树定位', icon: FolderOpen },
      {
        id: 'exec',
        label: '终端 cd',
        icon: Terminal,
        payloadTransform: (v) => `cd '${v.replace(/'/g, "'\\''")}'`,
      },
    ];
  }
  if (entity.kind === 'address') {
    return [
      { id: 'clipboard', label: '剪贴板', icon: Copy },
      { id: 'debugger-goto', label: 'OllyDbg 跳转 (Ctrl+G)', icon: Crosshair },
    ];
  }
  if (entity.kind === 'type-text') {
    if (isHighStakesExam) {
      return [{ id: 'clipboard', label: '复制', icon: Copy }];
    }
    return [
      { id: 'type-text', label: '逐键注入 (Type-Text)', icon: Keyboard },
      { id: 'clipboard', label: '复制', icon: Copy },
    ];
  }
  if (entity.kind === 'url') {
    return [
      { id: 'open-url', label: '内置预览打开', icon: Globe },
      { id: 'clipboard', label: '复制', icon: Copy },
    ];
  }
  if (isHighStakesExam) {
    return [{ id: 'clipboard', label: '复制', icon: Copy }];
  }
  return [
    { id: 'exec', label: '终端执行', icon: Play },
    { id: 'exec-interrupt', label: '中断并执行', icon: Zap },
    { id: 'clipboard', label: '复制', icon: Copy },
  ];
}

export interface ExecutableProseLayerProps {
  containerRef: React.RefObject<HTMLElement | null>;
  contentKey: string;
  isHighStakesExam?: boolean;
  onInject: (action: ProseInjectAction, payload: string, entity: DetectedProseEntity) => Promise<boolean> | boolean;
}

interface ActivePopover {
  entity: DetectedProseEntity;
  anchorEl: HTMLElement;
  top: number;
  left: number;
}

export function ExecutableProseLayer({
  containerRef,
  contentKey,
  isHighStakesExam = false,
  onInject,
}: ExecutableProseLayerProps) {
  const [active, setActive] = useState<ActivePopover | null>(null);
  const [deliveredAction, setDeliveredAction] = useState<ProseInjectAction | null>(null);
  const hideTimerRef = useRef<number | null>(null);
  const deliveredTimerRef = useRef<number | null>(null);

  const clearHideTimer = useCallback(() => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);

  const scheduleHide = useCallback(() => {
    clearHideTimer();
    hideTimerRef.current = window.setTimeout(() => {
      setActive(null);
      setDeliveredAction(null);
    }, 240);
  }, [clearHideTimer]);

  const showForElement = useCallback(
    (el: HTMLElement, entity: DetectedProseEntity) => {
      clearHideTimer();
      const rect = el.getBoundingClientRect();
      const top = Math.max(56, rect.top - 40);
      const left = Math.min(window.innerWidth - 320, Math.max(12, rect.left));
      setDeliveredAction(null);
      setActive({ entity, anchorEl: el, top, left });
    },
    [clearHideTimer],
  );

  useEffect(() => {
    const root = containerRef.current;
    if (!root) return;

    const entityMap = new WeakMap<HTMLElement, DetectedProseEntity>();
    const codeEls = Array.from(root.querySelectorAll<HTMLElement>('code'));

    for (const codeEl of codeEls) {
      const parentPre = codeEl.closest('pre');
      const isCodeBlock = Boolean(parentPre);
      let explicitDirective: string | undefined;

      const nextSibling = codeEl.nextSibling;
      if (nextSibling && nextSibling.nodeType === Node.TEXT_NODE && nextSibling.textContent) {
        const match = nextSibling.textContent.match(EXPLICIT_DIRECTIVE_RE);
        if (match) {
          explicitDirective = match[1];
          nextSibling.textContent = nextSibling.textContent.slice(match[0].length);
        }
      }

      const text = (codeEl.textContent || '').trim();
      const detected = detectExecutableEntity(text, explicitDirective, isCodeBlock);
      if (!detected) continue;

      const targetEl = isCodeBlock && parentPre ? parentPre : codeEl;
      entityMap.set(targetEl, detected);
      targetEl.setAttribute('data-xj-prose-entity', detected.kind);
      targetEl.setAttribute('tabindex', targetEl.getAttribute('tabindex') || '0');
      targetEl.style.cursor = 'pointer';
      if (!isCodeBlock) {
        targetEl.style.textDecoration = 'underline';
        targetEl.style.textDecorationStyle = 'dotted';
        targetEl.style.textUnderlineOffset = '3px';
      }
    }

    const onPointerOver = (event: Event) => {
      const target = (event.target as HTMLElement | null)?.closest<HTMLElement>('[data-xj-prose-entity]');
      if (!target || !root.contains(target)) return;
      const entity = entityMap.get(target);
      if (entity) showForElement(target, entity);
    };

    const onPointerOut = (event: PointerEvent) => {
      const related = event.relatedTarget as HTMLElement | null;
      if (related?.closest?.('[data-testid="executable-prose-toolbar"]')) return;
      const target = (event.target as HTMLElement | null)?.closest<HTMLElement>('[data-xj-prose-entity]');
      if (target) scheduleHide();
    };

    const onClick = (event: MouseEvent) => {
      const target = (event.target as HTMLElement | null)?.closest<HTMLElement>('[data-xj-prose-entity]');
      if (!target || !root.contains(target)) return;
      const entity = entityMap.get(target);
      if (entity) showForElement(target, entity);
    };

    const onFocusIn = (event: FocusEvent) => {
      const target = (event.target as HTMLElement | null)?.closest<HTMLElement>('[data-xj-prose-entity]');
      if (!target || !root.contains(target)) return;
      const entity = entityMap.get(target);
      if (entity) showForElement(target, entity);
    };

    root.addEventListener('pointerover', onPointerOver);
    root.addEventListener('pointerout', onPointerOut);
    root.addEventListener('click', onClick);
    root.addEventListener('focusin', onFocusIn);

    return () => {
      root.removeEventListener('pointerover', onPointerOver);
      root.removeEventListener('pointerout', onPointerOut);
      root.removeEventListener('click', onClick);
      root.removeEventListener('focusin', onFocusIn);
      clearHideTimer();
    };
  }, [clearHideTimer, containerRef, contentKey, scheduleHide, showForElement]);

  useEffect(() => {
    if (!active) return;
    return escStack.push('executable-prose-toolbar', ESCAPE_LEVEL.INLINE_TOOLBAR, () => {
      setActive(null);
      setDeliveredAction(null);
      return true;
    });
  }, [active]);

  useEffect(() => {
    return () => {
      clearHideTimer();
      if (deliveredTimerRef.current !== null) window.clearTimeout(deliveredTimerRef.current);
    };
  }, [clearHideTimer]);

  if (!active) return null;

  const actions = getActionsForEntity(active.entity, isHighStakesExam).slice(0, 3);

  const handleActionClick = async (spec: ActionSpec, triggerEl: HTMLElement) => {
    const payload = spec.payloadTransform
      ? spec.payloadTransform(active.entity.value, active.entity.kind)
      : active.entity.value;

    const isExecutionAction =
      spec.id === 'exec' || spec.id === 'exec-interrupt' || spec.id === 'type-text';

    if (isExecutionAction && (active.entity.highRisk || isHighRiskCommand(payload))) {
      const confirmed = await confirmPopover.open({
        anchor: triggerEl,
        title: '高危命令执行确认',
        message: `即将向实验环境发送高危指令：${payload.slice(0, 96)}，请确认不会破坏实验数据。`,
        confirmLabel: '确认执行',
        cancelLabel: '取消',
        tone: 'danger',
      });
      if (!confirmed) return;
    }

    const ok = await onInject(spec.id, payload, active.entity);
    if (ok) {
      if (deliveredTimerRef.current !== null) window.clearTimeout(deliveredTimerRef.current);
      deliveredTimerRef.current = window.setTimeout(() => {
        setDeliveredAction(spec.id);
      }, 140);
    }
  };

  return (
    <div
      data-testid="executable-prose-toolbar"
      data-entity-kind={active.entity.kind}
      role="toolbar"
      aria-label="可执行题干快捷操作"
      onPointerEnter={clearHideTimer}
      onPointerLeave={scheduleHide}
      onPointerDown={(e) => e.preventDefault()}
      style={{
        position: 'fixed',
        top: active.top,
        left: active.left,
        zIndex: 'var(--cgpt-z-popover, 70)' as any,
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        padding: '4px 6px',
        borderRadius: 'var(--cgpt-radius-menu, 12px)',
        background: 'var(--cgpt-bg-elevated)',
        border: '1px solid var(--cgpt-border-default)',
        boxShadow: 'var(--cgpt-shadow-popover)',
      }}
    >
      {actions.map((spec) => {
        const Icon = deliveredAction === spec.id ? Check : spec.icon;
        const isDone = deliveredAction === spec.id;
        return (
          <button
            key={spec.id}
            type="button"
            className="xj-btn xj-btn-ghost xj-btn-sm"
            data-testid={`prose-action-${spec.id}`}
            style={{
              height: 26,
              paddingInline: 8,
              fontSize: 12,
              color: isDone ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-text-primary)',
              transition: 'color var(--cgpt-dur-micro, 140ms) var(--cgpt-ease-micro)',
            }}
            onClick={(e) => void handleActionClick(spec, e.currentTarget)}
          >
            <Icon size={13} strokeWidth={1.75} />
            <span>{isDone ? '已送达' : spec.label}</span>
          </button>
        );
      })}
    </div>
  );
}
