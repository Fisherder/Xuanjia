import assert from 'node:assert/strict';
import test from 'node:test';
import {
  align2,
  buildTeacherDeepLink,
  clampDualTrackScore,
  ClipboardEchoGuard,
  computeAnchorZoom,
  computeFullJitterBackoffMs,
  computeGuestResolution,
  computeScaledHotspot,
  CONSOLE_V2_CHANNEL,
  createConsoleNonce,
  DesktopErgonomicsBridge,
  DUAL_TRACK_BOUNDS,
  FULLSCREEN_KEYBOARD_LOCK_WHITELIST,
  isClipboardActionAllowed,
  LAB_SYNC_CHANNEL_NAME,
  LabSyncChannel,
  mapFsmStateToStage,
  mapHostToGuestPoint,
  mapTriageStatusToBucket,
  normalizeDisclosurePolicy,
  observePhysicalBox,
  QualityHysteresisController,
  redactDiagnosticForTutor,
  redactGradingFlags,
  resolveSmartShortcut,
  sanitizeExamSilentReport,
  SOFTKEY_PRESETS,
  StuckKeyGuard,
  TrackpadDamper,
  XuanjiaShellBus,
  type CoCreateIntent,
  type DeepLinkRouteId,
  type DiagnosticCriterionResult,
  type GradebookTemplateDocument,
  type LabSyncMessage,
  type OfflineGradingBatchSummary,
  type ShellBusMessage,
  type StudentDiagnosticReport,
} from '../../../packages/xuanjia-ui-kernel/index.ts';

function createMockChannelClass() {
  const registry = new Map<string, Set<MockBroadcastChannel>>();
  class MockBroadcastChannel {
    readonly name: string;
    onmessage: ((ev: { data: unknown }) => void) | null = null;

    constructor(name: string) {
      this.name = name;
      if (!registry.has(name)) registry.set(name, new Set());
      registry.get(name)!.add(this);
    }

    postMessage(data: unknown) {
      for (const peer of registry.get(this.name) || []) {
        if (peer !== this) peer.onmessage?.({ data });
      }
    }

    close() {
      registry.get(this.name)?.delete(this);
    }
  }
  return { MockBroadcastChannel, registry };
}

test('LabSyncChannel exchanges typed messages, heartbeats, and auto-recalls on close or timeout', async () => {
  const { MockBroadcastChannel, registry } = createMockChannelClass();
  const host = new LabSyncChannel(MockBroadcastChannel);
  const detached = new LabSyncChannel(MockBroadcastChannel);

  assert.ok(registry.has(LAB_SYNC_CHANNEL_NAME));

  const hostInbox: LabSyncMessage[] = [];
  const detachedInbox: LabSyncMessage[] = [];
  host.subscribe((msg) => hostInbox.push(msg));
  detached.subscribe((msg) => detachedInbox.push(msg));

  host.send({
    type: 'lab.prose.inject',
    sessionId: 'sess-1',
    action: 'debugger-goto',
    payload: '0x00401014',
    requestId: 'req-1',
  });
  assert.equal(detachedInbox.length, 1);
  assert.equal(detachedInbox[0].type, 'lab.prose.inject');

  detached.send({
    type: 'lab.prose.ack',
    sessionId: 'sess-1',
    requestId: 'req-1',
    ok: true,
  });
  detached.send({
    type: 'lab.telemetry.steps',
    sessionId: 'sess-1',
    steps: [{ id: 'step-1', state: 'evidence_detected', evidenceSummary: 'work\\method1.exe' }],
  });
  assert.equal(hostInbox.length, 2);
  assert.equal(hostInbox[1].type, 'lab.telemetry.steps');

  let lostByClose = 0;
  const stopWatchClose = host.watchDetached('sess-close', () => {
    lostByClose += 1;
  }, 500);
  const stopHb = detached.startHeartbeat('sess-close', () => ({ rttMs: 12, activeTab: 'desktop' }), 100);
  detached.send({ type: 'lab.detached.closed', sessionId: 'sess-close', ts: Date.now() });
  assert.equal(lostByClose, 1);
  stopHb();
  stopWatchClose();

  let lostByTimeout = 0;
  const stopWatchTimeout = host.watchDetached('sess-timeout', () => {
    lostByTimeout += 1;
  }, 80);
  await new Promise((resolve) => setTimeout(resolve, 130));
  assert.equal(lostByTimeout, 1);
  stopWatchTimeout();

  host.close();
  detached.close();
});

test('display-scaler computes crisp-integer 2x Retina resolutions and <=1px inverse affine clicks', () => {
  assert.equal(align2(1367), 1366);
  assert.equal(align2(1024), 1024);

  const crisp = computeGuestResolution(2561, 1601, 2, 'crisp-integer');
  assert.equal(crisp.integerMultiplier, 2);
  assert.equal(crisp.guestWidth, 1280);
  assert.equal(crisp.guestHeight, 800);
  assert.equal(crisp.guestWidth % 2, 0);
  assert.equal(crisp.guestHeight % 2, 0);
  assert.equal(crisp.canvasPhysicalWidth, crisp.guestWidth * 2);
  assert.equal(crisp.canvasPhysicalHeight, crisp.guestHeight * 2);
  assert.equal(crisp.imageRendering, 'pixelated');

  const hidpi = computeGuestResolution(2880, 1800, 2, 'native-hidpi');
  assert.equal(hidpi.guestWidth, 2880);
  assert.equal(hidpi.guestHeight, 1800);
  assert.equal(hidpi.scaleFactor, 2);

  const fit = computeGuestResolution(1920, 1080, 1.5, 'dynamic-fit', 1024, 768);
  assert.equal(fit.guestWidth, 1024);
  assert.equal(fit.guestHeight, 768);
  assert.equal(fit.smoothingQuality, 'high');

  const p1 = computeGuestResolution(1440, 900, 2, 'pixel-1to1', 1024, 768);
  assert.equal(p1.cssWidth, 1024);
  assert.equal(p1.imageRendering, 'pixelated');

  const z2 = computeAnchorZoom({ zoom: 1, tx: 0, ty: 0 }, -Math.log(2) / 0.008, 320, 240);
  assert.ok(Math.abs(z2.zoom - 2) < 1e-6);
  assert.ok(Math.abs(z2.tx - -320) < 1e-6);
  assert.ok(Math.abs(z2.ty - -240) < 1e-6);

  const zClampedMax = computeAnchorZoom({ zoom: 3.5, tx: -100, ty: -50 }, -500, 200, 200, 1, 4);
  assert.equal(zClampedMax.zoom, 4);

  const zResetMin = computeAnchorZoom({ zoom: 2, tx: -100, ty: -50 }, 500, 200, 200, 1, 4);
  assert.deepEqual(zResetMin, { zoom: 1, tx: 0, ty: 0 });

  const rect = { left: 40, top: 60 };
  const ox = 16;
  const oy = 12;
  const baseScale = 0.75;
  for (const zoom of [1, 2, 3.5]) {
    const tx = -90 * (zoom - 1);
    const ty = -45 * (zoom - 1);
    const trueGuestX = 513;
    const trueGuestY = 319;
    const clientX = rect.left + ox + tx + (trueGuestX + 0.5) * baseScale * zoom;
    const clientY = rect.top + oy + ty + (trueGuestY + 0.5) * baseScale * zoom;

    const mappedMerged = mapHostToGuestPoint(clientX, clientY, rect, ox + tx, oy + ty, baseScale, zoom, 1280, 800);
    assert.ok(Math.abs(mappedMerged.x - trueGuestX) <= 1);
    assert.ok(Math.abs(mappedMerged.y - trueGuestY) <= 1);

    const mappedSplit = mapHostToGuestPoint(clientX, clientY, rect, ox, oy, baseScale, zoom, 1280, 800, tx, ty);
    assert.ok(Math.abs(mappedSplit.x - trueGuestX) <= 1);
    assert.ok(Math.abs(mappedSplit.y - trueGuestY) <= 1);
  }

  const hotspot = computeScaledHotspot(6, 10, 1, 2);
  assert.deepEqual(hotspot, { x: 12, y: 20, scale: 2 });
  const hotspotMax = computeScaledHotspot(10, 10, 2, 2);
  assert.deepEqual(hotspotMax, { x: 25, y: 25, scale: 2.5 });
});

test('observePhysicalBox prefers devicePixelContentBoxSize and falls back to contentRect*dpr', () => {
  const originalRO = globalThis.ResizeObserver;
  const originalWindow = globalThis.window;

  let capturedCallback: ResizeObserverCallback | null = null;
  class MockRO {
    constructor(cb: ResizeObserverCallback) {
      capturedCallback = cb;
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = MockRO;
  (globalThis as unknown as { window: unknown }).window = { devicePixelRatio: 2 };

  try {
    const received: Array<{ width: number; height: number; dpr: number }> = [];
    const fakeEl = { getBoundingClientRect: () => ({ width: 500, height: 300 }) } as unknown as Element;
    const stop = observePhysicalBox(fakeEl, (size) => received.push(size));

    capturedCallback!(
      [
        {
          devicePixelContentBoxSize: [{ inlineSize: 1600, blockSize: 1000 }],
          contentRect: { width: 800, height: 500 },
        } as unknown as ResizeObserverEntry,
      ],
      {} as ResizeObserver,
    );
    assert.deepEqual(received[0], { width: 1600, height: 1000, dpr: 2 });

    capturedCallback!(
      [
        {
          contentRect: { width: 640, height: 400 },
        } as unknown as ResizeObserverEntry,
      ],
      {} as ResizeObserver,
    );
    assert.deepEqual(received[1], { width: 1280, height: 800, dpr: 2 });

    stop();
  } finally {
    (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = originalRO;
    (globalThis as unknown as { window: unknown }).window = originalWindow;
  }
});

test('input-mapper protects physical Ctrl+C as SIGINT, damps macOS trackpad scroll, and enforces LIFO StuckKeyGuard', () => {
  assert.ok(SOFTKEY_PRESETS['reverse-win'].some((item) => item.chord === 'f8'));
  assert.ok(SOFTKEY_PRESETS['reverse-win'].some((item) => item.chord === 'ctrl-g'));
  assert.ok(SOFTKEY_PRESETS['linux-gui'].some((item) => item.chord === 'ctrl-c'));
  assert.ok(FULLSCREEN_KEYBOARD_LOCK_WHITELIST.includes('F8'));
  assert.ok(FULLSCREEN_KEYBOARD_LOCK_WHITELIST.includes('Escape'));

  const sigintSmart = resolveSmartShortcut({ key: 'c', ctrlKey: true }, 'smart', 'terminal');
  assert.equal(sigintSmart.action, 'sigint');
  assert.equal(sigintSmart.hijackClipboard, false);

  const sigintWinOnMac = resolveSmartShortcut({ key: 'c', ctrlKey: true }, 'win-on-mac', 'gui');
  assert.equal(sigintWinOnMac.action, 'sigint');
  assert.equal(sigintWinOnMac.hijackClipboard, false);

  const cmdCopyTerminal = resolveSmartShortcut({ key: 'c', metaKey: true }, 'smart', 'terminal');
  assert.equal(cmdCopyTerminal.action, 'clipboard-copy');
  assert.equal(cmdCopyTerminal.chord, 'copy-terminal');
  assert.equal(cmdCopyTerminal.hijackClipboard, true);

  const cmdCopyGui = resolveSmartShortcut({ key: 'c', metaKey: true }, 'smart', 'gui');
  assert.equal(cmdCopyGui.chord, 'copy');

  const bareCtrl = resolveSmartShortcut({ key: 'Control', ctrlKey: true }, 'smart', 'gui');
  assert.equal(bareCtrl.action, 'passthrough');

  const imeGuard = resolveSmartShortcut({ key: 'Process', isComposing: true, keyCode: 229 }, 'smart', 'gui');
  assert.equal(imeGuard.action, 'ime-compose');

  const damper = new TrackpadDamper({ pixelStepThreshold: 42, maxTicksPerSec: 22 });
  const pinch = damper.feed({ deltaY: -12, deltaMode: 0, ctrlKey: true, physicalCtrlHeldMs: 0 }, 0);
  assert.equal(pinch.kind, 'pinch-zoom');

  let totalTicks = 0;
  for (let frame = 0; frame < 60; frame++) {
    const out = damper.feed({ deltaY: 4, deltaMode: 0 }, Math.round(frame * 16.67));
    totalTicks += Math.abs(out.ticksY);
  }
  assert.ok(totalTicks >= 4 && totalTicks <= 6, `expected 4-6 ticks, got ${totalTicks}`);

  damper.reset();
  let burstTicks = 0;
  for (let frame = 0; frame < 60; frame++) {
    const out = damper.feed({ deltaY: 100, deltaMode: 0 }, frame * 15);
    burstTicks += Math.abs(out.ticksY);
  }
  assert.ok(burstTicks <= 22, `expected <= 22 ticks/sec, got ${burstTicks}`);

  damper.reset();
  damper.feed({ deltaY: 2.0, deltaMode: 0 }, 1000);
  damper.feed({ deltaY: 1.5, deltaMode: 0 }, 1016);
  const tailCutoff = damper.feed({ deltaY: 1.0, deltaMode: 0 }, 1032);
  assert.equal(tailCutoff.kind, 'suppressed');
  assert.equal(tailCutoff.ticksY, 0);

  damper.reset();
  damper.setNaturalScroll(true);
  const inverted = damper.feed({ deltaY: 50, deltaMode: 0 }, 2000);
  assert.equal(inverted.ticksY, -1);

  const guard = new StuckKeyGuard();
  guard.press('ControlLeft', 0xffe3);
  guard.press('ShiftLeft', 0xffe1);
  guard.press('KeyG', 0x0067);
  const released: string[] = [];
  guard.releaseAll((code) => released.push(code));
  assert.deepEqual(released, ['KeyG', 'ShiftLeft', 'ControlLeft']);
  assert.equal(guard.size(), 0);
});

test('ergonomics-controller enforces quality hysteresis, Full-Jitter backoff, SHA-256 echo guard, and strict origin bridge', async () => {
  const nonceA = createConsoleNonce();
  const nonceB = createConsoleNonce();
  assert.match(nonceA, /^[0-9a-f]{64}$/);
  assert.notEqual(nonceA, nonceB);

  const quality = new QualityHysteresisController({ initialTier: 'Q3' });
  assert.equal(quality.update({ rttMs: 200, lossPct: 4 }, 0).tier, 'Q3');
  assert.equal(quality.update({ rttMs: 200, lossPct: 4 }, 1500).tier, 'Q3');
  const downgraded = quality.update({ rttMs: 200, lossPct: 4 }, 2100);
  assert.equal(downgraded.tier, 'Q0');
  assert.equal(downgraded.changed, true);

  assert.equal(quality.update({ rttMs: 12, lossPct: 0, frameChanged: true }, 3000).triggerLosslessRefresh, false);
  const lossless = quality.update({ rttMs: 12, lossPct: 0, frameChanged: false }, 3450);
  assert.equal(lossless.triggerLosslessRefresh, true);
  assert.equal(lossless.tier, 'Q0');

  assert.equal(quality.update({ rttMs: 12, lossPct: 0 }, 9000).tier, 'Q0');
  const upgraded = quality.update({ rttMs: 12, lossPct: 0 }, 11100);
  assert.equal(upgraded.tier, 'Q3');
  assert.equal(upgraded.changed, true);

  for (let attempt = 1; attempt <= 8; attempt++) {
    const cap = Math.min(15000, 500 * Math.pow(2, attempt - 1));
    const minVal = computeFullJitterBackoffMs(attempt, 500, 15000, () => 0);
    const maxVal = computeFullJitterBackoffMs(attempt, 500, 15000, () => 0.9999);
    assert.equal(minVal, 0);
    assert.ok(maxVal >= 0 && maxVal <= cap);
  }

  const echo = new ClipboardEchoGuard(2000);
  await echo.record('pwn.college{demo}', 'host-to-guest', 1000);
  assert.equal(await echo.isEcho('pwn.college{demo}', 'guest-to-host', 2500), true);
  assert.equal(await echo.isEcho('pwn.college{demo}', 'host-to-guest', 2500), false);
  assert.equal(await echo.isEcho('pwn.college{demo}', 'guest-to-host', 3500), false);

  assert.equal(isClipboardActionAllowed('bidirectional', 'host-to-guest'), true);
  assert.equal(isClipboardActionAllowed('guest_to_host_only', 'host-to-guest'), false);
  assert.equal(isClipboardActionAllowed('guest_to_host_only', 'guest-to-host'), true);
  assert.equal(isClipboardActionAllowed('flag_only', 'guest-to-host'), false);
  assert.equal(isClipboardActionAllowed('locked', 'type-text'), false);
  assert.equal(isClipboardActionAllowed('locked', 'verified-flag'), true);

  const posted: Array<{ message: unknown; origin: string }> = [];
  const bridge = new DesktopErgonomicsBridge({
    allowedOrigins: ['https://lab.example.edu', '*'],
    targetWindow: { postMessage: (message, origin) => posted.push({ message, origin }) },
    targetOrigin: 'https://lab.example.edu',
  });
  assert.equal(bridge.isOriginAllowed('*'), false);
  assert.equal(bridge.isOriginAllowed('https://evil.example.com'), false);
  assert.equal(bridge.send({ type: 'send-chord', chord: 'f8' }), true);
  assert.equal(posted.length, 1);
  assert.equal(posted[0].origin, 'https://lab.example.edu');
  assert.equal((posted[0].message as { channel: string }).channel, CONSOLE_V2_CHANNEL);

  const received: unknown[] = [];
  bridge.subscribe((msg) => received.push(msg));
  assert.equal(
    bridge.receive({
      origin: 'https://evil.example.com',
      data: { channel: CONSOLE_V2_CHANNEL, nonce: bridge.nonce, type: 'runtime-escape' },
    }),
    null,
  );
  assert.equal(
    bridge.receive({
      origin: 'https://lab.example.edu',
      data: { channel: CONSOLE_V2_CHANNEL, nonce: 'bad-nonce', type: 'runtime-escape' },
    }),
    null,
  );
  const okMsg = bridge.receive({
    origin: 'https://lab.example.edu',
    data: { channel: CONSOLE_V2_CHANNEL, nonce: bridge.nonce, type: 'runtime-escape' },
  });
  assert.ok(okMsg);
  assert.equal(received.length, 1);
  bridge.destroy();
});

test('autograding-types enforces DUAL_TRACK bounds, FSM/triage mappings, EXAM_SILENT redaction, and Tutor handoff scrubbing', () => {
  assert.deepEqual(DUAL_TRACK_BOUNDS.base, { min: 70, max: 100 });
  assert.deepEqual(DUAL_TRACK_BOUNDS.thinking, { min: 0, max: 100 });

  assert.equal(clampDualTrackScore('base', 52, 'VALID'), 70);
  assert.equal(clampDualTrackScore('base', 96.46, 'VALID'), 96.5);
  assert.equal(clampDualTrackScore('base', 112, 'VALID'), 100);
  assert.equal(clampDualTrackScore('base', 88, 'ABSENT'), 0);
  assert.equal(clampDualTrackScore('base', 85, 'MISMATCH'), 0);
  assert.equal(clampDualTrackScore('base', 75, 'TEMPLATE_ONLY'), 0);

  assert.equal(clampDualTrackScore('thinking', 78, 'PARTIAL'), 78);
  assert.equal(clampDualTrackScore('thinking', 95, 'NOT_SUBMITTED'), 0);
  assert.equal(clampDualTrackScore('thinking', -10, 'PARTIAL'), 0);

  assert.equal(normalizeDisclosurePolicy('PRACTICE_IMMEDIATE'), 'IMMEDIATE_COACHING');
  assert.equal(normalizeDisclosurePolicy('HOMEWORK_DEFERRED'), 'POST_DEADLINE_RELEASE');
  assert.equal(normalizeDisclosurePolicy('EXAM_SILENT_REDACTED'), 'EXAM_SILENT');

  assert.deepEqual(mapFsmStateToStage('HARVESTING_L2_L3'), { stageId: 'snapshot_forensics', stageIndex: 1 });
  assert.deepEqual(mapFsmStateToStage('SANDBOX_VERIFYING'), { stageId: 'deterministic_probe', stageIndex: 2 });
  assert.deepEqual(mapFsmStateToStage('CANONICALIZING'), { stageId: 'structural_diff', stageIndex: 3 });
  assert.deepEqual(mapFsmStateToStage('LLM_JUDGING'), { stageId: 'pedagogical_ai', stageIndex: 4 });

  assert.equal(mapTriageStatusToBucket('TRIAGED_AUTO_FINAL'), 'high_confidence');
  assert.equal(mapTriageStatusToBucket('NEEDS_TEACHER_REVIEW'), 'needs_manual_review');
  assert.equal(mapTriageStatusToBucket('SECURITY_QUARANTINED'), 'security_anomaly');
  assert.equal(mapTriageStatusToBucket('TRIAGED_AUTO_FINAL', true), 'student_regrade');

  assert.equal(
    redactGradingFlags('flag leaked: pwn.college{secret_token_123} ok'),
    'flag leaked: [REDACTED_FLAG] ok',
  );

  const sampleCriterion: DiagnosticCriterionResult = {
    criterionId: 'crit_flags',
    title: '条件标志位与补丁原理',
    awarded: 16,
    maxPoints: 30,
    corridor: { floor: 10, sym: 16, ceiling: 30 },
    probeStatus: 'partial',
    aiConfidence: 0.91,
    rationale: '误将 ZF 写作 CF，参考输出含 pwn.college{leak_test}',
    evidenceDiffs: [
      {
        filePath: 'work/method1.exe',
        language: 'asm',
        addressOrLineStart: '0x004012A8',
        lines: [
          { kind: 'del', content: '74 14 JZ short loc_4012BE' },
          { kind: 'add', content: '75 14 JNZ short loc_4012BE ; pwn.college{secret}' },
        ],
      },
    ],
    materialProvenance: [
      {
        anchorId: 'anc_secret_ref',
        locatorKey: 'mat_99:p1:c1',
        materialId: 'mat_99',
        materialTitle: '教师参考答案',
        pageNumber: 1,
        sectionHeading: '内部答案',
        blockType: 'ref_code_invariant',
        studentDisclosable: false,
        excerptMarkdown: 'secret',
      },
      {
        anchorId: 'anc_public_p18',
        locatorKey: 'mat_42:p18:c2',
        materialId: 'mat_42',
        materialTitle: '第2讲：x86汇编与动态调试',
        pageNumber: 18,
        sectionHeading: 'EFLAGS 零标志位 ZF',
        blockType: 'slide_body',
        studentDisclosable: true,
        excerptMarkdown: 'JZ/JNZ 跳转指令检测 ZF 标志位。',
      },
    ],
  };

  const fullReport: StudentDiagnosticReport = {
    runId: 'grun_001',
    attemptNumber: 2,
    snapshotSha256: 'abcdef1234567890',
    submittedAt: '2026-12-20T16:00:00Z',
    disclosurePolicy: 'IMMEDIATE_COACHING',
    isDisclosed: true,
    scoringMode: 'DUAL_TRACK',
    dualTrack: {
      scoringMode: 'DUAL_TRACK',
      baseScore: 91,
      baseMin: 70,
      baseMax: 100,
      baseStatus: 'VALID',
      baseTier: 'GOOD',
      thinkingScore: 80,
      thinkingMin: 0,
      thinkingMax: 100,
      thinkingStatus: 'VERIFIED_PASS',
      platformVerified: true,
    },
    totalScore: 84,
    maxScore: 100,
    criteria: [sampleCriterion],
    verifiedFlag: 'pwn.college{verified_ok}',
    collectedArtifacts: [{ relativePath: 'work/method1.exe', sizeBytes: 20480, sha256Short: 'abcdef12' }],
  };

  const tutorAttachment = redactDiagnosticForTutor(fullReport, sampleCriterion);
  assert.ok(!tutorAttachment.redactedRationale.includes('pwn.college{'));
  assert.ok(tutorAttachment.redactedRationale.includes('[REDACTED_FLAG]'));
  assert.ok(tutorAttachment.redactedDiffSnippet?.includes('[REDACTED_FLAG]'));
  assert.equal(tutorAttachment.materialAnchor?.anchorId, 'anc_public_p18');
  assert.equal(tutorAttachment.materialAnchor?.pageNumber, 18);

  const silentSanitized = sanitizeExamSilentReport({
    ...fullReport,
    disclosurePolicy: 'EXAM_SILENT',
    isDisclosed: true,
  });
  assert.equal(silentSanitized.isDisclosed, false);
  assert.equal(silentSanitized.totalScore, undefined);
  assert.equal(silentSanitized.criteria, undefined);
  assert.equal(silentSanitized.dualTrack, undefined);
  assert.equal(silentSanitized.verifiedFlag, undefined);
  assert.equal(silentSanitized.collectedArtifacts?.length, 1);

  const gradebookSample: GradebookTemplateDocument = {
    gradebookId: 'gb_01',
    fileName: 'qdb.xls',
    detectedFormat: 'xls',
    rowCount: 87,
    studentCount: 70,
    hasRepeatedPageHeader: true,
    slots: [{ colIndex: 3, colLetter: 'C3', headerLabel: '实1基', assignmentKey: 'lab1', trackId: 'base' }],
    students: [{ rowIndex: 6, seqNo: 1, studentId: '2024210001', studentName: '张三' }],
    uploadedAt: '2026-12-20T16:00:00Z',
  };
  const batchSample: OfflineGradingBatchSummary = {
    batchId: 'batch_01',
    dojoRef: 'ollydbg-practice~003a97d0',
    assignmentKey: 'lab1',
    gradebookId: gradebookSample.gradebookId,
    archiveFileName: '实验1.zip',
    status: 'READY_FOR_REVIEW',
    totalStudents: 70,
    processedCount: 70,
    orphanCount: 1,
    anomalyCount: 2,
    avgBaseScore: 87.5,
    avgThinkingScore: 68.2,
    items: [],
    createdAt: '2026-12-20T16:00:00Z',
    updatedAt: '2026-12-20T16:05:00Z',
  };
  assert.equal(batchSample.gradebookId, 'gb_01');
});

test('deeplink-contract L21-L24 intents and XuanjiaShellBus grading.* event channels roundtrip', () => {
  const routes: DeepLinkRouteId[] = ['L21', 'L22', 'L23', 'L24'];
  const intents: CoCreateIntent[] = [
    'author_rubric',
    'calibrate_rubric',
    'generate_lecture_debrief',
    'remediate_grading_cluster',
  ];
  assert.equal(routes.length, 4);
  assert.equal(intents.length, 4);

  const l21 = buildTeacherDeepLink({
    routeId: 'L21',
    intent: 'author_rubric',
    dojoRef: 'ollydbg-practice~003a97d0',
    materialId: 'mat_42',
    anchorIds: ['anc_a1', 'anc_b2'],
    challengeId: 1528,
    origin: { href: '/teacher/library', title: '教学素材库' },
  });
  assert.ok(l21.includes('route_id=L21'));
  assert.ok(l21.includes('intent=author_rubric'));
  assert.ok(l21.includes('material_id=mat_42'));
  assert.ok(l21.includes('anchor_ids=anc_a1%2Canc_b2'));
  assert.ok(l21.includes('challenge_id=1528'));
  assert.ok(l21.includes('returnTo=%2Fteacher%2Flibrary'));

  const l23 = buildTeacherDeepLink({
    routeId: 'L23',
    intent: 'generate_lecture_debrief',
    dojoRef: 'ollydbg-practice~003a97d0',
    rubricVersionId: 'rubv_7',
    clusterId: 'clu_zf_cf',
    misconceptionTag: 'MISCON_ZF_VS_CF',
  });
  assert.ok(l23.includes('route_id=L23'));
  assert.ok(l23.includes('intent=generate_lecture_debrief'));
  assert.ok(l23.includes('rubric_version_id=rubv_7'));
  assert.ok(l23.includes('cluster_id=clu_zf_cf'));
  assert.ok(l23.includes('misconception_tag=MISCON_ZF_VS_CF'));

  const { MockBroadcastChannel } = createMockChannelClass();
  const busA = new XuanjiaShellBus(MockBroadcastChannel, 'grader-tab-a');
  const busB = new XuanjiaShellBus(MockBroadcastChannel, 'grader-tab-b');
  busA.connect();
  busB.connect();

  const received: ShellBusMessage[] = [];
  busB.subscribe((msg) => received.push(msg));

  busA.publish({
    type: 'grading.run.started',
    ts: 2001,
    grading: { runId: 'grun_1', challengeId: 1528, disclosurePolicy: 'IMMEDIATE_COACHING' },
  });
  busA.publish({
    type: 'grading.run.stage_changed',
    ts: 2002,
    grading: { runId: 'grun_1', stageId: 'deterministic_probe', stageIndex: 2, progress: 52 },
  });
  busA.publish({
    type: 'grading.run.completed',
    ts: 2003,
    grading: { runId: 'grun_1', totalScore: 88, maxScore: 100, baseScore: 92, thinkingScore: 80 },
  });
  busA.publish({
    type: 'grading.rubric.published',
    ts: 2004,
    grading: { rubricVersionId: 'rubv_7', challengeId: 1528 },
  });
  busA.publish({
    type: 'grading.appeal.submitted',
    ts: 2005,
    grading: { runId: 'grun_1', criterionId: 'crit_flags', appealId: 'app_1' },
  });
  busA.publish({
    type: 'grading.batch.updated',
    ts: 2006,
    grading: { batchId: 'batch_01' },
  });

  assert.deepEqual(
    received.map((m) => m.type),
    [
      'grading.run.started',
      'grading.run.stage_changed',
      'grading.run.completed',
      'grading.rubric.published',
      'grading.appeal.submitted',
      'grading.batch.updated',
    ],
  );
  assert.equal(received[2].grading?.baseScore, 92);
  assert.equal(received[2].grading?.thinkingScore, 80);

  busA.disconnect();
  busB.disconnect();
});
