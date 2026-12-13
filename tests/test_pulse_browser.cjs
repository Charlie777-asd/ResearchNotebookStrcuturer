// Run against the local Flask app with Pulse disabled. Each context is disposable.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:5050/';
const output = 'release-verification/structura';
fs.mkdirSync(output, {recursive:true});
const report = {origin, errors:[], layouts:[], checks:[]};
const check = name => { report.checks.push(name); console.log('PASS', name); };

async function pageFor(browser, width, height) {
  const page = await browser.newPage({viewport:{width,height}, acceptDownloads:true});
  page.setDefaultTimeout(12000);
  page.on('pageerror', error => { report.errors.push(error.message); console.error(error); });
  return page;
}

async function publicPage(browser, width, height) {
  const page = await pageFor(browser,width,height);
  const visible = selector => page.locator(selector).isVisible();
  const capture = name => page.screenshot({path:output+'/'+width+'-'+name+'.png'});
  const active = async id => {
    await page.waitForSelector('[data-nav-section='+id+'][aria-current].is-active', {state:'attached'});
    assert.equal(await page.locator('.nav-link[aria-current], .nav-link.is-active').count(), 1);
  };
  const navigate = async id => {
    if (width < 1001) await page.click('.nav-toggle');
    await page.click('[data-nav-section='+id+']');
    await active(id);
    await page.waitForTimeout(330);
    assert.equal(await visible('#asciiOpeningLoader'),false);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    const views = await page.locator('main > section:visible').evaluateAll(nodes=>nodes.map(n=>n.id));
    assert.deepEqual(views, ['hero','features'].includes(id)
      ? ['hero','features','engine-performance','future-development','identity']
      : id==='dashboard' ? ['dashboard','projects'] : [id]);
    assert.equal(await visible('#feedbackFloat'),views.includes('hero'));
  };
  const enter = async () => {
    await page.waitForSelector('#enterStructuraBtn');
    assert.equal(await visible('#feedbackFloat'), false);
    assert.equal(await page.textContent('#openingStatus'), 'Ready to begin.');
    await page.click('#enterStructuraBtn');
    await page.waitForSelector('#feedbackFloat');
  };

  await page.goto(origin);
  await page.waitForSelector('#enterStructuraBtn');
  await page.waitForTimeout(550);
  await capture('welcome');
  await enter();
  await page.reload();
  await enter();
  await active('hero');
  await capture('hero');
  const layout = await page.evaluate(() => {
    const el = s => document.querySelector(s);
    const rect = s => el(s).getBoundingClientRect();
    const css = s => getComputedStyle(el(s));
    const columns = s => css(s).gridTemplateColumns.split(' ').length;
    return {
      width:innerWidth, overflow:document.documentElement.scrollWidth - innerWidth,
      headerHeight:rect('.site-nav').height, logo:rect('.nav-logo').left, headline:rect('.hero-title').left,
      linksCenter:rect('.nav-links').left+rect('.nav-links').width/2,
      headerOverlap:rect('.nav-logo').right > rect('.nav-cta').left,
      grid:css('.performance-grid').display, analytics:columns('.performance-grid'), goals:columns('.priority-grid'),
      padding:css('.panel-inner').padding, margin:css('.panel-inner').marginLeft,
      metric:css('.measured-score strong').fontSize, background:css('.future').backgroundColor,
      feedback:[rect('#feedbackFloat').width,rect('#feedbackFloat svg').width,css('#feedbackFloat').color],
      images:[...document.querySelectorAll('.hero-artwork-img,.workflow-artwork-img')].map(i=>i.currentSrc || i.src)
    };
  });
  report.layouts.push(layout);
  assert.equal(layout.overflow,0);
  assert.equal(layout.headerOverlap,false);
  assert.equal(layout.grid,'grid');
  assert.equal(layout.analytics,width<641?1:2);
  assert.equal(layout.goals,width<641?1:width<=1000?2:4);
  assert.equal(layout.background,'rgb(36, 72, 59)');
  assert.deepEqual(layout.feedback,[56,24,'rgb(255, 255, 255)']);
  assert.deepEqual(layout.images,['workflow','hero'].map(n=>origin+'static/images/'+n+'-research-v2.webp'));
  if (width===1440) {
    assert.equal(layout.logo, layout.headline);
    assert.ok(Math.abs(layout.linksCenter - width/2) < 1);
    assert.equal(layout.padding,'80px 24px');
    assert.equal(layout.margin,'120px');
    assert.equal(layout.metric,'88px');
  }

  await navigate('features');
  await page.locator('.workflow-artwork-img').evaluate(img=>img.decode());
  assert.ok(await page.evaluate(()=>document.getElementById('features').getBoundingClientRect().top>=document.querySelector('.site-nav').offsetHeight));
  await capture('workflow');
  const resources = () => page.evaluate(()=>performance.getEntriesByType('resource').filter(r=>r.name.includes('hero-research-v2')).length);
  const count = await resources();
  for (const label of ['Refine','Design','Create','Gather']) {
    await page.locator('.workflow-stages button').filter({hasText:label}).click();
    assert.equal(await page.locator('.workflow-stages [aria-pressed=true]').count(),1);
  }
  assert.equal(await resources(),count);
  await page.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}));
  await active('hero');
  await page.mouse.move(20,240);
  await page.mouse.wheel(0, await page.locator('#hero').evaluate(el=>el.offsetHeight));
  await active('features');
  for (const [id,name] of [['engine-performance','performance'],['future-development','future']]) {
    await page.locator('#'+id).evaluate(e=>e.scrollIntoView({behavior:'instant'}));
    await page.waitForTimeout(350);
    await capture(name);
    if ((await page.locator('#'+id).boundingBox()).height>height-72)
      await page.locator('#'+id).screenshot({path:output+'/'+width+'-'+name+'-full.png'});
  }
  await navigate('hero');
  await page.click('#feedbackFloat');
  await page.fill('#feedbackForm [name=name]','Ada');
  await page.click('#feedbackForm [type=submit]');
  assert.equal(await page.locator('#feedbackForm').evaluate(form=>form.checkValidity()), false);
  await page.check('[aria-label="3 stars"]');
  await page.keyboard.press('ArrowRight');
  assert.equal(await page.locator('input[name=rating]:checked').inputValue(),'4');
  await page.locator('#feedbackPopup textarea').pressSequentially('Too short');
  await page.click('#feedbackForm [type=submit]');
  assert.equal(await page.locator('#feedbackForm').evaluate(form=>form.checkValidity()),false);
  await page.fill('#feedbackPopup textarea','The source review makes it easy to check a quotation.');
  await capture('feedback');
  const posted = page.waitForResponse(response=>response.url().endsWith('/api/pulse/feedback'));
  await page.click('#feedbackForm [type=submit]');
  assert.equal((await posted).status(),503);
  await page.getByText(/not configured/).waitFor();
  await page.keyboard.press('Escape');
  assert.equal(await visible('#feedbackPopup'),false);
  await navigate('dashboard');
  await page.locator('#projectCount').getByText('0 / 5').waitFor();
  await capture('workspace');
  await navigate('templates');
  await page.waitForSelector('.template-card');
  await page.locator('#templatesGrid img').evaluateAll(imgs => Promise.all(imgs.map(img=>{
    img.loading='eager';
    return img.decode();
  })));
  await capture('templates');
  await navigate('examples');
  await page.waitForSelector('#samplesGrid button');
  await capture('examples');
  await page.goBack();
  await active('templates');
  await page.goForward();
  await active('examples');
  await page.reload();
  await active('examples');
  assert.equal(await visible('#asciiOpeningLoader'),false);
  await page.click('.nav-logo');
  await active('hero');
  assert.equal(await visible('#asciiOpeningLoader'),false);
  await page.click('#openWorkspaceBtn');
  await page.waitForSelector('#guidedWorkflowModal.open');
  assert.equal(await visible('#feedbackFloat'),false);
  await page.keyboard.press('Escape');
  await page.context().close();
  check(width+'px welcome, sections, navigation/history, feedback, responsive grids');
}

(async()=>{
  const browser = await chromium.launch();
  try {
    report.browser = browser.version();
    const config = await (await fetch(origin+'api/pulse/config')).json();
    assert.equal(config.enabled,false,'Run only against local Flask with feedback disabled');
    const fallback = await pageFor(browser,390,844);
    await fallback.emulateMedia({reducedMotion:'reduce'});
    await fallback.route('**/workflow-research-v2.webp', route => route.abort());
    await fallback.goto(origin);
    await fallback.waitForSelector('#enterStructuraBtn');
    assert.match(await fallback.textContent('#openingStatus'), /unavailable/);
    await fallback.keyboard.press('Enter');
    await fallback.waitForSelector('#feedbackFloat');
    await fallback.context().close();
    check('Failed hero resource, reduced motion and keyboard entry');
    for (const [w,h] of [[1440,900],[768,1024],[390,844]]) await publicPage(browser,w,h);
    assert.deepEqual(report.errors,[]);
    check('No uncaught JavaScript errors');
  } finally {
    fs.writeFileSync(output+'/browser-results.json',JSON.stringify(report,null,2));
    await browser.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
