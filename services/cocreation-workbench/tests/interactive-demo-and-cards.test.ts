import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  applyVirtualFilesToArtifactPayload,
  extractInteractiveHtmlScenes,
  extractNormalizedSlides,
  isArtifactAutoVerified,
  resolveArtifactPreviewUrl,
  resolveCanvasPluginId,
  serializeArtifactToVirtualFiles,
  shouldDefaultOpenInPreview,
  supportsSandboxVerify,
} from '../src/core/store/canvas-engine.ts';
import { filterSkillCapsules } from '../src/core/store/composer-machine.ts';
import { buildConversationTree } from '../src/core/store/conversation-tree.ts';
import { UnifiedStreamController } from '../src/core/store/stream-controller.ts';
import type { Artifact, ServerMessageRow } from '../src/core/types.ts';

function readSrc(relPath: string): string {
  return readFileSync(new URL(`../src/${relPath}`, import.meta.url), 'utf8');
}

test('Issue #5: simulation / attack-defense-scene / learning-flow / debate route to interactive-demo and open in preview by default', () => {
  for (const kind of ['simulation', 'attack-defense-scene', 'learning-flow', 'debate']) {
    assert.equal(resolveCanvasPluginId(kind), 'interactive-demo', `${kind} must route to interactive-demo`);
    assert.equal(shouldDefaultOpenInPreview(kind), true, `${kind} should default to preview mode`);
    assert.equal(supportsSandboxVerify(kind), false, `${kind} must not use container sandbox verify`);
  }

  for (const kind of ['ctf-challenge', 'practice', 'question-set']) {
    assert.equal(resolveCanvasPluginId(kind), 'container-target-lab');
  }
  assert.equal(resolveCanvasPluginId('coding'), 'coding-workspace');
  assert.equal(resolveCanvasPluginId('slide-deck'), 'markdown-courseware');
  assert.equal(shouldDefaultOpenInPreview('slide-deck'), true);
  assert.equal(shouldDefaultOpenInPreview('interactive-lesson'), true);
  assert.equal(shouldDefaultOpenInPreview('coding'), false);
});

test('Issue #5: serializeArtifactToVirtualFiles extracts index.html for simulation/debate and round-trips edits cleanly', () => {
  const htmlDoc = '<!doctype html><html><body><canvas id="scene"></canvas><script>console.log(1)</script></body></html>';
  const simArtifact: Artifact = {
    id: 'artifact_4cd97b77f0504821b3b3b57d44b99d3b',
    title: '银行大厅里的虚拟内存：三个4GB账本与512MB金库',
    type: 'simulation',
    status: 'READY',
    currentRevision: 2,
    revision: {
      revision: 2,
      content: {
        schema: 'xuanjia.lesson.v1',
        artifactType: 'simulation',
        renderer: 'agent-runtime-stage',
        plan: { topic: 'virtual-memory' },
        lesson: {
          id: 'lesson_vm',
          title: '虚拟内存三维演示',
          artifacts: [
            {
              type: 'simulation',
              title: '主场景',
              content: {
                html: htmlDoc,
                widgetType: 'visualization3d',
                renderingMode: 'cinematic-v1',
              },
            },
          ],
        },
      },
    },
  };

  const scenes = extractInteractiveHtmlScenes(simArtifact);
  assert.equal(scenes.length, 1);
  assert.equal(scenes[0].html, htmlDoc);
  assert.equal(scenes[0].widgetType, 'visualization3d');

  const vfiles = serializeArtifactToVirtualFiles(simArtifact);
  assert.equal(vfiles.length, 1);
  assert.equal(vfiles[0].path, 'index.html');
  assert.equal(vfiles[0].language, 'html');
  assert.equal(vfiles[0].content, htmlDoc);

  const editedHtml = htmlDoc.replace('console.log(1)', 'console.log(2)');
  const patched = applyVirtualFilesToArtifactPayload(simArtifact, [
    { ...vfiles[0], content: editedHtml },
  ]) as Record<string, any>;
  assert.equal(patched.renderer, 'agent-runtime-stage');
  assert.equal(patched.lesson.artifacts[0].content.html, editedHtml);

  assert.equal(
    resolveArtifactPreviewUrl(simArtifact, 2),
    '/pwncollege_api/v1/teaching/artifacts/artifact_4cd97b77f0504821b3b3b57d44b99d3b/preview?revision=2',
  );
  assert.equal(
    resolveArtifactPreviewUrl({ ...simArtifact, previewUrl: '/custom/preview?r=2' }, 2),
    '/custom/preview?r=2',
  );
});

test('Issue #5: slide-deck with lesson.artifacts[].content.{studio,elements} extracts structured slides instead of raw artifact.json', () => {
  const slideArtifact: Artifact = {
    id: 'artifact_slides_1',
    title: '栈溢出攻防原理课件',
    type: 'slide-deck',
    status: 'READY',
    currentRevision: 1,
    revision: {
      revision: 1,
      content: {
        plan: { outline: ['导入', '栈帧结构'] },
        lesson: {
          artifacts: [
            {
              type: 'slide',
              content: {
                studio: {
                  page: { title: '第 1 页：函数调用栈帧', subtitle: '理解 EBP / ESP 与返回地址', speakerNotes: '强调压栈方向。' },
                  theme: { mode: 'light' },
                },
                elements: [
                  { type: 'heading', text: '栈帧关键区域' },
                  { type: 'list', items: ['局部变量缓冲区', '保存的帧指针', '函数返回地址'] },
                ],
              },
            },
          ],
        },
      },
    },
  };

  const slides = extractNormalizedSlides(slideArtifact);
  assert.equal(slides.length, 1);
  assert.equal(slides[0].title, '第 1 页：函数调用栈帧');
  assert.equal(slides[0].subtitle, '理解 EBP / ESP 与返回地址');
  assert.equal(slides[0].speakerNotes, '强调压栈方向。');
  assert.ok(slides[0].content.includes('局部变量缓冲区'));

  const vfiles = serializeArtifactToVirtualFiles(slideArtifact);
  assert.equal(vfiles[0].path, 'slides.md');
  assert.equal(vfiles[0].language, 'markdown');
  assert.ok(vfiles[0].content.includes('函数调用栈帧'));
  assert.ok(!vfiles.some((f) => f.path === 'artifact.json'));
});

test('Issue #6: honest autoValidation check rejects unrun defaults and CanvasWorkspace / PublishPopover have zero manual 验题 tab', () => {
  assert.equal(isArtifactAutoVerified(null), false);
  assert.equal(isArtifactAutoVerified({ id: 'a1' }), false);
  assert.equal(isArtifactAutoVerified({ autoValidation: { verified: false, status: 'UNVERIFIED' } }), false);
  assert.equal(isArtifactAutoVerified({ autoValidation: { verified: false, status: 'FAIL' } }), false);
  assert.equal(isArtifactAutoVerified({ autoValidation: { status: 'PASS' } }), false);
  assert.equal(
    isArtifactAutoVerified({
      autoValidation: { verified: true, status: 'PASS', checkedAt: '2026-12-21T00:00:00Z', checks: [{ name: 'html', passed: true }] },
    }),
    true,
  );

  const canvasSrc = readSrc('v4-views/canvas/CanvasWorkspace.tsx');
  assert.equal(canvasSrc.includes('canvas-mode-verify'), false, 'CanvasWorkspace must not render verify tab');
  assert.equal(canvasSrc.includes('run-sandbox-verify-btn'), false, 'CanvasWorkspace must not render manual sandbox verify button');
  assert.equal(canvasSrc.includes('一键沙箱验题'), false);
  assert.equal(canvasSrc.includes('自动验题已通过'), false);
  assert.equal(canvasSrc.includes('InteractiveDemoPlugin'), true, 'CanvasWorkspace must mount InteractiveDemoPlugin');

  const publishSrc = readSrc('v4-views/canvas/PublishPopover.tsx');
  assert.equal(publishSrc.includes('先验题'), false, 'PublishPopover must not render 先验题 button');
  assert.equal(publishSrc.includes('待沙箱验题'), false);
});

test('Issue #7: live SSE tool.progress, autoOpenCanvas: false, demo skill matching, and inline card structure', () => {
  const stepEvents: Array<{ phase: string; title: string; meta: Record<string, any> }> = [];
  const openEvents: Array<{ artifactId: string; autoOpenCanvas?: boolean; previewUrl?: string }> = [];
  const revEvents: Array<{ artifactId: string; autoOpenCanvas?: boolean; previewUrl?: string; autoValidation?: any }> = [];

  const ctrl = new UnifiedStreamController({
    onSessionMeta: () => {},
    onReasoningStart: () => {},
    onReasoningDone: () => {},
    onToolStep: (p) => stepEvents.push({ phase: p.phase, title: p.step.title, meta: p.step.meta || {} }),
    onBatchedFrame: () => {},
    onMessageDone: () => {},
    onCanvasOpen: (p) => openEvents.push({ artifactId: p.artifactId, autoOpenCanvas: p.autoOpenCanvas, previewUrl: p.previewUrl }),
    onCanvasRevisionCreated: (p) =>
      revEvents.push({
        artifactId: p.artifactId,
        autoOpenCanvas: p.autoOpenCanvas,
        previewUrl: p.previewUrl,
        autoValidation: p.autoValidation,
      }),
    onVerifyLint: () => {},
    onVerifySandboxResult: () => {},
    onStreamAborted: () => {},
    onStreamError: () => {},
    onConnectionHealth: () => {},
  });

  ctrl.dispatchParsedFrame(
    'tool.progress',
    JSON.stringify({
      callId: 'c1',
      jobId: 'job_demo_1',
      stage: 'authoring',
      label: '2/4 生成三维/交互演示页面',
      percent: 55,
      stepIndex: 2,
      stepTotal: 4,
      artifactType: 'simulation',
    }),
  );

  ctrl.dispatchParsedFrame(
    'canvas.open',
    JSON.stringify({
      artifactId: 'art_demo_1',
      artifactType: 'simulation',
      title: '安全字符串攻防演示',
      autoOpenCanvas: false,
      previewUrl: '/pwncollege_api/v1/teaching/artifacts/art_demo_1/preview?revision=1',
    }),
  );

  ctrl.dispatchParsedFrame(
    'canvas.revision_created',
    JSON.stringify({
      artifactId: 'art_demo_1',
      revisionId: 'rev_1',
      revisionNumber: 1,
      artifactType: 'simulation',
      title: '安全字符串攻防演示',
      autoOpenCanvas: false,
      previewUrl: '/pwncollege_api/v1/teaching/artifacts/art_demo_1/preview?revision=1',
      autoValidation: { verified: true, status: 'PASS', checkedAt: '2026-12-21T05:00:00Z' },
    }),
  );

  assert.equal(stepEvents.length, 1);
  assert.equal(stepEvents[0].phase, 'progress');
  assert.equal(stepEvents[0].meta.percent, 55);
  assert.equal(stepEvents[0].meta.artifactType, 'simulation');

  assert.equal(openEvents.length, 1);
  assert.equal(openEvents[0].autoOpenCanvas, false);
  assert.equal(openEvents[0].previewUrl, '/pwncollege_api/v1/teaching/artifacts/art_demo_1/preview?revision=1');

  assert.equal(revEvents.length, 1);
  assert.equal(revEvents[0].autoOpenCanvas, false);
  assert.equal(revEvents[0].autoValidation?.verified, true);

  const rows: ServerMessageRow[] = [
    { id: 1, role: 'user', content: '就按这个执行。' },
    {
      id: 2,
      parentMessageId: 1,
      role: 'assistant',
      content: '已为你生成交互演示。',
      metadata: {
        artifactBindings: [
          {
            artifactId: 'art_demo_1',
            revisionNumber: 1,
            title: '安全字符串攻防演示',
            artifactType: 'simulation',
            previewUrl: '/pwncollege_api/v1/teaching/artifacts/art_demo_1/preview?revision=1',
            downloadUrl: '/pwncollege_api/v1/teaching/jobs/j1/files/f1',
            autoOpenCanvas: false,
            autoValidation: { verified: true, status: 'PASS' },
          },
        ],
      },
    },
  ];
  const tree = buildConversationTree('thr_demo', rows);
  const binding = tree.nodesById[2].artifactBindings[0];
  assert.equal(binding.previewUrl, '/pwncollege_api/v1/teaching/artifacts/art_demo_1/preview?revision=1');
  assert.equal(binding.downloadUrl, '/pwncollege_api/v1/teaching/jobs/j1/files/f1');
  assert.equal(binding.autoOpenCanvas, false);
  assert.equal(binding.autoValidation?.verified, true);

  for (const q of ['演示', '3d', 'demo', '仿真', 'simulation']) {
    const matched = filterSkillCapsules(q);
    assert.ok(
      matched.some((s) => s.id === 'simulation'),
      `expected query "${q}" to match interactive demo skill`,
    );
  }
  assert.equal(
    filterSkillCapsules('验题').some((s) => s.id === 'sandbox-verify'),
    false,
    'manual 验题 skill should not be listed',
  );

  const cardSrc = readSrc('v4-views/stream/InlineArtifactProgressCard.tsx');
  assert.ok(cardSrc.includes('inline-demo-result-card'));
  assert.ok(cardSrc.includes('inline-demo-expand-btn'));
  assert.ok(cardSrc.includes('inline-demo-sidebar-btn'));
  assert.ok(cardSrc.includes('inline-generation-progress-card'));
  assert.ok(cardSrc.includes('sandbox="allow-scripts allow-downloads allow-forms allow-modals"'));
  assert.ok(!cardSrc.includes('allow-same-origin'));

  const demoPluginSrc = readSrc('v4-views/canvas/plugins/InteractiveDemoPlugin.tsx');
  assert.ok(demoPluginSrc.includes('sandbox="allow-scripts allow-downloads allow-forms allow-modals"'));
  assert.ok(!demoPluginSrc.includes('allow-same-origin'));
  assert.ok(demoPluginSrc.includes('刷新预览'));
  assert.ok(demoPluginSrc.includes('新窗口打开'));
  assert.ok(demoPluginSrc.includes('下载 HTML'));

  const stageSrc = readSrc('v4-views/stream/ConversationStage.tsx');
  assert.ok(stageSrc.includes('互动演示 / 3D 仿真'));
  assert.ok(stageSrc.includes('InlineArtifactProgressCard'));
  assert.ok(stageSrc.includes('InlineGenerationProgressCard'));
});

test('Zero OS Emoji and zero native <select> in touched v4 view files', () => {
  const emojiPattern = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
  const files = [
    'v4-views/canvas/plugins/InteractiveDemoPlugin.tsx',
    'v4-views/canvas/plugins/CoursewarePlugin.tsx',
    'v4-views/canvas/CanvasWorkspace.tsx',
    'v4-views/canvas/PublishPopover.tsx',
    'v4-views/stream/InlineArtifactProgressCard.tsx',
    'v4-views/stream/ConversationStage.tsx',
    'v4-views/composer/ChatGPTComposer.tsx',
    'v4-views/shared/store-bridge.ts',
  ];
  for (const rel of files) {
    const content = readSrc(rel);
    assert.equal(emojiPattern.test(content), false, `OS Emoji found in ${rel}`);
    assert.equal(/<select[\s>]/i.test(content), false, `native <select> found in ${rel}`);
  }
});
