import React from 'react';
import { createRoot } from 'react-dom/client';
import { UnifiedLearningPlayer, type UnifiedPlayerConfig } from './player/UnifiedLearningPlayer.tsx';
import {
  CohortBottleneckCards,
  openCourseHealthDrawer,
  SyllabusDragComposer,
  type SyllabusModuleNode,
} from './studio/TeacherStudioWidgets.tsx';
import {
  mountMaterialKnowledgeDock,
  mountTeacherGradebook,
  mountTeacherSpeedGrader,
  openMaterialKnowledgeDock,
} from './index.ts';

function mountPlayerIslands(): void {
  const playerRoot = document.querySelector<HTMLElement>('[data-xj-player-root]');
  if (playerRoot && !playerRoot.dataset.xjMounted) {
    playerRoot.dataset.xjMounted = '1';
    const raw =
      playerRoot.dataset.xjPlayerConfig ||
      document.getElementById('xj-player-config')?.textContent ||
      '{}';
    try {
      const config = JSON.parse(raw) as UnifiedPlayerConfig;
      if (config && Array.isArray(config.items) && config.items.length > 0) {
        createRoot(playerRoot).render(<UnifiedLearningPlayer config={config} />);
      }
    } catch {
      void 0;
    }
  }

  const studioRoot = document.querySelector<HTMLElement>('[data-xj-teacher-studio-root]');
  if (studioRoot && !studioRoot.dataset.xjMounted) {
    studioRoot.dataset.xjMounted = '1';
    const dojoRef = studioRoot.dataset.dojoRef || '';
    const orderEndpoint = studioRoot.dataset.orderEndpoint || '';
    const rawModules =
      studioRoot.dataset.xjModules ||
      document.getElementById('xj-teacher-modules-config')?.textContent ||
      '[]';
    try {
      const modules = JSON.parse(rawModules) as SyllabusModuleNode[];
      if (dojoRef) {
        createRoot(studioRoot).render(
          <SyllabusDragComposer
            dojoRef={dojoRef}
            initialModules={Array.isArray(modules) ? modules : []}
            orderEndpoint={orderEndpoint || undefined}
          />,
        );
      }
    } catch {
      void 0;
    }
  }

  const bottlenecksRoot = document.querySelector<HTMLElement>('[data-xj-bottlenecks-root]');
  if (bottlenecksRoot && !bottlenecksRoot.dataset.xjMounted) {
    bottlenecksRoot.dataset.xjMounted = '1';
    const dojoRef = bottlenecksRoot.dataset.dojoRef || '';
    if (dojoRef) {
      createRoot(bottlenecksRoot).render(<CohortBottleneckCards dojoRef={dojoRef} />);
    }
  }

  const gradebookRoot = document.querySelector<HTMLElement>('[data-xj-gradebook-root]');
  if (gradebookRoot) {
    const syncGradebook = () => {
      const mode = gradebookRoot.dataset.mode === 'global' ? 'global' : 'course';
      const dojoRef = gradebookRoot.dataset.dojoRef || '';
      if (mode === 'course' && !dojoRef) return;
      const mountKey = `${mode}:${dojoRef}`;
      if (gradebookRoot.dataset.xjMountedKey === mountKey) return;
      gradebookRoot.dataset.xjMountedKey = mountKey;
      if (dojoRef) gradebookRoot.dataset.xjMountedDojo = dojoRef;
      mountTeacherGradebook(gradebookRoot, { mode, dojoRef: dojoRef || undefined });
    };
    syncGradebook();
    if (!gradebookRoot.dataset.xjObserved && typeof MutationObserver === 'function') {
      gradebookRoot.dataset.xjObserved = '1';
      new MutationObserver(syncGradebook).observe(gradebookRoot, {
        attributes: true,
        attributeFilter: ['data-dojo-ref', 'data-mode'],
      });
    }
  }

  const speedGraderRoot = document.querySelector<HTMLElement>('[data-xj-speedgrader-root]');
  if (speedGraderRoot) {
    const syncSpeedGrader = () => {
      const dojoRef = speedGraderRoot.dataset.dojoRef || '';
      if (!dojoRef) return;
      const challengeIdRaw = Number(speedGraderRoot.dataset.challengeId || 1508);
      const challengeId = Number.isFinite(challengeIdRaw) && challengeIdRaw > 0 ? challengeIdRaw : 1508;
      const rubricVersionId = speedGraderRoot.dataset.rubricVersionId || undefined;
      if (speedGraderRoot.dataset.xjMountedDojo === dojoRef) return;
      speedGraderRoot.dataset.xjMountedDojo = dojoRef;
      mountTeacherSpeedGrader(speedGraderRoot, { dojoRef, challengeId, rubricVersionId });
    };
    syncSpeedGrader();
    if (!speedGraderRoot.dataset.xjObserved && typeof MutationObserver === 'function') {
      speedGraderRoot.dataset.xjObserved = '1';
      new MutationObserver(syncSpeedGrader).observe(speedGraderRoot, {
        attributes: true,
        attributeFilter: ['data-dojo-ref', 'data-challenge-id', 'data-rubric-version-id'],
      });
    }
  }

  const materialIndexRoot = document.querySelector<HTMLElement>('[data-xj-material-index-root]');
  if (materialIndexRoot && !materialIndexRoot.dataset.xjMounted) {
    const materialId = materialIndexRoot.dataset.materialId || '';
    if (materialId) {
      mountMaterialKnowledgeDock(materialIndexRoot, {
        materialId,
        materialTitle: materialIndexRoot.dataset.materialTitle || undefined,
        dojoRef: materialIndexRoot.dataset.dojoRef || undefined,
      });
    }
  }

  document.querySelectorAll<HTMLElement>('[data-xj-material-knowledge-trigger]').forEach((btn) => {
    if (btn.dataset.xjBound) return;
    btn.dataset.xjBound = '1';
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      const materialId = btn.dataset.materialId || btn.dataset.xjSheetKey || 'default';
      const materialTitle = btn.dataset.materialTitle || '课程资料切片';
      const dojoRef = btn.dataset.dojoRef || '';
      openMaterialKnowledgeDock(materialId, {
        materialTitle,
        dojoRef: dojoRef || undefined,
        triggerEl: btn,
      });
    });
  });

  document.querySelectorAll<HTMLElement>('[data-xj-course-health-trigger]').forEach((btn) => {
    if (btn.dataset.xjBound || btn.dataset.xjAction === 'sheet:open') return;
    btn.dataset.xjBound = '1';
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      const dojoRef = btn.dataset.dojoRef || btn.dataset.xjSheetKey || '';
      const dojoName = btn.dataset.dojoName || btn.dataset.xjSheetSubtitle || '';
      if (dojoRef) openCourseHealthDrawer(dojoRef, dojoName);
    });
  });

  const shell = (window as any).XJ_SHELL;
  shell?.sheets?.register?.('course-health', (sheetKey: string) => {
    if (!sheetKey) return null;
    openCourseHealthDrawer(sheetKey, '');
    return null;
  });

  shell?.sheets?.register?.('material-knowledge-index', (sheetKey: string) => {
    if (!sheetKey) return null;
    openMaterialKnowledgeDock(sheetKey, {});
    return null;
  });

  const studioApi = {
    openCourseHealthDrawer,
    openMaterialKnowledgeDock,
    mountTeacherGradebook,
    mountTeacherSpeedGrader,
    mountMaterialKnowledgeDock,
  };
  (window as any).XJ_STUDIO = studioApi;
  (window as any).XJPlatformShell = {
    ...((window as any).XJPlatformShell || {}),
    ...studioApi,
  };
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', mountPlayerIslands, { once: true });
} else {
  mountPlayerIslands();
}
