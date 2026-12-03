/**
 * app.js — Core Application Logic & State Management
 * ResearchAI — Document-First Research Workspace
 */

/* ── Global Utilities ─────────────────────────────────────────── */
function showToast(message, type = 'info') {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = message;
  toast.className = `visible toast-${type}`;
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { toast.className = ''; }, 3800);
}

function showLoading(title = 'Processing…') {
  const overlay = document.getElementById('loadingOverlay');
  if (overlay) overlay.classList.add('active');
  const titleEl = document.getElementById('loadingTitle');
  if (titleEl) titleEl.textContent = title;
  setLoadingProgress(0);
}

function hideLoading() {
  const overlay = document.getElementById('loadingOverlay');
  if (overlay) overlay.classList.remove('active');
}

function setLoadingProgress(pct) {
  const fill = document.getElementById('loadingProgress');
  if (fill) fill.style.width = Math.min(100, pct) + '%';
}

function setLoadingMsg(msg) {
  const el = document.getElementById('loadingMsg');
  if (el) el.textContent = msg;
}

function escapeHtml(str) {
  if (typeof str !== 'string') return '';
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* ── Main App Controller ──────────────────────────────────────── */
const APP = (() => {
  let rawDocText = '';
  let templatesCache = [];
  let activeTemplateId = 'ieee';
  let currentLayoutConfig = null;

  // Source-preserving structuring state
  let currentBlocks = [];
  let currentBlockMap = {};
  let currentAssignments = {};
  let currentUnassignedIds = [];
  let currentDuplicates = [];
  let currentMissingSections = [];
  let activeTraceBlockId = '';

  let selectedParaText = '';
  let loadingMsgTimer = null;

  const LOADING_MESSAGES = [
    'Splitting source notes into verifiable blocks…',
    'Preserving original filenames and page numbers…',
    'Classifying source blocks into template sections…',
    'Checking missing sections and unassigned content…',
    'Assembling document with deterministic layout…',
  ];

  function startLoadingMessages() {
    let idx = 0;
    setLoadingMsg(LOADING_MESSAGES[0]);
    clearInterval(loadingMsgTimer);
    loadingMsgTimer = setInterval(() => {
      idx = (idx + 1) % LOADING_MESSAGES.length;
      setLoadingMsg(LOADING_MESSAGES[idx]);
    }, 2200);
  }

  function stopLoadingMessages() {
    clearInterval(loadingMsgTimer);
    loadingMsgTimer = null;
  }

  // ── Initialization ─────────────────────────────────────────────
  async function init() {
    if (window.EDITOR) EDITOR.init();
    if (window.UPLOAD) UPLOAD.init();
    if (window.VERSIONS) VERSIONS.init();
    if (window.TREE) TREE.renderDefault();

    bindWorkspaceEvents();
    checkHealth();
    await fetchTemplates();

    const params = new URLSearchParams(window.location.search);
    const mode = params.get('mode') || '';
    const templateParam = params.get('template') || '';
    const start = params.get('start') || '';

    if (mode === 'blank') {
      const targetTpl = templateParam || 'custom_blank';
      await applyTemplateById(targetTpl, { insertSkeleton: Boolean(templateParam && templateParam !== 'custom_blank'), silent: true });
      if (!templateParam || templateParam === 'custom_blank') {
        const docName = document.getElementById('docName');
        if (docName) docName.textContent = 'Untitled Document';
        showToast('Blank document ready (offline-capable)', 'success');
      }
    } else if (mode === 'structure' || start === 'upload') {
      if (templateParam) {
        await applyTemplateById(templateParam, { insertSkeleton: false, silent: true });
      }
      openSourcesAndStructure({ focusUpload: true });
      showToast('Upload notes or click "Paste Unstructured Notes" to classify into a template.', 'info');
    } else if (mode === 'import') {
      openSourcesAndStructure({ focusUpload: false });
      showToast('Click "Import Paper to Edit" in Sources (or File → Import) to load an existing document.', 'info');
    } else if (start === 'paste') {
      openSourcesAndStructure({ focusUpload: false });
      openPasteNotesModal();
    } else if (start.startsWith('template-')) {
      const tplId = start.replace('template-', '');
      await applyTemplateById(tplId, { insertSkeleton: true, silent: false });
    } else if (start.startsWith('project-')) {
      loadProject(start.replace('project-', ''));
    } else if (window.VERSIONS) {
      const recovered = VERSIONS.recoverAutosave();
      if (recovered) {
        syncActionButtons(Boolean(EDITOR && EDITOR.getText().trim()));
      } else {
        await applyTemplateById('ieee', { insertSkeleton: false, silent: true });
      }
    }

    syncActionButtons(Boolean((EDITOR && EDITOR.getText().trim()) || rawDocText.trim() || currentBlocks.length));
  }

  function bindWorkspaceEvents() {
    window.addEventListener('beforeunload', (e) => {
      if (window.VERSIONS && VERSIONS.isDirty()) {
        VERSIONS.autosave();
        e.preventDefault();
        e.returnValue = '';
      }
    });
    window.addEventListener('pagehide', () => {
      if (window.VERSIONS && VERSIONS.isDirty()) VERSIONS.autosave();
    });

    document.addEventListener('keydown', globalKeydown);

    document.addEventListener('click', (e) => {
      const popover = document.getElementById('aiPopover');
      if (popover && !popover.contains(e.target)) {
        popover.classList.add('hidden');
      }
      const menubar = document.getElementById('wsMenubar');
      if (menubar && !menubar.contains(e.target)) {
        closeMenus();
      }
    });

    const docName = document.getElementById('docName');
    if (docName) {
      docName.addEventListener('blur', () => {
        if (window.VERSIONS) VERSIONS.autosave();
      });
    }

    const importInput = document.getElementById('importDocInput');
    if (importInput) {
      importInput.addEventListener('change', (e) => {
        const file = e.target.files?.[0];
        if (file) handleImportDocument(file);
        importInput.value = '';
      });
    }

    const eqInput = document.getElementById('equationInput');
    if (eqInput) {
      eqInput.addEventListener('input', () => {
        const preview = document.getElementById('equationPreview');
        if (preview) preview.textContent = eqInput.value ? `[ ${eqInput.value} ]` : '';
      });
    }

    const editorContent = document.getElementById('editorContent');
    if (editorContent) {
      editorContent.addEventListener('mouseup', showFloatingAiButton);
      editorContent.addEventListener('keyup', (e) => {
        if (e.shiftKey) showFloatingAiButton();
      });
      editorContent.addEventListener('click', (e) => {
        const popover = document.getElementById('aiPopover');
        if (popover && !popover.contains(e.target)) popover.classList.add('hidden');
        handleTraceClick(e.target);
      });
      editorContent.addEventListener('focus', () => {
        if (!editorContent.textContent.trim() && !editorContent.querySelector('img, table, hr, pre, .page-break')) {
          editorContent.innerHTML = '';
        }
      });
    }

    const templateSel = document.getElementById('templateSelect');
    if (templateSel) {
      templateSel.addEventListener('change', () => {
        const id = templateSel.value;
        activeTemplateId = id;
        const tpl = getSelectedTemplate();
        if (tpl) {
          renderTemplateMeta(tpl);
          renderCitationRuleBox(tpl);
          if (window.TREE) TREE.renderTemplateSections(tpl, currentAssignments);
          renderMissingSections(computeMissingSections(tpl, currentAssignments));
        }
      });
    }

    const formatSel = document.getElementById('formatSelect');
    if (formatSel) {
      formatSel.addEventListener('change', () => {
        showToast(`Citation format preference: ${formatSel.value.toUpperCase()}`);
      });
    }
  }

  function openSourcesAndStructure({ focusUpload = false } = {}) {
    const shell = document.getElementById('workspaceShell');
    if (shell) shell.classList.remove('left-collapsed', 'right-collapsed');
    const sourcesTab = document.getElementById('tab-sources');
    if (sourcesTab) switchLeftTab(sourcesTab);
    switchRightTabByName('structure');
    if (window.innerWidth <= 768) toggleMobilePanel('left', true);
    if (focusUpload) {
      const zone = document.getElementById('sidebarUploadZone');
      if (zone) {
        zone.scrollIntoView({ behavior: 'smooth', block: 'center' });
        zone.classList.add('dragover');
        setTimeout(() => zone.classList.remove('dragover'), 1800);
      }
    }
  }

  function globalKeydown(e) {
    if (e.key === 'Escape') {
      document.querySelectorAll('.modal-backdrop.open').forEach(m => m.classList.remove('open'));
      closeAiPopover();
      closeMenus();
      closeMobilePanels();
      if (window.EDITOR) EDITOR.closeFindBar();
    }
  }

  // ── Menu Bar & Collapsible Sidebars ────────────────────────────
  function toggleMenu(menuId, triggerEl) {
    const group = document.getElementById(menuId) || triggerEl?.closest('.menu-group');
    if (!group) return;
    const wasOpen = group.classList.contains('open');
    closeMenus();
    if (!wasOpen) group.classList.add('open');
  }

  function closeMenus() {
    document.querySelectorAll('.menu-group.open').forEach(g => g.classList.remove('open'));
  }

  function toggleSidebar(side) {
    const shell = document.getElementById('workspaceShell');
    if (!shell) return;
    if (side === 'left') {
      const collapsed = shell.classList.toggle('left-collapsed');
      document.getElementById('toggleLeftSidebarBtn')?.setAttribute('aria-expanded', String(!collapsed));
    } else if (side === 'right') {
      const collapsed = shell.classList.toggle('right-collapsed');
      document.getElementById('toggleRightSidebarBtn')?.setAttribute('aria-expanded', String(!collapsed));
    }
  }

  function switchToExportPanel() {
    const shell = document.getElementById('workspaceShell');
    if (shell) shell.classList.remove('right-collapsed');
    switchRightTabByName('export');
    if (window.innerWidth <= 768) toggleMobilePanel('right', true);
  }

  function openPageSetupModal() {
    const shell = document.getElementById('workspaceShell');
    if (shell) shell.classList.remove('right-collapsed');
    switchRightTabByName('format');
    if (window.innerWidth <= 768) toggleMobilePanel('right', true);
  }

  function openHelpModal() {
    document.getElementById('helpModal')?.classList.add('open');
  }

  function showWordCountToast() {
    const text = EDITOR ? EDITOR.getText().trim() : '';
    const words = text ? text.split(/\s+/).length : 0;
    const chars = text.length;
    showToast(`Word count: ${words.toLocaleString()} words · ${chars.toLocaleString()} characters`, 'info');
  }

  // ── Health Check ───────────────────────────────────────────────
  async function fetchHealthWithTimeout(timeoutMs = 10000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const r = await fetch('/api/health', { signal: controller.signal });
      const data = await r.json();
      return { ok: r.ok, data };
    } finally {
      clearTimeout(timer);
    }
  }

  async function checkHealth() {
    const dot = document.getElementById('wsStatusDot');
    const text = document.getElementById('wsStatusText');
    try {
      const { ok, data } = await fetchHealthWithTimeout(10000);
      if (ok && data.status === 'ok') {
        if (dot) dot.className = 'ws-status-dot';
        if (text) text.textContent = data.model || 'Ready';
      } else {
        if (dot) dot.className = 'ws-status-dot error';
        if (text) text.textContent = data.configured === false ? 'Editor Only (No API Key)' : 'API Error';
      }
    } catch {
      if (dot) dot.className = 'ws-status-dot error';
      if (text) text.textContent = 'Offline Editor';
    }
  }

  function syncActionButtons(hasEditorText = false) {
    const hasContent = Boolean(hasEditorText || (rawDocText && rawDocText.trim()) || currentBlocks.length > 0);
    const structureBtn = document.getElementById('structureResearchBtn');
    if (structureBtn) structureBtn.disabled = false; // Allow click to guide user if empty
    const reassembleBtn = document.getElementById('reassembleBtn');
    if (reassembleBtn) reassembleBtn.disabled = currentBlocks.length === 0;
    return hasContent;
  }

  // ── Left & Right Sidebar Tabs ──────────────────────────────────
  function switchLeftTab(tabEl) {
    if (!tabEl) return;
    const panelId = tabEl.dataset.panel;
    document.querySelectorAll('.ws-tab').forEach(t => {
      t.classList.remove('active');
      t.setAttribute('aria-selected', 'false');
    });
    document.querySelectorAll('.ws-panel').forEach(p => p.classList.remove('active'));
    tabEl.classList.add('active');
    tabEl.setAttribute('aria-selected', 'true');
    document.getElementById(`panel-${panelId}`)?.classList.add('active');
  }

  function switchRightTab(tabEl) {
    if (!tabEl) return;
    const panelId = tabEl.dataset.rpanel;
    document.querySelectorAll('.ws-right-tab').forEach(t => {
      t.classList.remove('active');
      t.setAttribute('aria-selected', 'false');
    });
    document.querySelectorAll('.ws-right-panel').forEach(p => p.classList.remove('active'));
    tabEl.classList.add('active');
    tabEl.setAttribute('aria-selected', 'true');
    document.getElementById(`rpanel-${panelId}`)?.classList.add('active');
  }

  function switchRightTabByName(panelId) {
    const tab = document.querySelector(`.ws-right-tab[data-rpanel="${panelId}"]`);
    if (tab) switchRightTab(tab);
  }

  // ── Deterministic Template Library & Page Formatting ───────────
  async function fetchTemplates() {
    try {
      const r = await fetch('/api/templates');
      const data = await r.json();
      templatesCache = data.templates || [];
      populateTemplateSelect(templatesCache);
    } catch {
      templatesCache = [];
    }
    return templatesCache;
  }

  function populateTemplateSelect(templates) {
    const sel = document.getElementById('templateSelect');
    if (!sel) return;
    sel.innerHTML = '';
    templates.forEach(t => {
      const opt = document.createElement('option');
      opt.value = t.id;
      opt.textContent = `${t.icon || '📄'} ${t.name}`;
      sel.appendChild(opt);
    });
    if (templates.some(t => t.id === activeTemplateId)) {
      sel.value = activeTemplateId;
    } else if (templates.length > 0) {
      activeTemplateId = templates[0].id;
      sel.value = activeTemplateId;
    }
    const tpl = getSelectedTemplate();
    if (tpl) {
      renderTemplateMeta(tpl);
      renderCitationRuleBox(tpl);
    }
  }

  function getSelectedTemplate() {
    return templatesCache.find(t => t.id === activeTemplateId) || templatesCache[0] || null;
  }

  function getActiveTemplateId() {
    return document.getElementById('templateSelect')?.value || activeTemplateId || 'ieee';
  }

  function renderTemplateMeta(tpl) {
    const box = document.getElementById('templateMetaBox');
    if (!box || !tpl) return;
    const cols = tpl.layout?.columns || 1;
    const pg = tpl.page?.size || 'A4';
    const font = tpl.typography?.font_family || 'Georgia, serif';
    const reqCount = (tpl.sections || []).filter(s => s.required).length;
    box.innerHTML = `
      <div><strong>${escapeHtml(tpl.name)}</strong></div>
      <div style="margin-top:2px;">${escapeHtml(pg)} · ${cols}-col · ${escapeHtml(font.split(',')[0])} ${tpl.typography?.body_size_pt || 11}pt · ${tpl.sections?.length || 0} sections (${reqCount} req)</div>
      ${tpl.compliance_note ? `<div style="margin-top:4px;font-size:11px;color:var(--col-text-light);">${escapeHtml(tpl.compliance_note)}</div>` : ''}
    `;
  }

  function renderCitationRuleBox(tpl) {
    const box = document.getElementById('citationRuleBox');
    if (!box || !tpl) return;
    const cite = tpl.citation_style || {};
    box.innerHTML = `
      <div><strong>${escapeHtml(cite.name || 'Standard')}</strong></div>
      <div style="margin-top:4px;">In-text: <code>${escapeHtml(cite.in_text || '[1]')}</code></div>
      <div style="margin-top:2px;">Bibliography: ${escapeHtml(cite.bibliography || '')}</div>
    `;
    const formatSel = document.getElementById('formatSelect');
    if (formatSel && cite.id) {
      const optExists = Array.from(formatSel.options).some(o => o.value === cite.id);
      formatSel.value = optExists ? cite.id : 'general';
    }
  }

  async function applyTemplateById(templateId, { insertSkeleton = false, silent = false } = {}) {
    if (!templatesCache.length) await fetchTemplates();
    const tpl = templatesCache.find(t => t.id === templateId) || templatesCache[0];
    if (!tpl) return;

    activeTemplateId = tpl.id;
    const sel = document.getElementById('templateSelect');
    if (sel) sel.value = tpl.id;

    applyLayoutConfig(tpl, tpl.id);
    renderTemplateMeta(tpl);
    renderCitationRuleBox(tpl);

    if (insertSkeleton && window.EDITOR) {
      const titleText = document.getElementById('docName')?.textContent?.trim() || `${tpl.name} Draft`;
      const secsHtml = (tpl.sections || []).map(sec => {
        const tag = sec.required ? 'REQUIRED SECTION' : 'OPTIONAL SECTION';
        return `<h2 data-section-id="${escapeHtml(sec.id)}">${escapeHtml(sec.label)}</h2><p class="missing-section-placeholder"><em>[${tag}: ${escapeHtml(sec.label)} — ${escapeHtml(sec.description || 'Add content here.')}]</em></p>`;
      }).join('\n');
      EDITOR.setRawHTML(`<h1>${escapeHtml(titleText)}</h1>\n${secsHtml}`);
      const docName = document.getElementById('docName');
      if (docName && (!docName.textContent.trim() || docName.textContent.startsWith('Untitled'))) {
        docName.textContent = `${tpl.name} Draft`;
      }
    }

    if (window.TREE) TREE.renderTemplateSections(tpl, currentAssignments);
    renderMissingSections(computeMissingSections(tpl, currentAssignments));

    if (!silent) {
      showToast(`Template applied: ${tpl.name}`, 'success');
    }
  }

  function applySelectedTemplateLayout() {
    applyTemplateById(getActiveTemplateId(), { insertSkeleton: false, silent: false });
  }

  function insertSelectedTemplateSkeleton() {
    const existing = EDITOR ? EDITOR.getText().trim() : '';
    if (existing && !window.confirm('Replace current editor content with template section headings? Unsaved edits can still be undone or recovered via Version History.')) {
      return;
    }
    applyTemplateById(getActiveTemplateId(), { insertSkeleton: true, silent: false });
  }

  function applyLayoutConfig(cfg = {}, templateId = null) {
    if (!cfg) return;
    currentLayoutConfig = cfg;
    if (templateId) activeTemplateId = templateId;

    const p = cfg.page || {};
    const m = p.margins_mm || {};
    const l = cfg.layout || {};
    const hf = cfg.header_footer || {};

    const setVal = (id, val) => { const el = document.getElementById(id); if (el && val !== undefined) el.value = String(val); };
    const setChk = (id, val) => { const el = document.getElementById(id); if (el && val !== undefined) el.checked = Boolean(val); };

    setVal('pageSizeSelect', p.size || 'A4');
    setVal('columnLayoutSelect', String(l.columns || 1));
    setVal('marginTopInput', m.top ?? 25.4);
    setVal('marginBottomInput', m.bottom ?? 25.4);
    setVal('marginLeftInput', m.left ?? 25.4);
    setVal('marginRightInput', m.right ?? 25.4);
    setVal('paraSpacingInput', l.paragraph_spacing_pt ?? 6);
    setVal('headerTextInput', hf.header_text || '');
    setVal('footerTextInput', hf.footer_text || '');
    setChk('showHeaderChk', hf.show_header !== false);
    setChk('showPageNumsChk', hf.show_page_numbers !== false);

    syncPageVisualChrome(cfg);
    if (window.EDITOR && EDITOR.applyLayoutConfig) {
      EDITOR.applyLayoutConfig(cfg);
    }
  }

  function getLayoutConfig() {
    const base = currentLayoutConfig || getSelectedTemplate() || {};
    const pageSize = document.getElementById('pageSizeSelect')?.value || base.page?.size || 'A4';
    const isLetter = pageSize === 'Letter';
    const cols = parseInt(document.getElementById('columnLayoutSelect')?.value || base.layout?.columns || '1', 10);
    const num = (id, fallback) => {
      const v = parseFloat(document.getElementById(id)?.value);
      return Number.isFinite(v) ? v : fallback;
    };
    const showHeader = document.getElementById('showHeaderChk')?.checked ?? true;
    const showPg = document.getElementById('showPageNumsChk')?.checked ?? true;
    const headerText = document.getElementById('headerTextInput')?.value ?? '';
    const footerText = document.getElementById('footerTextInput')?.value ?? '';
    const fontSel = document.getElementById('fontFamilySelect')?.value || base.typography?.font_family || 'Georgia, serif';
    const sizeStr = document.getElementById('fontSizeSelect')?.value || `${base.typography?.body_size_pt || 11}pt`;
    const bodyPt = parseFloat(sizeStr) || 11;
    const lineSpacing = parseFloat(document.getElementById('lineSpacingSelect')?.value || base.typography?.line_spacing || '1.5');

    return {
      page: {
        size: pageSize,
        width_mm: isLetter ? 215.9 : 210,
        height_mm: isLetter ? 279.4 : 297,
        margins_mm: {
          top: num('marginTopInput', 25.4),
          bottom: num('marginBottomInput', 25.4),
          left: num('marginLeftInput', 25.4),
          right: num('marginRightInput', 25.4),
        },
      },
      typography: {
        font_family: fontSel,
        body_size_pt: bodyPt,
        line_spacing: Number.isFinite(lineSpacing) ? lineSpacing : 1.5,
      },
      layout: {
        columns: cols === 2 ? 2 : 1,
        column_gap_mm: base.layout?.column_gap_mm ?? 6.35,
        paragraph_spacing_pt: num('paraSpacingInput', 6),
      },
      header_footer: {
        show_header: showHeader,
        show_page_numbers: showPg,
        header_text: headerText,
        footer_text: footerText,
        page_number_position: base.header_footer?.page_number_position || 'bottom-center',
      },
    };
  }

  function updateFormattingSettings() {
    const cfg = getLayoutConfig();
    currentLayoutConfig = cfg;
    syncPageVisualChrome(cfg);
    if (window.EDITOR && EDITOR.applyLayoutConfig) {
      EDITOR.applyLayoutConfig(cfg);
    }
  }

  function setColumns(cols) {
    const sel = document.getElementById('columnLayoutSelect');
    if (sel) sel.value = String(cols === 2 ? 2 : 1);
    updateFormattingSettings();
    showToast(`Page layout set to ${cols === 2 ? 'Two-Column' : 'Single-Column'}`);
  }

  function syncPageVisualChrome(cfg) {
    const hf = cfg.header_footer || {};
    const p = cfg.page || {};
    const l = cfg.layout || {};
    const hdrBar = document.getElementById('pageHeaderBar');
    const hdrLeft = document.getElementById('headerLeft');
    const hdrRight = document.getElementById('headerRight');
    const ftrBar = document.getElementById('pageFooterBar');
    const ftrLeft = document.getElementById('footerLeft');
    const ftrCenter = document.getElementById('footerCenter');

    if (hdrBar) hdrBar.style.display = hf.show_header === false ? 'none' : 'flex';
    if (hdrLeft && hf.header_text !== undefined) {
      hdrLeft.textContent = hf.header_text || document.getElementById('docName')?.textContent || 'ResearchAI Workspace';
    }
    if (hdrRight) hdrRight.textContent = `${p.size || 'A4'} · ${l.columns || 1}-col`;

    if (ftrLeft) ftrLeft.textContent = hf.footer_text || '';
    if (ftrCenter) ftrCenter.style.display = hf.show_page_numbers === false ? 'none' : '';
    if (ftrBar) {
      const hasAny = (hf.footer_text || '').trim() || hf.show_page_numbers !== false;
      ftrBar.style.display = hasAny ? 'flex' : 'none';
    }
  }

  // ── Mode A: Blank Document ─────────────────────────────────────
  function newBlankDocument() {
    closeMenus();
    if (window.VERSIONS && VERSIONS.isDirty() && EDITOR && EDITOR.getText().trim()) {
      if (!window.confirm('Start a new blank document? Unsaved changes will be cleared from the canvas (previous versions remain in Version History).')) {
        return;
      }
    }
    rawDocText = '';
    currentBlocks = [];
    currentBlockMap = {};
    currentAssignments = {};
    currentUnassignedIds = [];
    currentDuplicates = [];
    currentMissingSections = [];
    hideTraceBar();

    if (window.AI) AI.setDocumentContext('', null);
    if (window.EDITOR) EDITOR.setRawHTML('<p></p>');
    const docName = document.getElementById('docName');
    if (docName) docName.textContent = 'Untitled Document';

    applyTemplateById('custom_blank', { insertSkeleton: false, silent: true });
    renderMappingPanel();
    renderMissingSections([]);
    syncActionButtons(false);
    showToast('Opened new blank document', 'success');
  }

  // ── Mode C: Import Existing Document ───────────────────────────
  function triggerImportDocument() {
    closeMenus();
    document.getElementById('importDocInput')?.click();
  }

  async function handleImportDocument(file) {
    showLoading(`Importing ${file.name}…`);
    setLoadingProgress(30);
    setLoadingMsg('Preserving headings, lists, tables, and formatting without rewriting text…');

    const fd = new FormData();
    fd.append('file', file);

    try {
      const r = await fetch('/api/import-document', { method: 'POST', body: fd });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        throw new Error(data.error || `Import failed (HTTP ${r.status})`);
      }

      setLoadingProgress(85);
      if (window.EDITOR) {
        EDITOR.setRawHTML(data.html || '<p></p>');
      }
      const docName = document.getElementById('docName');
      if (docName && data.title) docName.textContent = data.title;

      currentBlocks = [];
      currentAssignments = {};
      setDocumentText(data.text || (EDITOR ? EDITOR.getText() : ''), []);
      if (window.VERSIONS) VERSIONS.autosave();
      hideLoading();

      const warnings = data.warnings || [];
      if (warnings.length > 0) {
        showImportWarningsModal(file.name, warnings);
      } else {
        showToast(`Imported "${file.name}" cleanly without modifying original text.`, 'success');
      }
    } catch (err) {
      hideLoading();
      showToast('Import failed: ' + err.message, 'error');
    }
  }

  function showImportWarningsModal(filename, warnings) {
    const titleEl = document.getElementById('importWarningsTitle');
    const listEl = document.getElementById('importWarningsList');
    if (titleEl) titleEl.textContent = `Import Notice — ${filename}`;
    if (listEl) {
      listEl.innerHTML = warnings.map(w => `<div style="padding:8px 10px;background:rgba(245,158,11,0.1);border-left:3px solid var(--col-warning);border-radius:var(--radius-sm);margin-bottom:8px;font-size:12.5px;">${escapeHtml(w)}</div>`).join('');
    }
    document.getElementById('importWarningsModal')?.classList.add('open');
  }

  // ── Document Text & Reference Tracking ─────────────────────────
  function setDocumentText(text, files = [], meta = null) {
    rawDocText = text || '';
    if (meta?.blocks) {
      currentBlocks = meta.blocks;
      currentBlockMap = {};
      currentBlocks.forEach(b => { currentBlockMap[b.id] = b; });
    }
    if (window.AI) {
      const sess = meta?.sessionId ? { sessionId: meta.sessionId, sessionToken: meta.sessionToken } : null;
      AI.setDocumentContext(rawDocText, sess);
    }
    updateReferencesPanel(rawDocText);
    syncActionButtons(Boolean(rawDocText.trim() || (EDITOR && EDITOR.getText().trim())));
  }

  function updateReferencesPanel(text) {
    const refsList = document.getElementById('refsList');
    if (!refsList || !text) return;
    const refs = extractReferences(text);
    if (refs.length > 0) {
      refsList.innerHTML = refs.slice(0, 30).map(r =>
        `<div class="ref-item"><div class="citation-ref">Detected Reference</div><div class="citation-text">${escapeHtml(r)}</div></div>`
      ).join('');
    }
  }

  function extractReferences(text) {
    const patterns = [
      /\[\d+\]\s+.+/g,
      /\[[\w,\s]+\d{4}\].+/g,
      /^\d+\.\s+.+(?:\(\d{4}\)|,\s*\d{4}).+/gm,
    ];
    const found = new Set();
    for (const p of patterns) {
      const matches = text.match(p) || [];
      matches.forEach(m => found.add(m.trim().slice(0, 220)));
    }
    return Array.from(found);
  }

  // ── Mode B: Source-Preserving Research Structuring ─────────────
  async function structureResearchContent() {
    const editorText = EDITOR ? EDITOR.getText().trim() : '';
    const uploadSess = window.UPLOAD ? UPLOAD.getSession() : {};
    const hasSession = Boolean(uploadSess?.sessionId);
    const noteText = (rawDocText && rawDocText.trim()) ? rawDocText : editorText;

    if (!hasSession && !noteText) {
      showToast('Upload files or paste research notes first before structuring.', 'error');
      openSourcesAndStructure({ focusUpload: true });
      return;
    }

    const templateId = getActiveTemplateId();
    const docTitle = document.getElementById('docName')?.textContent?.trim() || '';

    showLoading('Structuring your notes into template…');
    setLoadingProgress(20);
    startLoadingMessages();

    try {
      const payload = {
        template_id: templateId,
        title: docTitle && docTitle !== 'Untitled Document' && docTitle !== 'Untitled Research Paper' ? docTitle : '',
      };
      if (hasSession) {
        payload.session_id = uploadSess.sessionId;
      } else {
        payload.text = noteText;
      }

      const res = await AI.structureResearch(payload);
      setLoadingProgress(95);
      applyStructuringResult(res);
      stopLoadingMessages();
      hideLoading();

      const blockCount = (res.blocks || []).length;
      const unassignedCount = (res.unassigned_ids || []).length;
      const missingCount = (res.missing_sections || []).length;
      const batchNote = res.batch_count > 1 ? ` across ${res.batch_count} batches` : '';
      showToast(`Structured ${blockCount} source blocks${batchNote} · ${unassignedCount} unassigned · ${missingCount} missing sections`, 'success');
    } catch (err) {
      stopLoadingMessages();
      hideLoading();
      showToast('Structuring failed: ' + err.message, 'error');
    }
  }

  function applyStructuringResult(res) {
    if (!res) return;
    activeTemplateId = res.template_id || activeTemplateId;
    const sel = document.getElementById('templateSelect');
    if (sel) sel.value = activeTemplateId;

    currentBlocks = res.blocks || [];
    currentBlockMap = res.block_map || {};
    if (!Object.keys(currentBlockMap).length && currentBlocks.length) {
      currentBlocks.forEach(b => { currentBlockMap[b.id] = b; });
    }
    currentAssignments = res.assignments || {};
    currentUnassignedIds = res.unassigned_ids || [];
    currentDuplicates = Array.isArray(res.duplicates) ? res.duplicates : [];
    currentMissingSections = res.missing_sections || [];

    if (window.EDITOR) {
      EDITOR.setRawHTML(res.assembled_html || '<p></p>');
    }
    const docName = document.getElementById('docName');
    if (docName && res.title) docName.textContent = res.title;

    if (res.template) {
      applyLayoutConfig(res.template, activeTemplateId);
      renderTemplateMeta(res.template);
      renderCitationRuleBox(res.template);
      if (window.TREE) TREE.renderTemplateSections(res.template, currentAssignments);
    }

    renderMissingSections(currentMissingSections);
    renderMappingPanel();
    updateReferencesPanel((res.references || []).join('\n') || (EDITOR ? EDITOR.getText() : ''));
    if (window.VERSIONS) VERSIONS.autosave();
    syncActionButtons(true);

    if (currentUnassignedIds.length > 0 || currentDuplicates.length > 0) {
      switchRightTabByName('mapping');
    }
  }

  function computeMissingSections(tpl, assignments) {
    if (!tpl || !tpl.sections) return [];
    return tpl.sections
      .filter(s => !(assignments[s.id] && assignments[s.id].length > 0))
      .map(s => ({ id: s.id, label: s.label, required: Boolean(s.required), description: s.description || '' }));
  }

  function renderMissingSections(missing) {
    const el = document.getElementById('missingSectionsList');
    if (!el) return;
    if (!missing || missing.length === 0) {
      el.innerHTML = '<div style="color:var(--col-success);font-size:12px;">All template sections have assigned content.</div>';
      return;
    }
    el.innerHTML = missing.map(m => `
      <div class="missing-sec-item" style="padding:7px 9px;border-radius:var(--radius-sm);background:var(--col-bg-2);border-left:3px solid ${m.required ? 'var(--col-warning)' : 'var(--col-border-strong)'};margin-bottom:6px;font-size:12px;cursor:pointer;"
           onclick="if(window.TREE) TREE.scrollToSection('${escapeHtml(m.id)}', null, '${escapeHtml(m.label)}')">
        <div style="font-weight:600;color:var(--col-text);">${escapeHtml(m.label)} <span style="font-size:10px;opacity:0.75;">(${m.required ? 'Required' : 'Optional'})</span></div>
        ${m.description ? `<div style="font-size:11px;color:var(--col-text-muted);margin-top:2px;">${escapeHtml(m.description)}</div>` : ''}
      </div>
    `).join('');
  }

  function renderMappingPanel() {
    const mapEl = document.getElementById('sourceMappingList');
    const unassignedEl = document.getElementById('unassignedBlocksList');
    const dupEl = document.getElementById('duplicateMappingAlert');
    const reassembleBtn = document.getElementById('reassembleBtn');
    const tpl = getSelectedTemplate();
    const sections = tpl?.sections || [];

    if (reassembleBtn) reassembleBtn.disabled = currentBlocks.length === 0;

    // Duplicates alert
    const dupEntries = Array.isArray(currentDuplicates) ? currentDuplicates : [];
    if (dupEl) {
      if (dupEntries.length > 0) {
        dupEl.classList.remove('hidden');
        dupEl.innerHTML = `<strong>Duplicate assignments detected:</strong> ${dupEntries.map(d => `<code>${escapeHtml(d.block_id || '')}</code> → ${(d.section_ids || []).map(s => escapeHtml(s)).join(', ')}`).join('; ')}. Adjust dropdowns below and click Reassemble.`;
      } else {
        dupEl.classList.add('hidden');
        dupEl.innerHTML = '';
      }
    }

    if (!currentBlocks.length) {
      if (mapEl) mapEl.innerHTML = '<div style="font-size:12px;color:var(--col-text-muted);">No source blocks mapped yet. Upload or paste notes and click "Structure Research Content".</div>';
      if (unassignedEl) unassignedEl.innerHTML = '<div style="font-size:12px;color:var(--col-text-muted);">No unassigned blocks.</div>';
      return;
    }

    // Build reverse map blockId -> [sectionIds]
    const blockToSections = {};
    Object.entries(currentAssignments).forEach(([secId, ids]) => {
      (ids || []).forEach(bid => {
        if (!blockToSections[bid]) blockToSections[bid] = [];
        if (!blockToSections[bid].includes(secId)) blockToSections[bid].push(secId);
      });
    });

    const sectionOptions = (selectedSec) => {
      const opts = [`<option value="__unassigned__"${!selectedSec ? ' selected' : ''}>— Unassigned —</option>`];
      sections.forEach(s => {
        opts.push(`<option value="${escapeHtml(s.id)}"${s.id === selectedSec ? ' selected' : ''}>${escapeHtml(s.label)}</option>`);
      });
      return opts.join('');
    };

    const assignedBlocks = currentBlocks.filter(b => (blockToSections[b.id] || []).length > 0);
    if (mapEl) {
      if (!assignedBlocks.length) {
        mapEl.innerHTML = '<div style="font-size:12px;color:var(--col-text-muted);">No blocks currently assigned to template sections.</div>';
      } else {
        mapEl.innerHTML = assignedBlocks.map(b => {
          const secs = blockToSections[b.id] || [];
          const primarySec = secs[0] || '';
          const meta = `${b.filename || b.source_file || 'Notes'}${b.page ? ` · p.${b.page}` : ''}`;
          return `
            <div class="map-block-card" data-map-block-id="${escapeHtml(b.id)}" style="padding:8px;border:1px solid var(--col-border);border-radius:var(--radius-sm);margin-bottom:8px;background:var(--col-bg);">
              <div style="display:flex;justify-content:space-between;align-items:center;font-size:10.5px;color:var(--col-text-light);margin-bottom:4px;">
                <code>${escapeHtml(b.id)}</code>
                <span>${escapeHtml(meta)}</span>
              </div>
              <div style="font-size:12px;color:var(--col-text);margin-bottom:6px;line-height:1.45;">${escapeHtml((b.text || '').slice(0, 140))}${(b.text || '').length > 140 ? '…' : ''}</div>
              <select class="input" style="font-size:11.5px;padding:4px 6px;" onchange="APP.reassignBlock('${escapeHtml(b.id)}', this.value)" aria-label="Section for ${escapeHtml(b.id)}">
                ${sectionOptions(primarySec)}
              </select>
            </div>
          `;
        }).join('');
      }
    }

    if (unassignedEl) {
      const unIds = currentBlocks.map(b => b.id).filter(id => !(blockToSections[id] || []).length);
      currentUnassignedIds = unIds;
      if (!unIds.length) {
        unassignedEl.innerHTML = '<div style="font-size:12px;color:var(--col-text-muted);">All source blocks are assigned.</div>';
      } else {
        unassignedEl.innerHTML = unIds.map(bid => {
          const b = currentBlockMap[bid] || currentBlocks.find(x => x.id === bid) || { id: bid, text: '' };
          const meta = `${b.filename || b.source_file || 'Notes'}${b.page ? ` · p.${b.page}` : ''}`;
          return `
            <div class="map-block-card" data-map-block-id="${escapeHtml(bid)}" style="padding:8px;border:1px solid var(--col-warning);border-radius:var(--radius-sm);margin-bottom:8px;background:rgba(245,158,11,0.06);">
              <div style="display:flex;justify-content:space-between;font-size:10.5px;color:var(--col-text-light);margin-bottom:4px;">
                <code>${escapeHtml(bid)}</code><span>${escapeHtml(meta)}</span>
              </div>
              <div style="font-size:12px;color:var(--col-text);margin-bottom:6px;line-height:1.45;">${escapeHtml((b.text || '').slice(0, 160))}${(b.text || '').length > 160 ? '…' : ''}</div>
              <select class="input" style="font-size:11.5px;padding:4px 6px;" onchange="APP.reassignBlock('${escapeHtml(bid)}', this.value)" aria-label="Assign ${escapeHtml(bid)} to section">
                ${sectionOptions('')}
              </select>
            </div>
          `;
        }).join('');
      }
    }
  }

  function reassignBlock(blockId, newSectionId) {
    // Remove from every existing section first so duplicates are resolved cleanly
    Object.keys(currentAssignments).forEach(secId => {
      currentAssignments[secId] = (currentAssignments[secId] || []).filter(id => id !== blockId);
    });
    if (newSectionId && newSectionId !== '__unassigned__') {
      if (!currentAssignments[newSectionId]) currentAssignments[newSectionId] = [];
      currentAssignments[newSectionId].push(blockId);
    }

    // Recompute duplicate check
    const seen = {};
    const dupMap = {};
    Object.entries(currentAssignments).forEach(([secId, ids]) => {
      (ids || []).forEach(bid => {
        if (seen[bid]) {
          if (!dupMap[bid]) dupMap[bid] = [seen[bid]];
          dupMap[bid].push(secId);
        } else {
          seen[bid] = secId;
        }
      });
    });
    currentDuplicates = Object.entries(dupMap).map(([bid, secs]) => ({
      block_id: bid,
      section_ids: secs,
    }));

    const tpl = getSelectedTemplate();
    if (tpl) {
      if (window.TREE) TREE.renderTemplateSections(tpl, currentAssignments);
      renderMissingSections(computeMissingSections(tpl, currentAssignments));
    }
    renderMappingPanel();
    showToast('Updated section mapping — click "Reassemble" to update the document.', 'info');
  }

  async function reassembleFromMapping() {
    if (!currentBlocks.length) {
      showToast('No source blocks to reassemble', 'error');
      return;
    }
    showLoading('Reassembling document from source mapping…');
    try {
      const payload = {
        template_id: getActiveTemplateId(),
        blocks: currentBlocks,
        assignments: currentAssignments,
        title: document.getElementById('docName')?.textContent?.trim() || '',
      };
      const res = await AI.reassembleDocument(payload);
      applyStructuringResult(res);
      hideLoading();
      showToast('Document reassembled deterministically from your section mapping.', 'success');
    } catch (err) {
      hideLoading();
      showToast('Reassemble failed: ' + err.message, 'error');
    }
  }

  // ── Traceability Bar ───────────────────────────────────────────
  function handleTraceClick(targetEl) {
    const blockEl = targetEl?.closest?.('.structured-block[data-block-id]');
    if (!blockEl) return;
    const bid = blockEl.getAttribute('data-block-id') || '';
    const srcFile = blockEl.getAttribute('data-source') || blockEl.getAttribute('data-source-file') || 'Source Notes';
    const srcPage = blockEl.getAttribute('data-page') || blockEl.getAttribute('data-source-page');
    activeTraceBlockId = bid;

    const bar = document.getElementById('traceBar');
    const info = document.getElementById('traceBarInfo');
    if (info) {
      const blk = currentBlockMap[bid];
      const preview = (blk?.text || blockEl.textContent || '').trim().slice(0, 90);
      info.textContent = `Source: ${srcFile}${srcPage ? ` (p.${srcPage})` : ''} · Block ${bid} · "${preview}${preview.length >= 90 ? '…' : ''}"`;
    }
    if (bar) bar.classList.remove('hidden');
  }

  function inspectSelectedTraceBlock() {
    if (!activeTraceBlockId) return;
    const shell = document.getElementById('workspaceShell');
    if (shell) shell.classList.remove('right-collapsed');
    switchRightTabByName('mapping');
    if (window.innerWidth <= 768) toggleMobilePanel('right', true);

    setTimeout(() => {
      const card = document.querySelector(`[data-map-block-id="${CSS.escape(activeTraceBlockId)}"]`);
      if (card) {
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.style.outline = '2px solid var(--col-accent)';
        setTimeout(() => { card.style.outline = ''; }, 2000);
      }
    }, 60);
  }

  function hideTraceBar() {
    document.getElementById('traceBar')?.classList.add('hidden');
    activeTraceBlockId = '';
  }

  // ── Optional Review / Preview Popover (Opt-in Only) ────────────
  function showFloatingAiButton() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.toString().trim()) return;
    const selectedText = sel.toString().trim();
    if (selectedText.length < 15) return;

    selectedParaText = selectedText;
    if (window.EDITOR) EDITOR.saveSelection();

    const popover = document.getElementById('aiPopover');
    if (!popover) return;
    const range = sel.getRangeAt(0);
    const rect = range.getBoundingClientRect();

    popover.style.top = `${Math.min(window.innerHeight - 320, Math.max(10, rect.bottom + 8))}px`;
    popover.style.left = `${Math.max(10, Math.min(window.innerWidth - 240, rect.left))}px`;
    popover.classList.remove('hidden');
  }

  async function aiAction(action) {
    closeAiPopover();
    if (!selectedParaText) {
      showToast('Select some text in the editor first', 'error');
      return;
    }
    if (window.EDITOR) EDITOR.restoreSelection();
    const sectionName = detectSectionFromContext(selectedParaText);
    await AI.rewriteSection(selectedParaText, action, sectionName);
  }

  function closeAiPopover() {
    document.getElementById('aiPopover')?.classList.add('hidden');
  }

  function detectSectionFromContext(text) {
    const lower = text.toLowerCase();
    if (lower.includes('method') || lower.includes('procedure')) return 'Methodology';
    if (lower.includes('result') || lower.includes('accuracy') || lower.includes('performance')) return 'Results';
    if (lower.includes('discuss') || lower.includes('implication')) return 'Discussion';
    if (lower.includes('conclude') || lower.includes('conclusion')) return 'Conclusion';
    if (lower.includes('introduc') || lower.includes('background')) return 'Introduction';
    if (lower.includes('related') || lower.includes('literature')) return 'Literature Review';
    return 'section';
  }

  function applyAiResult() {
    const result = AI.getCurrentResult ? AI.getCurrentResult() : '';
    if (!result) { closeModal('aiResultModal'); return; }
    const mode = AI.getInsertMode ? AI.getInsertMode() : 'replace-selection';
    if (window.EDITOR) EDITOR.insertAiResult(result, mode);
    closeModal('aiResultModal');
    showToast('Approved suggestion applied to document.', 'success');
  }

  // Fallback handler if any legacy outline node triggers section scroll
  function generateSection(sectionId, sectionLabel) {
    if (window.TREE) TREE.scrollToSection(sectionId, null, sectionLabel);
  }

  // ── Secondary Tools: Chat, Quality Score, Citations ────────────
  async function quickChat(message) {
    switchRightTabByName('tools');
    const input = document.getElementById('chatInput');
    if (input) input.value = message;
    await sendChat();
  }

  async function sendChat() {
    const input = document.getElementById('chatInput');
    if (!input) return;
    const message = input.value.trim();
    if (!message) return;
    input.value = '';
    input.style.height = 'auto';
    await AI.sendChat(message);
  }

  function chatKeydown(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendChat();
    }
    const input = document.getElementById('chatInput');
    if (input) {
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 120) + 'px';
    }
  }

  async function scoreDocument() {
    const text = EDITOR ? EDITOR.getText() : '';
    if (!text.trim()) {
      showToast('Add or structure document content first', 'error');
      return;
    }
    switchRightTabByName('tools');
    const scoreContent = document.getElementById('scoreContent');
    if (scoreContent) scoreContent.classList.remove('hidden');
    showToast('Analyzing draft quality…', 'info');

    try {
      const score = await AI.getQualityScore(text);
      renderQualityScore(score);
      showToast('Quality analysis complete', 'success');
    } catch (err) {
      showToast('Review error: ' + err.message, 'error');
    }
  }

  function renderQualityScore(data) {
    const overall = data.overall || data.score || 0;
    const ring = document.getElementById('scoreRing');
    if (ring) ring.style.setProperty('--score', overall);
    const setText = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    setText('scoreVal', overall);
    setText('scoreGrade', data.grade || getGrade(overall));
    setText('scoreReadiness', data.journal_readiness || '');
    setText('acceptanceChance', data.estimated_acceptance_chance || '');

    const barsEl = document.getElementById('scoreBars');
    if (barsEl && data.breakdown) {
      const bars = [
        { label: 'Structure', val: data.breakdown.structure_completeness, max: 15 },
        { label: 'Citations', val: data.breakdown.citation_quality, max: 10 },
        { label: 'Novelty', val: data.breakdown.novelty, max: 15 },
        { label: 'Grammar', val: data.breakdown.grammar_language, max: 10 },
        { label: 'Academic Tone', val: data.breakdown.academic_tone, max: 10 },
        { label: 'Methodology', val: data.breakdown.methodology, max: 15 },
        { label: 'Results', val: data.breakdown.result_clarity, max: 10 },
        { label: 'Flow', val: data.breakdown.logical_flow, max: 10 },
      ];
      barsEl.innerHTML = bars.map(b => `
        <div class="score-bar-item">
          <div class="score-bar-label"><span>${b.label}</span><span>${b.val || 0}/${b.max}</span></div>
          <div class="score-bar-track"><div class="score-bar-fill" style="width:${b.max > 0 ? ((b.val || 0) / b.max * 100) : 0}%;"></div></div>
        </div>`).join('');
    }

    const strengthsEl = document.getElementById('strengthsList');
    if (strengthsEl) {
      const strengths = data.strengths || data.feedback || [];
      strengthsEl.innerHTML = strengths.map(s => `<li class="feedback-item">${escapeHtml(s)}</li>`).join('');
    }

    const recsEl = document.getElementById('recommendationsList');
    if (recsEl) {
      const recs = data.recommendations || data.critical_issues?.map(i => ({ priority: 'High', action: i })) || [];
      recsEl.innerHTML = recs.map(r => {
        const prio = (r.priority || 'Medium').toLowerCase();
        return `<div class="rec-card ${escapeHtml(prio)}">
          <span class="rec-priority ${escapeHtml(prio)}">${escapeHtml(r.priority || 'Medium')}</span>
          <div class="rec-text">${escapeHtml(r.action || r)}${r.section ? ` <em style="color:var(--col-text-light);">(${escapeHtml(r.section)})</em>` : ''}</div>
        </div>`;
      }).join('');
    }
  }

  function getGrade(score) {
    if (score >= 90) return 'A+';
    if (score >= 85) return 'A';
    if (score >= 80) return 'B+';
    if (score >= 70) return 'B';
    if (score >= 60) return 'C';
    if (score >= 50) return 'D';
    return 'F';
  }

  async function convertCitations(type) {
    const text = EDITOR ? EDITOR.getText() : '';
    if (!text.trim()) { showToast('Nothing to convert yet', 'error'); return; }
    const actionMap = {
      'apa-ieee': 'convert_apa_ieee',
      'ieee-apa': 'convert_ieee_apa',
      'apa-nature': 'convert_apa_nature',
    };
    showToast('Preparing citation preview…', 'info');
    await AI.rewriteSection(text, actionMap[type] || 'convert_apa_ieee', 'References');
  }

  // ── Save Version Modal ─────────────────────────────────────────
  function saveVersion() {
    document.getElementById('saveVersionModal')?.classList.add('open');
    const input = document.getElementById('versionNameInput');
    if (input && window.VERSIONS) {
      const count = VERSIONS.getVersions().length;
      input.value = `Draft v${count + 1}`;
      setTimeout(() => input.select(), 80);
    }
  }

  function confirmSaveVersion() {
    const name = document.getElementById('versionNameInput')?.value?.trim() || '';
    if (window.VERSIONS) VERSIONS.save(name);
    closeModal('saveVersionModal');
  }

  // ── Paste Notes Modal (Mode B) ─────────────────────────────────
  function openPasteNotesModal() {
    closeMenus();
    const modal = document.getElementById('pasteNotesModal');
    const input = document.getElementById('pasteNotesInput');
    if (modal) modal.classList.add('open');
    if (input) setTimeout(() => input.focus(), 80);
  }

  async function confirmPasteNotes(runStructuring = false) {
    const input = document.getElementById('pasteNotesInput');
    const text = input?.value?.trim() || '';
    if (!text) {
      showToast('Please paste some research notes first', 'error');
      return;
    }

    if (window.EDITOR) EDITOR.setMarkdownContent(text);
    setDocumentText(text, [], null);
    if (window.VERSIONS) VERSIONS.autosave();
    closeModal('pasteNotesModal');
    if (input) input.value = '';

    if (runStructuring) {
      await structureResearchContent();
    } else {
      showToast('Notes loaded into editor', 'success');
    }
  }

  // ── Project Loader ─────────────────────────────────────────────
  function loadProject(projectId) {
    try {
      const saved = JSON.parse(localStorage.getItem('researchai_projects') || '[]');
      const found = saved.find(p => String(p.id) === String(projectId));
      if (found) {
        const docName = document.getElementById('docName');
        if (docName && found.title) docName.textContent = found.title;
        if (found.content && window.EDITOR) {
          EDITOR.setRawHTML(found.content);
          setDocumentText(EDITOR.getText(), []);
        }
        showToast(`Opened project: ${found.title}`, 'success');
        return;
      }
    } catch { /* ignore */ }

    const sampleDocs = {
      '1': { title: 'Deep Learning for Medical Imaging', tpl: 'ieee', body: '<h1>Deep Learning for Medical Imaging</h1><h2>Abstract</h2><p>Sample project draft. Upload or paste your notes to structure content.</p>' },
      '2': { title: 'Systematic Review: NLP in Education', tpl: 'apa', body: '<h1>Systematic Review: NLP in Education</h1><h2>Abstract</h2><p>Sample systematic review workspace draft.</p>' },
      '3': { title: 'CRISPR Gene Editing: A Survey', tpl: 'literature_review', body: '<h1>CRISPR Gene Editing: A Survey</h1><h2>Abstract</h2><p>Sample literature survey workspace draft.</p>' },
    };
    const sample = sampleDocs[String(projectId)];
    if (sample) {
      const docName = document.getElementById('docName');
      if (docName) docName.textContent = sample.title;
      if (window.EDITOR) EDITOR.setRawHTML(sample.body);
      setDocumentText(EDITOR ? EDITOR.getText() : '', []);
      applyTemplateById(sample.tpl, { insertSkeleton: false, silent: true });
      showToast(`Loaded project: ${sample.title}`, 'info');
    }
  }

  // ── Mobile Panel Drawers ───────────────────────────────────────
  function toggleMobilePanel(side, forceOpen = null) {
    const left = document.getElementById('wsLeftSidebar');
    const right = document.getElementById('wsRightSidebar');
    const backdrop = document.getElementById('wsDrawerBackdrop');
    const leftBtn = document.getElementById('mobileLeftBtn');
    const rightBtn = document.getElementById('mobileRightBtn');

    const target = side === 'left' ? left : right;
    const other = side === 'left' ? right : left;
    if (!target) return;

    const shouldOpen = forceOpen !== null ? forceOpen : !target.classList.contains('mobile-open');
    if (other) other.classList.remove('mobile-open');
    target.classList.toggle('mobile-open', shouldOpen);
    if (backdrop) backdrop.classList.toggle('open', shouldOpen);
    if (leftBtn) leftBtn.setAttribute('aria-expanded', String(side === 'left' && shouldOpen));
    if (rightBtn) rightBtn.setAttribute('aria-expanded', String(side === 'right' && shouldOpen));
  }

  function closeMobilePanels() {
    document.getElementById('wsLeftSidebar')?.classList.remove('mobile-open');
    document.getElementById('wsRightSidebar')?.classList.remove('mobile-open');
    document.getElementById('wsDrawerBackdrop')?.classList.remove('open');
    document.getElementById('mobileLeftBtn')?.setAttribute('aria-expanded', 'false');
    document.getElementById('mobileRightBtn')?.setAttribute('aria-expanded', 'false');
  }

  function closeModal(id) {
    document.getElementById(id)?.classList.remove('open');
  }

  // ── Homepage Utility ───────────────────────────────────────────
  function initHomePage() {
    checkHealthHome();
  }

  async function checkHealthHome() {
    const dot = document.getElementById('statusDot');
    const text = document.getElementById('statusText');
    try {
      const { ok, data } = await fetchHealthWithTimeout(10000);
      if (ok && data.status === 'ok') {
        if (dot) dot.className = 'ws-status-dot';
        if (text) text.textContent = data.model || 'Ready';
      } else {
        if (dot) dot.className = 'ws-status-dot error';
        if (text) text.textContent = data.configured === false ? 'Editor Ready (No API Key)' : 'API Error';
      }
    } catch {
      if (dot) dot.className = 'ws-status-dot error';
      if (text) text.textContent = 'Offline Editor';
    }
  }

  return {
    init,
    initHomePage,
    checkHealth,
    syncActionButtons,
    toggleMenu,
    closeMenus,
    toggleSidebar,
    switchLeftTab,
    switchRightTab,
    switchRightTabByName,
    switchToExportPanel,
    openPageSetupModal,
    openHelpModal,
    showWordCountToast,
    newBlankDocument,
    triggerImportDocument,
    applySelectedTemplateLayout,
    insertSelectedTemplateSkeleton,
    getActiveTemplateId,
    getLayoutConfig,
    applyLayoutConfig,
    updateFormattingSettings,
    setColumns,
    setDocumentText,
    structureResearchContent,
    reassignBlock,
    reassembleFromMapping,
    inspectSelectedTraceBlock,
    hideTraceBar,
    showFloatingAiButton,
    aiAction,
    closeAiPopover,
    applyAiResult,
    generateSection,
    quickChat,
    sendChat,
    chatKeydown,
    scoreDocument,
    convertCitations,
    loadTemplate: applyTemplateById,
    openPasteNotesModal,
    confirmPasteNotes,
    loadProject,
    toggleMobilePanel,
    closeMobilePanels,
    saveVersion,
    confirmSaveVersion,
    closeModal,
  };
})();
window.APP = APP;

/* ── Bootstrap on DOM ready ────────────────────────────────────── */
document.addEventListener('DOMContentLoaded', () => {
  const isWorkspace = !!document.getElementById('editorContent');
  const isHome = document.body.classList.contains('home-page');

  if (isWorkspace) {
    APP.init();
  } else if (isHome) {
    APP.initHomePage();
  }
});
