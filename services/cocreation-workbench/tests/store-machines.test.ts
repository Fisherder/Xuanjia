import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  buildConversationTree,
  focusMessageInTree,
  insertOptimisticAssistantBranch,
  insertOptimisticTurnPair,
  reconcileOptimisticNodeIds,
  resolveActivePath,
  switchBranchByParent,
  switchMessageBranch,
} from '../src/core/store/conversation-tree.ts';
import { SmartScrollMachine } from '../src/core/store/scroll-machine.ts';
import {
  DraftVault,
  ImeGuard,
  MAX_PENDING_TURNS,
  detectComposerTrigger,
  enqueuePendingTurnItem,
  resolveImplicitExecutionMode,
  stripTriggerToken,
} from '../src/core/store/composer-machine.ts';
import {
  applyStreamingCanvasPatchDelta,
  createStreamingPatchSession,
  finalizePatchedDocument,
  locateAnchoredLineRange,
  stepChangedDiffHunkIndex,
} from '../src/core/store/canvas-engine.ts';
import {
  SseFrameParser,
  UnifiedStreamController,
  computeFullJitterBackoffMs,
} from '../src/core/store/stream-controller.ts';
import {
  EscapeStackManager,
  ShortcutAndSyncManager,
  matchesKeyCombo,
  normalizeShortcutsConfig,
  parseBroadcastMessage,
} from '../src/core/store/shortcut-manager.ts';
import { resolveDeepLinkPlan } from '../src/core/store/deeplink-hydrator.ts';
import type { ArtifactRevisionBinding, ServerMessageRow } from '../src/core/types.ts';

test('DAG tree builds legacy flat messages into a single chain and switches branches <8ms with Canvas time-machine sync', () => {
  const legacyRows: ServerMessageRow[] = [
    { id: 1, role: 'user', content: '第一问' },
    { id: 2, role: 'assistant', content: '第一答' },
    { id: 3, role: 'user', content: '第二问' },
    { id: 4, role: 'assistant', content: '第二答' },
  ];
  const flatTree = buildConversationTree('thread_legacy', legacyRows);
  const flatPath = resolveActivePath(flatTree);
  assert.deepEqual(
    flatPath.map((p) => p.node.id),
    [1, 2, 3, 4],
  );
  assert.equal(flatTree.nodesById[2].parentId, 1);
  assert.equal(flatTree.nodesById[4].parentId, 3);

  const branchedRows: ServerMessageRow[] = [
    { id: 10, parentMessageId: null, branchIndex: 0, role: 'user', content: '总主题' },
    { id: 11, parentMessageId: 10, branchIndex: 0, role: 'assistant', content: '初步大纲' },
    { id: 20, parentMessageId: 11, branchIndex: 0, role: 'user', content: '方向A：栈溢出练习' },
    {
      id: 21,
      parentMessageId: 20,
      branchIndex: 0,
      role: 'assistant',
      content: '已生成栈溢出靶机 v1',
      metadata: {
        artifactBindings: [
          { artifactId: 'art_1', revisionNumber: 1, title: '栈溢出练习', artifactType: 'coding' },
        ],
      },
    },
    { id: 30, parentMessageId: 11, branchIndex: 1, role: 'user', content: '方向B：Win2k 逆向题' },
    {
      id: 31,
      parentMessageId: 30,
      branchIndex: 0,
      role: 'assistant',
      content: '已生成 Win2k v2',
      metadata: {
        artifactBindings: [
          { artifactId: 'art_1', revisionNumber: 2, title: 'Win2k 逆向', artifactType: 'practice' },
        ],
      },
    },
    {
      id: 32,
      parentMessageId: 30,
      branchIndex: 1,
      role: 'assistant',
      content: '重新生成 Win2k v3',
      metadata: {
        artifactBindings: [
          { artifactId: 'art_1', revisionNumber: 3, title: 'Win2k 逆向优化版', artifactType: 'practice' },
        ],
      },
    },
  ];

  const tree = buildConversationTree('thread_dag', branchedRows, 32);
  const initialPath = resolveActivePath(tree);
  assert.deepEqual(
    initialPath.map((p) => p.node.id),
    [10, 11, 30, 32],
  );
  assert.equal(initialPath[2].siblingIndex, 2);
  assert.equal(initialPath[2].siblingCount, 2);
  assert.equal(initialPath[3].siblingIndex, 2);
  assert.equal(initialPath[3].siblingCount, 2);

  const syncedEvents: ArtifactRevisionBinding[] = [];
  const t0 = performance.now();
  const switchedToA = switchBranchByParent(tree, 11, 0, {
    preferredArtifactId: 'art_1',
    onSyncArtifact: (binding) => syncedEvents.push(binding),
  });
  const elapsedMs = performance.now() - t0;
  assert.ok(elapsedMs < 8, `branch switch took ${elapsedMs}ms`);
  assert.deepEqual(
    resolveActivePath(switchedToA.nextTree).map((p) => p.node.id),
    [10, 11, 20, 21],
  );
  assert.equal(syncedEvents.length, 1);
  assert.equal(syncedEvents[0].revisionNumber, 1);

  const switchedBackToB = switchMessageBranch(switchedToA.nextTree, 20, 1, {
    preferredArtifactId: 'art_1',
    onSyncArtifact: (binding) => syncedEvents.push(binding),
  });
  assert.deepEqual(
    resolveActivePath(switchedBackToB.nextTree).map((p) => p.node.id),
    [10, 11, 30, 32],
  );
  assert.equal(syncedEvents[1].revisionNumber, 3);

  const focusedOldRegen = focusMessageInTree(switchedBackToB.nextTree, 31);
  assert.deepEqual(
    resolveActivePath(focusedOldRegen).map((p) => p.node.id),
    [10, 11, 30, 31],
  );

  const withEdit = insertOptimisticTurnPair(tree, {
    parentMessageId: 11,
    userId: -101,
    assistantId: -102,
    userContent: '方向C：格式化字符串',
    contextPills: [],
  });
  const reconciled = reconcileOptimisticNodeIds(withEdit, {
    tempUserId: -101,
    realUserId: 40,
    tempAssistantId: -102,
    realAssistantId: 41,
  });
  const withRegen = insertOptimisticAssistantBranch(reconciled, {
    parentUserMessageId: 40,
    assistantId: -103,
  });
  assert.equal(withRegen.nodesById[11].childrenIds.length, 3);
  assert.equal(withRegen.nodesById[40].childrenIds.length, 2);
});

test('Quadruple Chinese IME guard blocks composing, native isComposing, keyCode 229, and 40ms WebKit post-compositionend window', () => {
  let fakeNow = 1000;
  const guard = new ImeGuard(() => fakeNow);

  assert.equal(guard.shouldBlockSubmitKey({ key: 'Enter' }), false);

  guard.onCompositionStart();
  assert.equal(guard.shouldBlockSubmitKey({ key: 'Enter' }), true);

  guard.onCompositionEnd();
  fakeNow = 1015;
  assert.equal(guard.shouldBlockSubmitKey({ key: 'Enter', isComposing: false }), true);
  fakeNow = 1039;
  assert.equal(guard.shouldBlockSubmitKey({ key: 'Enter', isComposing: false }), true);
  fakeNow = 1040;
  assert.equal(guard.shouldBlockSubmitKey({ key: 'Enter', isComposing: false }), false);

  assert.equal(
    guard.shouldBlockSubmitKey({ key: 'Enter', nativeEvent: { isComposing: true } }),
    true,
  );
  assert.equal(
    guard.shouldBlockSubmitKey({ key: 'Enter', nativeEvent: { keyCode: 229 } }),
    true,
  );
});

test('SmartScrollMachine enforces >=10px upward unlock, programmatic guard, and NEW_TURN_PIN_TOP dynamic spacer shrink', () => {
  let fakeNow = 500;
  const machine = new SmartScrollMachine(() => fakeNow);
  const viewport = {
    scrollTop: 800,
    scrollHeight: 1600,
    clientHeight: 800,
    scrollTo: ({ top }: { top: number }) => {
      viewport.scrollTop = top;
    },
  };
  machine.attach(viewport);
  assert.equal(machine.getSnapshot().mode, 'ANCHORED_BOTTOM');

  machine.handleWheelDelta(-6);
  assert.equal(machine.getSnapshot().mode, 'ANCHORED_BOTTOM');
  viewport.scrollTop = 650;
  machine.handleWheelDelta(-4);
  assert.equal(machine.getSnapshot().mode, 'USER_SCROLLED_UP');
  assert.equal(machine.getSnapshot().showScrollBottomPill, true);

  machine.jumpToBottomSmooth();
  assert.equal(machine.getSnapshot().mode, 'ANCHORED_BOTTOM');
  viewport.scrollTop = 700;
  machine.handleScrollEvent(fakeNow + 100);
  assert.equal(machine.getSnapshot().mode, 'ANCHORED_BOTTOM');

  fakeNow += 500;
  machine.onNewTurnSubmitted({ offsetHeight: 80, offsetTop: 1500, id: 'turn-1' });
  assert.equal(machine.getSnapshot().mode, 'NEW_TURN_PIN_TOP');
  assert.equal(machine.getSnapshot().tailSpacerPx, 800 - 80 - 24 - 32);

  machine.recalculatePinTopSpacer({ userHeight: 80, assistantHeight: 300 });
  assert.equal(machine.getSnapshot().mode, 'NEW_TURN_PIN_TOP');
  assert.equal(machine.getSnapshot().tailSpacerPx, 800 - 80 - 300 - 24 - 32);

  machine.recalculatePinTopSpacer({ userHeight: 80, assistantHeight: 700 });
  assert.equal(machine.getSnapshot().tailSpacerPx, 0);
  assert.equal(machine.getSnapshot().mode, 'ANCHORED_BOTTOM');
});

test('Composer triggers, isolated DraftVault, MAX_PENDING_TURNS=8, and implicit ask routing', () => {
  const mention = detectComposerTrigger('请参考 @第2章讲义', 10);
  assert.deepEqual(mention, { kind: 'mention', query: '第2章讲义', triggerStart: 4, triggerEnd: 10 });
  assert.equal(stripTriggerToken('请参考 @第2章讲义', 4, 10), '请参考 ');

  const skill = detectComposerTrigger('/靶机题', 4);
  assert.deepEqual(skill, { kind: 'skill', query: '靶机题', triggerStart: 0, triggerEnd: 4 });

  const vault = new DraftVault('teacher_42');
  const scopeA = DraftVault.makeScopeKey('thread_a', null);
  const scopeProj = DraftVault.makeScopeKey(null, 3839952);
  vault.save(scopeA, { text: '会话A草稿', contextPills: [], activeSkill: null }, true);
  vault.save(
    scopeProj,
    {
      text: '项目草稿',
      contextPills: [{ kind: 'library-item', id: 'material_abc', label: '跨课素材' }],
      activeSkill: null,
    },
    true,
  );
  assert.equal(vault.readSync(scopeA).text, '会话A草稿');
  assert.equal(vault.readSync(scopeProj).contextPills[0].kind, 'library-item');

  let queue: any[] = [];
  for (let i = 0; i < MAX_PENDING_TURNS; i++) {
    queue = enqueuePendingTurnItem(queue, { jobId: `j${i}`, content: `m${i}`, revision: 1, status: 'QUEUED' });
  }
  assert.throws(() =>
    enqueuePendingTurnItem(queue, { jobId: 'overflow', content: 'x', revision: 1, status: 'QUEUED' }),
  );

  const askRoute = resolveImplicitExecutionMode({
    text: '这份讲义第3章主要讲了什么核心漏洞原理？',
    contextPills: [{ kind: 'material', id: 'mat_1', label: '讲义.pdf' }],
    uploads: [],
    activeSkill: null,
  });
  assert.deepEqual(askRoute, { executionMode: 'ask', materialQuestion: true });

  const buildRoute = resolveImplicitExecutionMode({
    text: '请根据这份讲义生成一道安全编程题',
    contextPills: [{ kind: 'material', id: 'mat_1', label: '讲义.pdf' }],
    uploads: [],
    activeSkill: null,
  });
  assert.deepEqual(buildRoute, { executionMode: 'auto', materialQuestion: false });
});

test('Canvas 2.0 ±8-line context anchor locator and Myers-LCS streaming patch Accept/Revert merge', () => {
  const originalDoc = [
    '#include <stdio.h>',
    '#include <string.h>',
    '',
    'void helper_banner(void) {',
    '  puts("lab");',
    '}',
    '',
    'void copy_input(char *dst, const char *src) {',
    '  strcpy(dst, src);',
    '}',
    '',
    'int main(void) {',
    '  return 0;',
    '}',
  ].join('\n');

  const shiftedAnchor = {
    startLine: 5,
    endLine: 7,
    selectedText: 'void copy_input(char *dst, const char *src) {\n  strcpy(dst, src);\n}',
    prefixContext: ['void helper_banner(void) {', '  puts("lab");', '}'],
    suffixContext: ['', 'int main(void) {', '  return 0;'],
  };

  const located = locateAnchoredLineRange(originalDoc, shiftedAnchor);
  assert.deepEqual(located, { startIdx: 7, endIdx: 9 });

  let session = createStreamingPatchSession({
    artifactId: 'art_safe_copy',
    baseRevision: 1,
    filePath: 'work/safe_copy.c',
    fullText: originalDoc,
    anchor: shiftedAnchor,
  });

  session = applyStreamingCanvasPatchDelta(
    session,
    'void copy_input(char *dst, size_t cap, const char *src) {\n',
    false,
  );
  session = applyStreamingCanvasPatchDelta(
    session,
    '  snprintf(dst, cap, "%s", src);\n}',
    true,
  );

  assert.equal(session.isComplete, true);
  assert.ok(session.diffHunks.some((h) => h.type === 'del'));
  assert.ok(session.diffHunks.some((h) => h.type === 'add'));

  const firstChanged = stepChangedDiffHunkIndex(session.diffHunks, -1, 1);
  assert.notEqual(session.diffHunks[firstChanged].type, 'same');

  const accepted = finalizePatchedDocument(session, 'accept');
  assert.ok(accepted.includes('snprintf(dst, cap, "%s", src);'));
  assert.ok(accepted.includes('void helper_banner(void)'));
  assert.ok(accepted.includes('int main(void)'));
  assert.ok(!accepted.includes('strcpy(dst, src);'));

  const reverted = finalizePatchedDocument(session, 'revert');
  assert.equal(reverted, originalDoc);
});

test('SSE parser, rAF frame coalescing, stream.reconnect cursor rollover, and full-jitter backoff', () => {
  const parser = new SseFrameParser();
  const frames1 = parser.feed(': ping 123\n\nid: 12:4\nevent: message.delta\ndata: {"delta":"你');
  assert.equal(frames1.length, 0);
  const frames2 = parser.feed('好"}\n\nid: 12:5\nevent: stream.reconnect\ndata: {"resumeEventId":"12:5"}\n\n');
  assert.equal(frames2.length, 2);
  assert.equal(frames2[0].event, 'message.delta');
  assert.equal(frames2[1].event, 'stream.reconnect');

  const batched: string[] = [];
  const ctrl = new UnifiedStreamController({
    onSessionMeta: () => {},
    onReasoningStart: () => {},
    onReasoningDone: () => {},
    onToolStep: () => {},
    onBatchedFrame: (f) => batched.push(f.msgDelta),
    onMessageDone: () => {},
    onCanvasOpen: () => {},
    onCanvasRevisionCreated: () => {},
    onVerifyLint: () => {},
    onVerifySandboxResult: () => {},
    onStreamAborted: () => {},
    onStreamError: () => {},
    onConnectionHealth: () => {},
  });

  ctrl.dispatchParsedFrame('message.delta', JSON.stringify({ delta: '第一段' }));
  ctrl.dispatchParsedFrame('message.delta', JSON.stringify({ delta: '第二段' }));
  ctrl.flushPendingFrameNow();
  assert.deepEqual(batched, ['第一段第二段']);

  const rolloverOutcome = ctrl.dispatchParsedFrame(
    'stream.reconnect',
    JSON.stringify({ resumeEventId: '44:312', reason: 'LEASE_ROLLOVER' }),
  );
  assert.equal(rolloverOutcome, 'reconnect_rollover');
  assert.equal(ctrl.getLastEventId(), '44:312');

  const jitter0 = computeFullJitterBackoffMs(1, 0);
  const jitter1 = computeFullJitterBackoffMs(1, 1);
  assert.equal(jitter0, 500);
  assert.equal(jitter1, 1000);
  assert.ok(computeFullJitterBackoffMs(10, 1) <= 15_000);
});

test('Escape 6-level strict single-layer LIFO stack & Alt+N / Alt+ArrowDown zero-conflict shortcuts', () => {
  const stack = new EscapeStackManager();
  const fired: string[] = [];

  stack.push('l5-stream', 5, () => {
    fired.push('L5');
    return true;
  });
  stack.push('l4-modal', 4, () => {
    fired.push('L4');
    stack.remove('l4-modal');
    return true;
  });
  stack.push('l1-popover', 1, () => {
    fired.push('L1');
    stack.remove('l1-popover');
    return true;
  });

  stack.dispatchEscape();
  assert.deepEqual(fired, ['L1']);
  stack.dispatchEscape();
  assert.deepEqual(fired, ['L1', 'L4']);
  stack.dispatchEscape();
  assert.deepEqual(fired, ['L1', 'L4', 'L5']);

  assert.equal(matchesKeyCombo({ key: 'n', altKey: true }, 'Alt+N'), true);
  assert.equal(matchesKeyCombo({ key: 'ArrowDown', altKey: true }, 'Alt+ArrowDown'), true);
  assert.equal(matchesKeyCombo({ key: 'ArrowDown', altKey: true }, 'Alt+N'), false);
  assert.equal(matchesKeyCombo({ key: 'k', metaKey: true }, '⌘+K'), true);
  assert.equal(matchesKeyCombo({ key: 'o', metaKey: true, shiftKey: true }, '⌘+⇧+O'), true);

  const normalizedShortcuts = normalizeShortcutsConfig({
    commandPalette: '⌘+P',
    copyLastCode: 'Mod+Shift+L',
  });
  assert.deepEqual(normalizedShortcuts.search, ['⌘+P']);
  assert.deepEqual(normalizedShortcuts.copyLatestCode, ['Mod+Shift+L']);

  const parsedPrefs = parseBroadcastMessage(
    {
      source: 'settings-tab',
      type: 'preferences.updated',
      preferences: { appearance: 'dark', palette: 'midnight', reducedMotion: true },
      shortcuts: { commandPalette: 'Mod+P' },
    },
    'wb-self',
  );
  assert.equal(parsedPrefs.length, 2);
  assert.deepEqual(parsedPrefs[0], {
    type: 'theme',
    appearance: 'dark',
    palette: 'midnight',
    motion: 'reduced',
  });
  assert.deepEqual(parsedPrefs[1], {
    type: 'shortcuts',
    shortcuts: { commandPalette: 'Mod+P' },
  });

  const parsedRestored = parseBroadcastMessage(
    { source: 'settings-tab', type: 'threads.restored', threadId: 'thr_9' },
    'wb-self',
  );
  assert.deepEqual(parsedRestored, [{ type: 'threads-archived-changed', threadId: 'thr_9' }]);
  assert.deepEqual(parseBroadcastMessage({ source: 'wb-self', type: 'threads.deleted' }, 'wb-self'), []);

  const sm = new ShortcutAndSyncManager();
  let triggeredAction = '';
  sm.setActionHandlers({
    newChat: () => {
      triggeredAction = 'newChat';
    },
    nextDiffHunk: () => {
      triggeredAction = 'nextDiffHunk';
    },
  });
  sm.escapeStack.push('l5-stream', 5, () => {
    triggeredAction = 'stopStream';
    return true;
  });

  assert.equal(sm.handleShortcutKeyDown({ key: 'Escape' }), false);
  assert.equal(triggeredAction, '');
  assert.equal(sm.handleEscapeKeyDown({ key: 'Escape', defaultPrevented: true }), false);
  assert.equal(triggeredAction, '');
  assert.equal(sm.handleEscapeKeyDown({ key: 'Escape' }), true);
  assert.equal(triggeredAction, 'stopStream');

  sm.handleShortcutKeyDown({ key: 'n', altKey: true });
  assert.equal(triggeredAction, 'newChat');
  sm.handleShortcutKeyDown({ key: 'ArrowDown', altKey: true });
  assert.equal(triggeredAction, 'nextDiffHunk');
});

test('DeepLinkHydrator resolves all L1-L12 /teacher?... deep links with zero parameter loss', () => {
  const ctx = {
    teacherDojos: [
      {
        id: 3839952,
        referenceId: 'software-security~001',
        name: '软件安全',
        modules: [
          { moduleIndex: 0, id: 'mod-0', name: '第1章 栈溢出与安全拷贝' },
          { moduleIndex: 1, id: 'mod-1', name: '第2章 格式化字符串漏洞' },
        ],
      },
      { id: 9001, referenceId: 'dup-a', name: '重名课程', modules: [] },
      { id: 9002, referenceId: 'dup-b', name: '重名课程', modules: [] },
    ],
    jobs: [{ id: 'job_42', threadId: 'thread_job_42' }],
    artifacts: [{ id: 'art_99', threadId: 'thread_art_99', dojoId: 3839952 }],
  };

  const l1 = resolveDeepLinkPlan('', ctx);
  assert.equal(l1.routeId, 'L1');
  assert.equal(l1.mode, 'new_chat');

  const l2ByRef = resolveDeepLinkPlan('?prompt=继续完善课程&dojo=software-security~001', ctx);
  assert.equal(l2ByRef.routeId, 'L2');
  assert.equal(l2ByRef.mode, 'project_landing');
  assert.equal(l2ByRef.targetDojoId, 3839952);
  assert.equal(l2ByRef.prefillPrompt, '继续完善课程');

  const l2ByUniqueTitle = resolveDeepLinkPlan('?prompt=请协助我继续设计课程“软件安全”', ctx);
  assert.equal(l2ByUniqueTitle.targetDojoId, 3839952);

  const l2Ambiguous = resolveDeepLinkPlan('?prompt=请协助我继续设计课程“重名课程”', ctx);
  assert.equal(l2Ambiguous.targetDojoId, null);

  const l3 = resolveDeepLinkPlan('?dojo=software-security~001&module=0&prompt=设计本章实训', ctx);
  assert.equal(l3.routeId, 'L3');
  assert.equal(l3.contextPills[0].kind, 'module');
  assert.equal(l3.contextPills[0].moduleIndex, 0);

  const l4 = resolveDeepLinkPlan('?artifactType=slide-deck&prompt=制作栈溢出课件&candidateMode=auto', ctx);
  assert.equal(l4.routeId, 'L4');
  assert.equal(l4.activeSkill?.id, 'slide-deck');

  const l5 = resolveDeepLinkPlan('?dojo=3839952&moduleIndex=1&objectType=practice&field=description&prompt=润色题面', ctx);
  assert.equal(l5.routeId, 'L5');
  assert.equal(l5.targetDojoId, 3839952);
  assert.equal(l5.contextPills.some((p) => p.kind === 'module'), true);
  assert.equal(l5.contextPills.some((p) => p.kind === 'field'), true);
  assert.equal(l5.activeSkill?.exerciseMode, 'CONTAINER');

  const l6 = resolveDeepLinkPlan('?inquiry=1&dojo=software-security~001&module=0&prompt=AES探究', ctx);
  assert.equal(l6.routeId, 'L6');
  assert.equal(l6.activeSkill?.learningPattern, 'process-inquiry');

  const l6MissingDojo = resolveDeepLinkPlan('?inquiry=1&dojo=nonexistent-dojo', ctx);
  assert.ok(l6MissingDojo.error);

  const l7 = resolveDeepLinkPlan('?view=conversation&newProject=1', ctx);
  assert.equal(l7.routeId, 'L7');
  assert.equal(l7.focusComposer, true);

  const l8 = resolveDeepLinkPlan('?thread=thr_1&message=77', ctx);
  assert.equal(l8.routeId, 'L8');
  assert.equal(l8.targetThreadId, 'thr_1');
  assert.equal(l8.targetMessageId, 77);

  const l9Job = resolveDeepLinkPlan('?view=conversation&tasks=1&job=job_42', ctx);
  assert.equal(l9Job.routeId, 'L9');
  assert.equal(l9Job.targetThreadId, 'thread_job_42');
  assert.equal(l9Job.targetJobId, 'job_42');

  const l9OnlyTasks = resolveDeepLinkPlan('?view=conversation&tasks=1', ctx);
  assert.equal(l9OnlyTasks.openModal, 'search');

  const l10Art = resolveDeepLinkPlan('?artifact=art_99', ctx);
  assert.equal(l10Art.routeId, 'L10');
  assert.equal(l10Art.targetArtifactId, 'art_99');
  assert.equal(l10Art.targetThreadId, 'thread_art_99');

  const l11Fav = resolveDeepLinkPlan('?favorites=1', ctx);
  assert.equal(l11Fav.routeId, 'L11');
  assert.equal(l11Fav.openModal, 'library');
  assert.equal(l11Fav.libraryFilter, 'favorites');

  const l12Classroom = resolveDeepLinkPlan('?view=dashboard&thread=thr_cls&classroom=sess_88', ctx);
  assert.equal(l12Classroom.routeId, 'L12');
  assert.equal(l12Classroom.classroomSessionId, 'sess_88');
  assert.equal(l12Classroom.cleanedSearch, '?view=conversation&thread=thr_cls');

  const l12Plain = resolveDeepLinkPlan('?view=dashboard', ctx);
  assert.equal(l12Plain.routeId, 'L12');
  assert.equal(l12Plain.cleanedSearch, '?view=conversation');
});
