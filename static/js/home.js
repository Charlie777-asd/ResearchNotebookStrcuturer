/* One route and one active link for the public page and research desk. */
(() => {
  const benchmark = Object.freeze({
    previous: 39.0, current: 62.7, target: 95,
    precision: [31, 32], coverage: [32, 59],
  });
  for (const node of document.querySelectorAll('[data-metric]')) {
    const key = node.dataset.metric;
    const value = benchmark[key];
    if (key === 'improvement') {
      node.textContent = '+' + (benchmark.current - benchmark.previous).toFixed(1) + ' percentage points';
    } else if (Array.isArray(value)) {
      const [count, total] = value;
      node.textContent = (100 * count / total).toFixed(1) + '% (' + count + '/' + total + ')';
    } else {
      node.textContent = key === 'target' ? value + '%+' : value.toFixed(1) + '%';
      node.parentElement.style.setProperty('--score', value + '%');
    }
  }

  const stages = document.querySelectorAll('.workflow-stages button');
  const caption = document.getElementById('storyStageCaption');
  const descriptions = [caption.textContent, 'Extract and organize evidence.',
    'Structure content using academic templates.', 'Review, edit, verify and export.'];
  stages.forEach((button, index) => button.onclick = () => {
    stages.forEach(stage => stage.setAttribute('aria-pressed', String(stage === button)));
    caption.textContent = descriptions[index];
  });

  const nav = document.querySelector('.site-nav');
  const toggle = nav.querySelector('.nav-toggle');
  const links = nav.querySelectorAll('[data-nav-section]');
  const workflow = document.getElementById('features');
  const menu = open => toggle.setAttribute('aria-expanded', String(open));
  toggle.onclick = () => menu(toggle.getAttribute('aria-expanded') !== 'true');
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && toggle.getAttribute('aria-expanded') === 'true') {
      menu(false);
      toggle.focus();
    }
  });
  document.addEventListener('focusin', event => { if (!nav.contains(event.target)) menu(false); });

  function select(id) {
    for (const link of links) {
      const current = link.dataset.navSection === id;
      link.classList.toggle('is-active', current);
      if (current) link.setAttribute('aria-current', id === 'features' ? 'location' : 'page');
      else link.removeAttribute('aria-current');
    }
  }

  function renderRoute(scroll = true) {
    const hash = location.hash.slice(1);
    const view = new URLSearchParams(location.search).get('view');
    const desk = ['dashboard', 'templates', 'examples'];
    const id = desk.includes(hash) ? hash : hash === 'projects' ? 'dashboard' :
      desk.includes(view) ? view : hash === 'features' ? 'features' : 'hero';
    const internal = desk.includes(id);
    document.body.classList.toggle('dashboard-page', internal);
    document.body.dataset.view = internal ? id : 'home';
    document.getElementById('feedbackPopup')?.close();
    select(id);
    if (id === 'dashboard' && document.readyState !== 'loading') renderRecentProjects();
    if (scroll) {
      const destination = document.getElementById(hash || id);
      if (destination && destination.getClientRects().length) destination.scrollIntoView({behavior:'instant'});
      else window.scrollTo({top:0, behavior:'instant'});
    }
  }

  document.addEventListener('click', event => {
    if (!toggle.contains(event.target)) menu(false);
    const anchor = event.target.closest('a[href]');
    if (!anchor || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey ||
        event.shiftKey || event.altKey || anchor.target || anchor.hasAttribute('download')) return;
    const url = new URL(anchor.href);
    if (url.origin !== location.origin || url.pathname !== '/' ||
        !['', '#hero', '#features', '#templates', '#examples', '#projects', '#dashboard'].includes(url.hash)) return;
    event.preventDefault();
    if (url.href !== location.href) history.pushState(null, '', url);
    renderRoute();
    if (anchor.closest('.nav-links') && toggle.offsetWidth) toggle.focus({preventScroll:true});
  });
  addEventListener('popstate', () => renderRoute());
  addEventListener('hashchange', () => renderRoute());
  addEventListener('pageshow', event => { if (event.persisted) renderRoute(false); syncScroll(); });

  function syncScroll() {
    nav.classList.toggle('is-scrolled', scrollY > 24);
    if (document.body.dataset.view !== 'home') return;
    const {top, bottom} = workflow.getBoundingClientRect();
    const threshold = nav.offsetHeight + innerHeight * 0.22;
    const active = top <= threshold && bottom > threshold ? 'features' : 'hero';
    if (nav.querySelector('[aria-current]')?.dataset.navSection === active) return;
    select(active);
    if (['', '#hero', '#features'].includes(location.hash)) {
      history.replaceState(history.state, '', location.pathname + location.search + (active === 'features' ? '#features' : ''));
    }
  }
  addEventListener('scroll', syncScroll, { passive: true });
  addEventListener('resize', syncScroll);
  renderRoute(performance.getEntriesByType('navigation')[0]?.type !== 'back_forward');
  window.StructuraHome = true;
})();
