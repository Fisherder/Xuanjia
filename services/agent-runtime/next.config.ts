import type { NextConfig } from 'next';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH?.trim() || '';
const integratedMode = /^(1|true|yes)$/i.test(
  (process.env.AISECEDU_INTEGRATED ?? process.env.NEXT_PUBLIC_AISECEDU_INTEGRATED ?? '').trim(),
);
const configuredBuildCpus = Number.parseInt(
  process.env.GLOBAL_AGENT_RUNTIME_BUILD_CPUS ?? process.env.OPENMAIC_BUILD_CPUS ?? '4',
  10,
);
const buildCpus =
  Number.isFinite(configuredBuildCpus) && configuredBuildCpus > 0
    ? Math.min(configuredBuildCpus, 16)
    : 4;

const nextConfig: NextConfig = {
  typescript: {tsconfigPath: 'tsconfig.build.json'},
  ...(basePath ? { basePath } : {}),
  env: { NEXT_PUBLIC_AISECEDU_INTEGRATED: String(integratedMode) },
  output: process.env.VERCEL ? undefined : 'standalone',
  // Lets CI/verification builds avoid clobbering a running developer server.
  distDir:
    process.env.GLOBAL_AGENT_RUNTIME_NEXT_DIST_DIR || process.env.OPENMAIC_NEXT_DIST_DIR || '.next',
  webpack(config) {
    if (process.env.GLOBAL_AGENT_RUNTIME_BUILD_CACHE === '0') config.cache = false;
    config.module.rules.push({ resourceQuery: /raw/, type: 'asset/source' });
    return config;
  },
  // The parent workspace contains unrelated projects and lockfiles. Pinning
  // Turbopack here avoids scanning the entire /ccr workspace during builds.
  turbopack: {
    root: process.cwd(),
  },
  experimental: {
    proxyClientMaxBodySize: '200mb',
    // Large CI hosts can expose dozens of CPUs without enough memory to run
    // that many static-generation workers. Keep the default predictable while
    // allowing operators to tune it for their deployment host.
    cpus: buildCpus,
    staticGenerationMaxConcurrency: Math.min(buildCpus, 4),
    webpackBuildWorker: false,
  },
  async headers() {
    const extraAncestors = process.env.ALLOWED_FRAME_ANCESTORS?.trim();
    const frameAncestors = extraAncestors ? `'self' ${extraAncestors}` : "'self'";

    return [
      {
        source: '/(.*)',
        headers: [
          // X-Frame-Options only supports SAMEORIGIN (no allow-list),
          // so we omit it when custom ancestors are configured.
          ...(!extraAncestors ? [{ key: 'X-Frame-Options', value: 'SAMEORIGIN' }] : []),
          {
            key: 'Content-Security-Policy',
            value: `frame-ancestors ${frameAncestors}`,
          },
        ],
      },
    ];
  },
};

export default nextConfig;
