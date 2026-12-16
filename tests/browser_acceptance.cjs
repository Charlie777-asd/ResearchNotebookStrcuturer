const { chromium } = require('playwright');

const port = 5050;
const origin = `http://127.0.0.1:${port}`;
const results = { passed: [], failed: [] };

async function check(name, fn) {
  try {
    await fn();
    results.passed.push(name);
    console.log(`PASS: ${name}`);
  } catch (e) {
    results.failed.push(`${name}: ${e.message}`);
    console.log(`FAIL: ${name} - ${e.message}`);
  }
}

(async () => {
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: false,
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const context = await browser.newContext({ acceptDownloads: true, viewport: { width: 1350, height: 900 } });
  const page = await context.newPage();

  const errors = [];
  page.on('console', msg => {
    if (msg.type() === 'error') errors.push(msg.text());
  });

  await check('Application startup and navigation', async () => {
    await page.goto(origin + '/workspace', { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForFunction(() => window.CASUAL_DOCS?.isActive() === true, { timeout: 60000 });
    const title = await page.title();
    if (!title.includes('STRUCTURA')) throw new Error('Unexpected title: ' + title);
  });

  await check('Autosave reports Saved', async () => {
    await page.evaluate(() => window.CASUAL_DOCS.insertText('Browser verification test for autosave.'));
    await new Promise(r => setTimeout(r, 5000));
    const state = await page.evaluate(() => {
      const el = document.getElementById('autosaveStatus');
      return el ? el.dataset.state : 'unknown';
    });
    if (!['saved', 'idle'].includes(state)) throw new Error('Expected saved/idle, got ' + state);
  });

  await check('Content survives reload', async () => {
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => window.CASUAL_DOCS?.isActive() === true, { timeout: 60000 });
    await new Promise(r => setTimeout(r, 2000));
    const text = await page.evaluate(() => window.CASUAL_DOCS?.text?.() || '');
    if (!text.includes('Browser verification test for autosave')) throw new Error('Content not preserved after reload');
  });

  await check('BGE semantic inference via /api/health', async () => {
    const resp = await fetch(origin + '/api/health');
    const health = await resp.json();
    if (health.status !== 'ok') throw new Error('Health not ok');
    if (!health.capabilities.bge_available && !health.capabilities.semantic_available) throw new Error('BGE not available');
  });

  await check('Server exports (DOCX, PDF, RTF)', async () => {
    const formats = ['docx', 'pdf', 'rtf'];
    for (const fmt of formats) {
      const resp = await fetch(origin + '/api/export/' + fmt, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: 'Export Test',
          html: '<h1>Export Test</h1><p>Test content.</p>',
          options: { include_toc: false, include_refs: false, include_page_nums: false, include_header_footer: false },
        }),
      });
      if (!resp.ok) throw new Error('Export ' + fmt + ' failed with status ' + resp.status);
    }
    // Client-side exports (Markdown, LaTeX, HTML, TXT) are DOM-based and verified through export.js
    console.log('  Note: Markdown/LaTeX/HTML/TXT exports are client-side DOM conversions');
  });

  await check('Templates endpoint', async () => {
    const resp = await fetch(origin + '/api/templates');
    const data = await resp.json();
    if (!data.templates || data.templates.length === 0) throw new Error('No templates');
  });

  await check('Ask endpoint', async () => {
    const resp = await fetch(origin + '/api/ai-dock/ask', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: 'What is this?', context_scope: 'current_document', use_qwen: false }),
    });
    if (!resp.ok) throw new Error('Ask failed: ' + resp.status);
    const data = await resp.json();
    if (!data.answer && data.found !== false) throw new Error('Ask returned no answer');
  });

  await check('Plan endpoint', async () => {
    const resp = await fetch(origin + '/api/ai-dock/plan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ template_id: 'general', blocks: [], assignments: {}, html: '<h1>Test</h1>', use_qwen: false }),
    });
    if (!resp.ok) throw new Error('Plan failed: ' + resp.status);
  });

  await check('404 error page has STRUCTURA branding', async () => {
    const resp = await fetch(origin + '/nonexistent');
    if (resp.status !== 404) throw new Error('Expected 404, got ' + resp.status);
    const html = await resp.text();
    if (!html.includes('STRUCTURA')) throw new Error('404 page missing STRUCTURA branding');
  });

  await check('Console errors check', async () => {
    const criticalErrors = errors.filter(e => e.includes('autosave') || e.includes('IndexedDB') || e.includes('snapshot'));
    if (criticalErrors.length > 0) throw new Error('Critical console errors: ' + criticalErrors.join('; '));
  });

  await browser.close();

  console.log('\n=== RESULTS ===');
  console.log('Passed: ' + results.passed.length);
  console.log('Failed: ' + results.failed.length);
  results.failed.forEach(f => console.log('  FAIL: ' + f));
  process.exit(results.failed.length > 0 ? 1 : 0);
})().catch(e => { console.error('FATAL:', e.message); process.exit(1); });
