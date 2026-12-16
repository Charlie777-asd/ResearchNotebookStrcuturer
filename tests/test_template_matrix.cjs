// Offline only. Real Flask classification, HTML-to-Word conversion and editor.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const {chromium} = require('playwright');
const port = 5142;
const local = 'http://127.0.0.1:'+port;
const delay = ms=>new Promise(resolve=>setTimeout(resolve,ms));
const ids = ['ieee','apa','acm','general','literature_review','technical_report','university_report','thesis','case_study','custom_blank'];
const blocks = [
  {text:'Introduction',is_heading_only:true},
  {text:'Introduction to the calibration experiment. Twenty independent groups were observed during spring.'},
  {text:'Methods',is_heading_only:true},
  ...Array.from({length:34},(_,i)=>({text:'Station '+(i+1)+' was sampled at a depth of '+(i+6)+' meters. The calibrated instrument recorded water temperature and pressure at intervals of thirty minutes throughout the study period. All readings were independently verified.'})),
  {text:'Results',is_heading_only:true},
  {text:'The observed mean was 18.25 units with a confidence interval of 1.7.'},
  {text:'Station | Reading\nNorth | 19.32',content_type:'table',table_cells:[['Station','Reading'],['North','19.32']]},
  {text:'4/7',content_type:'equation',formula:['fraction',['text','4','plain'],['text','7','plain']]},
  {text:'Figure 1. Field station.',content_type:'figure',image_data:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAIgAAABBCAIAAACFP3t5AAAAsUlEQVR4nO3RQQ0AIBDAsAPlSMcAf/ZoFSzZmjME7d8BvBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMVHGRBkTZUyUMdN0AbYEAQIAUAADAAAAAElFTkSuQmCC'},
  {text:'References',is_heading_only:true},
  {text:'Anderson, A. (2024). Field calibration. Journal of Testing, 21, 30-38.'},
].map((b,position)=>({filename:'sample.txt',source_index:1,page:1,...b,position,id:'B'+(position+1)}));

function tour(){
  // Euler circuit covers each distinct source/destination pair exactly once.
  const remaining = new Map(ids.map(id=>[id,ids.filter(to=>to!==id)]));
  const stack = [ids.at(-1)], path=[];
  while(stack.length){
    const row=remaining.get(stack.at(-1));
    if(row.length) stack.push(row.shift());
    else path.push(stack.pop());
  }
  return path.reverse();
}

(async()=>{
  const server = spawn('python',['tests/loopback_server.py',String(port)],
    {windowsHide:true,stdio:['pipe','ignore','ignore'],env:{...process.env,CORS_ORIGINS:local}});
  let browser;
  const results = {direct:{},switches:[],repeat:[]};
  const save = ()=>fs.writeFileSync(process.env.QA_FOCUS ? 'output/matrix-focus.json' : 'output/template-matrix.json',JSON.stringify(results,null,2));
  try {
    for(let i=0;i<80;i++){
      try {if((await fetch(local+'/api/health')).ok)break;}catch{}
      await delay(300);
    }
    browser=await chromium.launch({executablePath:process.env.QA_CHROME,headless:true});
    const context=await browser.newContext({viewport:{width:1360,height:900}});
    await context.route('**/*',r=>r.request().url().startsWith(local+'/')?r.continue():r.abort());
    const page=await context.newPage();
    page.on('dialog',d=>d.accept());
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('console',msg=>{if(msg.type()==='warning')console.log(msg.text().slice(0,100));});
    await page.goto(local+'/workspace?mode=blank');
    await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive());
    const templates = await page.evaluate(async()=>(await (await fetch('/api/templates')).json()).templates);
    const baseline = {};
    const snapshot = async id=>{
      await page.waitForFunction(id=>window.CASUAL_DOCS?.isActive() && APP.getActiveTemplateId()===id && CASUAL_DOCS.text().includes('18.25'),id,{timeout:60000});
      const value = await page.evaluate(async()=>{
        await document.fonts.ready;
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        const cfg=APP.getLayoutConfig();
        const state=APP.getWorkspaceState({includeHTML:false});
        const html=CASUAL_DOCS.html();
        // The renderer virtualizes distant sheets. Measure each mounted body
        // including the final sheet, excluding running headers and page numbers.
        const sheets = Array.from(document.querySelectorAll('#casualDocsHost .layout-page'));
        const pages = [];
        for(const p of sheets) {
          p.scrollIntoView({block:'center',behavior:'instant'});
          for(let i=0;i<50 && !p.querySelector('.layout-page-content');i++)
            await new Promise(resolve=>setTimeout(resolve,30));
          const body = p.querySelector('.layout-page-content');
          if (!body) throw Error('Sheet never painted '+p.dataset.pageNumber);
          const bounds=p.getBoundingClientRect();
          for(const item of body.querySelectorAll('.layout-paragraph, img, table')){
            const rect=item.getBoundingClientRect();
            if(rect.bottom>bounds.bottom+2 || rect.right>bounds.right+2 || rect.left<bounds.left-2)
              throw Error('Clipped '+item.tagName+' on sheet '+p.dataset.pageNumber);
          }
          pages.push({width:p.offsetWidth,height:p.offsetHeight,text:body.textContent.replace(/\s+/g,' ').trim(),
            objects:body.querySelectorAll('img,table,math').length});
        }
        sheets[0]?.scrollIntoView({block:'start',behavior:'instant'});
        return {cfg:[cfg.id,cfg.page.margins_mm,cfg.typography.docx_font,cfg.layout.columns,cfg.citation_style?.name],
          canonical:state.canonicalBlocks,assignments:state.assignments,text:CASUAL_DOCS.text(),
          count:CASUAL_DOCS.pageCount(),pages,table:/<table/.test(html),image:/<img/.test(html),
          math:/docx-math|data-formula/.test(html),links:Array.from(new DOMParser().parseFromString(html,'text/html').querySelectorAll('[data-block-id]'),n=>n.dataset.blockId),
          sources:(html.match(/data-block-id/g)||[]).length};
      });
      assert.deepEqual(errors,[]);
      const t=templates.find(t=>t.id===id);
      assert.deepEqual(value.cfg,[id,t.page.margins_mm,t.typography.docx_font,t.layout.columns,t.citation_style.name]);
      assert.deepEqual(value.canonical,blocks);
      delete value.canonical;
      assert.ok(value.count>=2 && value.pages.length===value.count,JSON.stringify([id,value.count,value.pages.length]));
      if(process.env.QA_FOCUS || !value.pages.every(p=>p.text.length>0||p.objects)){
        console.log(value.pages.map(p=>[p.text.length,p.text.slice(0,40),p.objects]));
        const details=await page.evaluate(()=>[...document.querySelectorAll('#casualDocsHost .layout-page')].map(p=>[p.outerHTML.slice(0,500),p.textContent.slice(-80)]));
        fs.writeFileSync('output/page-diagnostics.json',JSON.stringify(details,null,2));
        fs.writeFileSync('output/diagnostic.docx',Buffer.from(await page.evaluate(async()=>Array.from(new Uint8Array(await CASUAL_DOCS.documentBytes())))));
      }
      assert.ok(value.pages.every(p=>p.text.length>0||p.objects),id+' empty page');
      assert.deepEqual([...value.links].sort(),blocks.map(b=>b.id).sort(),id+' source trace');
      assert.ok(value.table && value.image && value.math && value.sources===blocks.length,JSON.stringify([id,value.table,value.image,value.math,value.sources]));
      for(const text of ['18.25','19.32','Anderson','Station 34']) assert.ok(value.text.includes(text),id+' lost '+text);
      const painted=value.pages.map(p=>p.text).join(' ');
      for(let n=1;n<=34;n++) assert.ok(painted.includes('Station '+n+' was sampled'),id+' missing painted station '+n);
      assert.ok(!value.text.includes('[MISSING:'));
      return value;
    };
    for(const id of process.env.QA_FOCUS ? [process.env.QA_FOCUS] : ids){
      await page.evaluate(async({blocks,id})=>{
        const w=RESEARCH_WORKFLOW;
        const draft=await w.structure(w.sourceDraft(id,blocks,'Field readings'));
        await w.access('pending',{...w.applySectionChoices(draft,[]),canonical_blocks:blocks,canonical_title:'Field readings'});
      },{blocks,id});
      await page.goto(local+'/workspace?mode=structured&direct='+id);
      const value=baseline[id]=await snapshot(id);
      results.direct[id]={pages:value.count,links:value.sources};
      console.log('direct',id,value.count);
      save();
    }
    if(process.env.QA_FOCUS)return;
    async function change(id) {
      await page.evaluate(async id=>{
        const select=document.getElementById('templateSelect');
        select.value=id;
        select.dispatchEvent(new Event('change'));
        const observer=new MutationObserver(()=>{
          const dialog=document.querySelector('dialog.section-review[open]');
          if (!dialog)return;
          observer.disconnect();
          window.reviewed=dialog.querySelector('strong').textContent;
          const buttons=[...dialog.querySelectorAll('button')];
          (buttons.find(b=>b.textContent.includes('without missing')) || buttons.at(-1)).click();
        });
        window.reviewed=null;
        observer.observe(document.body,{childList:true});
        try{await APP.applySelectedTemplateLayout();}finally{observer.disconnect();}
        if(!window.reviewed || APP.getActiveTemplateId()!==id)throw Error(id+' '+document.getElementById('toast')?.textContent);
      },id);
      assert.equal(await page.evaluate(()=>window.reviewed),templates.find(t=>t.id===id).name);
      const after=await snapshot(id);
      assert.deepEqual(after,baseline[id],id+' direct and switched pagination or document mismatch');
    }
    const path=tour();
    for(let i=1;i<path.length;i++){
      await change(path[i]);
      results.switches.push(path[i-1]+'->'+path[i]);
      save();
      if(i%10===0)console.log('switched',i);
    }
    assert.equal(new Set(results.switches).size,90);
    for(const id of ['ieee','apa','ieee','apa']){
      await change(id);
      results.repeat.push(id);
      save();
    }
    console.log('PASS',ids.length,results.switches.length,results.repeat.length);
  } finally { server.stdin.end(); await browser?.close(); }
})().catch(error=>{console.error(error.stack.slice(0,1200));process.exitCode=1;});
