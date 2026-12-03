/**
 * versions.js — Version Control System
 * AI Research Workspace
 */

const VERSIONS = (() => {
  const STORAGE_KEY = 'researchai_versions';
  const AUTOSAVE_KEY = 'researchai_autosave';
  let versions = [];

  // ── Load ─────────────────────────────────────────────────────
  function init() {
    try {
      versions = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
      renderVersionList();
    } catch { versions = []; }
  }

  // ── Autosave ─────────────────────────────────────────────────
  let dirty = false;

  function markDirty() {
    dirty = true;
    updateSaveIndicator('unsaved');
  }

  function isDirty() { return dirty; }

  function autosave() {
    try {
      const content = EDITOR.getContent();
      const docName = document.getElementById('docName')?.textContent?.trim() || 'Untitled Research Paper';
      const snapshot = {
        id: 'autosave',
        name: 'Autosave',
        docName,
        content,
        templateId: (window.APP && APP.getActiveTemplateId) ? APP.getActiveTemplateId() : 'general',
        layoutConfig: (window.APP && APP.getLayoutConfig) ? APP.getLayoutConfig() : null,
        format: document.getElementById('formatSelect')?.value || 'ieee',
        timestamp: Date.now(),
        wordCount: EDITOR.updateWordCount()
      };
      localStorage.setItem(AUTOSAVE_KEY, JSON.stringify(snapshot));
      dirty = false;
      updateSaveIndicator('saved');
    } catch { /* storage might be full */ }
  }

  function recoverAutosave() {
    try {
      const raw = localStorage.getItem(AUTOSAVE_KEY);
      if (!raw) return false;
      const snap = JSON.parse(raw);
      if (!snap || !snap.content || !snap.content.trim()) return false;
      EDITOR.setRawHTML(snap.content, { recordUndo: false });
      const docName = document.getElementById('docName');
      if (docName && snap.docName) docName.textContent = snap.docName;
      const sel = document.getElementById('formatSelect');
      if (sel && snap.format) sel.value = snap.format;
      if (snap.layoutConfig && window.APP && APP.applyLayoutConfig) {
        APP.applyLayoutConfig(snap.layoutConfig, snap.templateId);
      }
      dirty = false;
      updateSaveIndicator('saved');
      return true;
    } catch {
      return false;
    }
  }

  function updateSaveIndicator(state) {
    const wrap = document.getElementById('autosaveStatus');
    if (!wrap) return;
    const dot = wrap.querySelector('.ws-autosave-dot');
    const span = wrap.querySelector('span');
    if (!span) return;
    if (state === 'saving') {
      if (dot) dot.style.background = 'var(--col-warning)';
      span.textContent = 'Saving…';
    } else if (state === 'unsaved') {
      if (dot) dot.style.background = 'var(--col-warning)';
      span.textContent = 'Unsaved changes';
    } else if (state === 'saved') {
      if (dot) dot.style.background = 'var(--col-success)';
      span.textContent = 'Saved';
    }
  }

  // ── Save named version ────────────────────────────────────────
  function save(name) {
    const content = EDITOR.getContent();
    const docName = document.getElementById('docName')?.textContent?.trim() || 'Untitled';
    const version = {
      id: Date.now().toString(),
      name: name || `Version ${versions.length + 1}`,
      docName,
      content,
      timestamp: Date.now(),
      wordCount: EDITOR.updateWordCount(),
      templateId: (window.APP && APP.getActiveTemplateId) ? APP.getActiveTemplateId() : 'general',
      layoutConfig: (window.APP && APP.getLayoutConfig) ? APP.getLayoutConfig() : null,
      format: document.getElementById('formatSelect')?.value || 'ieee'
    };
    versions.unshift(version);
    if (versions.length > 20) versions.pop();
    localStorage.setItem(STORAGE_KEY, JSON.stringify(versions));
    renderVersionList();
    showToast(`✅ Saved: ${version.name}`, 'success');
    return version;
  }

  // ── Restore version ───────────────────────────────────────────
  function restore(id) {
    const version = versions.find(v => v.id === id);
    if (!version) return;
    if (!confirm(`Restore "${version.name}"? Your current content will be replaced.`)) return;

    EDITOR.setRawHTML(version.content);
    const docName = document.getElementById('docName');
    if (docName) docName.textContent = version.docName;
    if (version.format) {
      const sel = document.getElementById('formatSelect');
      if (sel) sel.value = version.format;
    }
    if (version.layoutConfig && window.APP && APP.applyLayoutConfig) {
      APP.applyLayoutConfig(version.layoutConfig, version.templateId);
    }
    autosave();
    showToast(`✅ Restored: ${version.name}`, 'success');
    renderVersionList();
  }

  // ── Delete version ────────────────────────────────────────────
  function remove(id) {
    versions = versions.filter(v => v.id !== id);
    localStorage.setItem(STORAGE_KEY, JSON.stringify(versions));
    renderVersionList();
  }

  // ── Render list ───────────────────────────────────────────────
  function renderVersionList() {
    const container = document.getElementById('versionsList');
    if (!container) return;
    container.innerHTML = '';

    if (versions.length === 0) {
      container.innerHTML = '<div style="padding:8px;font-size:12px;color:var(--col-text-muted);text-align:center;">No saved versions yet.</div>';
      return;
    }

    versions.forEach((v, idx) => {
      const item = document.createElement('div');
      item.className = `version-item ${idx === 0 ? 'current' : ''}`;
      item.setAttribute('role', 'listitem');

      const date = new Date(v.timestamp);
      const timeStr = formatRelativeTime(date);

      item.innerHTML = `
        <div class="version-dot"></div>
        <div class="version-name truncate">${escapeHtml(v.name)}</div>
        <div class="version-date">${timeStr}</div>`;

      // Restore button on hover
      item.title = `${v.wordCount || 0} words · Click to restore`;
      item.onclick = () => restore(v.id);

      // Delete button
      const del = document.createElement('button');
      del.style.cssText = 'background:none;border:none;cursor:pointer;font-size:12px;color:var(--col-text-light);opacity:0;transition:opacity 0.2s;padding:0 2px;';
      del.textContent = '✕';
      del.title = 'Delete version';
      del.onclick = (e) => { e.stopPropagation(); remove(v.id); };
      item.appendChild(del);

      item.addEventListener('mouseenter', () => del.style.opacity = '1');
      item.addEventListener('mouseleave', () => del.style.opacity = '0');

      container.appendChild(item);
    });
  }

  function formatRelativeTime(date) {
    const now = Date.now();
    const diff = now - date.getTime();
    const mins = Math.floor(diff / 60000);
    const hours = Math.floor(diff / 3600000);
    const days = Math.floor(diff / 86400000);

    if (mins < 1) return 'Just now';
    if (mins < 60) return `${mins}m ago`;
    if (hours < 24) return `${hours}h ago`;
    if (days < 7) return `${days}d ago`;
    return date.toLocaleDateString();
  }

  function getVersions() { return versions; }
  function getLatest() { return versions[0] || null; }

  return {
    init, autosave, recoverAutosave, markDirty, isDirty,
    save, restore, remove, renderVersionList, getVersions, getLatest
  };
})();
window.VERSIONS = VERSIONS;
