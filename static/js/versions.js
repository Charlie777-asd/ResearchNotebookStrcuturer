const VERSIONS = (() => {
  const VERSIONS_KEY = 'researchai_versions';
  const AUTOSAVE = 'researchai_autosave';
  const ACTIVE = 'researchai_active_project_id';

  let projectId;
  let dirty = false;
  let generation = 0;
  let pending;
  let opening = false;
  let versionsCache = null;

  function escapeHtml(str) {
    if (typeof str !== 'string') return '';
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function read(storage, key, fallback) {
    try { return JSON.parse(storage.getItem(key) || 'null') ?? fallback; }
    catch { return fallback; }
  }

  async function loadProjectsCache() {
    const library = await DraftStore.run();
    versionsCache = library.versions;
    return library.projects;
  }

  async function loadVersionsCache() {
    await loadProjectsCache();
    return versionsCache;
  }

  function getActiveProjectId() {
    if (!projectId) {
      try { projectId = sessionStorage.getItem(ACTIVE); } catch {}
      if (!projectId) setActiveProjectId('proj_' + crypto.randomUUID());
    }
    return projectId;
  }

  function setActiveProjectId(id) {
    const previous = projectId;
    projectId = id;
    try {
      if (id) {
        if (previous && previous !== id) sessionStorage.removeItem(AUTOSAVE);
        sessionStorage.setItem(ACTIVE, id);
      }
      else {
        sessionStorage.removeItem(ACTIVE);
        sessionStorage.removeItem(AUTOSAVE);
      }
    } catch {}
    renderVersionList();
  }

  function researchSnapshot() {
    const { html, ...state } = window.APP?.getWorkspaceState({ includeHTML: false }) || {};
    return state.blocks?.length || state.experimentRecords?.experiments?.length ? state : undefined;
  }

  function snapshot(id) {
    const native = window.CASUAL_DOCS;
    if (!native?.isActive() || opening) return;
    const docName = document.getElementById('docName').textContent.trim() || 'Untitled Document';
    const html = window.EDITOR?.getContent?.() || '';
    const content = html.length <= 32_768 ? html :
      '<p>' + escapeHtml(window.EDITOR?.getText?.().slice(0, 22_000) || '').replace(/\n/g, '</p><p>') + '</p>';
    return {
      id, docName, title: docName, content, nativeKey: native.capture(),
      timestamp: Date.now(), updated: new Date().toLocaleDateString(), icon: '📄',
      templateId: APP?.getActiveTemplateId?.(), layoutConfig: APP?.getLayoutConfig?.(),
      format: document.getElementById('formatSelect')?.value || 'ieee',
      wordCount: window.EDITOR?.updateWordCount?.() || 0,
    };
  }

  function indicator(state) {
    const wrapper = document.getElementById('autosaveStatus');
    if (!wrapper) return;
    wrapper.dataset.state = state;
    wrapper.querySelector('span').textContent = {
      opening: 'Opening…', idle: 'Unsaved', unsaved: 'Unsaved changes',
      saving: 'Saving…', saved: 'Saved', failed: 'Save failed', recovery: 'Recovery needed',
    }[state];
  }

  function markDirty() {
    generation++;
    dirty = true;
    indicator('unsaved');
  }

  function openingDocument() {
    generation++;
    opening = true;
    indicator('opening');
  }

  function loadedDocument(saved, state = saved ? 'saved' : 'idle') {
    generation++;
    opening = false;
    dirty = false;
    indicator(state);
  }

  // ── Autosave with IndexedDB persistence ──

  async function autosave({ newCopy = false, announce = false, force = false } = {}) {
    const native = window.CASUAL_DOCS;
    if (!native?.isActive?.() || opening) return Promise.resolve(false);
    if (pending?.generation === generation && !newCopy) return pending.finish;
    const current = getActiveProjectId();
    const id = newCopy ? 'proj_' + crypto.randomUUID() : current;
    if (!force && !dirty && !announce && !window.EDITOR?.getText().trim() && !/<(?:table|img)\b/i.test(window.EDITOR?.getContent?.() || '')) {
      loadedDocument(false);
      return Promise.resolve(true);
    }
    const ticket = ++generation;
    indicator('saving');
    const finish = (async () => {
      try {
        const item = snapshot(id);
        if (!item) throw new Error('Snapshot unavailable');
        const saved = await native.whenSaved(item.nativeKey);
        if (saved === false) throw new Error('Native document persistence failed');
        if (ticket !== generation) return false;

        if (newCopy) {
          const originals = await window.RESEARCH_WORKFLOW?.projectOriginals(current);
          if (originals?.length) await window.RESEARCH_WORKFLOW.addOriginals(id, originals);
        }
        const library = await DraftStore.run({item, valid: () => ticket === generation});
        if (!library || ticket !== generation) return false;
        versionsCache = library.versions;
        setActiveProjectId(id);
        try { sessionStorage.setItem(AUTOSAVE, JSON.stringify({ ...item, projectId: id })); } catch {}
        dirty = false;
        indicator('saved');
        if (announce) showToast(`Saved “${item.title}”`, 'success');
        return true;
      } catch (error) {
        console.error('[STRUCTURA autosave]', error);
        if (ticket === generation) {
          dirty = true;
          indicator('failed');
          showToast('Draft could not be saved. Free browser storage or download a Word copy.', 'error');
        }
        return false;
      }
    })();
    pending = { generation: ticket, finish };
    void finish.finally(() => { if (pending?.finish === finish) pending = undefined; });
    return finish;
  }

  function CASUAL_DOCS_AVAILABLE() { return !opening && window.CASUAL_DOCS?.isActive(); }

  // Recover the newest compatible session or library snapshot.

  async function recoverAutosave() {
    const session = read(sessionStorage, AUTOSAVE, null) || read(localStorage, AUTOSAVE, null);
    let active;
    try { active = sessionStorage.getItem(ACTIVE); } catch {}
    const projects = await loadProjectsCache();
    const project = projects.find(item => item.id === (active || session?.projectId));
    const compatibleSession = !active || active === session?.projectId ? session : null;
    const item = [compatibleSession, project].filter(value =>
      value && (value.nativeKey || typeof value.content === 'string')).sort((a, b) => b.timestamp - a.timestamp)[0];
    if (!item) return false;
    setActiveProjectId(item.projectId || (item.id !== 'autosave' ? item.id : null));
    await openSnapshot(item);
    return true;
  }

  async function openSnapshot(item, persist = false) {
    // If item lacks full content (lightweight mirror), fetch from IndexedDB
    if (!item.content && item.nativeKey && window.CASUAL_DOCS) {
      try {
        const full = await window.CASUAL_DOCS.getAllProjects();
        const found = full.find(p => p.id === item.id || p.nativeKey === item.nativeKey);
        if (found) item = found;
      } catch {}
    }
    if (!item.content && item.nativeKey) {
      // Last resort: try to reconstruct from IndexedDB docx store (HTML not available there)
      // The docx store has the native package; HTML content was only in localStorage/project store
      console.warn('[STRUCTURA] Opening snapshot without HTML content; native package will be used.');
    }
    document.getElementById('docName').textContent = item.docName || item.title || 'Untitled Document';
    const format = document.getElementById('formatSelect');
    if (format && item.format) format.value = item.format;
    if (item.layoutConfig) APP.applyLayoutConfig(item.layoutConfig, item.templateId);
    APP.restoreResearchState(item.research, { clearMissing: persist });
    EDITOR.setRawHTML(item.content || '<p></p>', { nativeKey: item.nativeKey, persist });
  }

  function getVersions() {
    // Synchronous: prefer cache, fall back to localStorage mirror
    if (versionsCache !== null) return versionsCache.filter(v => !v.projectId || v.projectId === projectId);
    try {
      const raw = localStorage.getItem(VERSIONS_KEY) || '[]';
      const items = JSON.parse(raw);
      const all = Array.isArray(items) ? items : [];
      return all.filter(v => !v.projectId || v.projectId === projectId);
    } catch { return []; }
  }

  async function save(name, { silent = false } = {}) {
    try {
      const item = snapshot(crypto.randomUUID());
      if (!item) throw new Error('Snapshot unavailable');
      const saved = await window.CASUAL_DOCS.whenSaved(item.nativeKey);
      if (saved === false) throw new Error('Native document persistence failed');

      // Persist full version record to IndexedDB
      item.projectId = getActiveProjectId();
      item.name = name || `Version ${(await loadVersionsCache()).filter(v => v.projectId === item.projectId).length + 1}`;
      const library = await DraftStore.run({version: item});
      versionsCache = library.versions;

      renderVersionList();
      if (!silent) showToast(`Saved “${item.name}”`, 'success');
      return item;
    } catch {
      showToast('Could not save a checkpoint. Free browser storage or download a Word copy.', 'error');
      return null;
    }
  }

  async function restore(id) {
    const all = await loadVersionsCache();
    const version = all.find(v => v.id === id);
    if (!version || !confirm(`Restore “${version.name}”?`)) return;
    if (CASUAL_DOCS_AVAILABLE() && !await save('Before restoring version', { silent: true })) return;
    await openSnapshot(version, true);
    showToast(`Opening “${version.name}”`, 'info');
  }

  function renderVersionList() {
    const region = document.getElementById('versionsList');
    if (!region) return;
    region.replaceChildren();
    const versions = getVersions();
    if (!versions.length) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';
      empty.innerHTML = '<strong>No snapshots yet</strong><span>Save a version milestone before major edits. Autosave runs separately in the background.</span>';
      region.append(empty);
      return;
    }
    for (const item of versions) {
      const row = document.createElement('div');
      row.className = 'version-item version-timeline-item';
      row.setAttribute('role', 'listitem');
      const button = document.createElement('button');
      button.className = 'btn btn-ghost btn-xs version-title-btn';
      button.type = 'button';
      button.textContent = item.name;
      button.title = new Date(item.timestamp).toLocaleString();
      button.onclick = () => restore(item.id);

      const stamp = document.createElement('span');
      stamp.className = 'version-stamp';
      stamp.textContent = item.timestamp ? new Date(item.timestamp).toLocaleString() : 'Saved locally';
      row.append(button, stamp);
      region.append(row);
    }
  }

  return {
    init: () => {
      renderVersionList();
      loadProjectsCache().then(renderVersionList).catch(() => indicator('recovery'));
    }, autosave, recoverAutosave, getActiveProjectId, setActiveProjectId, researchSnapshot,
    save, getVersions, restore, openingDocument, loadedDocument, markDirty, isDirty: () => dirty,
    // Expose cache loaders for app.js
    loadProjectsCache, loadVersionsCache,
  };
})();
window.VERSIONS = VERSIONS;
