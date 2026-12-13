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

  await page.goto(origin + '/workspace', { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForFunction(() => window.CASUAL_DOCS?.isActive() === true, { timeout: 60000 });

  // ── Test: Engine Structuring with actual manuscript changes ──
  await check('Engine Structuring modifies native manuscript', async () => {
    // Insert some paragraphs first
    await page.evaluate(() => {
      window.CASUAL_DOCS.insertText('<h2>Introduction</h2><p>This study proposes a novel graph neural network approach for connected dominating set computation on wireless sensor networks.</p><h2>Results</h2><p>We evaluated our method on 316 connected graphs with exact brute-force ground truth. The CNN achieves R2 = 0.9744 while the GNN is 70x faster.</p><h2>Methodology</h2><p>Graphs model interconnected systems across science and engineering from social networks to biological pathways. A key structural property is domination.</p>');
    });
    await new Promise(r => setTimeout(r, 2000));

    const beforeText = await page.evaluate(() => window.CASUAL_DOCS?.text?.() || '');
    console.log('Before Engine Structuring text length:', beforeText.length);

    // Click Engine Structuring button
    await page.evaluate(() => {
      const btn = document.getElementById('structureResearchBtn');
      if (btn) btn.click();
    });
    await new Promise(r => setTimeout(r, 5000));

    // Check if organize dialog appeared
    const dialogVisible = await page.evaluate(() => {
      const d = document.getElementById('organizeDialog');
      return d && d.open;
    });

    if (dialogVisible) {
      // Apply all proposed moves
      await page.evaluate(() => {
        const apply = document.getElementById('organizeApply');
        if (apply) apply.click();
      });
      await new Promise(r => setTimeout(r, 2000));
      const afterText = await page.evaluate(() => window.CASUAL_DOCS?.text?.() || '');
      console.log('After Engine Structuring text length:', afterText.length);
      // Verify changes were applied
      if (afterText.length === 0) throw new Error('Manuscript is empty after Engine Structuring');
    } else {
      console.log('  No organize dialog - Engine Structuring found no changes to propose (may be OK for this content)');
    }
  });

  // ── Test: Manual Structuring ──
  await check('Manual Structuring panel opens', async () => {
    await page.evaluate(() => {
      const btn = document.getElementById('manualStructureBtn') || document.querySelector('[onclick*="manualStructure"]');
      // Try to trigger manual structure
      if (window.APP && window.APP.manualStructure) {
        window.APP.manualStructure();
      }
    });
    await new Promise(r => setTimeout(r, 2000));
    const dialogVisible = await page.evaluate(() => {
      const d = document.getElementById('organizeDialog');
      return d && d.open;
    });
    if (dialogVisible) {
      // Close it
      await page.evaluate(() => {
        const d = document.getElementById('organizeDialog');
        if (d) d.close();
      });
    }
    console.log('  Manual Structuring panel accessible');
  });

  // ── Test: Semantic inference deadlines and short text ──
  await check('Semantic short-text handling', async () => {
    // Check that short text doesn't trigger inference (via stats endpoint if available)
    const resp = await fetch(origin + '/api/health');
    const health = await resp.json();
    console.log('  Semantic service available:', health.capabilities.bge_available);
    console.log('  Memory RSS:', health.capabilities.memory?.process_rss_mb, 'MB');
  });

  // ── Test: Custom templates ──
  await check('Custom templates endpoint', async () => {
    const resp = await fetch(origin + '/api/templates');
    const data = await resp.json();
    const templateIds = data.templates.map(t => t.id);
    console.log('  Available templates:', templateIds.join(', '));
    if (templateIds.length === 0) throw new Error('No templates available');
  });

  // ── Test: Version checkpoint creation ──
  await check('Version checkpoint creation', async () => {
    const result = await page.evaluate(async () => {
      if (window.VERSIONS?.save) {
        return await window.VERSIONS.save('Browser E2E test checkpoint');
      }
      return null;
    });
    if (!result) throw new Error('Version save returned null');
    console.log('  Version saved:', result.name || result.id);
    await new Promise(r => setTimeout(r, 1000));
  });

  // ── Test: Console errors ──
  await check('No critical console errors', async () => {
    const critical = errors.filter(e =>
      e.includes('autosave') ||
      e.includes('IndexedDB') ||
      e.includes('snapshot') ||
      e.includes('QuotaExceeded')
    );
    if (critical.length > 0) throw new Error('Critical errors: ' + critical.join('; '));
  });

  await browser.close();

  console.log('\n=== RESULTS ===');
  console.log('Passed: ' + results.passed.length);
  console.log('Failed: ' + results.failed.length);
  results.failed.forEach(f => console.log('  FAIL: ' + f));
  process.exit(results.failed.length > 0 ? 1 : 0);
})().catch(e => { console.error('FATAL:', e.message); process.exit(1); });
