import { cp, mkdir, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const root = new URL('../', import.meta.url);
const output = new URL('web-build/', root);
const configured = process.env.RESEARCH_API_ORIGIN;
if (process.env.VERCEL && !configured) throw new Error('Set RESEARCH_API_ORIGIN to the Render HTTPS origin.');
let api;
try { api = configured && new URL(configured); }
catch { throw new Error('Invalid RESEARCH_API_ORIGIN. Expected the Render HTTPS origin.'); }
const isLocalOrigin = api && (api.hostname === '127.0.0.1' || api.hostname === 'localhost');
if (api && ((process.env.VERCEL && isLocalOrigin) || (api.protocol !== 'https:' && !(isLocalOrigin && api.protocol === 'http:')) || api.username || api.password || api.pathname !== '/' || api.search || api.hash)) {
  throw new Error('RESEARCH_API_ORIGIN must be the HTTPS origin (or localhost HTTP origin for local verification) of the STRUCTURA backend.');
}
await mkdir(output, { recursive: true });
for (const name of ['index.html', 'workspace.html']) {
  const html = await readFile(new URL(name, root), 'utf8');
  const meta = '<meta name="research-api-origin" content="">';
  if (!html.includes(meta)) throw new Error('API origin meta tag missing from ' + name);
  // Download anchors in the sample cards bypass the workflow fetch helper.
  const content = api ? html.replace(meta, '<meta name="research-api-origin" content="' + api.origin + '">')
    .replaceAll('href="/api/', 'href="' + api.origin + '/api/') : html;
  await writeFile(new URL(name, output), content);
}
await cp(fileURLToPath(new URL('static/', root)), fileURLToPath(new URL('static/', output)), {
  recursive: true,
  filter: source => !/(?:^|[\\/])(?:\.[^\\/]*|node_modules|__pycache__|.*\.(?:tmp|bak|log|pem|key))$/i.test(source),
});
