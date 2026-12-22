(function () {
  'use strict';
  if (window.XuanjiaConsoleFrame) return;

  document.documentElement.dataset.consoleBridge = 'loaded';
  document.documentElement.dataset.consoleVersion = '20261220-console-v2';

  const CHANNEL_V2 = 'xuanjia:console-v2';
  const VALID_CHANNELS = new Set([CHANNEL_V2, 'xuanjia:console-v1']);
  const NONCE_RE = /^[a-f0-9]{32,64}$/;
  const MAX_CLIPBOARD_BYTES = 262144;
  const MAX_TYPE_TEXT_CHARS = 4096;
  const FALLBACK_DOT_CURSOR =
    'url("data:image/svg+xml,' +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><circle cx="4" cy="4" r="3" fill="#fff" stroke="#000" stroke-width="1.2"/></svg>'
    ) +
    '") 4 4, crosshair';

  function nowMs() {
    return typeof performance !== 'undefined' && typeof performance.now === 'function' ? performance.now() : Date.now();
  }

  function resolveSelfOrigin() {
    const loc = (typeof location !== 'undefined' ? location : null) || window.location;
    if (loc && typeof loc.origin === 'string' && /^https?:\/\//.test(loc.origin)) {
      return loc.origin;
    }
    return '';
  }

  function resolveInitialOrigin() {
    const selfOrigin = resolveSelfOrigin();
    if (typeof document !== 'undefined' && document.referrer) {
      try {
        const parsed = new URL(document.referrer);
        if ((parsed.protocol === 'http:' || parsed.protocol === 'https:') && selfOrigin && parsed.origin === selfOrigin) {
          return parsed.origin;
        }
      } catch (_) {
      }
    }
    if (typeof window.XuanjiaConsoleParentOrigin === 'string' && /^https?:\/\//.test(window.XuanjiaConsoleParentOrigin)) {
      return window.XuanjiaConsoleParentOrigin;
    }
    if (typeof document !== 'undefined' && document.referrer) {
      try {
        const parsed = new URL(document.referrer);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return parsed.origin;
      } catch (_) {
      }
    }
    return selfOrigin;
  }

  let activeChannel = CHANNEL_V2;
  let allowedOrigin = resolveInitialOrigin();
  let session = null;
  let rfb = null;
  let ui = null;
  let kind = window.XuanjiaConsoleKind === 'code' ? 'code' : 'desktop';
  let standalone = null;
  let lastTarget = null;
  let lastCopy = '';
  let stagedText = null;
  let resizeObserver = null;
  let resizeScheduled = false;
  let desktopTimer = 0;
  let telemetryTimer = 0;
  let snapshotTimer = 0;
  let dprMediaQuery = null;
  let moduleUnavailable = false;
  let lastSnapshotDataUrl = '';
  let frameCounter = 0;
  let lastTelemetryAt = nowMs();
  let lastRttMs = 0;
  let lastPingSentAt = 0;
  let ctrlDownSince = 0;
  let typeTextCancelled = false;
  let readSequence = 0;
  let keyQueue = Promise.resolve();
  let pendingVncPassword = '';
  let vncAuthRequested = false;

  const pressedKeys = new Map();
  const clipboardReads = new Map();

  const config = {
    runtimeEnv: 'linux',
    clipboardPolicy: 'bidirectional',
    keymapMode: 'smart',
    displayMode: 'dynamic-fit',
    remoteWindowType: 'gui',
    naturalScroll: false,
    pixelStepThreshold: 42,
    maxTicksPerSec: 22,
  };

  const zoomState = {
    scale: 1,
    tx: 0,
    ty: 0,
    baseScale: 1,
    offsetX: 0,
    offsetY: 0,
    guestW: 1024,
    guestH: 768,
  };

  const trackpad = {
    accX: 0,
    accY: 0,
    tokens: 22,
    lastTokenRefill: nowMs(),
    recentAbsY: [],
  };

  const KEYSYMS = {
    control: 0xffe3,
    controlright: 0xffe4,
    shift: 0xffe1,
    shiftright: 0xffe2,
    alt: 0xffe9,
    altright: 0xffea,
    meta: 0xffeb,
    metaright: 0xffec,
    delete: 0xffff,
    backspace: 0xff08,
    tab: 0xff09,
    escape: 0xff1b,
    enter: 0xff0d,
    space: 0x0020,
    left: 0xff51,
    up: 0xff52,
    right: 0xff53,
    down: 0xff54,
    home: 0xff50,
    end: 0xff57,
    pageup: 0xff55,
    pagedown: 0xff56,
    insert: 0xff63,
  };

  const US_CODE_TO_ASCII = {
    Digit0: 0x30, Digit1: 0x31, Digit2: 0x32, Digit3: 0x33, Digit4: 0x34,
    Digit5: 0x35, Digit6: 0x36, Digit7: 0x37, Digit8: 0x38, Digit9: 0x39,
    Minus: 0x2d, Equal: 0x3d, BracketLeft: 0x5b, BracketRight: 0x5d,
    Backslash: 0x5c, Semicolon: 0x3b, Quote: 0x27, Backquote: 0x60,
    Comma: 0x2c, Period: 0x2e, Slash: 0x2f, Space: 0x20,
  };

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function align2(value) {
    return Math.max(2, Math.floor(value / 2) * 2);
  }

  function validateClipboardText(text) {
    if (typeof text !== 'string' || text.includes('\0') || new TextEncoder().encode(text).length > MAX_CLIPBOARD_BYTES) {
      throw new Error('Clipboard payload exceeds 256 KB or contains NUL bytes.');
    }
    return text;
  }

  function validateTypeText(text) {
    if (typeof text !== 'string' || text.includes('\0') || text.length > MAX_TYPE_TEXT_CHARS) {
      throw new Error('Type-text payload exceeds 4096 characters or contains NUL bytes.');
    }
    return text;
  }

  function canHostPushClipboard() {
    return config.clipboardPolicy === 'bidirectional';
  }

  function canGuestPullClipboard() {
    return config.clipboardPolicy === 'bidirectional' || config.clipboardPolicy === 'guest_to_host_only';
  }

  function emit(type, data = {}) {
    if (standalone) {
      standalone.receive({ type, nonce: standalone.nonce, ...data });
      return;
    }
    if (!session || parent === window || !allowedOrigin) return;
    parent.postMessage({ channel: activeChannel, type, nonce: session.nonce, ...data }, allowedOrigin);
  }

  function inputTarget(node) {
    return Boolean(node && (node.tagName === 'TEXTAREA' || node.tagName === 'INPUT' || node.isContentEditable));
  }

  function remoteTarget(node) {
    return Boolean(node && (node.tagName === 'CANVAS' || node.id === 'noVNC_keyboardinput'));
  }

  function getCanvas() {
    return document.querySelector('#noVNC_canvas') || document.querySelector('#noVNC_container canvas') || document.querySelector('canvas');
  }

  function getWrapper() {
    return document.querySelector('#noVNC_screen') || document.querySelector('#noVNC_container') || document.documentElement;
  }

  function focused() {
    return kind === 'code' ? lastTarget : getCanvas();
  }

  function focusRemote() {
    const node = focused();
    if (kind === 'desktop') {
      rfb?.focus();
      emit('focus-state', { state: session?.readonly || rfb?.viewOnly ? 'READONLY_OBSERVER' : 'GUEST_ACTIVE' });
    } else {
      node?.focus({ preventScroll: true });
    }
    return node;
  }

  function pressRemoteKey(sym, code) {
    if (!rfb || rfb.viewOnly) return;
    rfb.sendKey(sym, code, true);
    pressedKeys.set(code, sym);
  }

  function releaseRemoteKey(code) {
    if (!rfb || !pressedKeys.has(code)) return;
    const sym = pressedKeys.get(code);
    pressedKeys.delete(code);
    rfb.sendKey(sym, code, false);
  }

  function releaseAllKeys() {
    if (rfb && pressedKeys.size > 0) {
      const entries = Array.from(pressedKeys.entries()).reverse();
      for (const [code, sym] of entries) {
        try {
          rfb.sendKey(sym, code, false);
        } catch (_) {
        }
      }
    }
    pressedKeys.clear();
    ctrlDownSince = 0;
  }

  function captureLastFrame(quality = 0.82) {
    const canvas = getCanvas();
    if (!canvas || !canvas.width || !canvas.height) return lastSnapshotDataUrl;
    try {
      let url = canvas.toDataURL('image/webp', quality);
      if (!url || !url.startsWith('data:image/webp')) {
        url = canvas.toDataURL('image/png');
      }
      if (url && url.length < 420000) {
        lastSnapshotDataUrl = url;
      }
    } catch (_) {
    }
    return lastSnapshotDataUrl;
  }

  function computeGuestResolution(physW, physH, dpr, mode) {
    if (mode === 'crisp-integer') {
      const k = Math.max(1, Math.floor(dpr || 1));
      return {
        width: align2(clamp(Math.floor(physW / k), 800, 1920)),
        height: align2(clamp(Math.floor(physH / k), 600, 1200)),
        integerScale: k,
        pixelated: true,
      };
    }
    if (mode === 'native-hidpi') {
      return {
        width: align2(clamp(Math.floor(physW), 800, 3840)),
        height: align2(clamp(Math.floor(physH), 600, 2160)),
        integerScale: 1,
        pixelated: false,
      };
    }
    if (mode === 'pixel-1to1') {
      return {
        width: zoomState.guestW,
        height: zoomState.guestH,
        integerScale: 1,
        pixelated: true,
      };
    }
    const cssW = Math.max(640, Math.round(physW / Math.max(1, dpr || 1)));
    const cssH = Math.max(480, Math.round(physH / Math.max(1, dpr || 1)));
    return {
      width: align2(clamp(cssW, 800, 3840)),
      height: align2(clamp(cssH, 600, 2160)),
      integerScale: 1,
      pixelated: false,
    };
  }

  function updateCanvasGeometryMetrics() {
    const canvas = getCanvas();
    const wrapper = getWrapper();
    if (!canvas || !wrapper) return;
    const wRect = wrapper.getBoundingClientRect();
    const guestW = canvas.width || zoomState.guestW || 1024;
    const guestH = canvas.height || zoomState.guestH || 768;
    zoomState.guestW = guestW;
    zoomState.guestH = guestH;
    const scaleX = wRect.width > 0 ? wRect.width / guestW : 1;
    const scaleY = wRect.height > 0 ? wRect.height / guestH : 1;
    const baseScale = config.displayMode === 'pixel-1to1' ? 1 : Math.min(scaleX, scaleY);
    zoomState.baseScale = baseScale > 0 ? baseScale : 1;
    zoomState.offsetX = Math.max(0, (wRect.width - guestW * zoomState.baseScale) / 2);
    zoomState.offsetY = Math.max(0, (wRect.height - guestH * zoomState.baseScale) / 2);

    const dpr = window.devicePixelRatio || 1;
    const physScale = zoomState.baseScale * zoomState.scale * dpr;
    const isExactInteger = Math.abs(physScale - Math.round(physScale)) < 0.02;
    const shouldPixelate =
      config.displayMode === 'crisp-integer' ||
      config.displayMode === 'pixel-1to1' ||
      (isExactInteger && physScale >= 1.98) ||
      zoomState.scale >= 2;
    canvas.style.imageRendering = shouldPixelate ? 'pixelated' : 'auto';
  }

  function applyZoomTransform() {
    const canvas = getCanvas();
    if (!canvas) return;
    if (zoomState.scale <= 1.001) {
      zoomState.scale = 1;
      zoomState.tx = 0;
      zoomState.ty = 0;
      canvas.style.transform = '';
      canvas.style.transformOrigin = '';
    } else {
      canvas.style.transformOrigin = '0 0';
      canvas.style.transform = `translate3d(${zoomState.tx.toFixed(2)}px, ${zoomState.ty.toFixed(2)}px, 0) scale(${zoomState.scale.toFixed(4)})`;
    }
    updateCanvasGeometryMetrics();
    updateHardwareCursorScale();
  }

  function mapHostToGuestPoint(clientX, clientY) {
    const wrapper = getWrapper();
    const rect = wrapper.getBoundingClientRect();
    const denom = Math.max(0.0001, zoomState.baseScale * zoomState.scale);
    const xg = clamp(Math.floor(((clientX - rect.left) - zoomState.offsetX - zoomState.tx) / denom), 0, Math.max(0, zoomState.guestW - 1));
    const yg = clamp(Math.floor(((clientY - rect.top) - zoomState.offsetY - zoomState.ty) / denom), 0, Math.max(0, zoomState.guestH - 1));
    return { x: xg, y: yg };
  }

  function applyAnchorZoom(deltaY, anchorX, anchorY) {
    const prevZ = zoomState.scale;
    const nextZ = clamp(prevZ * Math.exp(-deltaY * 0.008), 1.0, 4.0);
    if (Math.abs(nextZ - prevZ) < 0.0005) return;
    const ratio = nextZ / prevZ;
    zoomState.tx = anchorX - ratio * (anchorX - zoomState.tx);
    zoomState.ty = anchorY - ratio * (anchorY - zoomState.ty);
    zoomState.scale = nextZ;
    if (nextZ <= 1.01) {
      zoomState.scale = 1;
      zoomState.tx = 0;
      zoomState.ty = 0;
    }
    applyZoomTransform();
    emit('telemetry', {
      zoom: Number(zoomState.scale.toFixed(3)),
      guestWidth: zoomState.guestW,
      guestHeight: zoomState.guestH,
    });
  }

  function updateHardwareCursorScale() {
    const canvas = getCanvas();
    if (!canvas) return;
    const cursorScale = clamp(zoomState.baseScale * zoomState.scale, 0.75, 2.5);
    canvas.dataset.cursorScale = cursorScale.toFixed(2);
    if (canvas.style.cursor === 'none' || canvas.style.cursor === 'url("")') {
      canvas.style.cursor = FALLBACK_DOT_CURSOR;
    }
  }

  function applyDisplayMode(mode) {
    if (mode) {
      const normalized = mode === 'original' ? 'pixel-1to1' : mode === 'fit' ? 'dynamic-fit' : mode;
      config.displayMode = normalized;
    }
    if (!rfb || kind !== 'desktop') return;
    const isOneToOne = config.displayMode === 'pixel-1to1';
    const allowDynamicResize = config.displayMode === 'native-hidpi' || config.displayMode === 'dynamic-fit' || config.displayMode === 'crisp-integer';
    rfb.resizeSession = allowDynamicResize;
    rfb.scaleViewport = !isOneToOne;
    rfb.clipViewport = isOneToOne;
    rfb.showDotCursor = false;
    document.documentElement.classList.toggle('xuanjia-console-fit', !isOneToOne);
    document.documentElement.dataset.displayMode = config.displayMode;
    scheduleFrameResize();
  }

  function scheduleFrameResize(entry) {
    if (resizeScheduled) return;
    resizeScheduled = true;
    requestAnimationFrame(() => {
      resizeScheduled = false;
      if (kind !== 'desktop' || !rfb) return;
      const dpr = window.devicePixelRatio || 1;
      const wrapper = getWrapper();
      let physW = 0;
      let physH = 0;
      if (entry && entry.devicePixelContentBoxSize && entry.devicePixelContentBoxSize[0]) {
        physW = entry.devicePixelContentBoxSize[0].inlineSize;
        physH = entry.devicePixelContentBoxSize[0].blockSize;
      } else {
        const rect = wrapper.getBoundingClientRect();
        physW = Math.round(rect.width * dpr);
        physH = Math.round(rect.height * dpr);
      }
      if (physW > 0 && physH > 0) {
        const target = computeGuestResolution(physW, physH, dpr, config.displayMode);
        document.documentElement.dataset.targetResolution = `${target.width}x${target.height}`;
      }
      if (rfb.scaleViewport || rfb.resizeSession) {
        window.dispatchEvent(new Event('resize'));
      }
      updateCanvasGeometryMetrics();
    });
  }

  function bindDprWatcher() {
    if (dprMediaQuery && typeof dprMediaQuery.removeEventListener === 'function') {
      dprMediaQuery.removeEventListener('change', onDprChange);
    }
    const dpr = window.devicePixelRatio || 1;
    if (typeof window.matchMedia === 'function') {
      dprMediaQuery = window.matchMedia(`(resolution: ${dpr}dppx)`);
      if (typeof dprMediaQuery.addEventListener === 'function') {
        dprMediaQuery.addEventListener('change', onDprChange, { once: true });
      }
    }
  }

  function onDprChange() {
    bindDprWatcher();
    scheduleFrameResize();
  }

  function resolveKeyspec(item) {
    if (typeof item === 'number') {
      const ch = String.fromCharCode(item);
      return { sym: item, code: /[a-z]/i.test(ch) ? 'Key' + ch.toUpperCase() : 'Unidentified' };
    }
    const lower = String(item).toLowerCase();
    if (/^f([1-9]|1[0-2])$/.test(lower)) {
      const n = Number(lower.slice(1));
      return { sym: 0xffbd + n, code: 'F' + n };
    }
    if (KEYSYMS[lower]) {
      const codeMap = {
        control: 'ControlLeft', controlright: 'ControlRight',
        shift: 'ShiftLeft', shiftright: 'ShiftRight',
        alt: 'AltLeft', altright: 'AltRight',
        meta: 'MetaLeft', metaright: 'MetaRight',
        delete: 'Delete', backspace: 'Backspace', tab: 'Tab',
        escape: 'Escape', enter: 'Enter', space: 'Space',
        left: 'ArrowLeft', up: 'ArrowUp', right: 'ArrowRight', down: 'ArrowDown',
        home: 'Home', end: 'End', pageup: 'PageUp', pagedown: 'PageDown', insert: 'Insert',
      };
      return { sym: KEYSYMS[lower], code: codeMap[lower] || 'Unidentified' };
    }
    if (lower.length === 1) {
      const cp = lower.codePointAt(0);
      return { sym: cp, code: /[a-z]/.test(lower) ? 'Key' + lower.toUpperCase() : 'Unidentified' };
    }
    return null;
  }

  async function sendChord(nameOrKeys) {
    if (!rfb || rfb.viewOnly) throw new Error('Current viewport is read-only or disconnected.');
    const combinations = {
      'select-all': ['control', 97],
      copy: ['control', 99],
      cut: ['control', 120],
      paste: ['control', 118],
      'copy-terminal': ['control', 'shift', 99],
      'paste-terminal': ['control', 'shift', 118],
      'ctrl-c': ['control', 99],
      'ctrl-v': ['control', 118],
      'ctrl-g': ['control', 103],
      'ctrl-f2': ['control', 'f2'],
      'alt-f9': ['alt', 'f9'],
      'ctrl-shift-c': ['control', 'shift', 99],
      'ctrl-shift-v': ['control', 'shift', 118],
      'ctrl-alt-del': ['control', 'alt', 'delete'],
      'alt-tab': ['alt', 'tab'],
      'task-manager': ['control', 'shift', 'escape'],
    };
    const sequence = Array.isArray(nameOrKeys) ? nameOrKeys : (combinations[nameOrKeys] || [nameOrKeys]);
    const resolved = sequence.map(resolveKeyspec);
    if (resolved.some((item) => !item || !item.sym)) {
      throw new Error('Unsupported key chord.');
    }
    releaseAllKeys();
    focusRemote();
    const pressed = [];
    const target = rfb;
    try {
      for (let i = 0; i < resolved.length; i++) {
        const { sym, code } = resolved[i];
        target.sendKey(sym, code, true);
        pressed.push([sym, code]);
        await new Promise((resolve) => setTimeout(resolve, i === resolved.length - 1 ? 55 : 28));
      }
    } finally {
      for (const [sym, code] of pressed.reverse()) {
        target.sendKey(sym, code, false);
        await new Promise((resolve) => setTimeout(resolve, 12));
      }
    }
    return { ok: true };
  }

  async function sendTypeText(text) {
    if (!canHostPushClipboard()) {
      throw new Error('Type-text is disabled by active clipboardPolicy.');
    }
    if (!rfb || rfb.viewOnly) throw new Error('Current viewport is read-only or disconnected.');
    validateTypeText(text);
    typeTextCancelled = false;
    releaseAllKeys();
    focusRemote();
    const chars = Array.from(text);
    let sent = 0;
    for (const ch of chars) {
      if (typeTextCancelled) {
        return { ok: false, cancelled: true, sent };
      }
      if (ch === '\n' || ch === '\r') {
        rfb.sendKey(KEYSYMS.enter, 'Enter', true);
        rfb.sendKey(KEYSYMS.enter, 'Enter', false);
      } else if (ch === '\t') {
        rfb.sendKey(KEYSYMS.tab, 'Tab', true);
        rfb.sendKey(KEYSYMS.tab, 'Tab', false);
      } else {
        const cp = ch.codePointAt(0);
        const sym = cp >= 0x20 && cp <= 0x7e ? cp : (0x01000000 | cp);
        rfb.sendKey(sym, null, true);
        rfb.sendKey(sym, null, false);
      }
      sent += 1;
      if (sent % 16 === 0) {
        await new Promise((resolve) => setTimeout(resolve, 4));
      }
    }
    return { ok: true, sent };
  }

  function codePaste(text) {
    validateClipboardText(text);
    const target = focusRemote();
    if (!target || !inputTarget(target)) throw new Error('Focus an editor or terminal input before pasting.');
    stagedText = text;
    const data = new DataTransfer();
    data.setData('text/plain', text);
    const event = new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true });
    target.dispatchEvent(event);
    stagedText = null;
    if (!event.defaultPrevented) throw new Error('Editor did not consume synthetic paste.');
    return { ok: true };
  }

  function codeCopy() {
    const target = focusRemote();
    if (!target) throw new Error('Select text in editor or terminal before copying.');
    const selection = window.getSelection()?.toString();
    if (selection) return { available: true, text: validateClipboardText(selection) };
    if (inputTarget(target) && target.selectionStart !== target.selectionEnd) {
      return { available: true, text: validateClipboardText(target.value.slice(target.selectionStart, target.selectionEnd)) };
    }
    lastCopy = '';
    const data = new DataTransfer();
    target.dispatchEvent(new ClipboardEvent('copy', { clipboardData: data, bubbles: true, cancelable: true }));
    return { available: true, text: validateClipboardText(data.getData('text/plain') || lastCopy) };
  }

  function resolveOptionMappedKeysym(event) {
    if (event.code && event.code.startsWith('Key') && event.code.length === 4) {
      const base = event.code.charCodeAt(3);
      return event.shiftKey ? base : base + 32;
    }
    if (event.code && US_CODE_TO_ASCII[event.code]) {
      return US_CODE_TO_ASCII[event.code];
    }
    return null;
  }

  function sendMouseWheelTicks(ticksY, ticksX, clientX, clientY) {
    if (!rfb || rfb.viewOnly) return;
    const pt = mapHostToGuestPoint(clientX, clientY);
    const dirY = config.naturalScroll ? -ticksY : ticksY;
    const dirX = config.naturalScroll ? -ticksX : ticksX;
    const sendButtonPulse = (buttonMask) => {
      if (typeof rfb._sendMouse === 'function') {
        rfb._sendMouse(pt.x, pt.y, buttonMask);
        rfb._sendMouse(pt.x, pt.y, 0);
      } else if (rfb._sock && typeof rfb.sendPointerEvent === 'function') {
        rfb.sendPointerEvent(pt.x, pt.y, buttonMask);
        rfb.sendPointerEvent(pt.x, pt.y, 0);
      }
    };
    const countY = Math.min(2, Math.abs(dirY));
    for (let i = 0; i < countY; i++) {
      sendButtonPulse(dirY > 0 ? 16 : 8);
    }
    const countX = Math.min(2, Math.abs(dirX));
    for (let i = 0; i < countX; i++) {
      sendButtonPulse(dirX > 0 ? 64 : 32);
    }
  }

  function handleTrackpadWheel(event) {
    if (kind !== 'desktop' || !rfb || rfb.viewOnly) return;
    if (!remoteTarget(event.target)) return;

    const physicalCtrlHeld = ctrlDownSince > 0 && (performance.now() - ctrlDownSince) > 120;
    if (event.ctrlKey && event.deltaMode === 0 && !physicalCtrlHeld) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const rect = getWrapper().getBoundingClientRect();
      applyAnchorZoom(event.deltaY, event.clientX - rect.left, event.clientY - rect.top);
      return;
    }

    const scaleFactor = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 120 : 1;
    const dx = event.deltaX * scaleFactor;
    const dy = event.deltaY * scaleFactor;
    const absY = Math.abs(dy);

    trackpad.recentAbsY.push(absY);
    if (trackpad.recentAbsY.length > 3) trackpad.recentAbsY.shift();
    if (
      trackpad.recentAbsY.length === 3 &&
      trackpad.recentAbsY[0] > trackpad.recentAbsY[1] &&
      trackpad.recentAbsY[1] > trackpad.recentAbsY[2] &&
      trackpad.recentAbsY[2] < 2.5
    ) {
      // Truncate macOS trackpad momentum tail so disassembly scrolling stops on the target line.
      trackpad.accY = 0;
      trackpad.accX = 0;
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }

    event.preventDefault();
    event.stopImmediatePropagation();

    const now = performance.now();
    const elapsedSec = Math.max(0, (now - trackpad.lastTokenRefill) / 1000);
    trackpad.tokens = Math.min(config.maxTicksPerSec, trackpad.tokens + elapsedSec * config.maxTicksPerSec);
    trackpad.lastTokenRefill = now;

    trackpad.accY += dy;
    trackpad.accX += dx;
    const step = Math.max(16, config.pixelStepThreshold || 42);

    let ticksY = 0;
    let ticksX = 0;
    while (Math.abs(trackpad.accY) >= step && Math.abs(ticksY) < 2 && trackpad.tokens >= 1) {
      const sign = Math.sign(trackpad.accY);
      ticksY += sign;
      trackpad.accY -= sign * step;
      trackpad.tokens -= 1;
    }
    while (Math.abs(trackpad.accX) >= step && Math.abs(ticksX) < 2 && trackpad.tokens >= 1) {
      const sign = Math.sign(trackpad.accX);
      ticksX += sign;
      trackpad.accX -= sign * step;
      trackpad.tokens -= 1;
    }

    if (ticksY !== 0 || ticksX !== 0) {
      sendMouseWheelTicks(ticksY, ticksX, event.clientX, event.clientY);
    }
  }

  function handleZoomedPointer(event) {
    if (kind !== 'desktop' || !rfb || rfb.viewOnly || zoomState.scale <= 1.001) return;
    if (!remoteTarget(event.target)) return;
    const pt = mapHostToGuestPoint(event.clientX, event.clientY);
    if (typeof rfb._sendMouse === 'function') {
      event.preventDefault();
      event.stopImmediatePropagation();
      rfb._sendMouse(pt.x, pt.y, event.buttons || 0);
    }
  }

  async function executeAction(action, payload = {}) {
    if (session?.readonly && ['chord', 'send-chord', 'paste', 'copy', 'type-text', 'clipboard-push'].includes(action)) {
      throw new Error('当前工作区处于只读观摩模式，禁止写入。');
    }
    if (action === 'clipboard-read-reply') {
      const job = clipboardReads.get(payload.request);
      if (!job) return { ok: false };
      clearTimeout(job.timer);
      clipboardReads.delete(payload.request);
      payload.error ? job.reject(new Error(payload.error)) : job.resolve(validateClipboardText(payload.text));
      return { ok: true };
    }
    if (action === 'focus-claim') {
      focusRemote();
      return { ok: true };
    }
    if (action === 'focus-release') {
      releaseAllKeys();
      emit('focus-state', { state: 'HOST_PAGE' });
      return { ok: true };
    }
    if (action === 'cancel-type-text') {
      typeTextCancelled = true;
      return { ok: true };
    }
    if (kind === 'code') {
      if (action === 'paste' || action === 'clipboard-push') return codePaste(payload.text);
      if (action === 'copy') return codeCopy();
      throw new Error('Action not supported in code viewport.');
    }
    if (!rfb) throw new Error('Remote desktop is still connecting.');
    if (action === 'chord' || action === 'send-chord') {
      const target = payload.keys || payload.name;
      const op = keyQueue.catch(() => {}).then(() => sendChord(target));
      keyQueue = op;
      return op;
    }
    if (action === 'type-text') {
      const op = keyQueue.catch(() => {}).then(() => sendTypeText(payload.text || ''));
      keyQueue = op;
      return op;
    }
    if (action === 'release') {
      releaseAllKeys();
      return { ok: true };
    }
    if (action === 'display' || action === 'display-configure') {
      if (payload.keymapMode) config.keymapMode = payload.keymapMode;
      if (payload.clipboardPolicy) config.clipboardPolicy = payload.clipboardPolicy;
      if (payload.remoteWindowType) config.remoteWindowType = payload.remoteWindowType;
      if (typeof payload.naturalScroll === 'boolean') config.naturalScroll = payload.naturalScroll;
      if (typeof payload.pixelStepThreshold === 'number') config.pixelStepThreshold = clamp(payload.pixelStepThreshold, 16, 128);
      applyDisplayMode(payload.displayMode || payload.mode);
      focusRemote();
      return { ok: true, displayMode: config.displayMode };
    }
    if (action === 'viewport-zoom') {
      if (payload.reset) {
        zoomState.scale = 1;
        zoomState.tx = 0;
        zoomState.ty = 0;
        applyZoomTransform();
      } else if (typeof payload.scale === 'number') {
        zoomState.scale = clamp(payload.scale, 1.0, 4.0);
        if (typeof payload.tx === 'number') zoomState.tx = payload.tx;
        if (typeof payload.ty === 'number') zoomState.ty = payload.ty;
        applyZoomTransform();
      } else if (typeof payload.deltaY === 'number') {
        applyAnchorZoom(payload.deltaY, payload.anchorX || 0, payload.anchorY || 0);
      }
      return { ok: true, scale: zoomState.scale, tx: zoomState.tx, ty: zoomState.ty };
    }
    if (action === 'clipboard-push') {
      if (!canHostPushClipboard()) throw new Error('Host-to-guest clipboard is blocked by clipboardPolicy.');
      const text = validateClipboardText(payload.text || '');
      if (typeof rfb.clipboardPasteFrom === 'function') {
        rfb.clipboardPasteFrom(text);
      }
      return { ok: true };
    }
    if (action === 'quality') {
      const presets = {
        Q3: [9, 0],
        Q2: [8, 1],
        Q1: [6, 3],
        Q0: [3, 6],
        clear: [9, 1],
        balanced: [6, 2],
        fast: [3, 6],
      };
      const pair = presets[payload.tier || payload.mode];
      if (!pair) throw new Error('Invalid quality preset.');
      rfb.qualityLevel = pair[0];
      rfb.compressionLevel = pair[1];
      return { ok: true };
    }
    if (action === 'screenshot' || action === 'capture-snapshot') {
      const dataUrl = captureLastFrame(payload.quality || 0.85) || (typeof rfb.toDataURL === 'function' ? rfb.toDataURL('image/png') : '');
      if (!dataUrl) throw new Error('Snapshot capture is unavailable.');
      return { dataUrl, snapshotDataUrl: dataUrl };
    }
    if (action === 'reconnect') {
      const snap = captureLastFrame();
      emit('connection-state', { connected: false, snapshotDataUrl: snap });
      releaseAllKeys();
      ui?.disconnect();
      rfb = null;
      setTimeout(() => {
        ui?.connect();
        startDesktopPoll();
      }, 250);
      return { ok: true };
    }
    throw new Error('Unsupported console action.');
  }

  function requestClipboard() {
    if (stagedText !== null) return Promise.resolve(stagedText);
    const request = 'read-' + (++readSequence);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        clipboardReads.delete(request);
        reject(new Error('Clipboard read timed out.'));
      }, 60000);
      clipboardReads.set(request, { resolve, reject, timer });
      emit('code-read-request', { request });
    });
  }

  function copyLocal(text) {
    lastCopy = validateClipboardText(text);
    emit('code-copy', { text: lastCopy });
    return Promise.resolve();
  }

  if (kind === 'code') {
    if (!navigator.clipboard) {
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: { readText: requestClipboard, writeText: copyLocal },
      });
    }
  }

  document.addEventListener('focusin', (event) => {
    if (kind === 'code' && inputTarget(event.target)) {
      lastTarget = event.target;
    } else if (kind === 'desktop' && remoteTarget(event.target)) {
      emit('focus-state', { state: session?.readonly || rfb?.viewOnly ? 'READONLY_OBSERVER' : 'GUEST_ACTIVE' });
    }
  });

  document.addEventListener('copy', (event) => {
    if (kind !== 'code') return;
    setTimeout(() => {
      const text = event.clipboardData?.getData('text/plain');
      if (text) lastCopy = text;
    }, 0);
  });

  document.addEventListener('compositionstart', () => {
    if (kind !== 'desktop' || !rfb) return;
    emit('ime-composition-start', { source: 'compositionstart' });
  }, true);

  window.addEventListener('keydown', (event) => {
    if (event.shiftKey && event.key === 'Escape' && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      event.stopImmediatePropagation();
      typeTextCancelled = true;
      releaseAllKeys();
      if (parent !== window && allowedOrigin) {
        parent.postMessage({ type: 'xj:runtime-escape', channel: activeChannel, nonce: session?.nonce || null }, allowedOrigin);
      }
      emit('runtime-escape', { ts: Date.now() });
      emit('focus-state', { state: 'HOST_PAGE' });
      return;
    }

    if (event.isComposing || event.key === 'Process' || event.keyCode === 229) {
      if (kind === 'desktop' && remoteTarget(document.activeElement)) {
        event.preventDefault();
        event.stopImmediatePropagation();
        emit('ime-composition-start', { key: event.key, code: event.code, keyCode: event.keyCode });
      }
      return;
    }

    if (event.key === 'Control' && !event.repeat) {
      ctrlDownSince = performance.now();
    }

    if (!event.isTrusted) return;

    const keyLower = (event.key || '').toLowerCase();
    if (kind === 'code') {
      if ((event.ctrlKey || event.metaKey) && keyLower === 'v' && inputTarget(document.activeElement)) {
        event.stopImmediatePropagation();
      }
      return;
    }

    if ((!session && !standalone) || !rfb || rfb.viewOnly || !remoteTarget(document.activeElement)) return;

    const util = window.AISecEduNoVNC?.util;
    if (!util) return;

    if (event.key === 'Control') {
      event.preventDefault();
      event.stopImmediatePropagation();
      const code = event.code === 'ControlRight' ? 'ControlRight' : 'ControlLeft';
      pressRemoteKey(code === 'ControlRight' ? KEYSYMS.controlright : KEYSYMS.control, code);
      return;
    }

    if (event.key === 'Meta') {
      event.preventDefault();
      event.stopImmediatePropagation();
      const code = event.code === 'MetaRight' ? 'MetaRight' : 'MetaLeft';
      pressRemoteKey(code === 'MetaRight' ? KEYSYMS.metaright : KEYSYMS.meta, code);
      return;
    }

    // Physical Ctrl+C (ctrlKey && !metaKey) ALWAYS passes directly as Control_L + c to preserve SIGINT.
    if (event.ctrlKey && !event.metaKey && keyLower === 'c') {
      event.preventDefault();
      event.stopImmediatePropagation();
      pressRemoteKey(KEYSYMS.control, 'ControlLeft');
      if (event.shiftKey) pressRemoteKey(KEYSYMS.shift, 'ShiftLeft');
      pressRemoteKey(0x63, 'KeyC');
      return;
    }

    if (config.keymapMode === 'smart' && event.metaKey && !event.ctrlKey && ['c', 'v', 'x'].includes(keyLower)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const isTerminal = config.remoteWindowType === 'terminal' && config.runtimeEnv === 'linux';
      if (keyLower === 'v') {
        if (!canHostPushClipboard()) {
          emit('clipboard-policy-blocked', { action: 'paste', policy: config.clipboardPolicy });
          return;
        }
        if (window.isSecureContext && navigator.clipboard?.readText) {
          navigator.clipboard.readText()
            .then((text) => emit('gesture', { action: 'paste', text: validateClipboardText(text), terminal: isTerminal }))
            .catch(() => emit('clipboard-request', { terminal: isTerminal }));
        } else {
          emit('clipboard-request', { terminal: isTerminal });
        }
        return;
      }
      if (keyLower === 'c' || keyLower === 'x') {
        if (!canGuestPullClipboard()) {
          sendChord(isTerminal ? 'copy-terminal' : (keyLower === 'x' ? 'cut' : 'copy')).catch(() => {});
          return;
        }
        emit('gesture', { action: keyLower === 'x' ? 'cut' : 'copy', shift: event.shiftKey, meta: true, terminal: isTerminal });
        return;
      }
    }

    if (config.keymapMode !== 'raw' && event.altKey && !event.ctrlKey && !event.metaKey) {
      const mapped = resolveOptionMappedKeysym(event);
      if (mapped !== null) {
        event.preventDefault();
        event.stopImmediatePropagation();
        pressRemoteKey(KEYSYMS.alt, 'AltLeft');
        pressRemoteKey(mapped, event.code || 'Unidentified');
        return;
      }
    }

    const code = util.getKeycode(event);
    const sym = util.getKeysym(event);
    if (!sym) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.ctrlKey && !pressedKeys.has('ControlLeft') && !pressedKeys.has('ControlRight')) {
      pressRemoteKey(KEYSYMS.control, 'ControlLeft');
    } else if (config.keymapMode === 'win-on-mac' && event.metaKey && !pressedKeys.has('ControlLeft')) {
      pressRemoteKey(KEYSYMS.control, 'ControlLeft');
    }
    pressRemoteKey(sym, code);
  }, true);

  window.addEventListener('keyup', (event) => {
    if (event.key === 'Control') {
      ctrlDownSince = 0;
    }
    if (kind !== 'desktop' || !rfb) return;
    if (event.key === 'Control') {
      event.preventDefault();
      event.stopImmediatePropagation();
      releaseRemoteKey(event.code === 'ControlRight' ? 'ControlRight' : 'ControlLeft');
      return;
    }
    if (event.key === 'Meta') {
      event.preventDefault();
      event.stopImmediatePropagation();
      releaseRemoteKey(event.code === 'MetaRight' ? 'MetaRight' : 'MetaLeft');
      if (config.keymapMode === 'win-on-mac') releaseRemoteKey('ControlLeft');
      return;
    }
    const util = window.AISecEduNoVNC?.util;
    const code = util?.getKeycode(event) || event.code;
    if (pressedKeys.has(code)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      releaseRemoteKey(code);
    }
  }, true);

  document.addEventListener('paste', (event) => {
    if ((!session && !standalone) || kind !== 'desktop' || !rfb || rfb.viewOnly || !remoteTarget(document.activeElement) || !event.isTrusted) {
      return;
    }
    if (!canHostPushClipboard()) {
      event.preventDefault();
      event.stopImmediatePropagation();
      emit('clipboard-policy-blocked', { action: 'paste', policy: config.clipboardPolicy });
      return;
    }
    document.documentElement.dataset.consolePaste = 'native';
    const text = event.clipboardData?.getData('text/plain');
    if (typeof text !== 'string') return;
    event.preventDefault();
    event.stopImmediatePropagation();
    try {
      emit('gesture', { action: 'paste', text: validateClipboardText(text) });
    } catch (error) {
      emit('error', { message: error.message });
    }
  }, true);

  window.addEventListener('wheel', handleTrackpadWheel, { capture: true, passive: false });
  window.addEventListener('pointerdown', handleZoomedPointer, true);
  window.addEventListener('pointermove', handleZoomedPointer, true);
  window.addEventListener('pointerup', handleZoomedPointer, true);

  window.addEventListener('blur', () => {
    releaseAllKeys();
    emit('focus-state', { state: 'HOST_PAGE' });
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      releaseAllKeys();
      emit('focus-state', { state: 'HOST_PAGE' });
    }
  });
  document.addEventListener('fullscreenchange', () => {
    releaseAllKeys();
    scheduleFrameResize();
  });

  async function handleHostMessage(origin, data) {
    if (!data || !VALID_CHANNELS.has(data.channel)) return;
    if (!/^https?:\/\//.test(origin)) return;

    if (data.type === 'init' && NONCE_RE.test(data.nonce || '')) {
      if (data.kind !== 'code' && data.kind !== 'desktop') return;
      if (session && origin !== session.origin) return;
      allowedOrigin = origin;
      activeChannel = data.channel;
      const nextKind = data.kind === 'code' ? 'code' : 'desktop';
      if (session?.nonce !== data.nonce) {
        releaseAllKeys();
        lastCopy = '';
        for (const job of clipboardReads.values()) {
          clearTimeout(job.timer);
          job.reject(new Error('Console session reset.'));
        }
        clipboardReads.clear();
      }
      session = { origin, nonce: data.nonce, readonly: Boolean(data.readonly) };
      kind = nextKind;
      if (data.runtimeEnv) config.runtimeEnv = data.runtimeEnv;
      if (data.clipboardPolicy) config.clipboardPolicy = data.clipboardPolicy;
      if (data.keymapMode) config.keymapMode = data.keymapMode;
      if (data.displayMode) config.displayMode = data.displayMode;
      if (typeof data.naturalScroll === 'boolean') config.naturalScroll = data.naturalScroll;
      if (typeof data.vncPassword === 'string' && data.vncPassword) {
        pendingVncPassword = data.vncPassword;
        document.documentElement.classList.add('xuanjia-auto-auth');
      }
      if (kind === 'code') {
        stopDesktopPoll();
      } else if (!rfb) {
        startDesktopPoll();
      }
      document.documentElement.dataset.consoleBridge = 'initialized';
      trySubmitVncCredentials();
      notifyReady();
      return;
    }

    if (!session || origin !== session.origin || data.nonce !== session.nonce) return;

    if (data.type === 'vnc-credentials') {
      if (typeof data.password === 'string' && data.password) {
        pendingVncPassword = data.password;
        document.documentElement.classList.add('xuanjia-auto-auth');
        trySubmitVncCredentials();
      }
      return;
    }

    if (data.type === 'ping') {
      emit('pong', { ts: data.ts || Date.now() });
      return;
    }
    if (data.type === 'pong' && lastPingSentAt > 0) {
      lastRttMs = Math.max(1, Math.round(performance.now() - lastPingSentAt));
      lastPingSentAt = 0;
      return;
    }

    const action = data.type === 'command' ? data.action : data.type;
    const payload = data.type === 'command' ? (data.payload || {}) : data;
    try {
      const result = await executeAction(action, payload);
      if (data.request !== undefined) {
        emit('reply', { request: data.request, result });
      }
    } catch (error) {
      if (data.request !== undefined) {
        emit('reply', { request: data.request, error: error.message });
      } else {
        emit('error', { action, message: error.message });
      }
    }
  }

  window.addEventListener('message', (event) => {
    if (event.source !== parent || parent === window) return;
    handleHostMessage(event.origin, event.data);
  });

  function startTelemetryLoops() {
    if (!telemetryTimer) {
      telemetryTimer = setInterval(() => {
        if (kind !== 'desktop' || !rfb) return;
        const now = performance.now();
        const elapsed = Math.max(0.25, (now - lastTelemetryAt) / 1000);
        const fps = Math.round(frameCounter / elapsed);
        frameCounter = 0;
        lastTelemetryAt = now;
        lastPingSentAt = now;
        emit('telemetry', {
          fps,
          rttMs: lastRttMs,
          guestWidth: zoomState.guestW,
          guestHeight: zoomState.guestH,
          zoom: Number(zoomState.scale.toFixed(3)),
          displayMode: config.displayMode,
          clipboardPolicy: config.clipboardPolicy,
          ts: Date.now(),
        });
      }, 2000);
    }
    if (!snapshotTimer) {
      snapshotTimer = setInterval(() => {
        if (kind === 'desktop' && rfb && !document.hidden) {
          captureLastFrame(0.8);
        }
      }, 5000);
    }
  }

  function notifyReady() {
    if (!session && !standalone) return;
    if (kind === 'desktop' && !rfb) return;
    document.documentElement.dataset.consoleBridge = 'ready';
    emit('ready', {
      connected: kind === 'code' || rfb?._rfbConnectionState === 'connected',
      readonly: Boolean(session?.readonly || rfb?.viewOnly),
      protocolVersion: 2,
      displayMode: config.displayMode,
      clipboardPolicy: config.clipboardPolicy,
    });
    if (kind === 'desktop') {
      document.documentElement.classList.add('xuanjia-console-ready');
      applyDisplayMode(config.displayMode);
      startTelemetryLoops();
    }
  }

  const style = document.createElement('style');
  style.textContent =
    '.xuanjia-console-ready #noVNC_control_bar_anchor,.xuanjia-console-ready #noVNC_control_bar{display:none!important}' +
    '.xuanjia-console-ready #noVNC_container{overflow:auto!important;border-radius:0!important}' +
    '.xuanjia-console-fit #noVNC_container,.xuanjia-console-fit #noVNC_screen{overflow:hidden!important}' +
    '.xuanjia-auto-auth #noVNC_credentials_dlg,.xuanjia-auto-auth #noVNC_status.noVNC_status_warn{display:none!important;transition:none!important}' +
    '.xuanjia-console-ready #noVNC_credentials_dlg,.xuanjia-console-ready #noVNC_transition{transition:none!important}';
  document.head.append(style);
  if (parent !== window && kind !== 'code') {
    document.documentElement.classList.add('xuanjia-auto-auth');
  }

  function isVncCredentialsDialogOpen() {
    const dlg = typeof document !== 'undefined' && typeof document.getElementById === 'function'
      ? document.getElementById('noVNC_credentials_dlg')
      : null;
    return Boolean(dlg && dlg.classList && dlg.classList.contains('noVNC_open'));
  }

  function closeVncCredentialsDialog() {
    if (typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
    const dlg = document.getElementById('noVNC_credentials_dlg');
    if (dlg && dlg.classList) dlg.classList.remove('noVNC_open');
    const pwInput = document.getElementById('noVNC_password_input');
    if (pwInput && 'value' in pwInput) pwInput.value = '';
    const statusBar = document.getElementById('noVNC_status');
    if (statusBar && statusBar.classList) {
      statusBar.classList.remove('noVNC_open', 'noVNC_status_warn');
    }
    if (ui && typeof ui.closeStatus === 'function') {
      try { ui.closeStatus(); } catch (_) {}
    }
  }

  function trySubmitVncCredentials() {
    if (kind !== 'desktop' || !rfb || !pendingVncPassword) return false;
    if (!vncAuthRequested && !isVncCredentialsDialogOpen()) return false;
    try {
      if (typeof rfb.sendCredentials === 'function') {
        rfb.sendCredentials({ password: pendingVncPassword });
      }
      if (ui) {
        ui.reconnectPassword = pendingVncPassword;
      }
      closeVncCredentialsDialog();
      vncAuthRequested = false;
      return true;
    } catch (_) {
      return false;
    }
  }

  function stopDesktopPoll() {
    if (desktopTimer) {
      clearInterval(desktopTimer);
      desktopTimer = 0;
    }
  }

  function startDesktopPoll(force = false) {
    if (kind === 'code' || moduleUnavailable || desktopTimer) return;
    if (rfb && !force) return;
    desktopTimer = setInterval(attachDesktopRfb, 300);
  }

  async function attachDesktopRfb() {
    if (kind === 'code' || moduleUnavailable) {
      stopDesktopPoll();
      return;
    }
    if (!window.AISecEduNoVNC) {
      try {
        const [u, k] = await Promise.all([
          import(new URL('app/ui.js', location.href)),
          import(new URL('core/input/util.js', location.href)),
        ]);
        window.AISecEduNoVNC = { UI: u.default, util: k };
      } catch (_) {
        moduleUnavailable = true;
        stopDesktopPoll();
        document.documentElement.dataset.consoleBridge = 'module-unavailable';
        return;
      }
    }
    ui = window.AISecEduNoVNC.UI;
    if (!ui.rfb) {
      document.documentElement.dataset.consoleBridge = 'waiting-for-screen';
      return;
    }
    if (ui.rfb !== rfb) {
      releaseAllKeys();
      rfb = ui.rfb;
      stopDesktopPoll();
      bindDprWatcher();

      if (!resizeObserver && typeof ResizeObserver === 'function') {
        resizeObserver = new ResizeObserver((entries) => {
          scheduleFrameResize(entries[0]);
        });
        resizeObserver.observe(getWrapper());
      }

      rfb.addEventListener('credentialsrequired', () => {
        vncAuthRequested = true;
        if (!trySubmitVncCredentials()) {
          emit('credentials-required', {});
        }
      });

      rfb.addEventListener('connect', () => {
        vncAuthRequested = false;
        closeVncCredentialsDialog();
        const transitionEl = typeof document !== 'undefined' && typeof document.getElementById === 'function'
          ? document.getElementById('noVNC_transition')
          : null;
        if (transitionEl && transitionEl.classList) transitionEl.classList.remove('noVNC_open');
        applyDisplayMode(config.displayMode);
        updateHardwareCursorScale();
        emit('connection-state', { connected: true });
      });

      rfb.addEventListener('disconnect', (ev) => {
        const snapshotDataUrl = captureLastFrame(0.82);
        releaseAllKeys();
        emit('connection-state', {
          connected: false,
          clean: Boolean(ev?.detail?.clean),
          snapshotDataUrl,
        });
        startDesktopPoll(true);
      });

      rfb.addEventListener('clipboard', (ev) => {
        const text = ev?.detail?.text;
        if (typeof text !== 'string') return;
        if (!canGuestPullClipboard()) return;
        try {
          emit('clipboard-pull', { text: validateClipboardText(text) });
        } catch (_) {
        }
      });

      rfb.addEventListener('desktopname', () => {
        frameCounter += 1;
        updateCanvasGeometryMetrics();
      });

      const canvas = getCanvas();
      if (canvas) {
        const origGetContext = canvas.getContext;
        if (typeof origGetContext === 'function') {
          const trackFrames = () => {
            frameCounter += 1;
            if (rfb && !document.hidden) requestAnimationFrame(trackFrames);
          };
          requestAnimationFrame(trackFrames);
        }
      }

      if (isVncCredentialsDialogOpen()) {
        vncAuthRequested = true;
        if (!trySubmitVncCredentials()) {
          emit('credentials-required', {});
        }
      }

      notifyReady();
    }
  }

  window.XuanjiaConsoleFrame = {
    command: executeAction,
    mapHostToGuestPoint,
    releaseAllKeys,
    captureLastFrame,
  };

  if (window.__XuanjiaConsolePendingInit) {
    const pending = window.__XuanjiaConsolePendingInit;
    delete window.__XuanjiaConsolePendingInit;
    handleHostMessage(pending.origin, pending.data);
  } else if (parent !== window && allowedOrigin) {
    parent.postMessage({ channel: CHANNEL_V2, type: 'hello', protocolVersion: 2 }, allowedOrigin);
  } else {
    async function startStandalone() {
      if (kind !== 'desktop') return;
      try {
        await attachDesktopRfb();
        if (!rfb) return;
        const service = String(location.pathname || '').includes('/6082/') ? 'desktop-windows' : 'desktop';
        const response = await fetch(allowedOrigin + '/pwncollege_api/v1/workspace?service=' + encodeURIComponent(service), { credentials: 'same-origin' });
        const data = await response.json();
        if (typeof data.vnc_password === 'string' && data.vnc_password) {
          pendingVncPassword = data.vnc_password;
          document.documentElement.classList.add('xuanjia-auto-auth');
          trySubmitVncCredentials();
        }
        if (!data.workspace_id) return;
        const script = document.createElement('script');
        script.src = allowedOrigin + '/themes/dojo_theme/static/js/dojo/remote-console.js?v=console-v2-20261220';
        script.onload = () => {
          standalone = window.AISecEduRemoteConsole.standalone(document.body, {
            workspaceId: data.workspace_id,
            csrfNonce: data.csrf_nonce,
            readonly: rfb.viewOnly,
            command: executeAction,
          });
          notifyReady();
        };
        document.head.append(script);
      } catch (_) {
      }
    }
    document.readyState === 'loading'
      ? document.addEventListener('DOMContentLoaded', startStandalone, { once: true })
      : startStandalone();
  }

  if (kind !== 'code') {
    startDesktopPoll();
    attachDesktopRfb();
  }
})();
