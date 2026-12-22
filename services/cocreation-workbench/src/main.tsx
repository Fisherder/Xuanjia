import { Component, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import { ControllerContext } from './core/context';
import { workbenchStore } from './core/store/workbench-store';
import tokensCss from './styles/tokens.css';
import shellCss from './styles/shell.css';
import proseAndCodeCss from './styles/prose-and-code.css';
import canvasAndDiffCss from './styles/canvas-and-diff.css';

class ErrorBoundary extends Component<{ children: ReactNode }, { error: boolean }> {
  state = { error: false };

  static getDerivedStateFromError() {
    return { error: true };
  }

  render() {
    return this.state.error ? (
      <div
        style={{
          display: 'grid',
          placeItems: 'center',
          height: '100dvh',
          padding: 24,
          textAlign: 'center',
          fontFamily: 'var(--cgpt-font-sans, system-ui, sans-serif)',
          color: 'var(--cgpt-text-primary, #0d0d0d)',
          background: 'var(--cgpt-bg-primary, #ffffff)',
        }}
      >
        <div>
          <h1 style={{ fontSize: 20, fontWeight: 600, marginBottom: 8 }}>工作台暂时无法显示</h1>
          <p style={{ fontSize: 14, color: 'var(--cgpt-text-secondary, #5d5d5d)', marginBottom: 16 }}>
            后台任务仍会继续，刷新后可以无缝恢复实时进度。
          </p>
          <button
            type="button"
            onClick={() => location.reload()}
            style={{
              height: 36,
              padding: '0 16px',
              borderRadius: 9999,
              border: 'none',
              background: 'var(--cgpt-action-invert-bg, #0d0d0d)',
              color: 'var(--cgpt-text-on-invert, #ffffff)',
              cursor: 'pointer',
            }}
          >
            重新打开工作台
          </button>
        </div>
      </div>
    ) : (
      this.props.children
    );
  }
}

function syncHostAppearanceFromDocument(host: HTMLElement): void {
  const root = document.documentElement;
  const attrTheme = root.getAttribute('data-aisecedu-theme');
  const prefersDark = window.matchMedia?.('(prefers-color-scheme: dark)').matches;
  const resolvedTheme =
    attrTheme === 'dark' ? 'dark' : attrTheme === 'light' ? 'light' : prefersDark ? 'dark' : 'light';
  const attrMotion = root.getAttribute('data-aisecedu-motion');
  const prefersReduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const resolvedMotion = attrMotion === 'reduced' || prefersReduced ? 'reduced' : 'full';

  host.dataset.theme = resolvedTheme;
  host.dataset.motion = resolvedMotion;
}

const host = document.getElementById('cocreation-workbench');
if (host) {
  syncHostAppearanceFromDocument(host);

  const shadow = host.shadowRoot || host.attachShadow({ mode: 'open' });
  shadow.textContent = '';

  const katexHref = host.dataset.katexCss || '/themes/dojo_theme/static/vendor/katex/katex.min.css';
  const katexLink = document.createElement('link');
  katexLink.rel = 'stylesheet';
  katexLink.href = katexHref;
  shadow.append(katexLink);

  const styleLayers: Array<[string, string]> = [
    ['cgpt-tokens', tokensCss],
    ['cgpt-shell', shellCss],
    ['cgpt-prose-and-code', proseAndCodeCss],
    ['cgpt-canvas-and-diff', canvasAndDiffCss],
  ];
  for (const [idName, cssText] of styleLayers) {
    const styleEl = document.createElement('style');
    styleEl.dataset.layer = idName;
    styleEl.textContent = cssText;
    shadow.append(styleEl);
  }

  const themeObserver = new MutationObserver(() => syncHostAppearanceFromDocument(host));
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-aisecedu-theme', 'data-aisecedu-palette', 'data-aisecedu-motion'],
  });

  const mount = document.createElement('div');
  mount.id = 'workbench-root';
  shadow.append(mount);

  createRoot(mount).render(
    <ErrorBoundary>
      <ControllerContext.Provider value={workbenchStore.legacyControllerBridge as any}>
        <App />
      </ControllerContext.Provider>
    </ErrorBoundary>,
  );
}
