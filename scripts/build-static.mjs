import { execFileSync } from 'node:child_process';
import { cp, mkdir, readFile, readdir, writeFile, unlink } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const root = new URL('../', import.meta.url);
const output = new URL('web-build/', root);
const pages = process.env.FRONTEND_BASE_PATH !== undefined;
const path = process.env.FRONTEND_BASE_PATH || '/';
if (!/^(?:\/|\/?[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:\/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*\/?)$/.test(path)) {
  throw new Error('FRONTEND_BASE_PATH must be a site path such as /ResearchNotebookStrcuturer/.');
}
const base = '/' + path.split('/').filter(Boolean).map(part => part + '/').join('');
const configured = process.env.RESEARCH_API_ORIGIN?.trim();
if (process.env.VERCEL && !configured) throw new Error('Set RESEARCH_API_ORIGIN to the Render HTTPS origin.');
let api;
try { api = configured && new URL(configured); }
catch { throw new Error('Invalid RESEARCH_API_ORIGIN. Expected the Render HTTPS origin.'); }
const local = api && ['127.0.0.1', 'localhost'].includes(api.hostname);
if (api && (((process.env.VERCEL || pages) && local) ||
    (api.protocol !== 'https:' && !(local && api.protocol === 'http:')) ||
    api.username || api.password || api.pathname !== '/' || api.search || api.hash)) {
  throw new Error('RESEARCH_API_ORIGIN must be the HTTPS origin of the STRUCTURA backend.');
}

// Relative CSS URLs and module-to-module imports already resolve beside their
// owner. Only rebase site-root URLs, never API endpoints or external resources.
function sitePaths(text) {
  if (!pages) return text;
  return text
    .replace(/(["'\x60(])\/static\//g, '$1' + base + 'static/')
    .replace(/(["'\x60])\/workspace(?=["'\x60?#])/g, '$1' + base + 'workspace.html')
    .replace(/((?:href\s*=\s*|pathname\s*!==\s*|history\.replaceState\(null, '', )["'])\/(?=["'?#])/g, '$1' + base);
}

async function writePage(name, meta) {
  const html = await readFile(new URL(name, root), 'utf8');
  const original = '<meta name="research-api-origin" content="">';
  if (!html.includes(original)) throw new Error('API origin meta tag missing from ' + name);
  let page = sitePaths(html).replace(original, meta);
  if (pages) page = page.replace(/((?:href|src)=["'])static\//g, '$1' + base + 'static/');
  if (api) page = page.replaceAll('href="/api/', 'href="' + api.origin + '/api/');
  else if (pages) page = page.replace(/href="\/api\/samples\/[^"]*"/g, 'aria-disabled="true"');
  // Vercel-only Web Analytics.
  if (process.env.VERCEL === '1' && !pages) {
    const analytics = '<script>window.va=window.va||function(){(window.vaq=window.vaq||[]).push(arguments);};</script><script defer src="/_vercel/insights/script.js"></script>';
    if (!page.includes('/_vercel/insights/script.js')) {
      page = page.replace('</head>', analytics + '</head>');
    }
  }
  await writeFile(new URL(name, output), page);
  if (pages && name === 'workspace.html') {
    // A directory index also serves bookmarks to /workspace/ on a static host.
    await mkdir(new URL('workspace/', output), { recursive: true });
    await writeFile(new URL('workspace/index.html', output), page);
  }
}

await mkdir(output, { recursive: true });
const catalog = 'static/templates.json';
let meta = '<meta name="research-api-origin" content="' + (api?.origin || '') + '"';
if (pages) meta += ' data-catalog="' + base + catalog + '"';
await Promise.all(['index.html','workspace.html'].map(name => writePage(name, meta + '>')));
await cp(fileURLToPath(new URL('static/', root)), fileURLToPath(new URL('static/', output)), {
  recursive: true,
  filter: source => !/(?:^|[\\/])(?:\.[^\\/]*|node_modules|__pycache__|.*\.(?:tmp|bak|log|pem|key))$/i.test(source),
});

if (pages) {
  // The editor bundle includes absolute external imports into static/js.
  for (const dir of ['static/js/', 'static/css/', 'static/casual-docs/dist/']) {
    const folder = new URL(dir, output);
    for (const name of await readdir(folder, {recursive:true})) {
      if (!/\.(?:m?js|css)$/.test(name)) continue;
      const file = new URL(name.replaceAll('\\', '/'), folder);
      const source = await readFile(file, 'utf8');
      const updated = dir.startsWith('static/casual-docs/')
        ? source.replace(/(import\(["'\x60])\/static\//g, '$1' + base + 'static/')
        : sitePaths(source);
      if (updated !== source) await writeFile(file, updated);
    }
  }
  // Standard-library only. Publish the same public catalog as /api/templates.
  const templates = execFileSync('python', ['-B', '-c',
    'import json, templates_library as t; print(json.dumps({"templates": t.list_templates()}))'], {cwd:root});
  await writeFile(new URL(catalog, output), templates);
} else {
  for (const name of ['workspace/index.html',catalog]) {
    try { await unlink(new URL(name, output)); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
}
