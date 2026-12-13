import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const origin = 'https://api.example.org';
const script = readFileSync(new URL('../static/js/workflow.js', import.meta.url), 'utf8');

function workflow(fetch) {
  const context = {window:{}, document:{querySelector:()=>({content:origin}),querySelectorAll:()=>[]},
    URL, AbortController, AbortSignal, fetch, setTimeout:fn=>queueMicrotask(fn), clearTimeout};
  runInNewContext(script,context);
  return context.window.RESEARCH_WORKFLOW;
}

test('cross-origin job submission, polling, result retry and feedback', async()=>{
  const calls = [];
  let attempts = 0;
  const api = workflow(async(url,opts)=>{
    calls.push({url,opts});
    if (url.endsWith('/structure')) return Response.json({id:'abc',token:'opaque'});
    if (url.endsWith('/status')) return Response.json({state:'ready'});
    if (url.endsWith('/result') && ++attempts===2) return Response.json({result:'ok'});
    return new Response(null,{status:503});
  });
  assert.equal((await api.structure({template_id:'ieee'})).result,'ok');
  const feedback = await api.request('/api/pulse/feedback',{method:'POST'});
  assert.equal(feedback.status,503);
  assert.deepEqual(calls.map(c=>c.url),['jobs/structure','jobs/abc/status','jobs/abc/result','jobs/abc/result','pulse/feedback']
    .map(path=>origin+'/api/'+path));
  for(const call of calls.slice(1,4)) assert.equal(call.opts.headers['X-Job-Token'],'opaque');
  assert.equal(api.url('/static/editor.js'),'/static/editor.js');
});

test('cancellation targets the same origin, job and token',async()=>{
  let polled;
  const pending = new Promise(resolve=>{polled=resolve;});
  let cancelled;
  const api = workflow((url,opts)=>{
    if (url.endsWith('/structure')) return Response.json({id:'job123',token:'opaque'});
    if (opts.method==='DELETE') {
      cancelled = {url,token:opts.headers['X-Job-Token']};
      return Response.json({state:'cancelled'});
    }
    polled();
    return new Promise((_,reject)=>opts.signal.addEventListener('abort',()=>reject(opts.signal.reason)));
  });
  const result = assert.rejects(api.structure({}), /cancelled/);
  await pending;
  await api.cancel();
  await result;
  assert.deepEqual(cancelled,{url:origin+'/api/jobs/job123/status',token:'opaque'});
});
