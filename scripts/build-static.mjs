import { cp, mkdir, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const root = new URL('../', import.meta.url);
const output = new URL('web-build/', root);
const configured = process.env.RESEARCH_API_ORIGIN;
const api = configured && new URL(configured);
const isLocalOrigin = api && (api.hostname === '127.0.0.1' || api.hostname === 'localhost');
if (api && ((api.protocol !== 'https:' && !(isLocalOrigin && api.protocol === 'http:')) || api.username || api.password || api.pathname !== '/' || api.search || api.hash)) {
  throw new Error('RESEARCH_API_ORIGIN must be the HTTPS origin (or localhost HTTP origin for local verification) of the STRUCTURA backend.');
}
await mkdir(output, { recursive: true });
for (const name of ['index.html', 'workspace.html']) {
  const html = await readFile(new URL(name, root), 'utf8');
  await writeFile(new URL(name, output), html.replace('<meta name="research-api-origin" content="">',
    `<meta name="research-api-origin" content="${api?.origin || ''}">`));
}
await cp(fileURLToPath(new URL('static/', root)), fileURLToPath(new URL('static/', output)), { recursive: true });
