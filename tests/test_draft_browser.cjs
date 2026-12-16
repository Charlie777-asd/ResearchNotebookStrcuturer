// Requires local Flask. Chromium contexts are independent of the user's browser profile.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:' + Number(process.env.QA_PORT || 5050) + '/';
const output = process.env.QA_OUTPUT || 'release-verification/structura';
fs.mkdirSync(output, {recursive:true});
const report = {origin,errors:[],checks:[]};
const pass = text => { report.checks.push(text); console.log('PASS', text); };

async function newPage(browser) {
  const page = await browser.newPage({viewport:{width:1440,height:900},acceptDownloads:true});
  await page.route('**/*',route=>route.request().url().startsWith(origin) ? route.continue() : route.abort());
  page.on('pageerror', error => {report.errors.push(error.message);console.error(error);});
  page.setDefaultTimeout(30000);
  await page.goto(origin+'?view=dashboard');
  await page.waitForFunction(()=>document.querySelector('#projectCount').textContent==='0 / 5');
  return page;
}

async function migration(browser) {
  const page = await newPage(browser);
  await page.evaluate(async () => {
    const projects = [2,4,3,1,7,5,6].map(id=>({id:'d'+id,title:'Draft '+id,timestamp:id,content:'<p>'+id+'</p>'}));
    localStorage.setItem('researchai_projects',JSON.stringify([...projects,{...projects[4],timestamp:8}]));
    localStorage.setItem('researchai_versions',JSON.stringify([{id:'v',projectId:'d1',content:'old'}]));
    await RESEARCH_WORKFLOW.addOriginals('d1',[{file:new File(['abc'],'test.txt'),name:'test'}]);
  });
  await page.reload();
  await page.waitForSelector('#legacyBackup');
  assert.deepEqual(await page.evaluate(()=>JSON.parse(localStorage.researchai_projects).map(row=>row.id)),['d7','d6','d5','d4','d3']);
  await page.click('#legacyBackup summary');
  await page.getByText('Recover Draft 1',{exact:true}).click();
  await page.getByRole('button',{name:'Recover',exact:true}).click();
  await page.waitForFunction(()=>JSON.parse(localStorage.researchai_projects)[0].id==='d1');
  assert.deepEqual(await page.evaluate(async()=>[(await DraftStore.run()).versions[0].content,
    (await RESEARCH_WORKFLOW.readOriginals('d1'))[0].file.size]),['old',3]);
  await page.context().close();
  pass('Legacy backup, deduplication, recovery of evicted draft, snapshot and source');
}

async function retention(browser) {
  const page = await newPage(browser);
  await page.click('.desk-action:has-text("New document")');
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive());
  const state = await page.evaluate(async () => {
    const save = async id => {
      VERSIONS.setActiveProjectId(id);
      document.getElementById('docName').textContent = 'Paper '+id;
      CASUAL_DOCS.insert('Text for paper '+id+'. ');
      if (!await VERSIONS.autosave({force:true})) throw new Error('save failed '+id);
    };
    const native = CASUAL_DOCS;
    const mirror = () => JSON.parse(localStorage.researchai_projects).map(row=>row.id);
    localStorage.setItem('unrelated', 'preserve');
    await RESEARCH_WORKFLOW.access('review',{paste:'unsaved'});
    await save('one');
    await save('two');
    const oldest = (await native.getAllProjects()).find(row=>row.id==='two');
    await VERSIONS.save('Old snapshot');
    await RESEARCH_WORKFLOW.addOriginals('two',[{file:new File(['a'],'test.txt'), name:'a'}]);
    await save('three');
    const shared = (await native.getAllProjects()).find(row=>row.id==='three');
    await DraftStore.run({version:{id:'shared',projectId:'two',nativeKey:shared.nativeKey}});
    await save('four');
    await save('five');
    await save('one');
    const before = mirror();
    const set = Storage.prototype.setItem;
    let rejected = false;
    try {
      Storage.prototype.setItem = function(key,value) {
        if (key==='researchai_projects') throw new DOMException('Full','QuotaExceededError');
        return set.call(this,key,value);
      };
      await DraftStore.run({item:{id:'failed',timestamp:Date.now()}});
    } catch { rejected = true; } finally { Storage.prototype.setItem=set; }
    const rollback = [rejected,mirror(),(await native.getAllProjects()).map(row=>row.id).sort()];
    await save('six');
    const keys = await new Promise((resolve,reject)=>{
      const request=indexedDB.open('researchai_native_documents',2);
      request.onsuccess=()=>{
        const all=request.result.transaction('docx').objectStore('docx').getAllKeys();
        all.onsuccess=()=>resolve(all.result);
        all.onerror=()=>reject(all.error);
      };
    });
    return {before,rollback,after:mirror(),native:(await native.getAllProjects()).map(row=>row.id).sort(),
      snapshots:(await native.getAllVersions()).filter(row=>row.projectId==='two').length,
      sources:!!await RESEARCH_WORKFLOW.readOriginals('two'),old:keys.includes(oldest.nativeKey),
      shared:keys.includes(shared.nativeKey),unrelated:localStorage.unrelated,review:(await RESEARCH_WORKFLOW.access('review')).paste};
  });
  report.storage = state;
  const initial = ['one','five','four','three','two'];
  const final = ['six',...initial.slice(0,4)];
  assert.deepEqual(state,{before:initial,rollback:[true,initial,[...initial].sort()],after:final,native:[...final].sort(),
    snapshots:0,sources:false,old:false,shared:true,unrelated:'preserve',review:'unsaved'});
  await page.goto(origin+'?view=dashboard');
  await page.reload();
  await page.getByText('5 / 5',{exact:true}).waitFor();
  assert.deepEqual(await page.locator('.project-details strong').allTextContents(),final.map(id=>'Paper '+id));
  await page.screenshot({path:output+'/recent.png'});
  await page.locator('.project-card-main').first().click();
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('Text for paper six.'));
  await page.context().close();
  pass('Six real editor saves, update ordering, failed save rollback, exclusive cleanup, shared package, unsaved review and reload');
}

async function smoke(browser) {
  const page = await newPage(browser);
  await page.click('#openWorkspaceBtn');
  const sample = 'samples/water_quality/water_quality.docx';
  await page.locator('#gwInitialFileInput').setInputFiles(sample);
  await page.waitForSelector('#gwStep1QueuedChips .queued-chip',{timeout:90000});
  await page.click('#gwNextBtn');
  await page.waitForFunction(()=>Number(document.getElementById('gwBlockCount').textContent)>0);
  await page.click('#gwNextBtn');
  await page.evaluate(()=>selectStep3Template('general'));
  await page.click('#gwNextBtn');
  await page.waitForSelector('#guidedWorkflowModal .write-ready',{timeout:120000});
  console.log('Preparation', await page.locator('#gwActiveEngineBadge').textContent());
  await page.click('#gwNextBtn');
  await page.getByRole('button',{name:'Continue to Editor'}).click();
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive(),null,{timeout:90000});
  assert.equal(await page.locator('#feedbackFloat, #hero, #dashboard').count(),0);
  await page.waitForFunction(()=>document.querySelector('#autosaveStatus')?.dataset.state!=='saving');
  await page.screenshot({path:output+'/editor.png'});
  async function download(format) {
    await page.click('#headerExportBtn');
    await page.click('[data-export='+format+']');
    if (format === 'pdf') await page.check('#exportCustomizeLayout');
    const event = page.waitForEvent('download');
    await page.click('#exportSubmit');
    const file = await event;
    const bytes = fs.readFileSync(await file.path());
    await page.evaluate(()=>APP.closeModal('exportModal'));
    return bytes;
  }
  const original = await download('docx');
  assert.equal(original.subarray(0,2).toString(),'PK');
  assert.ok(original.length>1000);
  console.log('Initial Word export', original.length);
  fs.writeFileSync(output+'/prepared.docx',original);
  await page.evaluate(async()=>{
    CASUAL_DOCS.insert('Verified saved revision.');
    await VERSIONS.autosave({force:true});
  });
  await page.reload();
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('Verified saved revision.'));
  const edited = await download('docx');
  console.log('Edited reload and Word export',edited.length);
  const pdf = await download('pdf');
  fs.writeFileSync(output+'/edited.docx',edited);
  fs.writeFileSync(output+'/edited.pdf',pdf);
  assert.equal(edited.subarray(0,2).toString(),'PK');
  assert.equal(pdf.subarray(0,4).toString(),'%PDF');
  report.exports={original:original.length,edited:edited.length,pdf:pdf.length};
  await page.click('.ws-logo');
  await page.waitForSelector('#hero');
  assert.equal(await page.locator('#asciiOpeningLoader').isVisible(),false);
  await page.goBack();
  await page.waitForSelector('.ws-logo');
  await page.goForward();
  await page.waitForSelector('#hero');
  assert.equal(await page.locator('#asciiOpeningLoader').isVisible(),false);
  await page.context().close();
  pass('DOCX upload, extraction, preparation, editor, structured Word, edited reload, Word and PDF export, logo and history');
}

(async()=>{
  const browser = await chromium.launch({executablePath:process.env.QA_CHROME});
  try {
    for (const test of [migration,retention,smoke]) {
      try { await test(browser); }
      catch (error) {
        console.error(test.name,error.message.slice(0,600));
        report.errors.push(test.name+': '+error.message.slice(0,600));
      }
    }
    assert.equal(report.errors.length,0);
  } finally {
    fs.writeFileSync(output+'/draft-results.json',JSON.stringify(report,null,2));
    await browser.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
