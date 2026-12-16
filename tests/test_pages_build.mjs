// Run after the editor and static builds. No browser or live service needed.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, readdirSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const out = new URL('../web-build/',import.meta.url);
const files = new Set(readdirSync(out,{recursive:true}).map(name=>name.replaceAll('\\','/')));
const read = path => readFileSync(new URL(path,out),'utf8');
const pages = process.env.FRONTEND_BASE_PATH !== undefined;
const base = '/' + (process.env.FRONTEND_BASE_PATH || '').split('/').filter(Boolean).map(p=>p+'/').join('');
const origin = process.env.RESEARCH_API_ORIGIN ? new URL(process.env.RESEARCH_API_ORIGIN).origin : '';
const site = 'https://owner.github.io';
const home = read('index.html');
const workspace = read('workspace.html');

function check(ref, from) {
  if (/^(?:#|data:|blob:|https?:|mailto:|javascript:|\$)/.test(ref)) return;
  const path = new URL(ref,site+base+from).pathname;
  assert.ok(path.startsWith(base),from+' escapes the site path: '+ref);
  const file = path.slice(base.length);
  if (!file || (!pages && file==='workspace')) return;
  assert.ok(files.has(decodeURIComponent(file)),from+' missing '+file);
}

test('static routes, API metadata and local HTML assets',()=>{
  if (pages) assert.equal(read('workspace/index.html'),workspace);
  for (const file of ['index.html','workspace.html',...(pages ? ['workspace/index.html'] : [])]) {
    const html = read(file);
    assert.ok(html.includes('name="research-api-origin" content="'+origin+'"'));
    for (const [,url] of html.matchAll(/\b(?:src|href)=["']([^"']+)["']/g)) {
      if (!url.includes('${') && !url.startsWith('/api/')) check(url,file);
    }
  }
  const route = base+(pages?'workspace.html':'workspace');
  for (const suffix of ["' + query","?mode=structured","?start=project-"]) assert.ok(home.includes(route+suffix));
  assert.ok(workspace.includes(base+'?from=workspace'));
  assert.ok(read('static/js/app.js').includes(base+'?workflow=1'));
  assert.ok(read('static/js/home.js').includes("url.pathname !== '"+base+"'"));
  if (origin) assert.ok(home.includes('href="'+origin+'/api/samples/'));
  if (pages) {
    assert.ok(!home.includes('href="/api/'));
    const {templates} = JSON.parse(read('static/templates.json'));
    assert.equal(templates.length,10);
    for (const {id} of templates) check(base+'static/images/templates/'+id+'.webp','index.html');
  }
  for(const name of files) assert.doesNotMatch(name,/(?:^|\/)(?:\.env|\.git|node_modules|__pycache__|.*\.(?:py|pem|key|log|tmp|bak))($|\/|\.)/);
});

test('only Vercel loads analytics, with one protected module per page',()=>{
  const enabled = !pages && process.env.VERCEL === '1' && process.env.VERCEL_ENV !== 'development';
  assert.equal(files.has('vercel-analytics.js'),enabled);
  for (const page of [home,workspace]) {
    assert.doesNotMatch(page,/window\.va\b|\/_vercel\/insights|@vercel\/analytics/);
    assert.equal(page.split('src="/vercel-analytics.js"').length-1,enabled ? 1 : 0);
    if (enabled) {
      assert.match(page,/<head>\s*<meta name="referrer" content="no-referrer">/);
      assert.match(page,/<script type="module" src="\/vercel-analytics\.js"><\/script>/);
    }
  }
  if (!enabled) return;

  // Execute the actual build with an inert script element. No network requests.
  const bundle = read('vercel-analytics.js');
  const paths = JSON.parse(process.env.VERCEL_OBSERVABILITY_CLIENT_CONFIG || '{}').analytics || {};
  const absolute = value => value && '/' + value.replace(/^\//,'');
  const host = 'https://example.vercel.app';
  function visit(url, referrer='') {
    const scripts = [];
    const window = {};
    const document = {referrer,createElement:()=>({dataset:{}}),
      head:{querySelector:()=>scripts[0],appendChild:script=>scripts.push(script)}};
    const context = {document,window,URL,location:new URL(url)};
    runInNewContext(bundle,context);
    runInNewContext(bundle,context);
    return {scripts,queue:window.vaq};
  }
  for (const path of ['/','/workspace']) {
    const url = host+path+'?start=project-private&file=sample.pdf#secret';
    const {scripts,queue} = visit(url);
    assert.equal(scripts.length,1);
    assert.equal(scripts[0].src,absolute(paths.scriptSrc) || '/_vercel/insights/script.js');
    for (const key of ['viewEndpoint','eventEndpoint','sessionEndpoint']) {
      assert.equal(scripts[0].dataset[key],absolute(paths[key]));
    }
    assert.equal(queue.length,1);
    const [[name,filter]] = queue;
    assert.equal(name,'beforeSend');
    const view = filter({type:'pageview',url,payload:{text:'private'}});
    assert.deepEqual({...view},{type:'pageview',url:host+path});
    assert.equal(filter({type:'event',url,payload:{name:'sample.pdf'}}),null);
  }
  assert.equal(visit(host+'/','https://example.org/private?token=secret').scripts.length,0);
  assert.equal(visit('https://localhost/workspace').scripts.length,0);
  assert.equal(visit(host+'/private.pdf').scripts.length,0);
});

test('editor, module imports, CSS fonts, PDF and OCR worker paths',()=>{
  const editor = 'static/casual-docs/dist/editor.js';
  assert.ok(read(editor).includes(base+'static/js/source-docx-package.mjs'));
  assert.ok(read('static/js/app.js').includes(base+editor));
  for (const file of files) {
    if (!/\.(?:m?js|css|html)$/.test(file) || file.startsWith('static/pdf-tools/')) continue;
    const text=read(file);
    if (base!=='/') assert.ok(!/["'\x60(]\/static\//.test(text),file+' has a root asset');
    if (file.endsWith('.css')) {
      for (const [,url] of text.matchAll(/url\(\s*["']?([^'")\s]+)/g)) check(url,file);
    } else {
      for (const [,url] of text.matchAll(/(?:\bimport\s*\(\s*|\bfrom\s*)["']((?:\.{0,2}\/)[\w./?&=#-]+)["']/g)) check(url,file);
    }
  }
  const pdf = 'static/js/pdf-preview.mjs';
  const moduleRoot = read(pdf).match(/new URL\('([^']+)', import\.meta\.url\)/)[1];
  const root = new URL(moduleRoot,site+base+pdf).pathname;
  for (const file of ['pdfjs/pdf.mjs','pdfjs/pdf.worker.mjs','pdfjs/cmaps','pdfjs/wasm','pdfjs/standard_fonts',
      'ocr/tesseract.min.js','ocr/worker.min.js','ocr/tesseract-core-lstm.wasm.js','ocr/eng.traineddata.gz']) {
    check(root+'/'+file,pdf);
  }
});

test('preview never sends documents to the static host',async()=>{
  const catalog = home.match(/data-catalog="([^"]+)"/)?.[1];
  assert.equal(catalog,pages ? base+'static/templates.json' : undefined);
  const backend = {content:origin, dataset:{catalog}};
  const calls=[];
  const context={document:{querySelector:()=>backend},window:{}, URL, Response, AbortSignal,
    fetch:async url=>{
      calls.push(url);
      if (url===catalog) return new Response(read('static/templates.json'));
      return new Response(null,{status:503});
    }, setTimeout:fn=>queueMicrotask(fn), clearTimeout};
  runInNewContext(read('static/js/workflow.js'),context);
  const workflow=context.window.RESEARCH_WORKFLOW;
  if (pages && !origin) {
    await assert.rejects(workflow.request('/api/jobs/upload',{method:'POST'}),/Preview mode/);
    assert.equal((await workflow.request('/api/health')).status,503);
    assert.equal(calls.length,0);
  } else {
    for(const path of ['/api/jobs/upload','/api/jobs/id/status','/api/export/pdf','/api/pulse/feedback']) {
      assert.equal(workflow.url(path),origin+path);
    }
  }
  if (pages) {
    const response = await workflow.request('/api/templates');
    assert.equal((await response.json()).templates.length,10);
    assert.equal(calls.at(-1),catalog);
    assert.ok(calls.slice(0,-1).every(url=>origin && url===origin+'/api/templates'));
    assert.deepEqual(await (await workflow.request('/api/samples')).json(),{samples:[]});
    assert.equal((await workflow.request('/api/health')).status,503);
    if (!origin) assert.deepEqual(calls,[catalog]);
    else {
      context.fetch = async url => Response.json({url});
      assert.equal((await (await workflow.request('/api/health')).json()).url,origin+'/api/health');
    }
  }
});
