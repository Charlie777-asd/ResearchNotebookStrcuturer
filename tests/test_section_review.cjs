// No remote pages or third-party assets. Exercise the real dialog in isolation.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');

test('section coverage, Back, Escape, all, none, default and subset on narrow screens',async()=>{
  const browser=await chromium.launch({executablePath:process.env.QA_CHROME,headless:true});
  try{
    const page=await browser.newPage({viewport:{width:320,height:568}});
    await page.route('**/*',r=>r.abort());
    await page.setContent('<!doctype html><button id="trigger">Review</button>');
    await page.addStyleTag({path:'static/css/styles.css'});
    await page.addScriptTag({path:'static/js/workflow.js'});
    await page.evaluate(()=>{
      window.sample={
        template:{name:'Controlled research',sections:['first','second','third','fourth','fifth','sixth'].map((id,i)=>({id,label:id,required:i<3}))},
        blocks:[{id:'a',text:'First',is_heading_only:true},{id:'b',text:'Actual observation'},
          {id:'c',text:'third'},{id:'d',image_data:'data:image/png;base64,abc'},{id:'e',table_cells:[['3']]}],
        assignments:{first:['a'],second:['b'],third:['c'],fourth:['d'],fifth:['e'],sixth:['missing']},
        assembled_html:'<h2 data-section-id="first">first</h2><p data-missing-section="first">[MISSING: first]</p>'+
          '<h2 data-section-id="second">second</h2><p data-block-id="b">Actual observation</p>'+
          '<h2 data-section-id="fourth">fourth</h2><h2 data-section-id="fifth">fifth</h2><h2 data-unassigned-section="true">Other</h2>'
      };
      window.start=()=>{window.choices=RESEARCH_WORKFLOW.reviewSections(sample);};
    });
    const click=name=>page.getByRole('button',{name,exact:true}).click();
    for(const [mode,expected] of [['back',null],['escape',null],['default',['first','third']],['none',[]],['all',['first','third','sixth']],['subset',['sixth']],['deselect',[]]]){
      await page.evaluate(()=>start());
      const dialog=page.getByRole('dialog',{name:'Template Section Review'});
      assert.match(await dialog.innerText(),/50% section coverage · 6 total · 3 detected · 3 missing · 3 optional/);
      assert.equal(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth && d.offsetWidth<=innerWidth && d.offsetHeight<=innerHeight),true);
      if(mode==='back')await click('Back');
      else if(mode==='escape')await page.keyboard.press('Escape');
      else if(mode==='none')await click('Continue without missing headings');
      else{
        if(mode==='all')await click('Select all missing');
        if(['subset','deselect'].includes(mode))await click('Deselect all missing');
        if(mode==='subset')await dialog.getByRole('checkbox').last().check();
        await click('Continue to Editor');
      }
      assert.deepEqual(await page.evaluate(()=>choices),expected);
      if(!expected)continue;
      const applied=await page.evaluate(async()=>{
        const result=RESEARCH_WORKFLOW.applySectionChoices(sample,await choices);
        const doc=new DOMParser().parseFromString(result.assembled_html,'text/html');
        return {order:[...doc.querySelectorAll('h2')].map(el=>el.textContent),
          empty:[...doc.querySelectorAll('h2')].filter(h=>h.nextElementSibling?.matches('p:has(br:only-child)')).map(el=>el.textContent),
          source:doc.querySelector('[data-block-id="b"]').textContent,placeholder:doc.querySelector('[data-missing-section]')!==null};
      });
      assert.deepEqual(applied.order,['first','second','third','fourth','fifth','sixth','Other'].filter(id=>expected.includes(id)||['second','fourth','fifth','Other'].includes(id)));
      assert.deepEqual(applied.empty,expected);
      assert.equal(applied.placeholder,false);
      assert.equal(applied.source,'Actual observation');
    }
  }finally{await browser.close();}
});
