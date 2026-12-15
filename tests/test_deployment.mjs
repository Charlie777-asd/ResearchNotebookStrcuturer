import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const origin = 'https://api.example.org';
const script = readFileSync(new URL('../static/js/workflow.js', import.meta.url), 'utf8');

function workflow(fetch, extra={}) {
  const context = {window:{}, document:{querySelector:()=>({content:origin}),querySelectorAll:()=>[]},
    URL, AbortController, AbortSignal, fetch, setTimeout:fn=>queueMicrotask(fn), clearTimeout, ...extra};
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

test('image reuse restores each original once and rejects unmatched blocks',async()=>{
  let id='scan';
  const api=workflow(async(url,opts)=>{
    if (url.endsWith('/structure')) {
      assert.equal(JSON.parse(opts.body).reuse_input_images,true);
      return Response.json({id:'upload',token:'random'});
    }
    if (url.endsWith('/status')) return Response.json({state:'ready'});
    return Response.json({blocks:[{id,input_image_index:0}]});
  });
  const payload={blocks:[{id:'scan',image_data:'data:image/jpeg;base64,ZmFrZQ=='}]};
  assert.deepEqual((await api.structure(payload)).blocks,payload.blocks);
  id='different';
  await assert.rejects(api.structure(payload),/match an image/);
});

test('busy admission is bounded and interrupted submissions are never replayed',async()=>{
  const api=workflow(()=>{throw Error('unexpected fetch');});
  let n=0;
  await assert.rejects(api.whenAvailable(()=>{n++; throw Object.assign(Error('busy'),{status:429});}),/busy/);
  assert.equal(n,5);
  await assert.rejects(api.whenAvailable(()=>{n++; throw Error('interrupted');}),/interrupted/);
  assert.equal(n,6);
});

test('private receipt resumes after reload and expires without replaying a stale result', async()=>{
  const store=new Map();
  const env={window:{crypto:globalThis.crypto},TextEncoder,sessionStorage:{
    getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)}};
  let offline=true, posts=0, polls=0;
  const messages=[];
  const mock=async (url,opts)=>{
    if(url.endsWith('/structure')){
      posts++;
      assert.match(opts.headers['X-Submission-Id'],/^[0-9a-f]{32}$/);
      return Response.json({id:'ticket',token:'secret'});
    }
    assert.equal(opts.headers['X-Job-Token'],'secret');
    if (offline) throw new Error('offline');
    if(url.endsWith('/status')) return Response.json(++polls===1 ?
      {state:'queued',queue_position:3,requests_ahead:3,eta_seconds:15}:{state:'ready'});
    return Response.json({blocks:[]});
  };
  const input = {text:'private draft'};
  await assert.rejects(workflow(mock,env).structure(input),/offline/);
  assert.ok(!JSON.stringify([...store]).includes(input.text));
  offline=false;
  await workflow(mock,env).structure(input,(_,text)=>messages.push(text));
  assert.equal(posts,1);
  assert.match(messages[0],/position 3.*15 s/);
  assert.equal(store.size,0);
  await workflow(mock,env).structure(input);
  assert.equal(posts,2);
});

test('lost acknowledgement reuses only the same private submission secret', async()=>{
  const store=new Map();
  const env={window:{crypto:globalThis.crypto},TextEncoder,sessionStorage:{
    getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)}};
  const keys=[];
  const mock=async (_,opts)=>{keys.push(opts.headers['X-Submission-Id']);throw Error('lost');};
  for(const text of ['a','a','b']) await assert.rejects(workflow(mock,env).structure({text}),/lost/);
  assert.equal(keys[0],keys[1]);
  assert.notEqual(keys[1],keys[2]);
});
