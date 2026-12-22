import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '../../..');

function readRepoFile(relPath: string): string {
  return readFileSync(path.join(repoRoot, relPath), 'utf8');
}

test('Issue #1: TutorDrawer removes manual H0-H4 ladder and hides lab capture when lab is stopped', () => {
  const tutor = readRepoFile('services/platform-shell/src/player/TutorDrawer.tsx');
  const spatial = readRepoFile('services/platform-shell/src/player/SpatialLabLayout.tsx');
  const player = readRepoFile('services/platform-shell/src/player/UnifiedLearningPlayer.tsx');

  assert.equal(tutor.includes('苏格拉底提示阶梯'), false);
  assert.equal(tutor.includes('aria-label="提示等级"'), false);
  assert.equal(tutor.includes('未能采集到实验现场数据'), false);
  assert.ok(tutor.includes("hintLevel: 'auto'"));
  assert.ok(tutor.includes('canShowAttachBar'));
  assert.ok(player.includes('hasAnyRunningLab\n          ? async (mode)'));
  assert.ok(spatial.includes("position: 'absolute'"));
});

test('Issue #2: Grader tab uses plain 提交 label and challenge-aware Flag vs Coding submission UI', () => {
  const deck = readRepoFile('services/platform-shell/src/player/UnifiedRuntimeDeck.tsx');
  const grader = readRepoFile('services/platform-shell/src/player/GraderConsole.tsx');

  assert.ok(deck.includes("id: 'grader', label: '提交'"));
  assert.ok(deck.includes('data-tab={t.id}'));
  assert.ok(deck.includes('data-testid={`runtime-tab-${t.id}`}'));

  assert.equal(grader.includes('工作区核验'), false);
  assert.equal(grader.includes('一键采集并核验'), false);
  assert.ok(grader.includes('challengeSubmissionMode'));
  assert.ok(grader.includes('提交 Flag'));
  assert.ok(grader.includes('提交代码检查'));
  assert.ok(grader.includes('检查并提交'));
});

test('Issue #3: Player removes green ready banner and keeps single collapse/expand lab control without duplicates', () => {
  const player = readRepoFile('services/platform-shell/src/player/UnifiedLearningPlayer.tsx');
  const deck = readRepoFile('services/platform-shell/src/player/UnifiedRuntimeDeck.tsx');
  const spatial = readRepoFile('services/platform-shell/src/player/SpatialLabLayout.tsx');
  const livePill = readRepoFile('services/platform-shell/src/live-pill/LiveActivityPill.tsx');

  assert.equal(player.includes('实训环境已在右侧黑曜石工作台就绪'), false);
  assert.ok(player.includes('data-testid="player-collapse-lab"'));
  assert.ok(player.includes('data-testid="player-expand-lab"'));
  assert.ok(player.includes('收起环境'));
  assert.ok(player.includes('展开实训环境'));
  // Zero duplicate collapse button in Obsidian deck header, zero duplicate SplitFocus icon, zero duplicate expand strip
  assert.equal(deck.includes('data-testid="runtime-collapse-lab-btn"'), false);
  assert.equal(player.includes('title="沉浸分屏"'), false);
  assert.equal(player.includes("spatialMode === 'ReadingOnly'"), true);
  assert.equal(player.includes("(!isAuthenticated || !activeIsRunning)"), true);
  assert.ok(spatial.includes("hidden={mode === 'ReadingOnly'}"));

  // LiveActivityPill stops container via DELETE /pwncollege_api/v1/docker and portals popover to document.body
  assert.equal(livePill.includes('/pwncollege_api/v1/workspace/stop'), false);
  assert.ok(livePill.includes("fetch('/pwncollege_api/v1/docker'"));
  assert.ok(livePill.includes("method: 'DELETE'"));
  assert.ok(livePill.includes('createPortal(popoverNode, document.body)'));
  assert.ok(livePill.includes('确认停止'));
});

test('Issue #4: Completion ring updates data-state + check SVG and primitives.css styles is-done/is-partial', () => {
  const player = readRepoFile('services/platform-shell/src/player/UnifiedLearningPlayer.tsx');
  const primitives = readRepoFile('packages/xuanjia-ui-kernel/styles/primitives.css');

  assert.ok(primitives.includes('.xj-status-ring.is-done'));
  assert.ok(primitives.includes('.xj-status-ring.is-partial'));
  assert.ok(player.includes('ring.dataset.state = nextState'));
  assert.ok(player.includes('<polyline points="20 6 9 17 4 12">'));
});

test('Top-right T3 Code AI tutor icon toggle replaces sub-header button and useless maximize button', () => {
  const player = readRepoFile('services/platform-shell/src/player/UnifiedLearningPlayer.tsx');
  const moduleHtml = readRepoFile('dojo_theme/templates/module.html');
  const primitives = readRepoFile('packages/xuanjia-ui-kernel/styles/primitives.css');

  assert.equal(player.includes('data-testid="runtime-cinema-btn"'), false);
  assert.equal(player.includes('xj-player-cinema-btn'), false);
  assert.equal(player.includes("{drawerOpen ? '收起伴学' : 'AI 助教'}"), false);
  assert.ok(player.includes('topbar-tutor-sidebar-toggle'));
  assert.ok(player.includes("new CustomEvent('xj:tutor-state'"));
  assert.ok(moduleHtml.includes('data-testid="topbar-tutor-sidebar-toggle"'));
  assert.ok(moduleHtml.includes('data-xj-action="toggle-player-dock"'));
  assert.ok(primitives.includes('.xj-topbar-tutor-toggle'));
  assert.ok(primitives.includes('.xj-icon-btn[aria-pressed="true"]'));
});

test('Scheme A: TutorDrawer flex-pushes on desktop, auto-collapses left syllabus, and adds collapsible prose toggle', () => {
  const player = readRepoFile('services/platform-shell/src/player/UnifiedLearningPlayer.tsx');
  const spatial = readRepoFile('services/platform-shell/src/player/SpatialLabLayout.tsx');
  const shell = readRepoFile('services/platform-shell/src/shell/PlatformShell.tsx');
  const archetypes = readRepoFile('packages/xuanjia-ui-kernel/styles/archetypes.css');

  assert.ok(player.includes('const isDrawerOverlay = viewportWidth < 900;'));
  assert.ok(player.includes("flex: '0 0 340px'"));
  assert.ok(player.includes("xj:set-sidebar-collapsed"));
  assert.ok(player.includes('data-testid="player-collapse-prose"'));
  assert.ok(player.includes('data-testid="player-expand-prose"'));
  assert.ok(player.includes('收起题面'));
  assert.ok(player.includes('查看题面'));
  assert.ok(spatial.includes('proseCollapsed'));
  assert.ok(spatial.includes('data-testid="spatial-reading-pane"'));
  assert.ok(shell.includes("window.addEventListener('xj:set-sidebar-collapsed'"));
  assert.ok(shell.includes("xj:sidebar-manual-toggle"));
  assert.ok(archetypes.includes('@media (max-width: 899px)'));
});
