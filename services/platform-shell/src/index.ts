import React from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { CohortLabFunnel, type CohortLabFunnelProps } from './studio/CohortLabFunnel.tsx';
import {
  MaterialKnowledgeDock,
  openMaterialKnowledgeDock,
  type MaterialKnowledgeDockProps,
} from './studio/MaterialKnowledgeDock.tsx';
import {
  TeacherGradebookApp,
  type TeacherGradebookAppProps,
} from './studio/TeacherGradebookApp.tsx';
import { type TeacherSpeedGraderAppProps } from './studio/TeacherSpeedGraderApp.tsx';

export {
  CohortLabFunnel,
  MaterialKnowledgeDock,
  openMaterialKnowledgeDock,
  TeacherGradebookApp,
  TeacherGradebookApp as TeacherSpeedGraderApp,
};
export type {
  CohortLabFunnelProps,
  MaterialKnowledgeDockProps,
  TeacherGradebookAppProps,
  TeacherSpeedGraderAppProps,
};

const mountedRoots = new WeakMap<HTMLElement, Root>();

export function mountTeacherGradebook(
  container: HTMLElement,
  props: TeacherGradebookAppProps,
): () => void {
  const existing = mountedRoots.get(container);
  const root = existing ?? createRoot(container);
  mountedRoots.set(container, root);
  container.dataset.xjMounted = '1';
  root.render(React.createElement(TeacherGradebookApp, props));
  return () => {
    root.unmount();
    mountedRoots.delete(container);
    delete container.dataset.xjMounted;
  };
}

export function mountTeacherSpeedGrader(
  container: HTMLElement,
  props: TeacherSpeedGraderAppProps,
): () => void {
  return mountTeacherGradebook(container, {
    mode: 'course',
    dojoRef: props.dojoRef,
    challengeId: props.challengeId,
    rubricVersionId: props.rubricVersionId,
  });
}

export function mountMaterialKnowledgeDock(
  container: HTMLElement,
  props: MaterialKnowledgeDockProps,
): () => void {
  const existing = mountedRoots.get(container);
  const root = existing ?? createRoot(container);
  mountedRoots.set(container, root);
  container.dataset.xjMounted = '1';
  root.render(React.createElement(MaterialKnowledgeDock, props));
  return () => {
    root.unmount();
    mountedRoots.delete(container);
    delete container.dataset.xjMounted;
  };
}
