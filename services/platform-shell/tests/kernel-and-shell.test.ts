import assert from 'node:assert/strict';
import test from 'node:test';
import {
  ACCOUNT_SYNC_CHANNEL,
  buildTeacherDeepLink,
  buildXjHash,
  clampHintLevel,
  computeSm2NextReview,
  ESCAPE_LEVEL,
  EscLifoStack,
  HINT_LADDER,
  isEditableOrTerminalFocus,
  isPreviewScopeMismatchResponse,
  normalizeShellSpaceId,
  parseXjHash,
  PlatformShortcutDispatcher,
  resolveAllowedHintLevels,
  safeInternalPath,
  SHELL_CHANNEL_NAME,
  ToastQueue,
  WORKBENCH_PREFS_CHANNEL,
  XuanjiaShellBus,
} from '../../../packages/xuanjia-ui-kernel/index.ts';
import { resolveDeepLinkPlan } from '../../cocreation-workbench/src/core/store/deeplink-hydrator.ts';

test('parseXjHash and buildXjHash roundtrip slide, heading, quote, file, cam, and panel anchors', () => {
  const parsed = parseXjHash('#xj:slide=7&heading=sql-inj&quote=12-48&file=solve.py:L42&cam=node_a&panel=tutor');
  assert.ok(parsed);
  assert.equal(parsed.slide, 7);
  assert.equal(parsed.heading, 'sql-inj');
  assert.deepEqual(parsed.quote, { start: 12, end: 48 });
  assert.deepEqual(parsed.file, { path: 'solve.py', line: 42 });
  assert.equal(parsed.cam, 'node_a');
  assert.equal(parsed.panel, 'tutor');

  const rebuilt = buildXjHash({
    slide: 7,
    heading: 'sql-inj',
    quote: { start: 12, end: 48 },
    file: { path: 'solve.py', line: 42 },
    cam: 'node_a',
    panel: 'notes',
  });
  assert.equal(
    rebuilt,
    '#xj:slide=7&heading=sql-inj&quote=12-48&file=solve.py%3AL42&cam=node_a&panel=notes',
  );
  assert.equal(parseXjHash('#not-xj'), null);
  assert.equal(parseXjHash('#xj:'), null);
});

test('EscLifoStack obeys strict 6-level priority, LIFO within level, empty no-op, and terminal protection', () => {
  const stack = new EscLifoStack();
  const order: string[] = [];

  const popDock = stack.push('dock', ESCAPE_LEVEL.SPLIT_DOCK, () => {
    order.push('dock');
    popDock();
    return true;
  });
  const popModal = stack.push('modal', ESCAPE_LEVEL.MODAL_OR_DRAWER, () => {
    order.push('modal');
    popModal();
    return true;
  });
  const popMenu1 = stack.push('menu-1', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
    order.push('menu-1');
    popMenu1();
    return true;
  });
  const popMenu2 = stack.push('menu-2', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
    order.push('menu-2');
    popMenu2();
    return true;
  });

  const terminalTarget = { tagName: 'TEXTAREA', classList: { contains: (c: string) => c === 'xterm-helper-textarea' } };
  assert.equal(stack.dispatch({ key: 'Escape', target: terminalTarget }, terminalTarget), false);
  assert.deepEqual(order, []);

  assert.equal(stack.dispatch({ key: 'Escape' }, null), true);
  assert.equal(stack.dispatch({ key: 'Escape' }, null), true);
  assert.equal(stack.dispatch({ key: 'Escape' }, null), true);
  assert.equal(stack.dispatch({ key: 'Escape' }, null), true);
  assert.equal(stack.dispatch({ key: 'Escape' }, null), false);
  assert.deepEqual(order, ['menu-2', 'menu-1', 'modal', 'dock']);
});

test('isEditableOrTerminalFocus guards [, ], F while allowing Shift+Escape and Cmd/Ctrl+Shift+Enter', () => {
  assert.equal(isEditableOrTerminalFocus({ tagName: 'INPUT' }), true);
  assert.equal(isEditableOrTerminalFocus({ tagName: 'TEXTAREA' }), true);
  assert.equal(isEditableOrTerminalFocus({ tagName: 'DIV', isContentEditable: true }), true);
  assert.equal(isEditableOrTerminalFocus({ tagName: 'IFRAME' }), true);
  assert.equal(isEditableOrTerminalFocus({ tagName: 'DIV', closest: (s: string) => s.includes('.xterm') }), true);
  assert.equal(isEditableOrTerminalFocus({ tagName: 'DIV', closest: () => null }), false);

  const dispatcher = new PlatformShortcutDispatcher();
  const fired: string[] = [];
  dispatcher.register({
    prevLesson: () => { fired.push('prev'); return true; },
    nextLesson: () => { fired.push('next'); return true; },
    toggleFullscreen: () => { fired.push('fullscreen'); return true; },
    completeAndNextLesson: () => { fired.push('completeNext'); return true; },
    escapeTerminalOrFocusComposer: () => { fired.push('escapeTerminal'); return true; },
  });

  const inputEl = { tagName: 'INPUT' };
  const xtermEl = { tagName: 'TEXTAREA', classList: { contains: (c: string) => c === 'xterm-helper-textarea' } };
  const bodyEl = { tagName: 'DIV', closest: () => null };

  assert.equal(dispatcher.dispatch({ key: '[' }, inputEl), false);
  assert.equal(dispatcher.dispatch({ key: 'f' }, inputEl), false);
  assert.equal(dispatcher.dispatch({ key: 'Escape', shiftKey: true }, xtermEl), true);
  assert.equal(dispatcher.dispatch({ key: ']' }, bodyEl), true);
  assert.equal(dispatcher.dispatch({ key: 'f' }, bodyEl), true);
  assert.equal(dispatcher.dispatch({ key: 'Enter', metaKey: true, shiftKey: true }, bodyEl), true);

  assert.deepEqual(fired, ['escapeTerminal', 'next', 'fullscreen', 'completeNext']);
});

test('XuanjiaShellBus bridges xj:shell:v4 with aisecedu:workbench-prefs and aisecedu:account-sync:v1', () => {
  const registry = new Map<string, Set<MockChannel>>();
  class MockChannel {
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

  const busA = new XuanjiaShellBus(MockChannel as any, 'tab-a');
  const busB = new XuanjiaShellBus(MockChannel as any, 'tab-b');
  busA.connect();
  busB.connect();

  const receivedByB: any[] = [];
  busB.subscribe((msg) => receivedByB.push(msg));

  const legacyPeer = new MockChannel(ACCOUNT_SYNC_CHANNEL);
  const receivedByLegacy: any[] = [];
  legacyPeer.onmessage = (ev) => receivedByLegacy.push(ev.data);

  const wbPeer = new MockChannel(WORKBENCH_PREFS_CHANNEL);
  const receivedByWb: any[] = [];
  wbPeer.onmessage = (ev) => receivedByWb.push(ev.data);

  busA.publish({ type: 'theme', appearance: 'dark', palette: 'midnight', ts: 1001 });
  assert.equal(receivedByB.length, 1);
  assert.equal(receivedByB[0].appearance, 'dark');
  assert.equal(receivedByLegacy.length, 1);
  assert.equal(receivedByWb.length, 1);

  const shellReceivedFromLegacy: any[] = [];
  busA.subscribe((msg) => shellReceivedFromLegacy.push(msg));
  legacyPeer.postMessage({ source: 'settings-tab', type: 'preferences.updated', ts: 1002, preferences: { appearance: 'light', reducedMotion: true } });

  assert.equal(shellReceivedFromLegacy.length, 1);
  assert.equal(shellReceivedFromLegacy[0].appearance, 'light');
  assert.equal(shellReceivedFromLegacy[0].motion, 'reduced');
  assert.ok(registry.has(SHELL_CHANNEL_NAME));

  busA.disconnect();
  busB.disconnect();
  legacyPeer.close();
  wbPeer.close();
});

test('SM-2 spaced repetition algorithm and H0-H4 hint ladder with exam lock', () => {
  const base = new Date('2026-12-17T00:00:00.000Z');
  const first = computeSm2NextReview({ intervalDays: 0, repetitions: 0, easeFactor: 2.5 }, 4, base);
  assert.equal(first.intervalDays, 1);
  assert.equal(first.repetitions, 1);

  const second = computeSm2NextReview(first, 5, base);
  assert.equal(second.intervalDays, 6);
  assert.equal(second.repetitions, 2);
  assert.ok(second.easeFactor > 2.5);

  const third = computeSm2NextReview(second, 4, base);
  assert.ok(third.intervalDays >= 15);

  const lapsed = computeSm2NextReview(third, 1, base);
  assert.equal(lapsed.intervalDays, 1);
  assert.equal(lapsed.repetitions, 0);
  assert.ok(lapsed.easeFactor >= 1.3);

  assert.equal(HINT_LADDER.length, 5);
  assert.deepEqual(resolveAllowedHintLevels(false).map((h) => h.id), ['H0', 'H1', 'H2', 'H3', 'H4']);
  assert.deepEqual(resolveAllowedHintLevels(true).map((h) => h.id), ['H0', 'H1']);
  assert.equal(clampHintLevel('H4', true), 'H1');
  assert.equal(clampHintLevel('H3', false), 'H3');
});

test('L13 DeepLinkHydrator hydrates bottleneck clusters into workbench Course Project', () => {
  const plan = resolveDeepLinkPlan(
    '?dojo=software-security~001&module=1&intent=remediate_cluster&target_id=cluster_rop&bottleneck=rop-gadget-confusion&prompt=生成ROP补救微测验',
    {
      teacherDojos: [
        {
          id: 42,
          referenceId: 'software-security~001',
          name: '软件安全',
          modules: [{ moduleIndex: 1, id: 'rop', name: 'ROP 构造' }],
        },
      ],
    },
  );
  assert.equal(plan.routeId, 'L13');
  assert.equal(plan.mode, 'project_landing');
  assert.equal(plan.targetDojoId, 42);
  assert.ok(plan.contextPills.some((p) => p.kind === 'analytics' && p.id.includes('rop-gadget-confusion')));
  assert.equal(plan.prefillPrompt, '生成ROP补救微测验');
});

test('v5 unified space vocabulary, safeInternalPath, L14-L20 deep links, ToastQueue and 409 preview mismatch', () => {
  assert.equal(normalizeShellSpaceId('student'), 'learn');
  assert.equal(normalizeShellSpaceId('learning'), 'learn');
  assert.equal(normalizeShellSpaceId('teacher'), 'teach');
  assert.equal(normalizeShellSpaceId('teaching'), 'teach');
  assert.equal(normalizeShellSpaceId('admin'), 'govern');
  assert.equal(normalizeShellSpaceId('public'), 'portal');

  assert.equal(safeInternalPath('/dojos?tab=mine'), '/dojos?tab=mine');
  assert.equal(safeInternalPath('//evil.com'), null);
  assert.equal(safeInternalPath('https://evil.com/x'), null);
  assert.equal(safeInternalPath('/login?next=/student'), null);

  const link = buildTeacherDeepLink({
    dojoRef: 'sec101',
    moduleIndex: 2,
    intent: 'audit_health_fix',
    targetId: 'missing-lab',
    origin: { href: '/teacher/courses?dojo=sec101', title: '课程中心' },
  });
  assert.ok(link.includes('intent=audit_health_fix'));
  assert.ok(link.includes('returnTo=%2Fteacher%2Fcourses%3Fdojo%3Dsec101'));

  const ctx = {
    teacherDojos: [{ id: 10, referenceId: 'sec101', name: '安全基础', modules: [{ moduleIndex: 2, id: 'm2', name: '漏洞分析' }] }],
  };
  const l14 = resolveDeepLinkPlan('?intent=create_course&returnTo=/teacher/courses&originTitle=课程中心', ctx);
  assert.equal(l14.routeId, 'L14');
  assert.equal(l14.activeSkill?.id, 'lesson-plan');
  assert.equal(l14.returnTo, '/teacher/courses');
  assert.equal(l14.returnLabel, '课程中心');

  const l15 = resolveDeepLinkPlan('?dojo=sec101&intent=create_assignment&target_id=hw1', ctx);
  assert.equal(l15.routeId, 'L15');
  assert.equal(l15.activeSkill?.id, 'quiz');

  const l16 = resolveDeepLinkPlan('?dojo=sec101&intent=refine_course', ctx);
  assert.equal(l16.routeId, 'L16');

  const l17 = resolveDeepLinkPlan('?dojo=sec101&intent=create_demo', ctx);
  assert.equal(l17.routeId, 'L17');
  assert.equal(l17.activeSkill?.id, 'attack-defense-scene');

  const l18 = resolveDeepLinkPlan('?dojo=sec101&intent=audit_health_fix&target_id=check_1', ctx);
  assert.equal(l18.routeId, 'L18');

  const l19 = resolveDeepLinkPlan('?dojo=sec101&intent=inspect_submission&target_id=sub_9', ctx);
  assert.equal(l19.routeId, 'L19');

  const l20 = resolveDeepLinkPlan('?dojo=sec101&module=2&item=slide_3&anchor=xj:slide=3&returnTo=/sec101/m2', ctx);
  assert.equal(l20.routeId, 'L20');
  assert.equal(l20.returnTo, '/sec101/m2');

  const queue = new ToastQueue();
  const t1 = queue.push('已删除技能', { variant: 'success', undoLabel: '撤销', onUndo: () => {} });
  assert.ok(t1);
  assert.equal(t1.durationMs, 5000);
  const tDup = queue.push('已删除技能', { variant: 'success' });
  assert.equal(tDup?.id, t1.id);
  queue.clear();

  assert.equal(isPreviewScopeMismatchResponse(409, { error: 'PREVIEW_SCOPE_MISMATCH' }), true);
  assert.equal(isPreviewScopeMismatchResponse(200, { error: 'PREVIEW_SCOPE_MISMATCH' }), false);
});
