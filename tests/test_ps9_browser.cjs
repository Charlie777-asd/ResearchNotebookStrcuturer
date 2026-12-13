const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {chromium} = require(process.env.QA_PLAYWRIGHT_MODULE || 'playwright');

const root = path.resolve(__dirname, '..');
const origin = 'http://127.0.0.1:' + (process.env.QA_PS9_PORT || '5093');
const output = path.resolve(process.env.QA_OUTPUT || path.join(root, 'output', 'ps9'));
const source = [
  'Experiment ID: field-repeat', 'Run 1: preliminary', 'Procedure: Collect readings from the fixed meter.',
  'Epochs: 20', 'Optimizer: Adam', 'Learning rate: 0.001', 'Accuracy was 91.8%.',
  'Run 2: final', 'Epochs: 30', 'Optimizer: SGD', 'Learning rate: 0.0005', 'Accuracy was 93.4%.',
].join('\n');
const server = spawn(process.env.QA_PYTHON || 'python', ['-c',
  "from server import app; app.run(host='127.0.0.1', port=" + new URL(origin).port + ", use_reloader=False)"],
{cwd:root, windowsHide:true, stdio:['ignore','ignore','pipe']});
if (process.env.QA_VERBOSE) server.stderr.pipe(process.stderr);
else server.stderr.resume();

async function openRecords(page) {
  await page.getByRole('menuitem',{name:'Research',exact:true}).click();
  await page.getByRole('menuitem',{name:'Experiment Records',exact:true}).click();
  return page.locator('#experimentRecords');
}

(async () => {
  let browser;
  try {
    await fs.mkdir(output, {recursive:true});
    for (let i=0; i<240; i++) {
      try { if ((await fetch(origin + '/api/health')).ok) break; } catch {}
      if (i === 239) throw Error('Local backend did not start.');
      await new Promise(resolve => setTimeout(resolve, 300));
    }
    browser = await chromium.launch({executablePath:process.env.QA_CHROME,headless:true});
    const context = await browser.newContext({acceptDownloads:true,viewport:{width:1340,height:900}});
    await context.route('**/*', route => route.request().url().startsWith(origin) ? route.continue() : route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(60000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(origin + '/workspace?mode=blank');
    await page.waitForFunction(() => window.CASUAL_DOCS?.isActive(),{}, {timeout:45000});
    await page.locator('#importDocInput').setInputFiles({
      name:'measurements.txt', mimeType:'text/plain', buffer:Buffer.from(source),
    });
    await page.waitForFunction(() => window.CASUAL_DOCS?.isActive() &&
      APP.getWorkspaceState({includeHTML:false}).blocks.some(block => block.filename === 'measurements.txt') &&
      CASUAL_DOCS.text().includes('Learning rate'));
    await page.evaluate(() => CASUAL_DOCS.insert('Browser manuscript preservation marker.', 'append'));
    await page.waitForFunction(() => CASUAL_DOCS.text().includes('preservation marker'));
    await page.locator('#autosaveStatus[data-state="saved"]').waitFor();

    let dialog = await openRecords(page);
    await dialog.getByRole('button',{name:'Extract from originals'}).click();
    await dialog.getByRole('heading',{name:'field-repeat',exact:true}).waitFor({timeout:25000});
    assert.match(await dialog.textContent(),/Learning rate|learning_rate/);
    assert.match(await dialog.textContent(),/91\.8%?/);
    await dialog.getByText('Runs · 1 → 2',{exact:true}).click();
    assert.match(await dialog.textContent(),/Modified · optimizer · Adam/);
    await dialog.getByRole('button',{name:'Close Experiment Records'}).click();
    assert.ok(await page.evaluate(() => VERSIONS.save('Before PS-9 edit',{silent:true})));
    dialog = await openRecords(page);
    await dialog.getByRole('button',{name:'Edit optimizer',exact:true}).first().click();
    await dialog.getByLabel('Value',{exact:true}).fill('AdamW');
    await dialog.getByRole('button',{name:'Save manual value'}).click();
    await dialog.getByText('optimizer · AdamW · preliminary · Manual',{exact:true}).waitFor();
    await page.locator('#autosaveStatus[data-state="saved"]').waitFor();
    const projectId = await page.evaluate(() => VERSIONS.getActiveProjectId());
    await page.reload();
    try {
      await page.waitForFunction(() => window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.text().includes('preservation marker'));
    } catch (error) {
      const evidence = await page.evaluate(() => ({
        ready:window.CASUAL_DOCS?.isActive(), 
        manuscript:window.CASUAL_DOCS?.isActive() ? CASUAL_DOCS.text() : null,
        keys:Object.keys(JSON.parse(localStorage.getItem('researchai_projects') || '[]')),
        recovery:document.getElementById('editorRecoveryMessage')?.textContent,
        active:sessionStorage.getItem('researchai_active_project_id'),
        status:document.getElementById('autosaveStatus')?.textContent.trim(),
      }));
      console.error('Reopen state', {projectId,...evidence});
      throw error;
    }
    dialog = await openRecords(page);
    await dialog.getByText('optimizer · AdamW · preliminary · Manual',{exact:true}).waitFor();
    await dialog.getByLabel('Compare saved version').selectOption({label:'Before PS-9 edit'});
    await dialog.getByText('Saved version · 1 → 1',{exact:true}).waitFor();
    const outputFile = page.waitForEvent('download');
    await dialog.getByRole('button',{name:'Download reproducibility report'}).click();
    const reportFile = path.join(output,'reproducibility.txt');
    await (await outputFile).saveAs(reportFile);
    const report = await fs.readFile(reportFile,'utf8');
    for (const marker of ['AdamW','Prior value evidence','measurements.txt','Unspecified.', '91.8','93.4','Version comparison'])
      assert.ok(report.includes(marker), marker);
    await page.screenshot({path:path.join(output,'experiment-records.png')});
    await dialog.getByText(/Evidence for the prior value/).first().click();
    await dialog.getByRole('button',{name:'Open in Source Compare'}).first().click();
    await page.locator('#compareViewport').getByText(/Optimi[sz]er: Adam/).waitFor();
    assert.deepEqual(errors, []);
    console.log('PASS PS-9 browser extraction, comparisons, manual provenance, save/reopen, version, report and original preview');
  } finally { await browser?.close(); server.kill(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
