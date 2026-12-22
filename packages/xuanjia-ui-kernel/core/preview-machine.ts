import type { XuanjiaShellBus } from './bus.ts';
import { safeInternalPath } from './deeplink-contract.ts';

export const PREVIEW_ENDPOINT = '/pwncollege_api/v1/session/preview';
const MIRROR_ORIGIN_KEY = 'xj:mirror-origin';

export interface MirrorPreviewOrigin {
  returnHref: string;
  originTitle?: string;
  scrollTop?: number;
  threadId?: string | null;
  artifactId?: string | null;
}

export interface PreviewMachineOptions {
  bus?: XuanjiaShellBus;
  getCsrfNonce?: () => string;
  onNavigate?: (href: string, dir: 'forward' | 'back') => void;
  onToast?: (message: string, variant?: 'info' | 'success' | 'warning' | 'error' | 'preview') => void;
  onStateChange?: (active: boolean, scopeMismatch: boolean) => void;
}

export function cleanPreviewExitQuery(): void {
  if (typeof window === 'undefined' || typeof history === 'undefined') return;
  try {
    const url = new URL(window.location.href);
    if (url.searchParams.get('preview') === 'exit') {
      url.searchParams.delete('preview');
      history.replaceState(history.state ?? {}, '', `${url.pathname}${url.search}${url.hash}`);
    }
  } catch {
    return;
  }
}

export function readMirrorOrigin(storage?: Storage | null): MirrorPreviewOrigin | null {
  const store = storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
  if (!store) return null;
  try {
    const raw = store.getItem(MIRROR_ORIGIN_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    const safeHref = safeInternalPath(parsed?.returnHref);
    if (!safeHref) return null;
    return {
      returnHref: safeHref,
      originTitle: typeof parsed.originTitle === 'string' ? parsed.originTitle : undefined,
      scrollTop: typeof parsed.scrollTop === 'number' ? parsed.scrollTop : undefined,
      threadId: parsed.threadId ?? null,
      artifactId: parsed.artifactId ?? null,
    };
  } catch {
    return null;
  }
}

export function saveMirrorOrigin(origin: MirrorPreviewOrigin, storage?: Storage | null): void {
  const safeHref = safeInternalPath(origin.returnHref);
  if (!safeHref) return;
  const store = storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
  if (!store) return;
  try {
    store.setItem(MIRROR_ORIGIN_KEY, JSON.stringify({ ...origin, returnHref: safeHref }));
  } catch {
    return;
  }
}

export function clearMirrorOrigin(storage?: Storage | null): void {
  const store = storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
  if (!store) return;
  try {
    store.removeItem(MIRROR_ORIGIN_KEY);
  } catch {
    return;
  }
}

export function isPreviewScopeMismatchResponse(status: number, data: unknown): boolean {
  if (status !== 409) return false;
  if (!data || typeof data !== 'object') return false;
  const rec = data as Record<string, unknown>;
  return rec.error === 'PREVIEW_SCOPE_MISMATCH' || rec.errorCode === 'PREVIEW_SCOPE_MISMATCH' || rec.scopeMismatch === true;
}

export class PreviewMachine {
  private active: boolean;
  private scopeMismatch: boolean;
  private options: PreviewMachineOptions;

  constructor(initialActive: boolean, initialScopeMismatch = false, options: PreviewMachineOptions = {}) {
    this.active = initialActive;
    this.scopeMismatch = initialScopeMismatch;
    this.options = options;
    cleanPreviewExitQuery();
  }

  isActive(): boolean {
    return this.active;
  }

  isScopeMismatch(): boolean {
    return this.scopeMismatch;
  }

  syncExternal(active: boolean): void {
    this.active = active;
    if (!active) this.scopeMismatch = false;
    if (typeof document !== 'undefined') {
      if (active) document.documentElement.dataset.xjPreview = 'student';
      else document.documentElement.removeAttribute('data-xj-preview');
    }
    this.options.onStateChange?.(this.active, this.scopeMismatch);
  }

  async enter(targetHref?: string): Promise<boolean> {
    if (typeof window === 'undefined') return false;
    const here = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    const stage = document.getElementById('main-content');
    saveMirrorOrigin({
      returnHref: here,
      originTitle: document.title.replace(/\s*·\s*玄甲$/, '') || '原页面',
      scrollTop: stage ? stage.scrollTop : window.scrollY,
    });

    const ok = await this.postPreviewToggle(true, here);
    if (!ok) return false;

    this.active = true;
    this.scopeMismatch = false;
    document.documentElement.dataset.xjPreview = 'student';
    this.options.bus?.publish({ type: 'mirror.preview.toggled', previewActive: true });
    this.options.onStateChange?.(true, false);

    const dest = safeInternalPath(targetHref) || here;
    if (this.options.onNavigate) {
      this.options.onNavigate(dest, 'forward');
    } else {
      window.location.assign(dest);
    }
    return true;
  }

  async exit(opts: { returnToOrigin?: boolean; stayInPlace?: boolean } = {}): Promise<boolean> {
    if (typeof window === 'undefined') return false;
    const origin = readMirrorOrigin();
    const ok = await this.postPreviewToggle(false, origin?.returnHref);
    if (!ok) return false;

    this.active = false;
    this.scopeMismatch = false;
    document.documentElement.removeAttribute('data-xj-preview');
    this.options.bus?.publish({ type: 'mirror.preview.toggled', previewActive: false });
    this.options.onStateChange?.(false, false);

    if (opts.stayInPlace) {
      clearMirrorOrigin();
      cleanPreviewExitQuery();
      this.options.onToast?.('已退出学生视角预览', 'success');
      return true;
    }

    const currentUrl = new URL(window.location.href);
    currentUrl.searchParams.delete('preview');
    const cleanHere = `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`;

    let dest = cleanHere;
    if (opts.returnToOrigin !== false && origin?.returnHref && origin.returnHref !== cleanHere) {
      dest = origin.returnHref;
    }
    clearMirrorOrigin();

    if (this.options.onNavigate) {
      this.options.onNavigate(dest, 'back');
    } else {
      window.location.assign(dest);
    }
    return true;
  }

  async toggle(targetHref?: string): Promise<boolean> {
    if (this.active || this.scopeMismatch) {
      return this.exit({ returnToOrigin: true });
    }
    return this.enter(targetHref);
  }

  private async postPreviewToggle(active: boolean, returnHref?: string): Promise<boolean> {
    try {
      const headers: Record<string, string> = {
        Accept: 'application/json',
        'Content-Type': 'application/json',
      };
      const nonce = this.options.getCsrfNonce?.() || (window as any).init?.csrfNonce || '';
      if (nonce) headers['CSRF-Token'] = nonce;
      const res = await fetch(PREVIEW_ENDPOINT, {
        method: 'POST',
        credentials: 'same-origin',
        headers,
        body: JSON.stringify({ active, returnHref: safeInternalPath(returnHref) || undefined }),
      });
      if (!res.ok) {
        this.options.onToast?.('切换预览模式失败，请稍后重试', 'error');
        return false;
      }
      return true;
    } catch {
      this.options.onToast?.('网络异常，无法切换预览模式', 'error');
      return false;
    }
  }
}
