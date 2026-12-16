window.WorkspaceModes = (() => {
  const get = id => document.getElementById(id);
  const documentPane = get('workspaceDocument');
  let mode = 'editor';
  let compare;
  let pending;
  let start;
  const shell = documentPane.closest('.workspace-shell');

  async function setMode(next) {
    if (!['editor', 'compare', 'companion'].includes(next)) return;
    mode = next;
    document.querySelectorAll('[data-workspace-mode]').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.workspaceMode === next)));
    get('companionPanel').hidden = next !== 'companion';
    if (next === 'companion') {
      window.AI_DOCK?.init();
      document.dispatchEvent(new Event('research-companion-open'));
    }
    get('compareMobileTabs').hidden = get('sourceCompare').hidden = next !== 'compare';
    const splitter = get('compareSplitter');
    if (splitter) splitter.hidden = next !== 'compare';
    if (next !== 'compare') {
      compare?.close();
      shell.classList.remove('compare-focus');
      get('compareFocus').setAttribute('aria-pressed', 'false');
      if (document.fullscreenElement === documentPane) void document.exitFullscreen();
      delete documentPane.dataset.comparePane;
      return;
    }
    showPane(documentPane.dataset.comparePane || 'editor');
    try {
      compare ||= await (start ??= import('/static/js/source-compare.mjs').then(module => module.bindSourceCompare())
        .catch(error => { start = null; throw error; }));
      const target = pending;
      if (mode === 'compare') await compare.open(target);
      if (pending === target) pending = null;
    } catch (error) { get('compareStatus').textContent = error.message; }
  }

  function showPane(name) {
    documentPane.dataset.comparePane = name;
    documentPane.querySelectorAll('[data-compare-pane]').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.comparePane === name)));
    compare?.refreshSize();
  }

  document.querySelectorAll('[data-workspace-mode]').forEach(button =>
    button.addEventListener('click', () => setMode(button.dataset.workspaceMode)));
  documentPane.querySelectorAll('button[data-compare-pane]').forEach(button =>
    button.addEventListener('click', () => showPane(button.dataset.comparePane)));
  get('compareClose').onclick = () => {
    setMode('editor');
    document.querySelector('[data-workspace-mode="compare"]').focus();
  };
  get('compareWidth').oninput = event => documentPane.style.setProperty('--compare-width', `${event.target.value}%`);
  const splitter = get('compareSplitter');
  if (splitter) {
    splitter.addEventListener('mousedown', event => {
      if (window.innerWidth <= 768) return;
      event.preventDefault();
      splitter.classList.add('active');
      const onMove = ev => {
        const rect = documentPane.getBoundingClientRect();
        if (!rect.width) return;
        const pct = Math.max(26, Math.min(66, Math.round(((ev.clientX - rect.left) / rect.width) * 100)));
        documentPane.style.setProperty('--compare-width', `${pct}%`);
        const slider = get('compareWidth');
        if (slider) slider.value = String(pct);
      };
      const onUp = () => {
        splitter.classList.remove('active');
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        compare?.refreshSize();
      };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    });
  }
  get('compareFocus').onclick = event => {
    window.APP.closeMobilePanels();
    const focus = shell.classList.toggle('compare-focus');
    event.currentTarget.setAttribute('aria-pressed', String(focus));
  };
  get('compareFullscreen').onclick = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if (documentPane.requestFullscreen) await documentPane.requestFullscreen();
      else throw Error();
    } catch { get('compareStatus').textContent = 'Full screen is unavailable in this browser window.'; }
  };
  document.addEventListener('fullscreenchange', () =>
    get('compareFullscreen').setAttribute('aria-pressed', String(document.fullscreenElement === documentPane)));

  return {
    setMode,
    refreshSources: () => { if (mode === 'compare') void compare?.open(); },
    trace: (name, page, metadata) => { if (mode === 'compare') compare?.trace({name,page,metadata}); },
    openSource(name, page, metadata) {
      pending = { name,page,metadata };
      showPane('source');
      void setMode('compare');
    },
  };
})();
