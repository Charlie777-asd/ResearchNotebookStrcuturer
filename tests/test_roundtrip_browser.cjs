const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { execFile, spawn } = require('node:child_process');
const { promisify } = require('node:util');

const root = path.resolve(__dirname,'..');
const output = path.resolve(process.env.QA_OUTPUT || path.join(root,'output','stabilization'));
const { chromium } = require(process.env.QA_PLAYWRIGHT_MODULE || 'playwright');
const port = Number(process.env.QA_PORT || 5076);
const origin = `http://127.0.0.1:${port}`;
const delay = ms => new Promise(resolve => setTimeout(resolve,ms));
const server = spawn(process.env.QA_PYTHON || 'python',['tests/loopback_server.py',String(port)],
  { cwd:root, windowsHide:true, stdio:['pipe','ignore','pipe'], env:{...process.env,CORS_ORIGINS:origin,RESEARCH_REQUIRE_JOBS:'1'} });
if (process.env.QA_VERBOSE) server.stderr.pipe(process.stderr);
else server.stderr.resume();

async function printPdf(page, filename) {
  const opening = page.waitForEvent('popup');
  await page.evaluate(()=>{
    const open = window.open;
    window.open = (...args)=>{
      const popup=open(...args);
      popup.print=()=>{popup.document.documentElement.dataset.printReady='true';};
      popup.close=()=>{};
      return popup;
    };
    APP.printDocument();
  });
  const popup = await opening;
  await popup.waitForFunction(()=>document.documentElement.dataset.printReady==='true');
  const sheets = await popup.locator('.layout-page').evaluateAll(pages=>pages.map(page=>[page.style.width,page.style.height]));
  await popup.pdf({ path:filename,preferCSSPageSize:true,printBackground:true });
  await popup.close();
  return sheets;
}

async function guided(page,file) {
  await page.goto(origin+'/?view=dashboard',{waitUntil:'domcontentloaded',timeout:90000});
  await page.evaluate(()=>openGuidedWorkflow());
  const waitForResult = async locator => {
    const toast = page.locator('#toast.toast-error:visible');
    await locator.or(toast).first().waitFor({timeout:360000});
    if (await toast.isVisible()) throw new Error(await toast.textContent());
  };
  await page.locator('#gwInitialFileInput').setInputFiles(file);
  await waitForResult(page.locator('#gwStep1QueuedChips .queued-chip').first());
  await page.getByRole('button',{name:'Review sources',exact:true}).click();
  await page.waitForFunction(()=>Number(document.getElementById('gwBlockCount').textContent)>0);
  await page.getByRole('button',{name:'Choose format',exact:true}).click();
  await page.evaluate(()=>selectStep3Template('general'));
  await page.getByRole('button',{name:'Prepare draft',exact:true}).click();
  await waitForResult(page.getByText('Your draft is ready.',{exact:true}));
  await page.getByRole('button',{name:'Open editor',exact:true}).click();
  await page.getByRole('button',{name:'Continue without missing headings',exact:true}).or(page.getByRole('button',{name:'Continue to Editor',exact:true})).first().click();
  await page.waitForURL('**/workspace?mode=structured');
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive(),{},{timeout:100000});
}

async function exportFromMenu(page, format, filename) {
  await page.getByRole('button',{name:'Export document',exact:true}).click();
  await page.locator(`[data-export="${format}"]`).click();
  if (format === 'pdf') await page.locator('#exportCustomizeLayout').check();
  const download = page.waitForEvent('download');
  await page.locator('#exportSubmit').click();
  await (await download).saveAs(filename);
  if (format === 'pdf') await page.locator('#exportCustomizeLayout').uncheck();
  await page.evaluate(()=>APP.closeModal('exportModal'));
}

async function nativeWord(browser, file, results) {
  const context = await browser.newContext({acceptDownloads:true,viewport:{width:1350,height:960}});
  await context.route('**/*',route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  page.on('dialog',dialog=>dialog.accept());
  if (process.env.QA_VERBOSE) page.on('pageerror',error=>console.error(error.message));
  await guided(page,file);
  assert.match(await page.locator('body').textContent(),/Preserve & Format/);
  const roundtrip = path.join(output,'word-roundtrip.docx');
  await exportFromMenu(page,'docx',roundtrip);
  assert.deepEqual(await fs.readFile(roundtrip),await fs.readFile(file),'Unedited native upload must preserve the package byte-for-byte');
  await printPdf(page,path.join(output,'word-roundtrip.pdf'));
  if (process.env.QA_CMDS_DOCX) {
    const paper = await page.evaluate(()=>({text:CASUAL_DOCS.text(),html:CASUAL_DOCS.html()}));
    assert.equal((paper.html.match(/<table\b/g)||[]).length,8);
    assert.equal((paper.html.match(/<img\b/g)||[]).length,4);
    assert.match(paper.text,/Exact CMDS Computation[\s\S]+Greedy CMDS Heuristic[\s\S]+References/);
    await page.screenshot({path:path.join(output,'native-word-editor.png')});
  }
  await page.evaluate(async()=>{
    CASUAL_DOCS.insert('Verified saved revision.');
    await VERSIONS.autosave();
  });
  await page.reload({waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('Verified saved revision.'),{},{timeout:65000});
  await exportFromMenu(page,'docx',path.join(output,'word-edited.docx'));
  await context.close();
  results.push({workflow:'Guided DOCX to the Document Editor, PDF and DOCX',status:'PASS',notes:'Byte identity before edits, autosave and native reopening verified.'});
}

async function templateRecovery(browser,results) {
  const context=await browser.newContext({viewport:{width:390,height:844}});
  await context.route('**/*',route=>route.request().url().startsWith(origin+'/') ? route.continue() : route.abort());
  const page=await context.newPage();
  page.on('dialog',d=>d.accept());
  await guided(page,{name:'trial.txt',mimeType:'text/plain',buffer:Buffer.from(
    'Introduction\n\nThe study tested a calibrated instrument in three independent laboratories.\n\nResults\n\nThe measurements showed 28.65 units for the control group.')});
  const source=await page.evaluate(()=>APP.getWorkspaceState().canonicalBlocks);
  assert.ok(source.length);
  await page.evaluate(async()=>{
    CASUAL_DOCS.insert('Private editor revision 753.');
    if(!await VERSIONS.autosave({force:true}))throw Error('edit was not saved');
  });
  await page.reload();
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('revision 753'),null,{timeout:60000});
  const openReview=async()=>{
    await page.evaluate(()=>{
      const select=document.getElementById('templateSelect');
      select.value='apa';
      select.dispatchEvent(new Event('change'));
      window.switched=APP.applySelectedTemplateLayout();
    });
    const dialog=page.getByRole('dialog',{name:'Template Section Review'});
    await dialog.waitFor({timeout:90000});
    assert.match(await dialog.innerText(),/APA/);
    assert.equal(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1),true);
    return dialog;
  };
  let dialog=await openReview();
  await dialog.getByRole('button',{name:'Back'}).click();
  await page.evaluate(()=>window.switched);
  assert.equal(await page.evaluate(()=>APP.getActiveTemplateId()),'general');
  assert.match(await page.evaluate(()=>CASUAL_DOCS.text()),/revision 753/);
  await page.setViewportSize({width:844,height:390});
  dialog=await openReview();
  await dialog.getByRole('button',{name:'Select all missing',exact:true}).click();
  const added=await dialog.getByRole('checkbox').evaluateAll(inputs=>inputs.map(el=>el.nextElementSibling.textContent));
  assert.ok(added.length);
  await dialog.getByRole('button',{name:'Continue to Editor'}).click();
  await page.evaluate(()=>window.switched);
  const after=await page.evaluate(()=>({id:APP.getActiveTemplateId(),canonical:APP.getWorkspaceState().canonicalBlocks,
    text:CASUAL_DOCS.text(),version:VERSIONS.getVersions().find(v=>v.name==='Before template change')?.id,
    overflow:document.documentElement.scrollWidth>innerWidth+1}));
  assert.equal(after.id,'apa');
  assert.ok(after.version);
  assert.equal(after.overflow,false);
  assert.deepEqual(after.canonical, source);
  assert.match(after.text,/28\.65/);
  assert.doesNotMatch(after.text,/revision 753|\[MISSING:/);
  for(const label of added) assert.ok(after.text.includes(label),label);
  await page.evaluate(id=>VERSIONS.restore(id),after.version);
  await page.waitForFunction(()=>CASUAL_DOCS.isActive() && CASUAL_DOCS.text().includes('revision 753'),null,{timeout:60000});
  assert.equal(await page.evaluate(()=>APP.getActiveTemplateId()),'general');
  assert.deepEqual(await page.evaluate(()=>APP.getWorkspaceState().canonicalBlocks),source);
  await context.close();
  results.push({workflow:'Mobile review, Back, source-only APA rebuild with inserted headings and edited version recovery',status:'PASS'});
}

async function functionalWorkspace(browser, results) {
  const context = await browser.newContext({ acceptDownloads:true, viewport:{width:1440,height:960} });
  await context.route('**/*', route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('dialog', dialog => dialog.accept());
  await page.goto(origin + '/workspace?mode=blank');
  await page.waitForFunction(() => window.CASUAL_DOCS?.isActive(), {}, {timeout:35000});
  assert.equal(await page.locator('#editorContent').count(), 0);
  const marker = 'The experimental procedure used a calibrated spectrometer. Samples were collected every 30 minutes and incubated at 25 degrees.';
  const article = 'The results showed an increase of 12.375 percent across the three independent replicates. The observed mean was higher than the control.';
  await page.locator('#docName').fill('Spectrometer Field Study');
  await page.locator('#docName').press('Enter');
  const editor = page.locator('#casualDocsHost .layout-page').first();
  await editor.click();
  await page.keyboard.insertText(marker);
  await page.keyboard.press('Enter');
  await page.keyboard.insertText(article);
  await page.locator('#autosaveStatus[data-state="saved"]').waitFor({ timeout:30000 });
  const before = await page.evaluate(() => CASUAL_DOCS.text());
  await page.getByRole('menuitem',{name:'Research',exact:true}).click();
  await page.getByRole('menuitem',{name:/Structure manuscript/}).click();
  await page.getByRole('button',{name:'Engine Structuring',exact:true}).click();
  const preview = page.locator('#organizeDialog');
  await preview.waitFor({timeout:360000});
  assert.match(await preview.textContent(), /Results|Method/);
  assert.equal(await page.evaluate(() => CASUAL_DOCS.text()), before);
  await page.screenshot({ path:path.join(output,'engine-structure-preview.png') });
  await preview.getByRole('button',{name:'Apply selected moves'}).click();
  await preview.waitFor({state:'hidden'});
  const engine = await page.evaluate(() => CASUAL_DOCS.text());
  assert.notEqual(engine, before);
  assert.ok(engine.includes(marker) && engine.includes(article));
  await page.getByRole('button',{ name:'Manual Structuring',exact:true }).click();
  const paragraphs = preview.getByRole('listbox',{name:'Manuscript paragraphs'});
  const options = await paragraphs.locator('option').evaluateAll(nodes => nodes.map(option => ({text:option.textContent,value:option.value})));
  const first = options.find(item => item.text.includes('calibrated spectrometer'));
  const second = options.find(item => item.text.includes('observed mean'));
  await paragraphs.selectOption(second.value);
  const destination = preview.getByLabel('Move paragraphs to');
  const position = engine.indexOf(article) > engine.indexOf(marker) ? 'before' : 'after';
  await destination.selectOption(position);
  await preview.getByLabel('Neighbor paragraph').selectOption(first.value);
  await preview.getByRole('button',{name:'Apply selected moves'}).click();
  await preview.waitFor({state:'hidden'});
  const manual = await page.evaluate(() => CASUAL_DOCS.text());
  assert.notEqual(manual, engine);
  assert.equal(manual.indexOf(article) < manual.indexOf(marker), position === 'before');
  await fs.writeFile(path.join(output,'structuring-before-after.json'), JSON.stringify({before,engine,manual},null,2));
  await page.locator('#autosaveStatus[data-state="saved"]').waitFor({timeout:30000});
  await page.reload();
  await page.waitForFunction(text => window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text() === text,manual);
  await page.locator('#toggleLeftSidebarBtn').click();
  await page.getByRole('tab',{name:'Versions',exact:true}).click();
  const checkpoints = page.locator('#versionsList').getByRole('button',{name:'Before structuring',exact:true});
  assert.equal(await checkpoints.count(),2);
  await checkpoints.first().click();
  await page.waitForFunction(text => window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text() === text,engine);
  await page.locator('#autosaveStatus[data-state="saved"]').waitFor();
  await page.evaluate(() => {
    const set = Storage.prototype.setItem;
    window.structuraUndoStorageFault = () => { Storage.prototype.setItem = set; };
    Storage.prototype.setItem = function(key, value) {
      if (key === 'researchai_projects') throw new DOMException('Test quota exhaustion','QuotaExceededError');
      return set.call(this,key,value);
    };
  });
  await editor.click();
  await page.keyboard.press('End');
  await page.keyboard.insertText(' Quota recovery marker.');
  await page.locator('#autosaveStatus[data-state="failed"]').waitFor();
  assert.match(await page.evaluate(() => CASUAL_DOCS.text()), /Quota recovery marker/);
  await page.evaluate(() => window.structuraUndoStorageFault());
  await page.getByRole('menuitem',{name:'File',exact:true}).click();
  await page.getByRole('menuitem',{name:/Save to My Documents/}).click();
  await page.locator('#autosaveStatus[data-state="saved"]').waitFor();
  await page.getByRole('menuitem',{name:'Research',exact:true}).click();
  await page.getByRole('menuitem',{name:'Citation manager',exact:true}).click();
  const citations = page.locator('#citationManager');
  await citations.waitFor();
  await page.locator('#citationFile').setInputFiles({name:'sources.bib',mimeType:'text/plain',buffer:Buffer.from('@article{lab, title={Spectrometer Calibration}, author={Kim, Avery}, year={2021}, journal={Measurement}}')});
  await citations.getByText('1 imported reference',{exact:true}).waitFor();
  await citations.getByRole('button',{name:'Insert citation',exact:true}).click();
  await citations.getByRole('button',{name:'Append bibliography',exact:true}).click();
  await page.waitForFunction(() => CASUAL_DOCS.text().includes('Spectrometer Calibration'));
  await citations.getByRole('button',{name:/Close/}).click();
  await page.locator('#toggleAiDockBtn').click();
  await page.locator('#aiDockPromptInput').fill('What was the observed mean or percentage increase?');
  await page.locator('#aiDockSendBtn').click();
  await page.locator('.ai-dock-msg-assistant').filter({hasText:/12\.375/}).first().waitFor();
  await page.locator('#dockModePlanBtn').click();
  await page.locator('#aiPlanGenerateBtn').click();
  await page.getByRole('button',{name:'Regenerate Plan',exact:true}).waitFor();
  await page.getByRole('menuitem',{name:'Research',exact:true}).click();
  await page.getByRole('menuitem',{name:'Research DNA',exact:true}).click();
  await page.locator('#dnaCount').getByText('No sources attached to this manuscript.').waitFor();
  await page.locator('#researchDNA').getByRole('button',{name:/Close/}).click();
  await page.getByRole('menuitem',{name:'Research',exact:true}).click();
  await page.getByRole('menuitem',{name:/Research Templates/}).click();
  await page.locator('#wordTemplateInput').setInputFiles(path.join(root,'samples','water_quality','water_quality.docx'));
  await page.locator('#wordTemplateDialog').waitFor({timeout:60000});
  await page.locator('#wordTemplateName').fill('Field Layout');
  await page.getByRole('button',{name:'Save template',exact:true}).click();
  await page.getByRole('button',{name:'Apply template',exact:true}).click();
  await page.getByText('Applied Field Layout',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'custom-template-applied.png')});
  await page.getByRole('button',{name:'Remove custom template',exact:true}).click();
  await page.getByText('Template removed. Saved manuscripts retain their page settings.',{exact:true}).waitFor();
  assert.match(await page.evaluate(() => CASUAL_DOCS.text()), /calibrated spectrometer/);
  const recent = JSON.parse(await page.evaluate(() => localStorage.getItem('researchai_projects')));
  assert.equal(recent[0].title,'Spectrometer Field Study');
  assert.deepEqual(errors,[]);
  const unavailable = await page.request.get(origin + '/missing-functional-route');
  assert.equal(unavailable.status(),404);
  assert.match(await unavailable.text(), /Page unavailable[\s\S]*STRUCTURA/);
  await context.close();
  results.push({workflow:'Blank native editing, engine preview and apply, manual reorder, autosave/reload, citations, Research DNA, Ask, Plan and custom templates',status:'PASS'});
}

async function nativeCompanion(_browser, results) {
  const context = await chromium.launchPersistentContext('', { executablePath:process.env.QA_CHROME, headless:true,
    args:['--enable-unsafe-extension-debugging'], ignoreDefaultArgs:['--disable-extensions'] });
  try {
    const cdp = await context.browser().newBrowserCDPSession();
    const chrome = (await cdp.send('Browser.getVersion')).product;
    const { id } = await cdp.send('Extensions.loadUnpacked', { path:path.join(root,'browser-extension') });
    await context.route('https://chatgpt.com/**', route => route.fulfill({body:'Provider navigation isolated for acceptance tests.',contentType:'text/plain'}));
    const page = context.pages()[0];
    await page.goto(origin + '/workspace?mode=blank');
    await page.getByRole('button',{name:'AI Companion',exact:true}).click();
    const worker = context.serviceWorkers().find(w => w.url().includes(id)) ||
      await context.waitForEvent('serviceworker',{predicate:worker => worker.url().includes(id)});
    await page.getByRole('link',{name:'Split View with ChatGPT',exact:true}).click();
    const status = page.locator('#companionSplitStatus');
    await status.getByText('Native Split View active with ChatGPT.',{exact:true}).waitFor();
    const tabs = () => worker.evaluate(() => globalThis.chrome.tabs.query({}).then(items => items.map(({url,splitViewId}) => ({url,splitViewId}))));
    const paired = await tabs();
    const left = paired.find(tab => tab.url?.includes('/workspace?'));
    const right = paired.find(tab => tab.url === 'https://chatgpt.com/');
    assert.ok(left?.splitViewId >= 0 && left.splitViewId === right?.splitViewId);
    await page.screenshot({path:path.join(output,'ai-companion.png')});
    let separate;
    if (await page.locator('#exitCompanionSplit').isVisible()) {
      await page.locator('#exitCompanionSplit').click();
      await page.locator('#exitCompanionSplit').waitFor({state:'hidden'});
      separate = await tabs();
      assert.ok(separate.every(tab => tab.splitViewId === -1));
    }
    await fs.writeFile(path.join(output,'companion-evidence.json'), JSON.stringify({chrome,platform:process.platform,paired,separate},null,2));
    results.push({workflow:'Unpacked companion on Chrome with matching native Split View tab IDs',status:'PASS'});
  } finally { await context.close(); }
}

async function restartWorkspace(_browser, results) {
  const parent = await fs.realpath(os.tmpdir());
  const profile = await fs.mkdtemp(path.join(parent,'structura-restart-'));
  const launch = () => chromium.launchPersistentContext(profile,{executablePath:process.env.QA_CHROME,headless:true});
  const marker = 'Migrated field notes use a verified reading of 18.25.';
  let context;
  try {
    context = await launch();
    const page = context.pages()[0];
    await page.goto(origin + '/workspace?mode=blank');
    await page.waitForFunction(() => window.CASUAL_DOCS?.isActive());
    await page.evaluate(text => localStorage.setItem('researchai_projects',JSON.stringify([{
      id:'legacy-html-fixture',title:'Legacy field notes',content:`<h1>Field notes</h1><p>${text}</p>`,templateId:'general',timestamp:Date.now(),
    }])),marker);
    await page.getByRole('menuitem',{name:'File',exact:true}).click();
    await page.getByRole('menuitem',{name:'Open Saved or Example…'}).click();
    await page.locator('#savedDocsModalList').getByRole('button',{name:'Open',exact:true}).click();
    await page.waitForFunction(text => window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes(text),marker);
    await page.locator('#autosaveStatus[data-state="saved"]').waitFor();
    assert.ok(await page.evaluate(() => JSON.parse(localStorage.getItem('researchai_projects')).find(project => project.id === 'legacy-html-fixture').nativeKey));
    await context.close();
    context = await launch();
    const reopened = context.pages()[0];
    const start = performance.now();
    await reopened.goto(origin + '/workspace?start=project-legacy-html-fixture');
    await reopened.waitForFunction(text => window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes(text),marker);
    const reopenMs = Math.round(performance.now() - start);
    const cdp = await context.newCDPSession(reopened);
    await cdp.send('Performance.enable');
    const { metrics } = await cdp.send('Performance.getMetrics');
    await fs.writeFile(path.join(output,'restart-recovery.json'), JSON.stringify({reopenMs,marker,
      pageMetrics:Object.fromEntries(metrics.filter(metric => ['JSHeapUsedSize','JSHeapTotalSize','Nodes'].includes(metric.name))
        .map(metric => [metric.name,metric.value])),
    },null,2));
    results.push({workflow:'Legacy HTML migrated to native Word and reopened after Chrome restart',status:'PASS'});
  } finally {
    await context?.close();
    const resolved = await fs.realpath(profile);
    assert.equal(path.dirname(resolved),parent);
    await fs.rm(resolved,{recursive:true,force:true,maxRetries:5});
  }
}

async function mixedWorkspace(browser, results) {
  const context = await browser.newContext({acceptDownloads:true,viewport:{width:1440,height:960}});
  await context.route('**/*', route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  page.on('dialog', dialog => dialog.accept());
  await page.goto(origin + '/workspace?mode=blank');
  await page.waitForFunction(() => window.CASUAL_DOCS?.isActive());
  const workspace = page.locator('#casualDocsHost .layout-page').first();
  await workspace.click();
  await page.keyboard.insertText('Existing greenhouse manuscript retains this edited sentence.');
  const fixture = path.join(output, 'unseen-inputs');
  await fs.mkdir(fixture, {recursive:true});
  const make = `
from pathlib import Path
import fitz, sys
folder = Path(sys.argv[1])
for name, text in {
    'winter.pdf':'The greenhouse leaf area was 19.75 cm2. The seedlings were grown for 14 days.',
    'summer.pdf':'The greenhouse leaf area was 21.50 cm2. The seedlings were grown for 14 days.\\nWeak coastal light was recorded in a fourth trial.'
}.items():
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((72,90),text)
        doc.save(folder / name)
with fitz.open(folder / 'summer.pdf') as src, fitz.open() as scan:
    page = scan.new_page()
    page.insert_image(page.rect, stream=src[0].get_pixmap().tobytes('png'))
    scan.save(folder / 'scan.pdf')
`;
  await promisify(execFile)(process.env.QA_PYTHON || 'python',['-c',make,fixture],{cwd:root});
  await page.locator('#toggleLeftSidebarBtn').click();
  await page.getByRole('tab',{name:'Sources',exact:true}).click();
  await page.locator('#sidebarFileInput').setInputFiles([
    {name:'winter.pdf',mimeType:'application/pdf',buffer:await fs.readFile(path.join(fixture,'winter.pdf'))},
    {name:'summer.pdf',mimeType:'application/pdf',buffer:await fs.readFile(path.join(fixture,'summer.pdf'))},
    {name:'field.csv',mimeType:'text/csv',buffer:Buffer.from('Station,Leaf area\n007,21.50\n008,19.75')},
    {name:'broken.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-1.5 broken')},
  ]);
  await page.getByRole('button',{name:'Add uploaded research',exact:true}).waitFor({timeout:150000});
  assert.match(await page.locator('#uploadedFiles').textContent(), /broken\.pdf/);
  for (const title of ['winter.pdf','summer.pdf','field.csv']) assert.ok((await page.locator('#uploadedFiles').textContent()).includes(title), title);
  assert.match(await page.evaluate(() => CASUAL_DOCS.text()), /Existing greenhouse manuscript/);
  await page.getByRole('button',{name:'Add uploaded research',exact:true}).click();
  await page.waitForFunction(() => CASUAL_DOCS.isActive() && CASUAL_DOCS.text().includes('21.50'), {}, {timeout:150000});
  const text = await page.evaluate(() => CASUAL_DOCS.text());
  assert.match(text,/Existing greenhouse manuscript[\s\S]*19\.75/);
  assert.match(text,/21\.50/);
  assert.match(text,/fourth trial/);
  assert.match(await page.evaluate(() => CASUAL_DOCS.html()), /<table/);
  const inventory = await page.evaluate(() => APP.getWorkspaceState({includeHTML:false}).blocks.map(block => block.filename));
  await fs.writeFile(path.join(output,'unseen-mixed-after.json'), JSON.stringify({text, inventory},null,2));
  await page.getByRole('menuitem',{name:'Research',exact:true}).click();
  await page.getByRole('menuitem',{name:'Research DNA',exact:true}).click();
  await page.getByRole('searchbox',{name:'Find source blocks'}).fill('summer.pdf');
  await page.locator('#dnaResults').getByRole('button',{name:'Open original',exact:true}).first().click();
  await page.locator('#compareViewport canvas').waitFor({timeout:30000});
  await page.locator('#compareFocus').click();
  assert.equal(await page.locator('#compareFocus').getAttribute('aria-pressed'),'true');
  await page.locator('#compareZoom').selectOption('1.25');
  await page.screenshot({path:path.join(output,'source-compare-focused.png')});
  await page.setViewportSize({width:390,height:844});
  await page.locator('#compareMobileTabs').getByRole('button',{name:'Editor'}).click();
  await page.locator('#casualDocsHost').waitFor();
  await page.locator('#compareMobileTabs').getByRole('button',{name:'Source'}).click();
  await page.locator('#compareClose').click();
  assert.equal(await page.evaluate(() => CASUAL_DOCS.text()),text);
  await page.setViewportSize({width:1440,height:960});
  await exportFromMenu(page,'docx',path.join(output,'unseen-mixed.docx'));
  await page.getByRole('button',{name:'Source Compare',exact:true}).click();
  await page.locator('#compareAttachFiles').setInputFiles(path.join(fixture,'scan.pdf'));
  await page.waitForFunction(() => document.querySelector('#compareFile').selectedOptions[0]?.textContent === 'scan.pdf');
  await page.locator('#compareViewport canvas').waitFor();
  await context.close();
  results.push({workflow:'Two independent PDFs and CSV with a corrupt member, native append, original provenance, narrow Source Compare and scanned-source preview',status:'PASS'});
}

async function alternativeExports(browser,results) {
  const context=await browser.newContext({acceptDownloads:true});
  await context.route('**/*',route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page=await context.newPage();
  await page.goto(origin+'/workspace?mode=blank',{waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>window.CASUAL_DOCS && window.EDITOR,{},{timeout:45000});
  const files = {
    txt:'Field observation Café 12.375.', md:'## Field observations\nField observation Café 12.375.',
    html:'<h2>Field observations</h2><p>Field observation Café 12.375.</p>',
    rtf:'{\\rtf1 Field observation Caf\\u233? 12.375.}', csv:'Station,Reading\n007,12.375\n'
  };
  for (const [ext,text] of Object.entries(files)) {
    await page.locator('#importDocInput').setInputFiles({name:'field.'+ext,mimeType:'application/octet-stream',buffer:Buffer.from(text)});
    await page.waitForFunction(ext=>CASUAL_DOCS.isActive() && CASUAL_DOCS.text().includes('12.375') && document.getElementById('docName').textContent.toLowerCase().includes('field'),ext,{timeout:65000});
    const value=await page.evaluate(()=>CASUAL_DOCS.text());
    assert.match(value,ext==='csv' ? /007/ : /Café/);
    if (await page.locator('#importWarningsModal').isVisible()) await page.evaluate(()=>APP.closeModal('importWarningsModal'));
    if (ext!=='csv') {
      await page.evaluate(()=>APP.newBlankDocument());
      await page.waitForFunction(()=>CASUAL_DOCS.isActive() && !CASUAL_DOCS.text().trim());
    }
    results.push({workflow:`${ext} direct import to native editor`,status:'PASS'});
  }
  for (const [format,extension] of Object.entries({markdown:'md',latex:'tex',html:'html',txt:'txt',rtf:'rtf',docx:'docx',pdf:'pdf'})) {
    const dest=path.join(output,'csv-to-'+format+'.'+extension);
    await exportFromMenu(page,format,dest);
    const file=await fs.readFile(dest);
    assert.ok(file.length>38);
    if (!['docx','pdf'].includes(format)) assert.match(file.toString(),/12\.375/);
    results.push({workflow:`CSV to ${format} download`,status:'PASS'});
  }
  await context.close();
}

async function nativePdf(browser,file,results) {
  const context=await browser.newContext({acceptDownloads:true,viewport:{width:1350,height:960}});
  await context.route('**/*',route=>route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page=await context.newPage();
  page.on('dialog',dialog=>dialog.accept());
  await guided(page,file);
  const observed=await page.evaluate(()=>{
    const counts={};
    for(const block of APP.getWorkspaceState().blocks) counts[block.content_type]=(counts[block.content_type]||0)+1;
    return counts;
  });
  for(const [kind,count] of Object.entries({table:8,figure:4,algorithm:2,equation:2})) assert.equal(observed[kind],count,kind);
  await exportFromMenu(page,'docx',path.join(output,'pdf-roundtrip.docx'));
  await printPdf(page,path.join(output,'pdf-roundtrip.pdf'));
  if (process.env.QA_CMDS_DOCX) {
    const oracle = `
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import sys
import fitz
from PIL import Image
from scripts.inspect_roundtrip import comparable, word
reference_docx, actual_docx, source_pdf = map(Path,sys.argv[1:])
source, actual = map(word,(reference_docx,actual_docx))
normalize = lambda doc: [[[comparable(cell) for cell in row] for row in table] for table in doc["tables"]]
assert normalize(actual) == normalize(source), "CMDS source cells moved or changed"
assert sum(bool(cell.strip()) for table in actual['tables'] for row in table for cell in row) == 199
assert actual['math_nodes'] == 2 and len(actual['algorithm_titles']) == 2
assert actual['references'] == 15
with fitz.open(source_pdf) as pdf:
    expected = sorted((i['width'],i['height']) for page in pdf for i in page.get_image_info())
with ZipFile(actual_docx) as archive:
    observed = sorted(Image.open(BytesIO(archive.read(name))).size for name in archive.namelist() if name.startswith('word/media/'))
assert len(expected) == 4 and observed == expected, (observed,expected)
`;
    await promisify(execFile)(process.env.QA_PYTHON || 'python',['-c',oracle,process.env.QA_CMDS_DOCX,path.join(output,'pdf-roundtrip.docx'),file],{cwd:root});
  }
  if (process.env.QA_ALL_FORMATS) {
    for (const [format,extension] of Object.entries({markdown:'md',latex:'tex',html:'html',txt:'txt',rtf:'rtf'})) {
      const filename=path.join(output,`scientific.${extension}`);
      await exportFromMenu(page,format,filename);
      assert.match(await fs.readFile(filename,'utf8'),/0\.9744/);
    }
    const txt=await fs.readFile(path.join(output,'scientific.txt'),'utf8');
    assert.match(txt,/Validation R2\t0\.9744\t0\.5227\tCNN/);
    results.push({workflow:'Scientific document exported across all seven formats',status:'PASS'});
  }
  await page.evaluate(()=>CASUAL_DOCS.replaceTextNodes([['145','146']]));
  const cell = page.locator('#casualDocsHost').getByText('146',{exact:true}).first();
  const rows = () => page.evaluate(()=>new DOMParser().parseFromString(CASUAL_DOCS.html(),'text/html').querySelectorAll('tr').length);
  const originalRows = await rows();
  await cell.click({button:'right'});
  await page.getByText('Insert row below',{exact:true}).first().click();
  assert.equal(await rows(),originalRows+1);
  await page.keyboard.press('Control+z');
  assert.equal(await rows(),originalRows);
  await page.locator('#casualDocsHost .docx-math').first().click();
  const equation = await page.evaluate(()=>CASUAL_DOCS.equationSelection()?.latex);
  assert.ok(equation?.includes('θ'));
  await page.evaluate(expression=>CASUAL_DOCS.insertEquation(expression.replace('θ','α'),true),equation);
  const png = await page.evaluate(()=>{
    const canvas = document.createElement('canvas');
    canvas.width = 32;
    canvas.height = 24;
    canvas.getContext('2d').fillRect(4,4,24,16);
    return canvas.toDataURL('image/png').split(',')[1];
  });
  const choosing = page.waitForEvent('filechooser');
  await page.evaluate(()=>EDITOR.insertImage());
  await (await choosing).setFiles({name:'edit-control.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')});
  await page.waitForFunction(()=>(CASUAL_DOCS.html().match(/<img\b/g)||[]).length===5);
  await page.evaluate(()=>{
    document.getElementById('templateSelect').value = 'ieee';
    return APP.applySelectedTemplateLayout();
  });
  await page.evaluate(()=>VERSIONS.autosave());
  await page.waitForFunction(()=>document.querySelector('#autosaveStatus span').textContent==='Saved');
  await page.reload({waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('146'),{},{timeout:90000});
  assert.equal(await page.evaluate(()=>(CASUAL_DOCS.html().match(/<img\b/g)||[]).length),5);
  await exportFromMenu(page,'docx',path.join(output,'cmds-edited.docx'));
  await page.screenshot({path:path.join(output,'cmds-edited.png')});
  await context.close();
  results.push({workflow:'Guided CMDS PDF to the Document Editor, PDF and DOCX',status:'PASS',counts:observed});
}

async function journalRecovery(browser,file,results) {
  const context = await browser.newContext({acceptDownloads:true,viewport:{width:1350,height:960}});
  await context.route('**/*',route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror',error => errors.push(String(error)));
  page.on('response',response => {
    if (response.url().startsWith(origin+'/api/') && response.status() >= 500) errors.push(`${response.status()} ${response.url()}`);
  });
  await guided(page,file);
  const journal = await page.evaluate(()=>{
    const blocks = APP.getWorkspaceState().blocks;
    const text = CASUAL_DOCS.text();
    const reviewed = blocks.filter(block=>block.metadata?.text_repairs?.count);
    return { text, blockCount:blocks.length, reviewed:reviewed.length,
      inventory:blocks.reduce((count,block)=>count+(block.metadata?.source_fragments?.length || 1),0),
      title:document.getElementById('docName').textContent,
      tables:blocks.filter(block=>block.content_type==='table').length,
      figures:blocks.filter(block=>block.content_type==='figure' && block.caption_text).length,
      formulas:blocks.filter(block=>block.metadata?.reconstruction==='unresolved_formula' && block.review_required).length,
      pages:CASUAL_DOCS.pageCount(), htmlLength:CASUAL_DOCS.html().length };
  });
  assert.equal(journal.title.replace(/\s+/g,' '),'Smart occupancy detection for road traffic parking using deep extreme learning machine');
  assert.match(journal.text,/Shahan Yamin Siddiqui[\s\S]*Muhammad Adnan Khan[\s\S]*Sagheer Abbas[\s\S]*Farrukh Khan/);
  assert.match(journal.text,/Abstract[\s\S]*60% of training \(21431 samples\)[\s\S]*91\.25%[\s\S]*effectiveness of the proposed DELM strategy/);
  assert.equal(journal.tables,3);
  assert.equal(journal.figures,3);
  assert.ok(journal.formulas >= 2);
  assert.ok(journal.reviewed > 0 && journal.inventory > 400 && journal.pages > 1 && journal.htmlLength > 20000);
  await page.screenshot({path:path.join(output,'journal-native.png')});
  for (const [format,extension] of Object.entries({docx:'docx',markdown:'md',latex:'tex',html:'html',txt:'txt',rtf:'rtf'})) {
    const dest = path.join(output,'journal.'+extension);
    await exportFromMenu(page,format,dest);
    const bytes = await fs.readFile(dest);
    assert.ok(bytes.length > 1000,format);
    if (format !== 'docx') assert.match(bytes.toString(),/Smart occupancy detection/i);
  }
  await printPdf(page,path.join(output,'journal.pdf'));
  assert.equal(await page.evaluate(async()=>{
    CASUAL_DOCS.insert('Journal native autosave marker.');
    return VERSIONS.autosave();
  }),true);
  await page.reload({waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('Journal native autosave marker.'),{},{timeout:65000});
  const snapshot = await page.evaluate(()=>sessionStorage.getItem('researchai_autosave'));
  const fault = route=>route.fulfill({status:200,json:{docx:'AAAA',sources:{}}});
  await page.route('**/api/export/docx',fault);
  await page.evaluate(()=>EDITOR.setRawHTML(EDITOR.getContent(),{recordUndo:false}));
  await page.locator('#editorRecovery').waitFor();
  assert.equal(await page.evaluate(()=>window.CASUAL_DOCS.isActive()),false);
  assert.equal(await page.locator('#editorContent').count(),0);
  assert.equal(await page.evaluate(()=>VERSIONS.autosave()),false);
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('researchai_autosave')),snapshot);
  await page.screenshot({path:path.join(output,'journal-recovery.png')});
  await page.getByRole('button',{name:'Source Compare',exact:true}).click();
  await page.locator('#compareViewport canvas').first().waitFor({timeout:25000});
  assert.match(await page.locator('#compareFile').textContent(),/j\.jksuci/i);
  await page.locator('#compareClose').click();
  await page.unroute('**/api/export/docx',fault);
  await page.getByRole('button',{name:'Retry',exact:true}).click();
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('Journal native autosave marker.'),{},{timeout:65000});
  await page.screenshot({path:path.join(output,'journal-native-retry.png')});
  assert.deepEqual(errors,[]);
  const reopened = await context.newPage();
  await guided(reopened,path.join(output,'journal.docx'));
  assert.match(await reopened.evaluate(()=>CASUAL_DOCS.text()),/Smart occupancy detection/i);
  await reopened.screenshot({path:path.join(output,'journal-docx-reimport.png')});
  await printPdf(reopened,path.join(output,'journal-docx-reimport.pdf'));
  await context.close();
  results.push({workflow:'King Saud journal, seven exports, native autosave, corrupt bridge, source preview, retry and DOCX re-import',
    status:'PASS', blocks:journal.blockCount, reviewed:journal.reviewed, pages:journal.pages,
    figures:journal.figures,tables:journal.tables,formulasInReview:journal.formulas});
}

async function scannedPages(browser, file, results) {
  const context = await browser.newContext({acceptDownloads:true});
  await context.route('**/*',route=>route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  await guided(page,file);
  const count = () => page.evaluate(()=>new DOMParser().parseFromString(CASUAL_DOCS.html(),'text/html').images.length);
  assert.equal(await count(),7);
  await page.evaluate(()=>VERSIONS.autosave());
  await page.reload({waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive(),null,{timeout:65000});
  assert.equal(await count(),7);
  await exportFromMenu(page,'docx',path.join(output,'scan.docx'));
  results.push({workflow:'Seven image pages through review, editor, saved draft, reload and DOCX',status:'PASS'});
  await context.close();
}

async function responsiveChrome(browser, results) {
  const sizes = {desktop:[1440,980],tablet:[834,1112],mobile:[390,844]};
  for (const [name,[width,height]] of Object.entries(sizes)) {
    const context = await browser.newContext({viewport:{width,height},reducedMotion:'reduce'});
    await context.route('**/*',route=>route.request().url().startsWith(origin) ? route.continue() : route.abort());
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror',error=>errors.push(error.message));
    await page.goto(origin,{waitUntil:'domcontentloaded'});
    await page.locator('#enterStructuraBtn').click();
    await page.evaluate(()=>document.fonts.ready);
    await page.getByRole('heading',{name:/Research is complex\./}).waitFor();
    assert.match(await page.title(),/^STRUCTURA/);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.equal(await page.locator('.nav-cta .btn').evaluate(node=>getComputedStyle(node).backgroundColor),'rgb(41, 72, 62)');
    await page.screenshot({path:path.join(output,`landing-${name}.png`),fullPage:true});
    if (name === 'desktop') {
      await page.locator('.nav-links').getByRole('link',{name:'Templates',exact:true}).click();
      await page.waitForURL('**/?view=dashboard#templates');
      await page.locator('#templatesGrid').waitFor();
      await page.locator('.nav-links').getByRole('link',{name:'Examples',exact:true}).click();
      await page.waitForURL('**/?view=dashboard#examples');
      await page.locator('#samplesGrid').waitFor();
      await page.locator('footer').getByRole('link',{name:'Privacy',exact:true}).click();
      await page.waitForURL(url=>url.hash==='#source-privacy');
      assert.equal(await page.locator('#source-privacy summary').isVisible(),true);
    }
    await page.getByRole('button',{name:'Start Research',exact:true}).first().click();
    await page.locator('#guidedWorkflowModal').waitFor();
    assert.equal(await page.locator('#guidedWorkflowModal .modal').evaluate(node=>node.scrollWidth <= node.clientWidth+1),true);
    await page.screenshot({path:path.join(output,`upload-${name}.png`)});
    await page.goto(origin+'/workspace?mode=blank',{waitUntil:'domcontentloaded'});
    await page.waitForFunction(()=>window.CASUAL_DOCS?.isActive(),{},{timeout:90000});
    await page.evaluate(()=>CASUAL_DOCS.insert('Field measurements. The instrument recorded 12.375 mV.'));
    await page.locator('#casualDocsHost .layout-paragraph').filter({hasText:'Field measurements.'}).first().waitFor();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.equal(await page.locator('#casualDocsHost [data-testid="editor-toolbar"]').count(),1);
    await page.screenshot({path:path.join(output,`workspace-${name}.png`)});
    await page.locator('button[aria-label="Export document"]').click();
    assert.equal(await page.locator('#exportModal .modal').evaluate(node=>node.scrollWidth <= node.clientWidth+1),true);
    assert.deepEqual(errors,[]);
    await context.close();
  }
  results.push({workflow:'STRUCTURA responsive landing, upload, primary editor and export dialog',status:'PASS'});
}

async function leafNotes(browser, file, results) {
  const context = await browser.newContext({acceptDownloads:true,viewport:{width:1350,height:960}});
  await context.route('**/*',route=>route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  page.on('dialog',dialog=>dialog.accept());
  await guided(page,file);
  const state = await page.evaluate(()=>({mode:APP.getWorkspaceState().structuringMode,
    blocks:APP.getWorkspaceState().blocks,html:CASUAL_DOCS.html(),text:CASUAL_DOCS.text()}));
  assert.equal(state.mode,'native');
  assert.equal((state.html.match(/<t[dh]\b/g)||[]).length,12);
  assert.equal((state.html.match(/<img\b/g)||[]).length,1);
  for (const label of ['Methodology','Results','Discussion']) assert.match(state.text,new RegExp(label,'i'));
  const epochNotes = state.blocks.filter(b=>/\b(?:20|30)\s*epochs\b/i.test(b.text));
  assert.ok(epochNotes.length>=2);
  assert.ok(epochNotes.some(b=>b.metadata?.readiness_issue?.includes('20 versus 30 epochs')));
  assert.ok(state.blocks.some(b=>b.status==='duplicate' || b.metadata?.duplicate_of));
  assert.ok(state.blocks.some(b=>b.text.includes('Lunch receipt') && b.status==='unassigned'));
  assert.doesNotMatch(state.text,/Lunch receipt/);
  await page.evaluate(()=>{
    document.getElementById('templateSelect').value = 'ieee';
    return APP.applySelectedTemplateLayout();
  });
  await page.waitForFunction(()=>CASUAL_DOCS.isActive() && CASUAL_DOCS.text().includes('420'));
  await page.waitForFunction(()=>document.querySelector('#autosaveStatus span').textContent==='Saved');
  await page.screenshot({path:path.join(output,'leaf-editor.png')});
  const docx = path.join(output,'leaf.docx'), pdf = path.join(output,'leaf.pdf');
  await exportFromMenu(page,'docx',docx);
  const sheets = await printPdf(page,pdf);
  assert.ok(sheets.length && sheets.every(([width,height])=>width==='816px' && height==='1056px'),JSON.stringify(sheets));
  const audit = `
from pathlib import Path
from posixpath import normpath
from zipfile import ZipFile
import sys
import fitz
from lxml import etree
from scripts.inspect_roundtrip import NS, word
docx, pdf = map(Path,sys.argv[1:3])
native = word(docx)
assert len(native["tables"]) == 1 and sum(len(r) for r in native["tables"][0]) == 12
assert native["math_nodes"] == 2
with ZipFile(docx) as package:
    root = etree.fromstring(package.read("word/document.xml"))
    drawings = root.xpath("//w:body//w:drawing",namespaces=NS)
    assert len(drawings) == 1
    relationship = drawings[0].xpath(".//*[local-name()='blip']/@*[local-name()='embed']")[0]
    relations = etree.fromstring(package.read("word/_rels/document.xml.rels"))
    image = next(rel.get('Target') for rel in relations if rel.get('Id')==relationship)
    assert package.read(normpath('word/'+image) if not image.startswith('/') else image[1:])
    sizes = [(p.get("{"+NS['w']+"}w"),p.get("{"+NS['w']+"}h"))
             for p in root.xpath("//w:sectPr/w:pgSz",namespaces=NS)]
    assert len(sizes) >= 2 and set(sizes) == {("12240","15840")}, sizes
    columns = [int(p.get("{"+NS['w']+"}num","1")) for p in root.xpath("//w:sectPr/w:cols",namespaces=NS)]
    assert columns[0] == 1 and columns[-1] == 2, columns
with fitz.open(pdf) as checked:
    assert len(checked) == int(sys.argv[3])
    assert all(p.rect.width == 612 and p.rect.height == 792 for p in checked)
    assert all(len(p.get_text().strip().splitlines()) >= 2 or p.get_image_info() for p in checked)
`;
  await promisify(execFile)(process.env.QA_PYTHON || 'python',['-c',audit,docx,pdf,String(sheets.length)],{cwd:root});
  await fs.writeFile(path.join(output,'leaf-geometry.json'),JSON.stringify({sheets,docxTwips:[12240,15840],pdfPoints:[612,792]},null,2));
  await context.close();
  results.push({workflow:'Leaf notes, intelligent organization, editable table and chart, template change',status:'PASS'});
}

async function independentPaper(browser, file, results) {
  const context = await browser.newContext({acceptDownloads:true,viewport:{width:1350,height:960}});
  await context.route('**/*',route=>route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('response',response=>{
    if (response.url().startsWith(origin+'/api/') && response.status() >= 500) errors.push(`HTTP ${response.status()}`);
  });
  await guided(page,file);
  const text = await page.evaluate(()=>CASUAL_DOCS.text());
  const normalize = value => value.replace(/\s+/g,' ').normalize('NFC');
  for (const marker of process.env.QA_UNSEEN_MARKERS.split('|')) assert.ok(normalize(text).includes(marker),marker);
  if (process.env.QA_UNSEEN_TITLE) {
    assert.equal(normalize(await page.locator('#docName').textContent()),process.env.QA_UNSEEN_TITLE);
    assert.match(text,/^.*\n[\s\S]*\bAbstract\b/);
    assert.doesNotMatch(text,/\[MISSING: Abstract/);
  }
  assert.deepEqual(errors,[]);
  await exportFromMenu(page,'docx',path.join(output,'independent.docx'));
  await printPdf(page,path.join(output,'independent.pdf'));
  await context.close();
  results.push({workflow:'Independent scientific PDF imported into the Document Editor and exported',status:'PASS'});
}

async function interruptedUpload(browser, results) {
  const context = await browser.newContext();
  await context.route('**/*',route=>route.request().url().startsWith(origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  await page.goto(origin+'/?view=dashboard',{waitUntil:'domcontentloaded'});
  await page.getByRole('button',{name:'Structure research',exact:true}).first().click();
  const input = page.locator('#gwInitialFileInput');
  const file = {name:'interrupted.txt',mimeType:'text/plain',buffer:Buffer.from('Recovery marker 123.75 mV.')};
  const accepted = page.waitForResponse(res=>res.url().endsWith('/api/jobs/upload') && res.status()===202);
  const polling = page.waitForRequest(req=>req.method()==='GET' && /\/api\/jobs\/\w+\/status$/.test(req.url()));
  await input.setInputFiles(file);
  const job = await (await accepted).json();
  await polling;
  const status = '/api/jobs/'+job.id+'/status';
  const cancelled = page.waitForResponse(res=>res.request().method()==='DELETE' && res.url().endsWith(status));
  await page.getByRole('button',{name:'Cancel processing',exact:true}).click();
  assert.equal((await cancelled).status(),200);
  await page.locator('#gwBusy').waitFor({state:'hidden'});
  assert.deepEqual(await page.evaluate(async()=>(await RESEARCH_WORKFLOW.savedFiles()).map(file=>file.name)),[file.name]);
  const headers = {'X-Job-Token':job.token};
  const cancellation = await page.evaluate(async ({status,headers})=>{
    for (let tick=0;tick<100;tick++) {
      const response = await fetch(status,{headers});
      const snapshot = await response.json();
      if (['ready','failed','cancelled'].includes(snapshot.state)) return snapshot;
      await new Promise(resolve=>setTimeout(resolve,100));
    }
  },{status,headers});
  assert.equal(cancellation?.state,'cancelled');
  assert.equal(cancellation.code,'cancelled');
  await input.setInputFiles(file);
  await page.locator('#gwBusyLabel').getByText(/Starting parser|Loading parser|Reading sources/).waitFor();
  await page.screenshot({path:path.join(output,'upload-live-processing.png')});
  await page.locator('#gwStep1QueuedChips .queued-chip').first().waitFor({timeout:360000});
  await context.close();
  results.push({workflow:'Cancelled browser transfer status, retained source and successful upload retry',status:'PASS'});
}

(async()=>{
  let browser;
  const results=process.env.QA_CASE ? await fs.readFile(path.join(output,'browser-results.json'),'utf8').then(JSON.parse,()=>[]) : [];
  await fs.mkdir(output,{recursive:true});
  try {
    for(let tick=0;tick<120;tick++) {
      try { if ((await fetch(origin+'/api/health')).ok) break; } catch {}
      if (tick===119) throw Error('Local backend failed to start');
      await delay(500);
    }
    browser=await chromium.launch({executablePath:process.env.QA_CHROME,headless:true});
    for (const [name,run] of [
      ...(!process.env.QA_CASE ? [
        ['Functional workspace',()=>functionalWorkspace(browser,results)],
        ['Native Word',()=>nativeWord(browser,process.env.QA_CMDS_DOCX || path.join(output,'word-fixture.docx'),results)],
        ['Native imports and downloads',()=>alternativeExports(browser,results)],
        ['Mixed independent sources',()=>mixedWorkspace(browser,results)],
        ['Legacy draft and Chrome restart',()=>restartWorkspace(browser,results)],
        ['Responsive application',()=>responsiveChrome(browser,results)],
        ['Upload cancellation',()=>interruptedUpload(browser,results)],
      ] : []),
      ...(process.env.QA_SCAN_PDF ? [['Image-only PDF',()=>scannedPages(browser,process.env.QA_SCAN_PDF,results)]] : []),
      ...(!process.env.QA_CASE || process.env.QA_CASE==='template' ? [['Template recovery',()=>templateRecovery(browser,results)]] : []),
      ...(process.env.QA_CASE==='responsive' ? [['Responsive application',()=>responsiveChrome(browser,results)]] : []),
      ...(process.env.QA_CASE==='functional' ? [['Functional workspace',()=>functionalWorkspace(browser,results)]] : []),
      ...(process.env.QA_CASE==='mixed' ? [['Mixed independent sources',()=>mixedWorkspace(browser,results)]] : []),
      ...(process.env.QA_CASE==='restart' ? [['Legacy draft and Chrome restart',()=>restartWorkspace(browser,results)]] : []),
      ...(process.env.QA_CASE==='core' ? [
        ['Functional workspace',()=>functionalWorkspace(browser,results)],
        ['Native Word',()=>nativeWord(browser,process.env.QA_CMDS_DOCX,results)],
        ['Native imports and downloads',()=>alternativeExports(browser,results)],
      ] : []),
      ...(process.env.QA_COMPANION === '1' ? [['Chrome Split View companion',()=>nativeCompanion(browser,results)]] : []),
      ...(process.env.QA_CASE==='word' ? [['Native Word',()=>nativeWord(browser,process.env.QA_CMDS_DOCX,results)]] : []),
      ...(process.env.QA_CMDS_PDF ? [['Native PDF',()=>nativePdf(browser,process.env.QA_CMDS_PDF,results)]] : []),
      ...(process.env.QA_JOURNAL_PDF ? [['King Saud journal recovery',()=>journalRecovery(browser,process.env.QA_JOURNAL_PDF,results)]] : []),
      ...(process.env.QA_LEAF_DOCX ? [['Leaf notes',()=>leafNotes(browser,process.env.QA_LEAF_DOCX,results)]] : []),
      ...(process.env.QA_UNSEEN_PDF ? [['Independent PDF',()=>independentPaper(browser,process.env.QA_UNSEEN_PDF,results)]] : []),
    ]) {
      if (results.at(-1)?.workflow===name && results.at(-1).status==='FAIL') results.pop();
      try { await run(); }
      catch (error) {
        console.error(error);
        results.push({workflow:name,status:'FAIL',notes:String(error.message).slice(0,500)});
        process.exitCode=1;
        await Promise.allSettled(browser.contexts().flatMap(context => context.pages())
          .map(page => page.evaluate(() => window.RESEARCH_WORKFLOW?.cancel())));
      } finally { await Promise.all(browser.contexts().map(context=>context.close())); }
      await fs.writeFile(path.join(output,'browser-results.json'),JSON.stringify(results,null,2));
      console.log(`${results.at(-1).status} ${name}`);
    }
    await fs.writeFile(path.join(output,'browser-results.json'),JSON.stringify(results,null,2));
    console.log(results.map(r=>`${r.status} ${r.workflow}`).join('\n'));
  } finally { server.stdin.end(); await browser?.close(); }
})().catch(error=>{ console.error(error);process.exitCode=1; });
