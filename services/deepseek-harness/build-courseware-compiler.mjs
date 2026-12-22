import { existsSync, readdirSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const here = new URL('.', import.meta.url);
const hereDir = fileURLToPath(here);

function loadEsbuild() {
  const candidates = [
    new URL('./package.json', here),
    new URL('../cocreation-workbench/package.json', here),
    new URL('../agent-runtime/package.json', here),
  ];
  for (const pkg of candidates) {
    try {
      return createRequire(pkg)('esbuild');
    } catch {
      // Try next workspace dependency tree.
    }
  }
  const pnpmDir = resolve(hereDir, '../agent-runtime/node_modules/.pnpm');
  if (existsSync(pnpmDir)) {
    for (const entry of readdirSync(pnpmDir)) {
      if (!entry.startsWith('esbuild@')) continue;
      const esbuildEntry = resolve(pnpmDir, entry, 'node_modules/esbuild/lib/main.js');
      if (existsSync(esbuildEntry)) {
        return createRequire(import.meta.url)(esbuildEntry);
      }
    }
  }
  throw new Error('Could not resolve esbuild from harness, workbench, or agent-runtime');
}

const { build } = loadEsbuild();
const dslEntry = resolve(hereDir, '../agent-runtime/packages/@openmaic/dsl/src/index.ts');
const dslDist = resolve(hereDir, '../agent-runtime/packages/@openmaic/dsl/dist/index.js');
const fallbackModules = [
  resolve(hereDir, 'node_modules'),
  resolve(hereDir, '../agent-runtime/node_modules'),
].filter((dir) => existsSync(dir));

await build({
  entryPoints: [resolve(hereDir, 'courseware-compiler.ts')],
  outfile: resolve(hereDir, 'courseware-compiler.mjs'),
  tsconfig: resolve(hereDir, '../agent-runtime/tsconfig.json'),
  bundle: true,
  platform: 'node',
  target: 'node24',
  format: 'esm',
  minify: true,
  nodePaths: fallbackModules,
  supported: { 'template-literal': false },
  plugins: [
    {
      name: 'openmaic-dsl-source-fallback',
      setup(builder) {
        builder.onResolve({ filter: /^@openmaic\/dsl$/ }, () => ({
          path: existsSync(dslDist) ? dslDist : dslEntry,
        }));
      },
    },
    {
      name: 'production-player-sources',
      setup(builder) {
        builder.onResolve({ filter: /\?raw$/ }, (args) => ({
          path: resolve(args.resolveDir, args.path.slice(0, -4)),
          namespace: 'raw-player-source',
        }));
        builder.onLoad({ filter: /./, namespace: 'raw-player-source' }, async (args) => ({
          contents: await readFile(args.path, 'utf8'),
          loader: 'text',
        }));
      },
    },
  ],
});
