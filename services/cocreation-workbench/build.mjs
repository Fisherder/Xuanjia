import { build, context } from 'esbuild';
import { createHash } from 'node:crypto';
import { mkdir, readFile, readdir, unlink, writeFile } from 'node:fs/promises';

const outputDir = new URL('../../dojo_theme/static/js/dojo/workbench-v3/', import.meta.url);
const templateUrl = new URL('../../dojo_theme/templates/teacher_workbench.html', import.meta.url);
await mkdir(outputDir, { recursive: true });

async function syncHashedAssets(metafile) {
  const appUrl = new URL('app.js', outputDir);
  const bundle = await readFile(appUrl);
  const digest = createHash('sha256').update(bundle).digest('hex');
  const shortHash = digest.slice(0, 12);
  const hashedFilename = `app-${shortHash}.js`;
  await writeFile(new URL(hashedFilename, outputDir), bundle);

  const entries = await readdir(outputDir);
  for (const name of entries) {
    if ((/^app-[0-9a-f]{12}\.js$/.test(name) && name !== hashedFilename) || name === 'app.min.js' || name === 'app.dev.js') {
      await unlink(new URL(name, outputDir)).catch(() => {});
    }
  }

  const templateSource = await readFile(templateUrl, 'utf8');
  const scriptPattern = /url_for\('views\.themes(?:_beta)?', path='js\/dojo\/workbench-v3\/[^']+', v='[^']+'\)/g;
  const replacement = `url_for('views.themes_beta', path='js/dojo/workbench-v3/${hashedFilename}', v='${shortHash}')`;
  const updatedTemplate = templateSource.replace(scriptPattern, replacement);
  if (updatedTemplate !== templateSource) {
    await writeFile(templateUrl, updatedTemplate, 'utf8');
  }

  if (metafile) {
    await writeFile(new URL('./build-meta.json', import.meta.url), JSON.stringify(metafile, null, 2));
  }
  console.log(`workbench asset: ${hashedFilename} (sha256: ${digest})`);
}

const options = {
  entryPoints: [new URL('./src/main.tsx', import.meta.url).pathname],
  outfile: new URL('app.js', outputDir).pathname,
  bundle: true,
  minify: true,
  sourcemap: false,
  metafile: true,
  target: ['es2022'],
  format: 'iife',
  jsx: 'automatic',
  loader: { '.css': 'text' },
  define: { 'process.env.NODE_ENV': '"production"' },
  legalComments: 'external',
  plugins: [
    {
      name: 'workbench-assets',
      setup(builder) {
        builder.onEnd(async (result) => {
          if (result.errors.length) return;
          await syncHashedAssets(result.metafile);
          if (process.argv.includes('--watch')) {
            console.log('Workbench rebuilt. Refresh the local preview.');
          }
        });
      },
    },
  ],
};

if (process.argv.includes('--watch')) {
  const watcher = await context(options);
  await watcher.watch();
} else {
  await build(options);
}
