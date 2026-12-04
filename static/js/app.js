/**
 * app.js — Core Workspace Controller, Entry Modes & Structuring State
 * ResearchAI — Document-First Academic Workspace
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
  let samplesCache = [];
  let activeTemplateId = 'ieee';
  let currentLayoutConfig = null;
  let structuringMode = 'native'; // 'native' (default) | 'smart' | 'manual'
  let isStructuredSession = false;

  // Source-preserving structuring state
  let currentBlocks = [];
  let currentBlockMap = {};
  let currentAssignments = {};
  let currentUnassignedIds = [];
  let currentDuplicates = [];
  let currentMissingSections = [];
  let activeTraceBlockId = '';
  let draggedBlockId = '';

  let selectedParaText = '';
  let loadingMsgTimer = null;

  const LOADING_MESSAGES = [
    'Segmenting source documents into identifiable blocks…',
    'Preserving original filenames, page numbers, and order…',
    'Running section classification without altering source text…',
    'Checking unassigned and ambiguous blocks…',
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

  function setModeBadge(label) {
    const el = document.getElementById('statusModeBadge');
    if (el) el.textContent = label;
  }

  function setBlankModeVisibility(isBlank) {
    isStructuredSession = !isBlank;
    const treeBlock = document.getElementById('structureTreeBlock');
    const missingWrap = document.getElementById('missingSectionsWrap');
    if (treeBlock) treeBlock.classList.toggle('hidden', isBlank);
    if (missingWrap) missingWrap.classList.toggle('hidden', isBlank);
  }

  // ── Initialization ─────────────────────────────────────────────
  async function init() {
    if (window.EDITOR) EDITOR.init();
    if (window.UPLOAD) UPLOAD.init();
    if (window.VERSIONS) VERSIONS.init();
    if (window.TREE) TREE.renderDefault();
    if (window.AI_DOCK) AI_DOCK.init();

    closeMobilePanels();
    bindWorkspaceEvents();
    checkHealth();
    await fetchTemplates();

    const params = new URLSearchParams(window.location.search);
    const mode = params.get('mode') || '';
    const templateParam = params.get('template') || '';
    const start = params.get('start') || '';

    if (mode === 'structured') {
      // Loaded from Guided 3-step Workflow — keep sidebars collapsed by default cleanly
      let loadedPending = false;
      try {
        const raw = sessionStorage.getItem('researchai_pending_structured');
        if (raw) {
          sessionStorage.removeItem('researchai_pending_structured');
          const parsed = JSON.parse(raw);
          applyStructuringResult(parsed, { keepCollapsed: true });
          loadedPending = true;
        }
      } catch { /* ignore */ }
      if (!loadedPending) {
        setBlankModeVisibility(false);
        expandSidebar('right', true);
        switchRightTabByName('mapping');
      }
    } else if (mode === 'blank') {
      setBlankModeVisibility(true);
      setModeBadge('Blank Editor');
      const targetTpl = templateParam || 'custom_blank';
      await applyTemplateById(targetTpl, {
        insertSkeleton: Boolean(templateParam && templateParam !== 'custom_blank'),
        silent: true,
        isBlankFlow: !templateParam || templateParam === 'custom_blank',
      });
      if (!templateParam || templateParam === 'custom_blank') {
        const docName = document.getElementById('docName');
        if (docName) docName.textContent = 'Untitled Document';
      }
    } else if (mode === 'structure' || start === 'upload') {
      setBlankModeVisibility(false);
      setModeBadge('Structuring');
      if (templateParam) {
        await applyTemplateById(templateParam, { insertSkeleton: false, silent: true });
      }
      openSourcesAndStructure({ focusUpload: true });
      showToast('Upload notes, paste text, or load a sample dataset to structure.', 'info');
    } else if (mode === 'import') {
      setBlankModeVisibility(true);
      setModeBadge('Import Ready');
      openSourcesAndStructure({ focusUpload: false });
      switchLeftTab(document.getElementById('tab-sources'));
      showToast('Click "Import Paper to Edit" under Sources to load a DOCX, PDF, MD, or TXT document.', 'info');
    } else if (start === 'paste') {
      setBlankModeVisibility(false);
      openSourcesAndStructure({ focusUpload: false });
      openPasteNotesModal();
    } else if (start.startsWith('template-')) {
      setBlankModeVisibility(false);
      const tplId = start.replace('template-', '');
      await applyTemplateById(tplId, { insertSkeleton: true, silent: false });
    } else if (start.startsWith('project-')) {
      setBlankModeVisibility(true);
      loadProject(start.replace('project-', ''));
    } else {
      // Default workspace launch keeps sidebars collapsed cleanly
      const recovered = window.VERSIONS ? VERSIONS.recoverAutosave() : false;
      if (recovered && EDITOR && EDITOR.getText().trim()) {
        setBlankModeVisibility(true);
        setModeBadge('Recovered Draft');
      } else {
        setBlankModeVisibility(true);
        setModeBadge('Blank Editor');
        await applyTemplateById('custom_blank', { insertSkeleton: false, silent: true, isBlankFlow: true });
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
      const overflowWrap = document.querySelector('.toolbar-overflow-wrap');
      if (overflowWrap && !overflowWrap.contains(e.target)) {
        closeToolbarOverflow();
      }
    });

    const docName = document.getElementById('docName');
    if (docName) {
      docName.addEventListener('blur', () => {
        if (window.VERSIONS) VERSIONS.autosave();
        const hdrLeft = document.getElementById('headerLeft');
        if (hdrLeft && (!document.getElementById('headerTextInput')?.value?.trim())) {
          hdrLeft.textContent = docName.textContent.trim() || 'Untitled Document';
        }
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
        activeTemplateId = templateSel.value;
        const tpl = getSelectedTemplate();
        if (tpl) {
          renderTemplateMeta(tpl);
          renderCitationRuleBox(tpl);
          if (isStructuredSession && window.TREE) {
            TREE.renderTemplateSections(tpl, currentAssignments);
            renderMissingSections(computeMissingSections(tpl, currentAssignments));
          }
        }
      });
    }

    // Preserve text selection before toolbar dropdowns/menus/dock buttons steal focus
    document.querySelector('.ws-top-chrome')?.addEventListener('mousedown', (e) => {
      if (e.target.closest('button, select, .menu-trigger')) {
        if (window.EDITOR && EDITOR.saveSelection) EDITOR.saveSelection();
      }
    });
    document.querySelector('.editor-toolbar')?.addEventListener('mousedown', (e) => {
      if (e.target.closest('button, select, label')) {
        if (window.EDITOR && EDITOR.saveSelection) EDITOR.saveSelection();
      }
    });

    // Right sidebar drag resizing within safe desktop bounds (300px .. 440px)
    const resizeHandle = document.getElementById('rightResizeHandle');
    if (resizeHandle) {
      resizeHandle.addEventListener('mousedown', (e) => {
        if (window.innerWidth <= 768) return;
        e.preventDefault();
        resizeHandle.classList.add('active');
        const onMove = (ev) => {
          const w = Math.max(300, Math.min(440, window.innerWidth - ev.clientX));
          document.documentElement.style.setProperty('--ws-right-width', `${w}px`);
        };
        const onUp = () => {
          resizeHandle.classList.remove('active');
          document.removeEventListener('mousemove', onMove);
          document.removeEventListener('mouseup', onUp);
        };
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
      });
    }
  }

  function openSourcesAndStructure({ focusUpload = false } = {}) {
    expandSidebar('left', true);
    expandSidebar('right', true);
    switchLeftTab(document.getElementById('tab-sources'));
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
      closeToolbarOverflow();
      closeMobilePanels();
      if (document.body.classList.contains('print-preview')) {
        document.body.classList.remove('print-preview');
      }
      if (window.EDITOR) EDITOR.closeFindBar();
      return;
    }

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (window.VERSIONS) VERSIONS.autosave();
      if (e.shiftKey) saveVersion();
      else showToast('Saved locally', 'success');
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'p') {
      e.preventDefault();
      printDocument();
    } else if ((e.ctrlKey || e.metaKey) && e.key === '\\') {
      e.preventDefault();
      toggleSidebar('left');
    }
  }

  // ── Menu Bar & Overflow Popover ────────────────────────────────
  function toggleMenu(menuId, triggerEl) {
    const dropdown = document.getElementById(menuId);
    if (!dropdown) return;
    const wasOpen = dropdown.classList.contains('open');
    closeMenus();
    closeToolbarOverflow();
    if (!wasOpen) {
      dropdown.classList.add('open');
      if (triggerEl) triggerEl.classList.add('open');
    }
  }

  function closeMenus() {
    document.querySelectorAll('.menu-dropdown.open').forEach(d => d.classList.remove('open'));
    document.querySelectorAll('.menu-trigger.open').forEach(t => t.classList.remove('open'));
  }

  function toggleToolbarOverflow(triggerEl) {
    const menu = document.getElementById('toolbarOverflowMenu');
    if (!menu) return;
    const wasOpen = menu.classList.contains('open');
    closeMenus();
    closeToolbarOverflow();
    if (!wasOpen) {
      menu.classList.add('open');
      if (triggerEl) triggerEl.setAttribute('aria-expanded', 'true');
    }
  }

  function closeToolbarOverflow() {
    document.getElementById('toolbarOverflowMenu')?.classList.remove('open');
    document.getElementById('toolbarMoreBtn')?.setAttribute('aria-expanded', 'false');
  }

  // ── Sidebars & Print ───────────────────────────────────────────
  function expandSidebar(side, expanded) {
    const shell = document.getElementById('workspaceShell');
    if (!shell) return;
    const cls = side === 'left' ? 'left-collapsed' : 'right-collapsed';
    shell.classList.toggle(cls, !expanded);
    const btnId = side === 'left' ? 'toggleLeftSidebarBtn' : 'toggleRightSidebarBtn';
    document.getElementById(btnId)?.setAttribute('aria-expanded', String(expanded));
  }

  function toggleSidebar(side) {
    const shell = document.getElementById('workspaceShell');
    if (!shell) return;
    const cls = side === 'left' ? 'left-collapsed' : 'right-collapsed';
    const isCollapsedNow = shell.classList.toggle(cls);
    const btnId = side === 'left' ? 'toggleLeftSidebarBtn' : 'toggleRightSidebarBtn';
    document.getElementById(btnId)?.setAttribute('aria-expanded', String(!isCollapsedNow));
  }

  function toggleAiDock(forceOpen = null) {
    if (window.innerWidth <= 768) {
      switchRightTab(document.getElementById('rtab-ai'));
      toggleMobilePanel('right', forceOpen === true ? true : null);
      return;
    }
    const shell = document.getElementById('workspaceShell');
    const aiPanel = document.getElementById('rpanel-ai');
    const isCurrentlyOpenOnAi = shell && !shell.classList.contains('right-collapsed') && aiPanel?.classList.contains('active');
    const shouldOpen = forceOpen !== null ? forceOpen : !isCurrentlyOpenOnAi;
    if (shouldOpen) {
      switchRightTab(document.getElementById('rtab-ai'));
      expandSidebar('right', true);
    } else {
      expandSidebar('right', false);
    }
    document.getElementById('toggleAiDockBtn')?.setAttribute('aria-expanded', String(shouldOpen));
  }

  function toggleRuler() {
    const ruler = document.getElementById('editorRuler');
    if (!ruler) return;
    const hiddenNow = ruler.classList.toggle('hidden');
    showToast(hiddenNow ? 'Ruler hidden' : 'Page ruler enabled', 'info');
  }

  function toggleFullscreen() {
    try {
      if (!document.fullscreenElement) {
        document.documentElement.requestFullscreen?.();
      } else {
        document.exitFullscreen?.();
      }
    } catch {
      showToast('Fullscreen unavailable in current browser frame', 'info');
    }
  }

  async function runDocumentValidation() {
    closeMenus();
    const html = window.EDITOR ? EDITOR.getCleanHTML() : '';
    try {
      const resp = await fetch('/api/validate-document', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_id: getActiveTemplateId(),
          blocks: currentBlocks,
          assignments: currentAssignments,
          unassigned_ids: currentUnassignedIds,
          html,
        }),
      });
      const report = await resp.json();
      renderValidationReport(report);
      if (window.innerWidth <= 768) toggleMobilePanel('left', true);
      switchLeftTab(document.getElementById('tab-validation'));
      showToast(`Validation complete: ${report.summary?.warning_count || 0} warning(s)`, 'info');
    } catch (err) {
      showToast('Validation failed: ' + err.message, 'error');
    }
  }

  function renderValidationReport(report) {
    const box = document.getElementById('validationReportBox');
    if (!box || !report) return;
    const issues = report.issues || [];
    const checks = report.checks || [];
    const warns = report.summary?.warning_count || 0;
    const summaryBg = warns === 0 ? 'rgba(16,185,129,0.12)' : 'var(--col-gold-soft)';
    const summaryColor = warns === 0 ? '#065F46' : '#785A28';

    box.innerHTML = `
      <div class="val-summary-pill" style="background:${summaryBg};color:${summaryColor};">
        ${warns === 0 ? '✓ No structural warnings detected' : `⚠ ${warns} structural warning(s) found`}
      </div>
      ${issues.map(i => `
        <div class="val-issue-card">
          <div style="font-weight:700;color:var(--col-text);font-size:11.5px;">${escapeHtml(i.message)}</div>
          ${i.action ? `<div style="font-size:11px;color:var(--col-text-muted);margin-top:3px;">${escapeHtml(i.action)}</div>` : ''}
        </div>
      `).join('')}
      ${checks.map(c => `<div class="val-check-item">✓ ${escapeHtml(c.message)}</div>`).join('')}
    `;
  }

  function printDocument() {
    closeMenus();
    closeToolbarOverflow();
    window.print?.();
  }

  function togglePrintPreview() {
    const on = document.body.classList.toggle('print-preview');
    if (on) showToast('Print preview active — press Esc or Print View again to exit', 'info');
  }

  function openExportModal() {
    closeMenus();
    document.getElementById('exportModal')?.classList.add('open');
  }

  function openSettingsModal() {
    closeMenus();
    document.getElementById('settingsModal')?.classList.add('open');
    checkHealth();
  }

  function openOptionalToolsModal(focus = 'review') {
    closeMenus();
    document.getElementById('optionalToolsModal')?.classList.add('open');
    if (focus === 'qa') {
      setTimeout(() => document.getElementById('chatInput')?.focus(), 80);
    }
  }

  function openPageSetupPanel() {
    closeMenus();
    expandSidebar('right', true);
    switchRightTabByName('format');
    if (window.innerWidth <= 768) toggleMobilePanel('right', true);
  }

  function openHelpModal() {
    closeMenus();
    document.getElementById('helpModal')?.classList.add('open');
  }

  function showWordCountToast() {
    const text = EDITOR ? EDITOR.getText().trim() : '';
    const words = text ? text.split(/\s+/).length : 0;
    const chars = text.length;
    showToast(`Word count: ${words.toLocaleString()} words · ${chars.toLocaleString()} characters`, 'info');
  }

  async function openRecentModal() {
    closeMenus();
    const savedList = document.getElementById('savedDocsModalList');
    const samplesList = document.getElementById('samplesModalList');
    if (savedList) {
      const saved = JSON.parse(localStorage.getItem('researchai_projects') || '[]');
      savedList.innerHTML = saved.length
        ? saved.slice(0, 6).map(p => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px;border:1px solid var(--col-border);border-radius:var(--radius-xs);margin-bottom:6px;">
              <div><strong>${escapeHtml(String(p.title || 'Untitled'))}</strong><div style="font-size:11px;color:var(--col-text-light);">${escapeHtml(String(p.updated || ''))}</div></div>
              <button class="btn btn-secondary btn-xs" onclick="APP.loadProject('${escapeHtml(String(p.id))}'); APP.closeModal('recentOpenModal')">Open</button>
            </div>
          `).join('')
        : '<div style="color:var(--col-text-muted);font-size:12px;">No saved local drafts yet.</div>';
    }
    if (samplesList) {
      if (!samplesCache.length) {
        try {
          const r = await fetch('/api/samples');
          const d = await r.json();
          samplesCache = d.samples || [];
        } catch { samplesCache = []; }
      }
      samplesList.innerHTML = samplesCache.length
        ? samplesCache.map(s => `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px;border:1px solid var(--col-border);border-radius:var(--radius-xs);margin-bottom:6px;">
              <div>
                <strong>${escapeHtml(s.short_label)}</strong> <span style="font-size:10.5px;color:var(--col-primary);">[${escapeHtml(s.badge)}]</span>
                <div style="font-size:11px;color:var(--col-text-muted);">${escapeHtml(s.description)}</div>
              </div>
              <button class="btn btn-primary btn-xs" onclick="APP.loadSampleIntoWorkspace('${escapeHtml(s.id)}')">Load &amp; Structure</button>
            </div>
          `).join('')
        : '<div style="color:var(--col-text-muted);font-size:12px;">Unable to load demonstration samples.</div>';
    }
    document.getElementById('recentOpenModal')?.classList.add('open');
  }

  async function loadSampleIntoWorkspace(sampleId) {
    closeModal('recentOpenModal');
    showLoading('Loading demonstration sample…');
    try {
      const r = await fetch(`/api/samples/${encodeURIComponent(sampleId)}`);
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || 'Failed to load sample');
      activeTemplateId = data.sample?.template_id || 'ieee';
      const sel = document.getElementById('templateSelect');
      if (sel) sel.value = activeTemplateId;

      setDocumentText(data.merged_text || '', data.files || [], {
        sessionId: data.session_id,
        sessionToken: data.session_token,
        blocks: data.blocks || [],
      });
      const docName = document.getElementById('docName');
      if (docName && data.sample?.title) docName.textContent = data.sample.title;
      hideLoading();
      await structureResearchContent();
    } catch (err) {
      hideLoading();
      showToast('Sample load error: ' + err.message, 'error');
    }
  }

  // ── Research Language Engine (RLE) Status (Background / Settings Modal) ──
  async function fetchHealthWithTimeout(timeoutMs = 8000) {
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
    const details = document.getElementById('rleModelDetails');
    try {
      const { ok, data } = await fetchHealthWithTimeout(8000);
      if (ok && data.status === 'ok') {
        const cap = data.capabilities || {};
        if (dot) dot.className = 'ws-status-dot';
        if (text) text.textContent = cap.minilm_available ? 'RLE · MiniLM Ready' : 'RLE · Native Ready';
        if (details) {
          const rssMb = cap.rss_mb != null ? `${cap.rss_mb} MB RSS` : 'n/a';
          const availMb = cap.system_available_mb != null ? `${cap.system_available_mb} MB free RAM` : 'n/a';
          details.textContent = `MiniLM ONNX: ${cap.minilm_available ? 'cached' : 'fallback'} · Qwen GGUF: ${cap.qwen_available ? 'cached' : 'unavailable'} · Memory: ${rssMb} (${availMb})`;
        }
      } else {
        if (dot) dot.className = 'ws-status-dot error';
        if (text) text.textContent = 'Native Engine Active';
      }
    } catch {
      if (dot) dot.className = 'ws-status-dot error';
      if (text) text.textContent = 'Offline (RLE Native Mode Active)';
    }
  }

  function syncActionButtons(hasEditorText = false) {
    const reassembleBtn = document.getElementById('reassembleBtn');
    if (reassembleBtn) reassembleBtn.disabled = currentBlocks.length === 0;
    return Boolean(hasEditorText || (rawDocText && rawDocText.trim()) || currentBlocks.length > 0);
  }

  // ── Tabs ───────────────────────────────────────────────────────
  function switchLeftTab(tabEl) {
    if (!tabEl) return;
    const panelId = tabEl.dataset.panel;
    expandSidebar('left', true);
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
    expandSidebar('right', true);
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
    const resolved = panelId === 'structure' ? 'mapping' : panelId;
    const tab = document.querySelector(`.ws-right-tab[data-rpanel="${resolved}"]`);
    if (tab) switchRightTab(tab);
  }

  // ── Templates & Page Formatting ────────────────────────────────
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
    const orient = tpl.page?.orientation || 'portrait';
    const font = tpl.typography?.docx_font || tpl.typography?.font_family || 'Georgia';
    const secs = tpl.sections || [];
    const reqCount = secs.filter(s => s.required).length;
    box.innerHTML = `
      <div><strong>${escapeHtml(tpl.name)}</strong></div>
      <div style="margin-top:3px;color:var(--col-text-muted);">${escapeHtml(tpl.description || '')}</div>
      <div style="margin-top:6px;font-size:11.5px;"><strong>Layout:</strong> ${escapeHtml(pg)} ${escapeHtml(orient)} · ${cols}-col · ${escapeHtml(font)} ${tpl.typography?.body_size_pt || 11}pt</div>
      <div style="margin-top:6px;font-size:11.5px;"><strong>Sections (${secs.length} total, ${reqCount} req):</strong></div>
      <div style="margin-top:3px;font-size:11px;color:var(--col-text-muted);">${secs.map(s => escapeHtml(s.label)).join(' → ')}</div>
      ${tpl.compliance_note ? `<div style="margin-top:6px;font-size:10.5px;color:var(--col-text-light);">${escapeHtml(tpl.compliance_note)}</div>` : ''}
    `;
  }

  function renderCitationRuleBox(tpl) {
    const box = document.getElementById('citationRuleBox');
    if (!box || !tpl) return;
    const cite = tpl.citation_style || {};
    box.innerHTML = `
      <div><strong>${escapeHtml(cite.name || 'Standard')}</strong></div>
      <div style="margin-top:4px;">In-text: <code>${escapeHtml(cite.in_text_rule || cite.in_text || '[1]')}</code></div>
      <div style="margin-top:2px;">References: ${escapeHtml(cite.reference_rule || cite.bibliography || '')}</div>
    `;
    const formatSel = document.getElementById('formatSelect');
    if (formatSel && cite.name) {
      const idGuess = cite.name.toLowerCase().includes('apa') ? 'apa'
        : cite.name.toLowerCase().includes('acm') ? 'acm'
        : cite.name.toLowerCase().includes('ieee') ? 'ieee' : 'general';
      formatSel.value = idGuess;
    }
  }

  async function applyTemplateById(templateId, { insertSkeleton = false, silent = false, isBlankFlow = false } = {}) {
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
      setBlankModeVisibility(false);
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
      if (window.TREE) TREE.renderTemplateSections(tpl, currentAssignments);
      renderMissingSections(computeMissingSections(tpl, currentAssignments));
    } else if (!isBlankFlow && isStructuredSession) {
      if (window.TREE) TREE.renderTemplateSections(tpl, currentAssignments);
      renderMissingSections(computeMissingSections(tpl, currentAssignments));
    }

    if (!silent) {
      showToast(`Template applied: ${tpl.name} (existing text preserved)`, 'success');
    }
  }

  function applySelectedTemplateLayout() {
    applyTemplateById(getActiveTemplateId(), { insertSkeleton: false, silent: false });
  }

  function insertSelectedTemplateSkeleton() {
    const existing = EDITOR ? EDITOR.getText().trim() : '';
    if (existing && !window.confirm('Insert template headings replacing current editor canvas? Unsaved edits remain recoverable via Version History.')) {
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
    setVal('orientationSelect', (p.orientation || 'portrait').toLowerCase());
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

    if (window.EDITOR && EDITOR.applyLayoutConfig) {
      EDITOR.applyLayoutConfig(cfg);
    }
  }

  function getLayoutConfig() {
    const base = currentLayoutConfig || getSelectedTemplate() || {};
    const pageSize = document.getElementById('pageSizeSelect')?.value || base.page?.size || 'A4';
    const orientation = (document.getElementById('orientationSelect')?.value || base.page?.orientation || 'portrait').toLowerCase();
    const isLetter = pageSize === 'Letter';
    const baseW = isLetter ? 215.9 : 210;
    const baseH = isLetter ? 279.4 : 297;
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
        orientation,
        width_mm: orientation === 'landscape' ? baseH : baseW,
        height_mm: orientation === 'landscape' ? baseW : baseH,
        margins_mm: {
          top: num('marginTopInput', 25.4),
          bottom: num('marginBottomInput', 25.4),
          left: num('marginLeftInput', 25.4),
          right: num('marginRightInput', 25.4),
        },
      },
      typography: {
        font_family: fontSel,
        docx_font: fontSel.split(',')[0].replace(/['"]/g, '').trim(),
        body_size_pt: bodyPt,
        line_spacing: Number.isFinite(lineSpacing) ? lineSpacing : 1.5,
        paragraph_spacing_pt: num('paraSpacingInput', 6),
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

  function setOrientation(orient) {
    const sel = document.getElementById('orientationSelect');
    if (sel) sel.value = orient === 'landscape' ? 'landscape' : 'portrait';
    updateFormattingSettings();
    showToast(`Page orientation set to ${orient === 'landscape' ? 'Landscape' : 'Portrait'}`);
  }

  // ── Mode A: Blank Document ─────────────────────────────────────
  function newBlankDocument() {
    closeMenus();
    if (window.VERSIONS && VERSIONS.isDirty() && EDITOR && EDITOR.getText().trim()) {
      if (!window.confirm('Start a new blank document? Unsaved edits remain recoverable via Version History.')) {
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
    setBlankModeVisibility(true);
    setModeBadge('Blank Editor');

    if (window.AI) AI.setDocumentContext('', null);
    if (window.EDITOR) EDITOR.setRawHTML('<p></p>');
    const docName = document.getElementById('docName');
    if (docName) docName.textContent = 'Untitled Document';

    applyTemplateById('custom_blank', { insertSkeleton: false, silent: true, isBlankFlow: true });
    renderMappingPanel();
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
      if (window.EDITOR) EDITOR.setRawHTML(data.html || '<p></p>');
      const docName = document.getElementById('docName');
      if (docName && data.title) docName.textContent = data.title;

      currentBlocks = [];
      currentAssignments = {};
      setBlankModeVisibility(true);
      setModeBadge('Imported Doc');
      setDocumentText(data.text || (EDITOR ? EDITOR.getText() : ''), []);
      if (window.VERSIONS) VERSIONS.autosave();
      hideLoading();

      const warnings = data.warnings || [];
      if (warnings.length > 0) {
        showImportWarningsModal(file.name, warnings);
      } else {
        showToast(`Imported "${file.name}" verbatim.`, 'success');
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

  // ── Structuring Modes (RLE / Manual) ──────────────────────────
  function setStructuringMode(mode) {
    const normalized = mode === 'manual' ? 'manual' : 'native';
    structuringMode = normalized;
    const radio = document.querySelector(`input[name="structureMode"][value="${normalized}"]`);
    if (radio) radio.checked = true;
  }

  async function structureResearchContent() {
    const editorText = EDITOR ? EDITOR.getText().trim() : '';
    const uploadSess = window.UPLOAD ? UPLOAD.getSession() : {};
    const hasSession = Boolean(uploadSess?.sessionId) || Boolean(window.AI && AI.getDocumentContext?.());
    const noteText = (rawDocText && rawDocText.trim()) ? rawDocText : editorText;

    if (!uploadSess?.sessionId && !noteText) {
      showToast('Upload files, paste notes, or load a sample first.', 'error');
      openSourcesAndStructure({ focusUpload: true });
      return;
    }

    const templateId = getActiveTemplateId();
    const docTitle = document.getElementById('docName')?.textContent?.trim() || '';

    showLoading(`Structuring with ${structuringMode.toUpperCase()} mode…`);
    setLoadingProgress(25);
    startLoadingMessages();

    try {
      const payload = {
        mode: structuringMode,
        template_id: templateId,
        title: docTitle && docTitle !== 'Untitled Document' ? docTitle : '',
      };
      if (uploadSess?.sessionId) {
        payload.session_id = uploadSess.sessionId;
        payload.session_token = uploadSess.sessionToken;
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
      const latencyNote = res.latency_ms ? ` in ${res.latency_ms} ms` : '';
      showToast(`Structured ${blockCount} blocks (${(res.mode_used || structuringMode).toUpperCase()}${latencyNote}) · ${unassignedCount} unassigned`, 'success');
    } catch (err) {
      stopLoadingMessages();
      hideLoading();
      showToast('Structuring failed: ' + err.message, 'error');
    }
  }

  function applyStructuringResult(res, { keepCollapsed = false } = {}) {
    if (!res) return;
    setBlankModeVisibility(false);
    const usedMode = (res.mode_used || structuringMode || 'native').toLowerCase();
    setStructuringMode(usedMode);
    setModeBadge(usedMode === 'manual' ? 'Manual Mode' : 'RLE Mode');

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

    if (window.EDITOR) EDITOR.setRawHTML(res.assembled_html || '<p></p>');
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
    if (res.validation) renderValidationReport(res.validation);
    updateReferencesPanel((res.references || []).join('\n') || (EDITOR ? EDITOR.getText() : ''));
    if (window.VERSIONS) VERSIONS.autosave();
    syncActionButtons(true);

    if (!keepCollapsed && (currentUnassignedIds.length > 0 || currentDuplicates.length > 0 || usedMode === 'manual')) {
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
    if (!isStructuredSession) {
      el.innerHTML = '';
      return;
    }
    if (!missing || missing.length === 0) {
      el.innerHTML = '<div style="color:var(--col-success);font-size:12px;">All template sections have assigned content.</div>';
      return;
    }
    el.innerHTML = missing.map(m => `
      <div class="missing-sec-item" style="padding:7px 9px;border-radius:var(--radius-sm);background:var(--col-bg-2);border-left:3px solid ${m.required ? 'var(--col-warning)' : 'var(--col-border-2)'};margin-bottom:6px;font-size:12px;cursor:pointer;"
           onclick="if(window.TREE) TREE.scrollToSection('${escapeHtml(m.id)}', null, '${escapeHtml(m.label)}')">
        <div style="font-weight:600;color:var(--col-text);">${escapeHtml(m.label)} <span style="font-size:10px;opacity:0.75;">(${m.required ? 'Required' : 'Optional'})</span></div>
        ${m.description ? `<div style="font-size:11px;color:var(--col-text-muted);margin-top:2px;">${escapeHtml(m.description)}</div>` : ''}
      </div>
    `).join('');
  }

  // ── Drag-and-Drop & Block Mapping Review ───────────────────────
  function onBlockDragStart(ev, bid) {
    draggedBlockId = bid;
    if (ev.dataTransfer) {
      ev.dataTransfer.setData('text/plain', bid);
      ev.dataTransfer.effectAllowed = 'move';
    }
  }

  function allowDrop(ev) {
    ev.preventDefault();
    ev.currentTarget?.classList?.add('dragover');
  }

  function onSectionDrop(ev, sectionId) {
    ev.preventDefault();
    ev.currentTarget?.classList?.remove('dragover');
    const bid = ev.dataTransfer?.getData('text/plain') || draggedBlockId;
    draggedBlockId = '';
    if (bid) reassignBlock(bid, sectionId);
  }

  function renderMappingPanel() {
    const mapEl = document.getElementById('sourceMappingList');
    const unassignedEl = document.getElementById('unassignedBlocksList');
    const dupEl = document.getElementById('duplicateMappingAlert');
    const reassembleBtn = document.getElementById('reassembleBtn');
    const tpl = getSelectedTemplate();
    const sections = tpl?.sections || [];

    if (reassembleBtn) reassembleBtn.disabled = currentBlocks.length === 0;

    const dupEntries = Array.isArray(currentDuplicates) ? currentDuplicates : [];
    if (dupEl) {
      if (dupEntries.length > 0) {
        dupEl.classList.remove('hidden');
        dupEl.innerHTML = `<strong>Duplicate assignments:</strong> ${dupEntries.map(d => `<code>${escapeHtml(d.block_id || '')}</code> → ${(d.section_ids || []).map(s => escapeHtml(s)).join(', ')}`).join('; ')}. Adjust and click Reassemble.`;
      } else {
        dupEl.classList.add('hidden');
        dupEl.innerHTML = '';
      }
    }

    if (!currentBlocks.length) {
      if (mapEl) mapEl.innerHTML = '<div style="font-size:12px;color:var(--col-text-muted);">Structure source notes or load a sample to inspect block assignments.</div>';
      if (unassignedEl) unassignedEl.innerHTML = '<div style="font-size:12px;color:var(--col-text-muted);">No unassigned blocks.</div>';
      return;
    }

    const blockLookup = {};
    currentBlocks.forEach(b => { blockLookup[b.id] = b; });

    const blockToSections = {};
    Object.entries(currentAssignments).forEach(([secId, ids]) => {
      (ids || []).forEach(bid => {
        if (!blockToSections[bid]) blockToSections[bid] = [];
        if (!blockToSections[bid].includes(secId)) blockToSections[bid].push(secId);
      });
    });

    const sectionOptions = (selectedSec) => [
      `<option value="__unassigned__"${!selectedSec ? ' selected' : ''}>— Unassigned —</option>`,
      ...sections.map(s => `<option value="${escapeHtml(s.id)}"${s.id === selectedSec ? ' selected' : ''}>${escapeHtml(s.label)}</option>`),
    ].join('');

    if (unassignedEl) {
      const unIds = currentBlocks.map(b => b.id).filter(id => !(blockToSections[id] || []).length);
      currentUnassignedIds = unIds;
      unassignedEl.innerHTML = `
        <div class="mapping-dropzone" ondragover="APP.allowDrop(event)" ondragleave="this.classList.remove('dragover')" ondrop="APP.onSectionDrop(event, '__unassigned__')">
          ${unIds.length ? unIds.map(bid => {
            const b = blockLookup[bid] || { id: bid, text: '' };
            const info = currentBlockMap[bid] || {};
            const meta = `${b.filename || 'Notes'} · p.${b.page || 1} · pos ${(b.position ?? 0) + 1}`;
            const cands = (b.candidate_sections || info.candidate_sections || []).map(c => `${c.label} (${c.score}%)`).join(', ');
            return `
              <div class="map-block-card" draggable="true" ondragstart="APP.onBlockDragStart(event, '${escapeHtml(bid)}')"
                   data-map-block-id="${escapeHtml(bid)}" style="padding:8px;border:1px solid var(--col-warning);border-radius:var(--radius-xs);margin-bottom:6px;background:#fff;cursor:grab;">
                <div style="display:flex;justify-content:space-between;font-size:10.5px;color:var(--col-text-light);margin-bottom:3px;">
                  <code>${escapeHtml(bid)} · ${escapeHtml((b.status || info.status || 'unassigned').toUpperCase())} (${b.confidence ?? info.confidence ?? 0}%)</code>
                  <span>${escapeHtml(meta)}</span>
                </div>
                <div style="font-size:12px;color:var(--col-text);margin-bottom:4px;">${escapeHtml((b.text || '').slice(0, 140))}${(b.text || '').length > 140 ? '…' : ''}</div>
                ${cands ? `<div style="font-size:10.5px;color:var(--col-text-muted);margin-bottom:4px;">Candidates: ${escapeHtml(cands)}</div>` : ''}
                <select class="input" style="font-size:11.5px;padding:4px 6px;" onchange="APP.reassignBlock('${escapeHtml(bid)}', this.value)" aria-label="Assign ${escapeHtml(bid)}">
                  ${sectionOptions('')}
                </select>
              </div>
            `;
          }).join('') : '<div style="font-size:11.5px;color:var(--col-text-muted);">All blocks are assigned. Drop a card here to unassign.</div>'}
        </div>
      `;
    }

    if (mapEl) {
      mapEl.innerHTML = sections.map(sec => {
        const secBids = (currentAssignments[sec.id] || []).filter(bid => Boolean(blockLookup[bid]));
        return `
          <div class="mapping-dropzone" data-drop-section="${escapeHtml(sec.id)}"
               ondragover="APP.allowDrop(event)"
               ondragleave="this.classList.remove('dragover')"
               ondrop="APP.onSectionDrop(event, '${escapeHtml(sec.id)}')">
            <div style="display:flex;justify-content:space-between;font-size:11.5px;font-weight:700;margin-bottom:6px;color:var(--col-text);">
              <span>${escapeHtml(sec.label)}</span>
              <span style="font-weight:500;color:var(--col-text-light);">${secBids.length} blk</span>
            </div>
            ${secBids.map(bid => {
              const b = blockLookup[bid];
              const info = currentBlockMap[bid] || {};
              const meta = `${b.filename || 'Notes'} · p.${b.page || 1} · ${b.confidence ?? info.confidence ?? 0}%`;
              return `
                <div class="map-block-card" draggable="true" ondragstart="APP.onBlockDragStart(event, '${escapeHtml(bid)}')"
                     data-map-block-id="${escapeHtml(bid)}" style="padding:7px;border:1px solid var(--col-border);border-radius:var(--radius-xs);margin-bottom:5px;background:#fff;cursor:grab;">
                  <div style="display:flex;justify-content:space-between;font-size:10.5px;color:var(--col-text-light);margin-bottom:3px;">
                    <code>${escapeHtml(bid)}</code>
                    <span>${escapeHtml(meta)}</span>
                  </div>
                  <div style="font-size:11.5px;color:var(--col-text);margin-bottom:4px;">${escapeHtml((b.text || '').slice(0, 120))}${(b.text || '').length > 120 ? '…' : ''}</div>
                  <select class="input" style="font-size:11px;padding:3px 6px;" onchange="APP.reassignBlock('${escapeHtml(bid)}', this.value)" aria-label="Move ${escapeHtml(bid)}">
                    ${sectionOptions(sec.id)}
                  </select>
                </div>
              `;
            }).join('')}
          </div>
        `;
      }).join('');
    }
  }

  function reassignBlock(blockId, newSectionId) {
    Object.keys(currentAssignments).forEach(secId => {
      currentAssignments[secId] = (currentAssignments[secId] || []).filter(id => id !== blockId);
    });
    if (newSectionId && newSectionId !== '__unassigned__') {
      if (!currentAssignments[newSectionId]) currentAssignments[newSectionId] = [];
      currentAssignments[newSectionId].push(blockId);
    }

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
    currentDuplicates = Object.entries(dupMap).map(([bid, secs]) => ({ block_id: bid, section_ids: secs }));

    const tpl = getSelectedTemplate();
    if (tpl) {
      if (window.TREE) TREE.renderTemplateSections(tpl, currentAssignments);
      renderMissingSections(computeMissingSections(tpl, currentAssignments));
    }
    renderMappingPanel();
    showToast('Updated section mapping — click Reassemble to update document.', 'info');
  }

  async function reassembleFromMapping() {
    if (!currentBlocks.length) {
      showToast('No source blocks to reassemble', 'error');
      return;
    }
    showLoading('Reassembling document from source mapping…');
    try {
      const res = await AI.reassembleDocument({
        template_id: getActiveTemplateId(),
        blocks: currentBlocks,
        assignments: currentAssignments,
        title: document.getElementById('docName')?.textContent?.trim() || '',
      });
      res.mode_used = structuringMode;
      applyStructuringResult(res);
      hideLoading();
      showToast('Document reassembled deterministically.', 'success');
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
      const preview = (blk?.text || blockEl.textContent || '').trim().slice(0, 85);
      info.textContent = `Source: ${srcFile}${srcPage ? ` (p.${srcPage})` : ''} · Block ${bid} · "${preview}${preview.length >= 85 ? '…' : ''}"`;
    }
    if (bar) bar.classList.remove('hidden');
  }

  function inspectSelectedTraceBlock() {
    if (!activeTraceBlockId) return;
    expandSidebar('right', true);
    switchRightTabByName('mapping');
    if (window.innerWidth <= 768) toggleMobilePanel('right', true);

    setTimeout(() => {
      const card = document.querySelector(`[data-map-block-id="${CSS.escape(activeTraceBlockId)}"]`);
      if (card) {
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.style.outline = '2px solid var(--col-primary)';
        setTimeout(() => { card.style.outline = ''; }, 2000);
      }
    }, 60);
  }

  function hideTraceBar() {
    document.getElementById('traceBar')?.classList.add('hidden');
    activeTraceBlockId = '';
  }

  // ── Optional Review Popover / Quality Score / Q&A ──────────────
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

    popover.style.top = `${Math.min(window.innerHeight - 300, Math.max(10, rect.bottom + 8))}px`;
    popover.style.left = `${Math.max(10, Math.min(window.innerWidth - 240, rect.left))}px`;
    popover.classList.remove('hidden');
  }

  async function aiAction(action) {
    closeAiPopover();
    if (!selectedParaText) { showToast('Select some text first', 'error'); return; }
    if (action === 'ask_selection') {
      toggleAiDock(true);
      if (window.AI_DOCK) {
        AI_DOCK.setMode('ask');
        AI_DOCK.askWithSelection(selectedParaText);
      }
      return;
    }
    if (window.EDITOR) EDITOR.restoreSelection();
    await AI.rewriteSection(selectedParaText, action, 'section');
  }

  function getWorkspaceState() {
    return {
      templateId: activeTemplateId,
      blocks: currentBlocks || [],
      assignments: currentAssignments || {},
      unassignedIds: currentUnassignedIds || [],
      ambiguousIds: [],
      html: window.EDITOR ? (EDITOR.getContent?.() || '') : '',
    };
  }

  function navigateToCitation(targetLoc = '', snippet = '') {
    const editorEl = document.getElementById('editorContent');
    if (!editorEl) return false;
    const cleanSnippet = (snippet || '').trim().slice(0, 60).toLowerCase();
    const cleanLoc = (targetLoc || '').trim().toLowerCase();
    const candidates = Array.from(editorEl.querySelectorAll('[data-block-id], h1, h2, h3, p, li, section'));
    let matchEl = null;

    if (cleanSnippet) {
      matchEl = candidates.find(el => (el.textContent || '').toLowerCase().includes(cleanSnippet));
    }
    if (!matchEl && cleanLoc) {
      matchEl = candidates.find(el => {
        const bid = (el.getAttribute('data-block-id') || '').toLowerCase();
        const txt = (el.textContent || '').toLowerCase();
        return (bid && cleanLoc.includes(bid)) || txt.includes(cleanLoc);
      });
    }
    if (!matchEl) return false;
    matchEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
    const prevBg = matchEl.style.backgroundColor;
    matchEl.style.backgroundColor = 'rgba(217, 160, 48, 0.22)';
    setTimeout(() => { matchEl.style.backgroundColor = prevBg || ''; }, 2200);
    return true;
  }

  function closeAiPopover() {
    document.getElementById('aiPopover')?.classList.add('hidden');
  }

  function applyAiResult() {
    const result = AI.getCurrentResult ? AI.getCurrentResult() : '';
    if (!result) { closeModal('aiResultModal'); return; }
    const mode = AI.getInsertMode ? AI.getInsertMode() : 'replace-selection';
    if (window.EDITOR) EDITOR.insertAiResult(result, mode);
    closeModal('aiResultModal');
    showToast('Approved suggestion applied.', 'success');
  }

  function generateSection(sectionId, sectionLabel) {
    if (window.TREE) TREE.scrollToSection(sectionId, null, sectionLabel);
  }

  async function quickChat(message) {
    openOptionalToolsModal('qa');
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
    if (!text.trim()) { showToast('Add or structure document content first', 'error'); return; }
    document.getElementById('scoreContent')?.classList.remove('hidden');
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
    setText('scoreGrade', data.grade || '—');
    setText('scoreReadiness', data.journal_readiness || '');
    setText('acceptanceChance', data.estimated_acceptance_chance || '');
    const barsEl = document.getElementById('scoreBars');
    if (barsEl && data.breakdown) {
      const bars = [
        { label: 'Structure', val: data.breakdown.structure_completeness, max: 15 },
        { label: 'Citations', val: data.breakdown.citation_quality, max: 10 },
        { label: 'Methodology', val: data.breakdown.methodology, max: 15 },
        { label: 'Results', val: data.breakdown.result_clarity, max: 10 },
      ];
      barsEl.innerHTML = bars.map(b => `
        <div class="score-bar-item">
          <div class="score-bar-label"><span>${b.label}</span><span>${b.val || 0}/${b.max}</span></div>
          <div class="score-bar-track"><div class="score-bar-fill" style="width:${b.max > 0 ? ((b.val || 0) / b.max * 100) : 0}%;"></div></div>
        </div>`).join('');
    }
    const strengthsEl = document.getElementById('strengthsList');
    if (strengthsEl) strengthsEl.innerHTML = (data.strengths || []).map(s => `<li class="feedback-item">${escapeHtml(s)}</li>`).join('');
    const recsEl = document.getElementById('recommendationsList');
    if (recsEl) {
      recsEl.innerHTML = (data.recommendations || []).map(r => `<div class="rec-card">${escapeHtml(r.action || r)}</div>`).join('');
    }
  }

  async function convertCitations(type) {
    const text = EDITOR ? EDITOR.getText() : '';
    if (!text.trim()) { showToast('Nothing to convert yet', 'error'); return; }
    const actionMap = { 'apa-ieee': 'convert_apa_ieee', 'ieee-apa': 'convert_ieee_apa' };
    showToast('Preparing citation preview…', 'info');
    await AI.rewriteSection(text, actionMap[type] || 'convert_apa_ieee', 'References');
  }

  // ── Version & Paste Modals ─────────────────────────────────────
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
    if (!text) { showToast('Please paste some research notes first', 'error'); return; }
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
      }
    } catch { /* ignore */ }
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

  function initHomePage() {
    // Homepage initializes its own grids inline; keep method exported for bootstrap compat
  }

  return {
    init,
    initHomePage,
    checkHealth,
    syncActionButtons,
    toggleMenu,
    closeMenus,
    toggleToolbarOverflow,
    closeToolbarOverflow,
    toggleSidebar,
    toggleAiDock,
    toggleRuler,
    toggleFullscreen,
    runDocumentValidation,
    renderValidationReport,
    printDocument,
    togglePrintPreview,
    openExportModal,
    openSettingsModal,
    openRecentModal,
    loadSampleIntoWorkspace,
    openOptionalToolsModal,
    switchLeftTab,
    switchRightTab,
    switchRightTabByName,
    switchToExportPanel: openExportModal,
    openPageSetupPanel,
    openPageSetupModal: openPageSetupPanel,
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
    setOrientation,
    setDocumentText,
    setStructuringMode,
    structureResearchContent,
    onBlockDragStart,
    allowDrop,
    onSectionDrop,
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
    getWorkspaceState,
    navigateToCitation,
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
