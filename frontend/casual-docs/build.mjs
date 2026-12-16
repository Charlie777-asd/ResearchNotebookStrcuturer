import { patchPagination } from './pagination-fixes.mjs';
import { build } from 'esbuild';
import { copyFile, mkdir, readFile, readdir } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(fileURLToPath(import.meta.url));
const outdir = resolve(root, '../../static/casual-docs/dist');
const sdk = /[\\/]@casualoffice[\\/]docs[\\/]dist[\\/]/;

await build({
  absWorkingDir: root,
  entryPoints: { editor: 'editor.mjs', citations: 'citations.mjs', 'source-csv':'source-csv.mjs', 'scientific-math':'scientific-math.mjs' },
  outdir,
  bundle: true,
  external: ['/static/*'],
  minify: true,
  format: 'esm',
  splitting: true,
  chunkNames: 'chunks/[name]-[hash]',
  target: 'es2022',
  assetNames: 'assets/[name]-[hash]',
  loader: { '.woff2': 'file', '.woff': 'file', '.ttf': 'file', '.wasm': 'file' },
  define: { 'process.env.NODE_ENV': '"production"' },
  plugins: [{
    name: 'local-editor-fonts',
    setup(builder) {
      builder.onLoad({ filter: /[\\/](styles|locales)\.json$/ }, async args => {
        if (!args.path.includes('plugin-csl')) return;
        const data = JSON.parse(await readFile(args.path, 'utf8'));
        const selected = args.path.endsWith('styles.json') ? ['apa', 'vancouver'] : ['en-US'];
        return { contents:JSON.stringify(Object.fromEntries(selected.map(key => [key, data[key]]))), loader:'json' };
      });
      builder.onLoad({ filter: /\.(css|mjs)$/ }, async args => {
        if (!sdk.test(args.path)) return;
        const original = await readFile(args.path, 'utf8');
        const text = args.path.endsWith('.mjs') ? patchPagination(original) : original;
        if (text === original && !text.includes('fonts.googleapis.com')) return;
        const css = args.path.endsWith('.css');
        const contents = css
          ? text.replace(/@import\s+url\(["']https:\/\/fonts\.googleapis\.com[^"']*["']\);/g, '')
          : text.replace(/`https:\/\/fonts\.googleapis\.com\/css2\?[^\x60]*`/g, '"data:text/css,"');
        return { contents, loader: css ? 'css' : 'js', resolveDir: dirname(args.path) };
      });
    },
  }],
});

const notices = join(outdir, 'licenses');
await mkdir(notices, { recursive: true });
for (const file of await readdir(join(root, 'licenses'))) {
  await copyFile(join(root, 'licenses', file), join(notices, file));
}
await copyFile(join(root, 'node_modules/material-symbols/LICENSE'), join(notices, 'MATERIAL-SYMBOLS.txt'));
await copyFile(join(root, 'node_modules/@casualoffice/docs/dist/fonts/LICENSE'), join(notices, 'SDK-FONTS.txt'));
await copyFile(join(root, 'node_modules/@citation-js/core/LICENSE.md'), join(notices, 'CITATION-JS.txt'));
await copyFile(join(root, 'node_modules/citeproc/LICENSE'), join(notices, 'CITEPROC-JS.txt'));
await copyFile(join(root, 'node_modules/papaparse/LICENSE'), join(notices, 'PAPA-PARSE.txt'));
await copyFile(join(root, 'node_modules/katex/LICENSE'), join(notices, 'KATEX.txt'));
