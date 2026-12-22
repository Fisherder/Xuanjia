export type DisplayScaleMode = 'crisp-integer' | 'native-hidpi' | 'dynamic-fit' | 'pixel-1to1';

export interface ViewportZoomState {
  zoom: number;
  tx: number;
  ty: number;
}

export interface GuestResolutionResult {
  mode: DisplayScaleMode;
  guestWidth: number;
  guestHeight: number;
  scaleFactor: number;
  integerMultiplier: number;
  canvasPhysicalWidth: number;
  canvasPhysicalHeight: number;
  cssWidth: number;
  cssHeight: number;
  imageRendering: 'pixelated' | 'auto';
  smoothingQuality: 'low' | 'medium' | 'high';
}

export interface RectLike {
  left: number;
  top: number;
  width?: number;
  height?: number;
}

export interface GuestPoint {
  x: number;
  y: number;
}

export interface ScaledHotspot {
  x: number;
  y: number;
  scale: number;
}

export interface PhysicalBoxSize {
  width: number;
  height: number;
  dpr: number;
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export function align2(value: number): number {
  if (!Number.isFinite(value) || value < 2) return 2;
  return Math.floor(value / 2) * 2;
}

export function computeGuestResolution(
  physW: number,
  physH: number,
  dpr: number,
  mode: DisplayScaleMode,
  fixedGuestW?: number,
  fixedGuestH?: number,
): GuestResolutionResult {
  const safeDpr = Number.isFinite(dpr) && dpr > 0 ? dpr : 1;
  const safePhysW = Math.max(2, Math.round(Number.isFinite(physW) ? physW : 1024));
  const safePhysH = Math.max(2, Math.round(Number.isFinite(physH) ? physH : 768));

  if (mode === 'crisp-integer') {
    const integerMultiplier = Math.max(1, Math.floor(safeDpr));
    const guestWidth = align2(clamp(Math.floor(safePhysW / integerMultiplier), 800, 1920));
    const guestHeight = align2(clamp(Math.floor(safePhysH / integerMultiplier), 600, 1200));
    const canvasPhysicalWidth = integerMultiplier * guestWidth;
    const canvasPhysicalHeight = integerMultiplier * guestHeight;
    return {
      mode,
      guestWidth,
      guestHeight,
      scaleFactor: 1,
      integerMultiplier,
      canvasPhysicalWidth,
      canvasPhysicalHeight,
      cssWidth: canvasPhysicalWidth / safeDpr,
      cssHeight: canvasPhysicalHeight / safeDpr,
      imageRendering: 'pixelated',
      smoothingQuality: 'low',
    };
  }

  if (mode === 'native-hidpi') {
    const guestWidth = align2(clamp(safePhysW, 320, 3840));
    const guestHeight = align2(clamp(safePhysH, 240, 2160));
    return {
      mode,
      guestWidth,
      guestHeight,
      scaleFactor: safeDpr,
      integerMultiplier: 1,
      canvasPhysicalWidth: guestWidth,
      canvasPhysicalHeight: guestHeight,
      cssWidth: guestWidth / safeDpr,
      cssHeight: guestHeight / safeDpr,
      imageRendering: 'auto',
      smoothingQuality: 'high',
    };
  }

  const cssBoxW = safePhysW / safeDpr;
  const cssBoxH = safePhysH / safeDpr;

  if (mode === 'pixel-1to1') {
    const guestWidth = fixedGuestW && fixedGuestW > 0 ? align2(fixedGuestW) : align2(Math.max(320, Math.round(cssBoxW)));
    const guestHeight = fixedGuestH && fixedGuestH > 0 ? align2(fixedGuestH) : align2(Math.max(240, Math.round(cssBoxH)));
    return {
      mode,
      guestWidth,
      guestHeight,
      scaleFactor: 1,
      integerMultiplier: 1,
      canvasPhysicalWidth: guestWidth,
      canvasPhysicalHeight: guestHeight,
      cssWidth: guestWidth,
      cssHeight: guestHeight,
      imageRendering: 'pixelated',
      smoothingQuality: 'low',
    };
  }

  const guestWidth =
    fixedGuestW && fixedGuestW > 0
      ? align2(fixedGuestW)
      : align2(clamp(Math.round(cssBoxW), 640, 3840));
  const guestHeight =
    fixedGuestH && fixedGuestH > 0
      ? align2(fixedGuestH)
      : align2(clamp(Math.round(cssBoxH), 480, 2160));
  const baseScale = Math.min(cssBoxW / guestWidth, cssBoxH / guestHeight);
  const physScale = baseScale * safeDpr;
  const isIntegerOrMagnified =
    physScale >= 2.0 || (physScale >= 1.0 && Math.abs(physScale - Math.round(physScale)) < 0.01);
  const cssWidth = Math.max(1, Math.round(guestWidth * baseScale));
  const cssHeight = Math.max(1, Math.round(guestHeight * baseScale));

  return {
    mode: 'dynamic-fit',
    guestWidth,
    guestHeight,
    scaleFactor: baseScale,
    integerMultiplier: Math.max(1, Math.round(physScale)),
    canvasPhysicalWidth: Math.round(cssWidth * safeDpr),
    canvasPhysicalHeight: Math.round(cssHeight * safeDpr),
    cssWidth,
    cssHeight,
    imageRendering: isIntegerOrMagnified ? 'pixelated' : 'auto',
    smoothingQuality: 'high',
  };
}

export function computeAnchorZoom(
  prev: ViewportZoomState,
  deltaY: number,
  anchorX: number,
  anchorY: number,
  min = 1,
  max = 4,
): ViewportZoomState {
  const safeMin = Math.max(0.25, min);
  const safeMax = Math.max(safeMin, max);
  const currentZoom = clamp(Number.isFinite(prev.zoom) ? prev.zoom : 1, safeMin, safeMax);
  const nextZoom = clamp(currentZoom * Math.exp(-deltaY * 0.008), safeMin, safeMax);
  if (safeMin === 1 && nextZoom <= 1.000001 && deltaY > 0) {
    return { zoom: 1, tx: 0, ty: 0 };
  }
  const ratio = nextZoom / currentZoom;
  return {
    zoom: nextZoom,
    tx: anchorX - ratio * (anchorX - prev.tx),
    ty: anchorY - ratio * (anchorY - prev.ty),
  };
}

export function mapHostToGuestPoint(
  clientX: number,
  clientY: number,
  rect: RectLike,
  offsetX: number,
  offsetY: number,
  baseScale: number,
  zoom: number,
  guestW: number,
  guestH: number,
  tx = 0,
  ty = 0,
): GuestPoint {
  const scale = Math.max(1e-6, baseScale * zoom);
  const maxX = Math.max(0, Math.floor(guestW) - 1);
  const maxY = Math.max(0, Math.floor(guestH) - 1);
  const rawX = Math.floor((clientX - rect.left - offsetX - tx) / scale);
  const rawY = Math.floor((clientY - rect.top - offsetY - ty) / scale);
  return {
    x: clamp(rawX, 0, maxX),
    y: clamp(rawY, 0, maxY),
  };
}

export function computeScaledHotspot(
  hx: number,
  hy: number,
  baseScale: number,
  zoom: number,
): ScaledHotspot {
  const scale = clamp(baseScale * zoom, 0.75, 2.5);
  return {
    x: Math.round(hx * scale),
    y: Math.round(hy * scale),
    scale,
  };
}

export function observePhysicalBox(
  el: Element,
  cb: (size: PhysicalBoxSize) => void,
): () => void {
  let disposed = false;
  let lastW = -1;
  let lastH = -1;
  let lastDpr = -1;
  let mediaQuery: MediaQueryList | null = null;

  const emit = (width: number, height: number, dpr: number) => {
    if (disposed) return;
    const roundedW = Math.max(1, Math.round(width));
    const roundedH = Math.max(1, Math.round(height));
    if (roundedW === lastW && roundedH === lastH && dpr === lastDpr) return;
    lastW = roundedW;
    lastH = roundedH;
    lastDpr = dpr;
    cb({ width: roundedW, height: roundedH, dpr });
  };

  const measureFallback = () => {
    const dpr = typeof window !== 'undefined' && window.devicePixelRatio ? window.devicePixelRatio : 1;
    const rect = el.getBoundingClientRect();
    emit(rect.width * dpr, rect.height * dpr, dpr);
  };

  const handleDprChange = () => {
    watchDpr();
    measureFallback();
  };

  const watchDpr = () => {
    if (mediaQuery) {
      mediaQuery.removeEventListener('change', handleDprChange);
      mediaQuery = null;
    }
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const dpr = window.devicePixelRatio || 1;
    mediaQuery = window.matchMedia(`(resolution: ${dpr}dppx)`);
    mediaQuery.addEventListener('change', handleDprChange);
  };

  let observer: ResizeObserver | null = null;
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry) return;
      const dpr = typeof window !== 'undefined' && window.devicePixelRatio ? window.devicePixelRatio : 1;
      const dpBox = (entry as ResizeObserverEntry & {
        devicePixelContentBoxSize?: ReadonlyArray<{ inlineSize: number; blockSize: number }>;
      }).devicePixelContentBoxSize;
      if (dpBox && dpBox.length > 0 && dpBox[0].inlineSize > 0 && dpBox[0].blockSize > 0) {
        emit(dpBox[0].inlineSize, dpBox[0].blockSize, dpr);
        return;
      }
      const rect = entry.contentRect;
      emit(rect.width * dpr, rect.height * dpr, dpr);
    });
    try {
      observer.observe(el, { box: 'device-pixel-content-box' } as ResizeObserverOptions);
    } catch {
      observer.observe(el);
    }
  } else {
    measureFallback();
  }

  watchDpr();

  return () => {
    disposed = true;
    observer?.disconnect();
    observer = null;
    if (mediaQuery) {
      mediaQuery.removeEventListener('change', handleDprChange);
      mediaQuery = null;
    }
  };
}
