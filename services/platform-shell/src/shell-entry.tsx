import React from 'react';
import { createRoot } from 'react-dom/client';
import { PlatformShell } from './shell/PlatformShell.tsx';
import { readShellBootstrap } from './shared/runtime.ts';

function bootPlatformShell(): void {
  if (document.documentElement.dataset.xjUi !== 'v4') return;
  const mount = document.getElementById('xj-shell-chrome');
  if (!mount) return;

  const bootstrap = readShellBootstrap();
  createRoot(mount).render(<PlatformShell bootstrap={bootstrap} />);

  const needsPlayerIsland = Boolean(
    document.querySelector(
      '[data-xj-player-root], [data-xj-teacher-studio-root], [data-xj-bottlenecks-root], [data-xj-course-health-trigger], [data-xj-gradebook-root], [data-xj-speedgrader-root], [data-xj-material-index-root], [data-xj-material-knowledge-trigger]',
    ),
  );
  if (needsPlayerIsland && bootstrap.playerAssetUrl && !document.querySelector('script[data-xj-player-island]')) {
    const script = document.createElement('script');
    script.src = bootstrap.playerAssetUrl;
    script.defer = true;
    script.dataset.xjPlayerIsland = 'true';
    document.body.appendChild(script);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', bootPlatformShell, { once: true });
} else {
  bootPlatformShell();
}
