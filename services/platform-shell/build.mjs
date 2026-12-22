import { createHash } from 'node:crypto';
import { mkdir, readFile, readdir, unlink, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '../..');
const sharedNodeModules = path.resolve(repoRoot, 'services/cocreation-workbench/node_modules');
const distDir = path.resolve(repoRoot, 'dojo_theme/static/dist');
const manifestPath = path.join(distDir, 'manifest.json');
const historyPath = path.join(distDir, '.manifest-history.json');
const kernelDir = path.resolve(repoRoot, 'packages/xuanjia-ui-kernel');

const require = createRequire(path.join(sharedNodeModules, 'esbuild/package.json'));
const esbuild = require(path.join(sharedNodeModules, 'esbuild'));

await mkdir(distDir, { recursive: true });

async function readPreviousManifest() {
  try {
    const raw = await readFile(manifestPath, 'utf8');
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function hash12(buffer) {
  return createHash('sha256').update(buffer).digest('hex').slice(0, 12);
}

async function emitCssBundle(logicalName, inputPaths) {
  const chunks = [];
  for (const filePath of inputPaths) {
    chunks.push(await readFile(filePath, 'utf8'));
  }
  const transformed = await esbuild.transform(chunks.join('\n'), {
    loader: 'css',
    minify: true,
    target: ['chrome115', 'safari16', 'firefox115'],
  });
  const content = Buffer.from(transformed.code, 'utf8');
  const h = hash12(content);
  const base = logicalName.replace(/\.css$/, '');
  const filename = `${base}-${h}.css`;
  await writeFile(path.join(distDir, filename), content);
  return { logicalName, filename, relPath: `dist/${filename}`, bytes: content.length };
}

async function emitJsBundle(logicalName, entryPath) {
  const result = await esbuild.build({
    entryPoints: [entryPath],
    bundle: true,
    write: false,
    minify: true,
    sourcemap: false,
    target: ['es2022'],
    format: 'iife',
    jsx: 'automatic',
    nodePaths: [sharedNodeModules],
    define: { 'process.env.NODE_ENV': '"production"' },
    legalComments: 'none',
  });
  const output = result.outputFiles[0];
  const content = Buffer.from(output.contents);
  const h = hash12(content);
  const base = logicalName.replace(/\.js$/, '');
  const filename = `${base}-${h}.js`;
  await writeFile(path.join(distDir, filename), content);
  return { logicalName, filename, relPath: `dist/${filename}`, bytes: content.length };
}

const prevManifest = await readPreviousManifest();
let prevHistory = {};
try {
  const rawHistory = await readFile(historyPath, 'utf8');
  const parsedHistory = JSON.parse(rawHistory);
  if (parsedHistory && typeof parsedHistory === 'object') prevHistory = parsedHistory;
} catch {
  prevHistory = {};
}

const outputs = [
  await emitCssBundle('platform-tokens.css', [path.join(kernelDir, 'styles/tokens.css')]),
  await emitCssBundle('platform-shell.css', [
    path.join(kernelDir, 'styles/shell.css'),
    path.join(kernelDir, 'styles/transitions.css'),
  ]),
  await emitCssBundle('platform-primitives.css', [path.join(kernelDir, 'styles/primitives.css')]),
  await emitCssBundle('platform-archetypes.css', [
    path.join(kernelDir, 'styles/archetypes.css'),
    path.join(kernelDir, 'styles/views.css'),
    path.join(repoRoot, 'dojo_theme/static/css/v4-compat-views.css'),
  ]),
  await emitJsBundle('platform-shell.js', path.join(__dirname, 'src/shell-entry.tsx')),
  await emitJsBundle('learning-player.js', path.join(__dirname, 'src/player-entry.tsx')),
];

const nextManifest = {};
const nextHistory = {};
const keepFiles = new Set(['manifest.json', '.manifest-history.json']);

for (const item of outputs) {
  nextManifest[item.logicalName] = item.relPath;
  const previousList = Array.isArray(prevHistory[item.logicalName])
    ? prevHistory[item.logicalName]
    : prevManifest[item.logicalName]
      ? [path.basename(String(prevManifest[item.logicalName]))]
      : [];
  const merged = [item.filename, ...previousList.filter((f) => f !== item.filename)].slice(0, 2);
  nextHistory[item.logicalName] = merged;
  for (const file of merged) keepFiles.add(file);
}

await writeFile(manifestPath, JSON.stringify(nextManifest, null, 2) + '\n', 'utf8');
await writeFile(historyPath, JSON.stringify(nextHistory, null, 2) + '\n', 'utf8');

const existing = await readdir(distDir);
for (const name of existing) {
  if (
    !keepFiles.has(name) &&
    /^(platform-tokens|platform-shell|platform-primitives|platform-archetypes|learning-player)-[0-9a-f]{12}\.(css|js)$/.test(
      name,
    )
  ) {
    await unlink(path.join(distDir, name)).catch(() => {});
  }
}

for (const item of outputs) {
  console.log(`${item.logicalName} -> ${item.relPath} (${(item.bytes / 1024).toFixed(1)} KB)`);
}
