export interface XjAnchorTarget {
  slide?: number;
  heading?: string;
  quote?: { start: number; end: number };
  file?: { path: string; line?: number };
  cam?: string;
  panel?: 'tutor' | 'notes' | 'qa' | 'lab' | 'canvas';
  msg?: string;
  student?: string;
  item?: string;
  step?: number;
  raw: Record<string, string>;
}

const VALID_PANELS = new Set(['tutor', 'notes', 'qa', 'lab', 'canvas']);

export function parseXjHash(hash: string): XjAnchorTarget | null {
  const cleaned = String(hash || '').trim().replace(/^#/, '');
  if (!cleaned.startsWith('xj:')) return null;

  const body = cleaned.slice(3);
  if (!body) return null;

  const raw: Record<string, string> = {};
  for (const segment of body.split('&')) {
    if (!segment) continue;
    const eqIndex = segment.indexOf('=');
    if (eqIndex <= 0) continue;
    const key = decodeURIComponent(segment.slice(0, eqIndex)).trim().toLowerCase();
    const val = decodeURIComponent(segment.slice(eqIndex + 1)).trim();
    if (!key || !val) continue;
    raw[key] = val;
  }

  if (Object.keys(raw).length === 0) return null;

  const target: XjAnchorTarget = { raw };

  if (raw.slide !== undefined) {
    const n = Number(raw.slide);
    if (Number.isInteger(n) && n >= 0) target.slide = n;
  }

  if (raw.heading) {
    target.heading = raw.heading;
  }

  if (raw.quote) {
    const quoteMatch = /^(\d+)-(\d+)$/.exec(raw.quote);
    if (quoteMatch) {
      const start = Number(quoteMatch[1]);
      const end = Number(quoteMatch[2]);
      if (end >= start) target.quote = { start, end };
    }
  }

  if (raw.file) {
    const lineMatch = /^(.*?):L?(\d+)$/i.exec(raw.file);
    if (lineMatch && lineMatch[1]) {
      target.file = { path: lineMatch[1], line: Number(lineMatch[2]) };
    } else {
      target.file = { path: raw.file };
    }
  }

  if (raw.cam) {
    target.cam = raw.cam;
  }

  if (raw.panel && VALID_PANELS.has(raw.panel.toLowerCase())) {
    target.panel = raw.panel.toLowerCase() as XjAnchorTarget['panel'];
  }

  if (raw.msg) target.msg = raw.msg;
  if (raw.student) target.student = raw.student;
  if (raw.item) target.item = raw.item;

  if (raw.step !== undefined) {
    const s = Number(raw.step);
    if (Number.isInteger(s) && s >= 0) target.step = s;
  }

  return target;
}

export function buildXjHash(target: Partial<Omit<XjAnchorTarget, 'raw'>>): string {
  const parts: string[] = [];
  if (target.slide !== undefined) parts.push(`slide=${target.slide}`);
  if (target.heading) parts.push(`heading=${encodeURIComponent(target.heading)}`);
  if (target.quote) parts.push(`quote=${target.quote.start}-${target.quote.end}`);
  if (target.file) {
    const fileVal =
      target.file.line !== undefined
        ? `${target.file.path}:L${target.file.line}`
        : target.file.path;
    parts.push(`file=${encodeURIComponent(fileVal)}`);
  }
  if (target.cam) parts.push(`cam=${encodeURIComponent(target.cam)}`);
  if (target.panel) parts.push(`panel=${encodeURIComponent(target.panel)}`);
  if (target.msg) parts.push(`msg=${encodeURIComponent(target.msg)}`);
  if (target.student) parts.push(`student=${encodeURIComponent(target.student)}`);
  if (target.item) parts.push(`item=${encodeURIComponent(target.item)}`);
  if (target.step !== undefined) parts.push(`step=${target.step}`);
  return parts.length > 0 ? `#xj:${parts.join('&')}` : '';
}

export function pulseElement(element: HTMLElement | null, durationMs = 1200): void {
  if (!element) return;
  const reduced =
    typeof window !== 'undefined' &&
    (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ||
      document.documentElement.dataset.aiseceduMotion === 'reduced');

  element.scrollIntoView({
    block: 'center',
    behavior: reduced ? 'auto' : 'smooth',
  });
  element.removeAttribute('data-xj-pulse');
  void element.offsetWidth;
  element.setAttribute('data-xj-pulse', 'true');
  window.setTimeout(() => {
    element.removeAttribute('data-xj-pulse');
  }, durationMs);
}

export function locateAndPulseAnchor(
  target: XjAnchorTarget,
  root: ParentNode = document,
): HTMLElement | null {
  const selectors: string[] = [];
  if (target.heading) {
    const safe = CSS.escape(target.heading);
    selectors.push(`#${safe}`, `[data-xj-anchor="heading:${safe}"]`, `[data-heading="${safe}"]`);
  }
  if (target.slide !== undefined) {
    selectors.push(`[data-xj-anchor="slide:${target.slide}"]`, `[data-slide="${target.slide}"]`);
  }
  if (target.file) {
    if (target.file.line !== undefined) {
      selectors.push(`[data-xj-line="${target.file.line}"]`, `[data-line="${target.file.line}"]`);
    }
    selectors.push(`[data-xj-file="${CSS.escape(target.file.path)}"]`);
  }
  if (target.step !== undefined) {
    selectors.push(`[data-xj-step="${target.step}"]`);
  }
  if (target.msg) {
    selectors.push(`[data-message-id="${CSS.escape(target.msg)}"]`, `#msg-${CSS.escape(target.msg)}`);
  }
  if (target.item) {
    selectors.push(`[data-xj-item="${CSS.escape(target.item)}"]`);
  }

  for (const selector of selectors) {
    try {
      const found = root.querySelector<HTMLElement>(selector);
      if (found) {
        pulseElement(found);
        return found;
      }
    } catch {
      continue;
    }
  }
  return null;
}
