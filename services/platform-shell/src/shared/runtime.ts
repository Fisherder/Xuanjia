import {
  ConfirmPopoverController,
  EscLifoStack,
  normalizeShellSpaceId,
  PlatformShortcutDispatcher,
  RovingControlsController,
  SheetHistoryController,
  ToastQueue,
  XuanjiaShellBus,
  type LiveActivitySnapshot,
  type SheetDescriptor,
  type ShellSpaceId,
  type ToastEntry,
} from '../../../../packages/xuanjia-ui-kernel/index.ts';

export type ToastItem = ToastEntry;
export type DockOpenRequest = SheetDescriptor;

export interface AvailableSpaceItem {
  id: ShellSpaceId;
  label: string;
  href: string;
  shortcut?: string;
}

export interface ShellBootstrap {
  authed: boolean;
  userId?: number | null;
  userName?: string;
  space: ShellSpaceId;
  spineMode?: string;
  shellLayout?: string;
  scene: string;
  title: string;
  backAnchor?: { href: string; label: string } | null;
  dojoRef?: string;
  dojoName?: string;
  moduleId?: string;
  moduleName?: string;
  isTeacher: boolean;
  isAdmin: boolean;
  isPreviewStudent: boolean;
  previewScopeMismatch: boolean;
  previewExitEndpoint?: string;
  availableSpaces: AvailableSpaceItem[];
  navigation: Array<{ key?: string; label: string; href: string; icon?: string; current?: boolean }>;
  liveSummary?: LiveActivitySnapshot;
  csrfNonce?: string;
  playerAssetUrl?: string;
}

const sharedRuntime: Record<string, any> =
  typeof globalThis !== 'undefined'
    ? ((globalThis as any).__XJ_SHARED_RUNTIME__ ??= {})
    : {};

export const shellBus: XuanjiaShellBus =
  sharedRuntime.shellBus ?? (sharedRuntime.shellBus = new XuanjiaShellBus());
export const escStack: EscLifoStack =
  sharedRuntime.escStack ?? (sharedRuntime.escStack = new EscLifoStack());
export const shortcutDispatcher: PlatformShortcutDispatcher =
  sharedRuntime.shortcutDispatcher ?? (sharedRuntime.shortcutDispatcher = new PlatformShortcutDispatcher());
export const toastQueue: ToastQueue =
  sharedRuntime.toastQueue ?? (sharedRuntime.toastQueue = new ToastQueue());
export const sheetHistory: SheetHistoryController =
  sharedRuntime.sheetHistory ?? (sharedRuntime.sheetHistory = new SheetHistoryController());
export const confirmPopover: ConfirmPopoverController =
  sharedRuntime.confirmPopover ?? (sharedRuntime.confirmPopover = new ConfirmPopoverController(escStack));
export const rovingControls: RovingControlsController =
  sharedRuntime.rovingControls ?? (sharedRuntime.rovingControls = new RovingControlsController(escStack));

export function getCsrfNonce(): string {
  const initObj = (window as any).init;
  if (initObj && typeof initObj.csrfNonce === 'string') return initObj.csrfNonce;
  const meta = document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]');
  return meta?.content || '';
}

export function isPreviewStudentActive(): boolean {
  return (
    document.documentElement.dataset.xjPreview === 'student' ||
    new URLSearchParams(window.location.search).get('preview') === 'student'
  );
}

export async function apiJson<T = any>(
  url: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal; headers?: Record<string, string> } = {},
): Promise<{ ok: boolean; status: number; data: T | null }> {
  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...(options.headers || {}),
  };
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  const nonce = getCsrfNonce();
  if (nonce && options.method && options.method !== 'GET') {
    headers['CSRF-Token'] = nonce;
  }
  if (isPreviewStudentActive()) {
    headers['X-XJ-Preview'] = 'student';
  }
  const response = await fetch(url, {
    method: options.method || 'GET',
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    credentials: 'same-origin',
    signal: options.signal,
  });
  let data: T | null = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  return { ok: response.ok, status: response.status, data };
}

function defaultHrefForSpace(id: ShellSpaceId): string {
  if (id === 'learn') return '/student';
  if (id === 'teach') return '/teacher/courses';
  if (id === 'govern') return '/admin';
  return '/dojos';
}

function normalizeAvailableSpaces(rawSpaces: unknown): AvailableSpaceItem[] {
  if (!Array.isArray(rawSpaces)) return [];
  const seen = new Set<ShellSpaceId>();
  const list: AvailableSpaceItem[] = [];
  for (const item of rawSpaces) {
    if (!item || typeof item !== 'object') continue;
    const rec = item as Record<string, any>;
    const id = normalizeShellSpaceId(rec.id);
    if (seen.has(id)) continue;
    seen.add(id);
    const rawHref = typeof rec.href === 'string' && rec.href.trim()
      ? rec.href.trim()
      : typeof rec.homeHref === 'string' && rec.homeHref.trim()
        ? rec.homeHref.trim()
        : defaultHrefForSpace(id);
    const shortcut =
      typeof rec.shortcut === 'string'
        ? rec.shortcut
        : id === 'learn'
          ? '⌘⇧1'
          : id === 'teach'
            ? '⌘⇧2'
            : id === 'govern'
              ? '⌘⇧3'
              : '';
    list.push({
      id,
      label: String(rec.label || id),
      href: rawHref,
      shortcut,
    });
  }
  return list;
}

export function readShellBootstrap(): ShellBootstrap {
  const el = document.getElementById('xj-shell-bootstrap');
  if (el?.textContent) {
    try {
      const parsed = JSON.parse(el.textContent);
      if (parsed && typeof parsed === 'object') {
        const space = normalizeShellSpaceId(parsed.space);
        return {
          ...(parsed as ShellBootstrap),
          space,
          isPreviewStudent: Boolean(parsed.isPreviewStudent || parsed.previewActive),
          previewScopeMismatch: Boolean(parsed.previewScopeMismatch),
          availableSpaces: normalizeAvailableSpaces(parsed.availableSpaces),
        };
      }
    } catch {
      void 0;
    }
  }
  const initObj = (window as any).init || {};
  const prod = initObj.product || {};
  const mode = normalizeShellSpaceId(document.documentElement.dataset.xjSpace || prod.mode || 'portal');
  return {
    authed: Boolean(initObj.userId),
    userId: initObj.userId || null,
    userName: prod.userName || '用户',
    space: mode,
    scene: document.documentElement.dataset.xjScene || 'global',
    title: document.title.replace(/\s*·\s*玄甲$/, '') || '玄甲',
    dojoRef: initObj.dojo || '',
    moduleId: initObj.module || '',
    isTeacher: document.body.dataset.productRole === 'teacher',
    isAdmin: mode === 'govern',
    isPreviewStudent: isPreviewStudentActive(),
    previewScopeMismatch: false,
    availableSpaces: normalizeAvailableSpaces(prod.availableModes),
    navigation: Array.isArray(prod.navigation) ? prod.navigation : [],
    csrfNonce: initObj.csrfNonce || '',
  };
}

export function applyThemeToDocument(appearance?: string, palette?: string, motion?: string): void {
  const html = document.documentElement;
  let resolved: 'light' | 'dark' = 'light';
  if (appearance === 'dark' || palette === 'midnight') {
    resolved = 'dark';
  } else if (appearance === 'system') {
    resolved = window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  } else if (appearance === 'light') {
    resolved = 'light';
  } else {
    resolved = html.dataset.aiseceduTheme === 'dark' ? 'dark' : 'light';
  }

  html.dataset.aiseceduTheme = resolved;
  html.dataset.theme = resolved;
  if (appearance) html.dataset.aiseceduAppearance = appearance;
  if (palette) html.dataset.aiseceduPalette = palette;
  if (motion === 'reduced' || motion === 'full') {
    html.dataset.aiseceduMotion = motion;
    html.dataset.motion = motion;
  }
  html.style.colorScheme = resolved;
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.content = resolved === 'dark' ? '#212121' : '#ffffff';
}

export function navigateWithTransition(href: string, dir: 'forward' | 'back' | 'peer' | 'space' = 'peer'): void {
  try {
    sessionStorage.setItem('xj:nav-intent', dir);
  } catch {
    void 0;
  }
  window.location.assign(href);
}
