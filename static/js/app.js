/**
 * app.js — Core Workspace Controller, Entry Modes & Structuring State
 * STRUCTURA — Document-First Academic Workspace
 */

/* ── Global Utilities ─────────────────────────────────────────── */
function showToast(message, type = 'info') {
  const toast = document.getElementById('toast');
  if (!toast) return;
  const iconMap = { success: 'check', error: 'alert', warning: 'alert', info: 'info' };
  const iconName = iconMap[type] || 'info';
  const body = document.createElement('div');
  body.className = 'toast-body';
  const msg = document.createElement('span');
  msg.className = 'toast-msg';
  msg.textContent = String(message || '');
  body.appendChild(msg);

  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'toast-close';
  close.setAttribute('aria-label', 'Dismiss notification');
  close.innerHTML = window.ResearchUI?.icon('close') || '×';
  close.onclick = () => {
    clearTimeout(toast._timer);
    toast.className = '';
  };

  toast.innerHTML = window.ResearchUI?.icon(iconName) || '';
  toast.append(body, close);
  toast.className = `visible toast-${type}`;
  clearTimeout(toast._timer);
  const timeoutMs = (type === 'error' || type === 'warning') ? 5400 : 3600;
  toast._timer = setTimeout(() => { toast.className = ''; }, timeoutMs);
}

function confirmDialog(title, message, confirmLabel = 'Confirm', destructive = false) {
  return new Promise(resolve => {
    if (typeof HTMLDialogElement !== 'function') {
      resolve(window.confirm(`${title}\n\n${message}`));
      return;
    }
    const dlg = document.createElement('dialog');
    dlg.className = 'confirm-dialog';
    dlg.setAttribute('aria-modal', 'true');
    const h = document.createElement('h3');
    h.className = 'confirm-dialog-title';
    h.textContent = title;
    const p = document.createElement('p');
    p.className = 'confirm-dialog-body';
    p.textContent = message;
    const actions = document.createElement('div');
    actions.className = 'confirm-dialog-actions';
    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'btn btn-secondary btn-sm';
    cancelBtn.textContent = 'Cancel';
    const okBtn = document.createElement('button');
    okBtn.type = 'button';
    okBtn.className = `btn ${destructive ? 'btn-danger' : 'btn-primary'} btn-sm`;
    okBtn.textContent = confirmLabel;
    let settled = false;
    const finish = val => {
      if (settled) return;
      settled = true;
      dlg.close();
      dlg.remove();
      resolve(val);
    };
    cancelBtn.onclick = () => finish(false);
    okBtn.onclick = () => finish(true);
    dlg.addEventListener('cancel', e => { e.preventDefault(); finish(false); });
    actions.append(cancelBtn, okBtn);
    dlg.append(h, p, actions);
    document.body.appendChild(dlg);
    dlg.showModal();
    okBtn.focus();
  });
}

function showLoading(title = 'Processing…') {
  const overlay = document.getElementById('loadingOverlay');
  if (overlay) overlay.classList.add('active');
  const titleEl = document.getElementById('loadingTitle');
  if (titleEl) titleEl.textContent = title;
  setLoadingProgress();
}

function hideLoading() {
  const overlay = document.getElementById('loadingOverlay');
  if (overlay) overlay.classList.remove('active');
}

function setLoadingProgress(pct) {
  const fill = document.getElementById('loadingProgress');
  if (!fill) return;
  const bar = fill.parentElement;
  const known = Number.isFinite(pct);
  bar?.classList.toggle('loading-indeterminate', !known);
  if (known) bar?.setAttribute('aria-valuenow', String(Math.round(pct)));
  else bar?.removeAttribute('aria-valuenow');
  fill.style.width = known ? Math.min(100, pct) + '%' : '';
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

function renderSourceImage(block) {
  const src = block.image_data || '';
  if (!/^data:image\/(?:png|jpeg|jpg);base64,[A-Za-z0-9+/]+={0,2}$/.test(src)) return '';
  const alt = block.caption_text || block.content_type?.replaceAll('_', ' ') || 'Source visual';
  return `<img loading="lazy" decoding="async" src="${src}" alt="${escapeHtml(alt)}" style="max-width:100%;max-height:320px;">`;
}

/* ── Main App Controller ──────────────────────────────────────── */
const APP = (() => {
  let rawDocText = '';
  let templatesCache = [];
  let samplesCache = [];
  const customTemplateKey = 'structura_custom_templates';
  let customTemplates = [];
  let candidateTemplate;
  let templateBusy = false;
  let activeTemplateId = 'ieee';
  let currentLayoutConfig = null;
  let mappingTemplateId = null;
  let structuringMode = 'native'; // 'native' (default) | 'smart' | 'manual'
  let isStructuredSession = false;
  let queuedSourceBlocks = [];

  // Source-preserving structuring state
  let currentBlocks = [];
  let canonicalBlocks = [];
  let canonicalTitle = '';
  let currentBlockMap = {};
  let currentAssignments = {};
  let currentUnassignedIds = [];
  let currentAmbiguousIds = [];
  let currentDuplicates = [];
  let currentMissingSections = [];
  let activeTraceBlockId = '';
  let draggedBlockId = '';

  let selectedParaText = '';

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
    if (window.UPLOAD) UPLOAD.init();
    if (window.VERSIONS) VERSIONS.init();
    if (window.TREE) TREE.renderDefault();
    if (window.AI_DOCK) AI_DOCK.init();

    closeMobilePanels();
    bindWorkspaceEvents();
    checkHealth();
    const network = () => { document.getElementById('networkState').hidden = navigator.onLine; };
    window.addEventListener('online', network);
    window.addEventListener('offline', network);
    network();
    await fetchTemplates();

    const params = new URLSearchParams(window.location.search);
    const mode = params.get('mode') || '';
    const templateParam = params.get('template') || '';
    const start = params.get('start') || '';

    const reloaded = performance.getEntriesByType?.('navigation')[0]?.type === 'reload';
    if (reloaded && window.VERSIONS?.recoverAutosave()) {
      setBlankModeVisibility(!currentBlocks.length);
      setModeBadge('Recovered Draft');
    } else if (mode === 'structured') {
      // Loaded from Guided 3-step Workflow — keep sidebars collapsed by default cleanly
      let loadedPending = false;
      try {
        const pending = await window.RESEARCH_WORKFLOW?.access('pending').catch(() => null);
        const raw = sessionStorage.getItem('researchai_pending_structured');
        if (pending || raw) {
          sessionStorage.removeItem('researchai_pending_structured');
          if (pending) await RESEARCH_WORKFLOW.access('pending', null);
          window.VERSIONS?.setActiveProjectId(null);
          const parsed = pending || JSON.parse(raw);
          const review = pending ? await RESEARCH_WORKFLOW.access('review').catch(() => null) : null;
          const originals = (review?.sources || []).map(source => ({file:source.original,name:source.name}));
          applyStructuringResult(parsed, { keepCollapsed: true, originals });
          if (pending) {
            sessionStorage.setItem('researchai_workflow_project', VERSIONS.getActiveProjectId());
            rememberOriginals(originals);
          }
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
      await loadProject(start.replace('project-', ''));
    } else {
      // Default workspace launch keeps sidebars collapsed cleanly
      const recovered = window.VERSIONS ? VERSIONS.recoverAutosave() : false;
      if (recovered && EDITOR && EDITOR.getText().trim()) {
        setBlankModeVisibility(!currentBlocks.length);
        setModeBadge('Recovered Draft');
      } else {
        setBlankModeVisibility(true);
        setModeBadge('Blank Editor');
        await applyTemplateById('custom_blank', { insertSkeleton: false, silent: true, isBlankFlow: true });
      }
    }

    syncActionButtons(Boolean((EDITOR && EDITOR.getText().trim()) || rawDocText.trim() || currentBlocks.length));
    syncDocumentTitle();
    await retryEditor();
  }

  function syncDocumentTitle() {
    const raw = document.getElementById('docName')?.textContent?.trim();
    if (!document.getElementById('casualDocsHost')) return;
    document.title = raw && raw !== 'Untitled Document' ? `${raw} — STRUCTURA` : 'STRUCTURA Workspace';
  }

  function bindWorkspaceEvents() {
    window.addEventListener('beforeunload', (e) => {
      if (window.VERSIONS && VERSIONS.isDirty()) {
        void VERSIONS.autosave();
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
      docName.addEventListener('input', () => window.VERSIONS?.markDirty());
      docName.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          docName.blur();
        }
      });
      docName.addEventListener('blur', () => {
        docName.textContent = docName.textContent.trim().replace(/\s+/g, ' ') || 'Untitled Document';
        syncDocumentTitle();
        if (window.VERSIONS?.isDirty()) VERSIONS.autosave();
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

    const editorHost = document.getElementById('casualDocsHost');
    editorHost?.addEventListener('mouseup', showFloatingAiButton);
    editorHost?.addEventListener('keyup', event => { if (event.shiftKey) showFloatingAiButton(); });

    const templateSel = document.getElementById('templateSelect');
    if (templateSel) {
      templateSel.addEventListener('change', () => {
        const candidate = templatesCache.find(template => template.id === templateSel.value);
        if (candidate) {
          renderTemplateMeta(candidate);
          if (!window.CASUAL_DOCS?.isActive()) applyTemplateById(candidate.id, { insertSkeleton: false, silent: true });
        }
        document.getElementById('removeWordTemplate').hidden = !candidate?.custom;
      });
    }

    // Preserve text selection before toolbar dropdowns/menus/dock buttons steal focus
    document.querySelector('.ws-top-chrome')?.addEventListener('mousedown', (e) => {
      if (e.target.closest('button, select, .menu-trigger')) {
        if (window.EDITOR && EDITOR.saveSelection) EDITOR.saveSelection();
      }
    });


    // Right & Left sidebar drag resizing within safe desktop bounds
    const leftResize = document.getElementById('leftResizeHandle');
    if (leftResize) {
      leftResize.addEventListener('mousedown', (e) => {
        if (window.innerWidth <= 768) return;
        e.preventDefault();
        leftResize.classList.add('active');
        const onMove = (ev) => {
          const w = Math.max(210, Math.min(360, ev.clientX));
          document.documentElement.style.setProperty('--ws-left-width', `${w}px`);
        };
        const onUp = () => {
          leftResize.classList.remove('active');
          document.removeEventListener('mousemove', onMove);
          document.removeEventListener('mouseup', onUp);
        };
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
      });
    }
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
      pendingCitationResult = null;
      document.querySelectorAll('.modal-backdrop.open').forEach(m => m.classList.remove('open'));
      closeAiPopover();
      closeMenus();
      closeToolbarOverflow();
      closeMobilePanels();
      if (document.body.classList.contains('print-preview')) {
        document.body.classList.remove('print-preview');
      }
      return;
    }

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (e.shiftKey) saveVersion();
      else saveDraft();
    } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'p') {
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
      if (triggerEl) {
        triggerEl.classList.add('open');
        triggerEl.setAttribute('aria-expanded', 'true');
      }
    }
  }

  function closeMenus() {
    document.querySelectorAll('.menu-dropdown.open').forEach(d => d.classList.remove('open'));
    document.querySelectorAll('.menu-trigger.open').forEach(t => {
      t.classList.remove('open');
      t.setAttribute('aria-expanded', 'false');
    });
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
    if (expanded && window.innerWidth > 768 && window.innerWidth <= 1100) {
      expandSidebar(side === 'left' ? 'right' : 'left', false);
    }
    const cls = side === 'left' ? 'left-collapsed' : 'right-collapsed';
    shell.classList.toggle(cls, !expanded);
    const btnId = side === 'left' ? 'toggleLeftSidebarBtn' : 'toggleRightSidebarBtn';
    document.getElementById(btnId)?.setAttribute('aria-expanded', String(expanded));
    if (side === 'right' && !expanded) document.getElementById('toggleAiDockBtn')?.setAttribute('aria-expanded', 'false');
    const focusActive = shell.classList.contains('left-collapsed') && shell.classList.contains('right-collapsed');
    shell.classList.toggle('editor-focus-mode', focusActive);
    document.getElementById('toggleFocusModeBtn')?.setAttribute('aria-pressed', String(focusActive));
    if (side === 'left' && expanded) window.EDITOR?.updateOutline?.();
  }

  function toggleFocusMode() {
    const shell = document.getElementById('workspaceShell');
    if (!shell) return;
    const entering = !(shell.classList.contains('left-collapsed') && shell.classList.contains('right-collapsed'));
    if (entering) {
      expandSidebar('left', false);
      expandSidebar('right', false);
      showToast('Focus Mode active — sidebars collapsed.', 'info');
    } else {
      expandSidebar('left', true);
    }
  }

  function toggleSidebar(side) {
    const shell = document.getElementById('workspaceShell');
    if (!shell) return;
    const cls = side === 'left' ? 'left-collapsed' : 'right-collapsed';
    expandSidebar(side, shell.classList.contains(cls));
  }

  function toggleAiDock(forceOpen = null) {
    if (window.innerWidth <= 768) {
      const dockOpen = document.getElementById('wsRightSidebar')?.classList.contains('mobile-open')
        && document.getElementById('rpanel-ai')?.classList.contains('active');
      const shouldOpen = forceOpen ?? !dockOpen;
      if (shouldOpen) switchRightTab(document.getElementById('rtab-ai'));
      toggleMobilePanel('right', shouldOpen);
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

  let editorRetry;
  async function retryEditor() {
    if (window.CASUAL_DOCS) return CASUAL_DOCS.retry();
    editorRetry ??= import(`/static/casual-docs/dist/editor.js${document.getElementById('editorRecovery').hidden ? '' : '?retry=' + Date.now()}`)
      .then(() => CASUAL_DOCS.start())
      .catch(() => {
        document.getElementById('editorLoading').hidden = true;
        document.getElementById('editorRecovery').hidden = false;
        document.getElementById('editorRecoveryMessage').textContent = 'The document editor could not start. Retry or download a recovery copy.';
        VERSIONS.loadedDocument(false, 'recovery');
      }).finally(() => { editorRetry = undefined; });
    return editorRetry;
  }

  async function downloadRecoverySource() {
    const originals = await RESEARCH_WORKFLOW.projectOriginals(VERSIONS.getActiveProjectId()).catch(() => []);
    const files = originals.length ? originals.map(source => ({file:source.file, name:source.name})) :
      [{ file: new Blob([EDITOR.getContent()], {type:'text/html'}), name:'STRUCTURA-recovery.html' }];
    for (const {file, name} of files) {
      const link = Object.assign(document.createElement('a'), {href:URL.createObjectURL(file), download:name});
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    }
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
    const html = window.EDITOR ? EDITOR.getContent() : '';
    try {
      const resp = await (window.RESEARCH_WORKFLOW?.processRequest || fetch)('/api/validate-document', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_id: getMappingTemplate()?.id || getActiveTemplateId(),
          blocks: currentBlocks,
          assignments: currentAssignments,
          unassigned_ids: currentUnassignedIds,
          html,
        }),
      });
      const report = await resp.json();
      if (!resp.ok) throw new Error(report.error || 'Validation could not run');
      renderValidationReport(report);
      if (window.innerWidth <= 768) toggleMobilePanel('left', true);
      switchLeftTab(document.getElementById('tab-validation'));
      showToast(`Validation complete: ${report.summary?.warning_count || 0} warning(s)`, 'info');
    } catch (err) {
      showToast('Validation failed: ' + err.message, 'error');
    }
  }

  function focusValidationIssue(code = '', location = '') {
    const cleanCode = String(code || '').trim();
    const cleanLoc = String(location || '').trim();
    if (cleanCode === 'unassigned_blocks' || cleanCode === 'missing_required_sections' || cleanCode === 'empty_optional_sections') {
      switchRightTabByName('mapping');
      if (cleanCode === 'unassigned_blocks') switchLeftTab(document.getElementById('tab-sources'));
      if (window.innerWidth <= 768) toggleMobilePanel('right', true);
      if (cleanLoc) window.CASUAL_DOCS?.navigate?.('', cleanLoc.split(',')[0].trim(), cleanLoc.split(',')[0].trim());
      return;
    }
    if (cleanCode.includes('reference') || cleanCode.includes('citation')) {
      switchRightTabByName('refs');
      window.CASUAL_DOCS?.navigate?.('', 'References', 'References');
      return;
    }
    if (cleanCode === 'duplicate_blocks') {
      const firstId = cleanLoc.split(',')[0].trim();
      if (!window.CASUAL_DOCS?.navigate?.(firstId, '', '')) {
        switchRightTabByName('mapping');
      }
      return;
    }
    switchRightTabByName('structure');
    if (cleanLoc) window.CASUAL_DOCS?.navigate?.('', cleanLoc.split(',')[0].trim(), '');
  }

  function renderValidationReport(report) {
    const box = document.getElementById('validationReportBox');
    if (!box || !report) return;
    const issues = report.issues || [];
    const checks = report.checks || [];
    const warns = report.summary?.warning_count || 0;
    const summaryBg = warns === 0 ? '#EDF3EE' : '#FBF5EA';
    const summaryColor = warns === 0 ? '#203B32' : '#654716';

    box.innerHTML = `
      <div class="val-summary-pill" style="display:flex;align-items:center;gap:6px;background:${summaryBg};color:${summaryColor};">
        ${window.ResearchUI?.icon(warns === 0 ? 'check' : 'alert') || ''}
        <span>${warns === 0 ? 'Manuscript structure looks complete' : `${warns} item(s) to review`}</span>
      </div>
      ${issues.map(i => `
        <div class="val-issue-card">
          <div style="font-weight:700;color:var(--col-text);font-size:11.5px;">${escapeHtml(i.message)}</div>
          ${i.action ? `<div style="font-size:11px;color:var(--col-text-muted);margin-top:3px;">${escapeHtml(i.action)}</div>` : ''}
          <div style="margin-top:5px;">
            <button type="button" class="btn btn-ghost btn-xs val-locate-btn" data-val-code="${escapeHtml(i.code || '')}" data-val-loc="${escapeHtml(i.location || '')}">Locate / Review</button>
          </div>
        </div>
      `).join('')}
      ${checks.map(c => `<div class="val-check-item" style="display:flex;align-items:center;gap:5px;">${window.ResearchUI?.icon('check') || ''} <span>${escapeHtml(c.message)}</span></div>`).join('')}
    `;
    box.querySelectorAll('.val-locate-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        focusValidationIssue(btn.dataset.valCode || '', btn.dataset.valLoc || '');
      });
    });
  }

  function printDocument() {
    closeMenus();
    closeToolbarOverflow();
    if (window.CASUAL_DOCS?.isActive()) return CASUAL_DOCS.print();
    showToast('Open the document before printing.', 'warning');
  }

  function openExportModal() {
    closeMenus();
    window.EXPORT?.prepareDialog?.();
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

  function saveDraft({ asCopy = false } = {}) {
    closeMenus();
    window.VERSIONS?.autosave({ newCopy: asCopy, announce: true });
  }

  function renameDocumentPrompt() {
    closeMenus();
    const docEl = document.getElementById('docName');
    if (!docEl) return;
    docEl.focus();
    const range = document.createRange();
    range.selectNodeContents(docEl);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(range);
    showToast('Type the new document title and press Enter or click away to save.', 'info');
  }

  function openHelpModal() {
    closeMenus();
    document.getElementById('helpModal')?.classList.add('open');
  }

  function showWordCountToast() {
    const text = EDITOR ? EDITOR.getText().trim() : '';
    const words = EDITOR.updateWordCount();
    const chars = text.length;
    showToast(`Word count: ${words.toLocaleString()} words · ${chars.toLocaleString()} characters`, 'info');
  }

  async function openRecentModal() {
    closeMenus();
    const savedList = document.getElementById('savedDocsModalList');
    const samplesList = document.getElementById('samplesModalList');
    if (savedList) {
      let saved = [];
      try {
        const items = await window.VERSIONS.loadProjectsCache();
        if (Array.isArray(items)) saved = items.filter(item => item?.id);
      } catch { showToast('The recent document list could not be read. Try reopening this tab’s recovery draft.', 'warning'); }
      document.getElementById('savedDocCount').textContent = saved.length + ' / ' + DraftStore.limit;
      savedList.innerHTML = saved.length
        ? saved.map(p => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px;border:1px solid var(--col-border);border-radius:var(--radius-xs);margin-bottom:6px;">
              <div><strong>${escapeHtml(String(p.title || 'Untitled'))}</strong><div style="font-size:11px;color:var(--col-text-light);">${escapeHtml(String(p.updated || ''))}</div></div>
              <button class="btn btn-secondary btn-xs" data-project-id="${escapeHtml(String(p.id))}">Open</button>
            </div>
          `).join('')
        : '<div style="color:var(--col-text-muted);font-size:12px;">No saved local drafts yet.</div>';
      savedList.querySelectorAll('[data-project-id]').forEach(button => {
        button.addEventListener('click', async () => {
          if (await loadProject(button.dataset.projectId)) closeModal('recentOpenModal');
        });
      });
    }
    if (samplesList) {
      if (!samplesCache.length) {
        try {
          const r = await fetch(window.RESEARCH_WORKFLOW?.url('/api/samples') || '/api/samples');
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
      const r = await fetch(window.RESEARCH_WORKFLOW?.url(`/api/samples/${encodeURIComponent(sampleId)}`) || `/api/samples/${encodeURIComponent(sampleId)}`);
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || 'Failed to load sample');
      if (!await switchDocumentContext()) return hideLoading();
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
      const template = getSelectedTemplate()?.custom ? 'general' : activeTemplateId;
      applyStructuringResult(await AI.structureResearch({blocks: currentBlocks, template_id: template, mode: 'auto'}));
    } catch (err) {
      hideLoading();
      showToast('Sample load error: ' + err.message, 'error');
    }
  }

  // ── Research Language Engine (RLE) Status (Background / Settings Modal) ──
  async function fetchHealthWithTimeout(timeoutMs = 90000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const r = await RESEARCH_WORKFLOW.request('/api/health', { signal: controller.signal });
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
      const { ok, data } = await fetchHealthWithTimeout();
      if (ok && data.status === 'ok') {
        const cap = data.capabilities || {};
        if (dot) dot.className = 'ws-status-dot';
        if (text) text.textContent = 'Document processing available';
        if (details) {
          const rssMb = cap.rss_mb != null ? `${cap.rss_mb} MB RSS` : 'n/a';
          const availMb = cap.system_available_mb != null ? `${cap.system_available_mb} MB free RAM` : 'n/a';
          details.textContent = `BGE ONNX: ${cap.bge_available ? 'cached' : 'fallback'} · Qwen GGUF: ${cap.qwen_available ? 'cached' : 'unavailable'} · Memory: ${rssMb} (${availMb})`;
        }
      } else {
        if (dot) dot.className = 'ws-status-dot error';
        if (text) text.textContent = RESEARCH_WORKFLOW.preview ? 'Preview mode' : 'Document processing unavailable';
      }
    } catch {
      if (dot) dot.className = 'ws-status-dot error';
      if (text) text.textContent = 'Document processing unavailable';
    }
  }

  function syncActionButtons(hasEditorText = false) {
    const append = document.getElementById('appendSourcesBtn');
    if (append) append.hidden = !queuedSourceBlocks.length;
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
    if (tab) {
      switchRightTab(tab);
      if (window.innerWidth <= 768) toggleMobilePanel('right', true);
    }
  }

  // ── Templates & Page Formatting ────────────────────────────────
  async function fetchTemplates() {
    try {
      const stored = JSON.parse(localStorage.getItem(customTemplateKey) || '[]');
      if (Array.isArray(stored)) customTemplates = stored.filter(item => item?.custom && item.id?.startsWith('custom-') && item.name && item.page && item.typography && item.layout);
    } catch {}
    try {
      const r = await RESEARCH_WORKFLOW.request('/api/templates', {signal:AbortSignal.timeout(90000)});
      const data = await r.json();
      templatesCache = [...(data.templates || []), ...customTemplates];
    } catch {
      templatesCache = customTemplates.slice();
    }
    populateTemplateSelect(templatesCache);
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
    return activeTemplateId || 'ieee';
  }

  function getMappingTemplate() {
    return templatesCache.find(template => template.id === mappingTemplateId) || getSelectedTemplate();
  }

  function renderTemplateMeta(tpl) {
    const box = document.getElementById('templateMetaBox');
    if (!box || !tpl) return;
    const cols = tpl.layout?.columns || 1;
    const pg = tpl.page?.size || 'A4';
    const orient = tpl.page?.orientation || 'portrait';
    const font = tpl.typography?.docx_font || tpl.typography?.font_family || 'Georgia';
    const secs = tpl.sections || [];
    box.innerHTML = `
      ${window.ResearchUI?.preview(tpl) || ''}
      <strong>${escapeHtml(tpl.name)}</strong>
      <small>${escapeHtml(pg)} · ${cols} column${cols === 1 ? '' : 's'}</small>
      <details class="outline-summary"><summary>Format details</summary>
        <p>${escapeHtml(orient)} · ${escapeHtml(font)} ${tpl.typography?.body_size_pt || 11} pt</p>
        <p>Line spacing ${tpl.typography?.line_spacing || 1.5}${tpl.page?.margins_mm ? ` · Margins ${['top','right','bottom','left'].map(side => tpl.page.margins_mm[side]).join(' / ')} mm` : ''}</p>
        <p>${secs.map(s => escapeHtml(s.label)).join(' · ')}</p>
        ${tpl.compliance_note ? `<p>${escapeHtml(tpl.compliance_note)}</p>` : ''}
        ${tpl.guideline_url?.startsWith('https://') ? `<a href="${escapeHtml(tpl.guideline_url)}" target="_blank" rel="noopener">Publisher guidance</a>` : ''}
      </details>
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

  // Never include custom names, exception messages, manuscript data or paths.
  function reportEditorEvent(action, {previous, format, start} = {}) {
    const known = id => templatesCache.some(t => !t.custom && t.id === id) ? id : 'custom';
    try {
      void fetch(window.RESEARCH_WORKFLOW?.url('/api/events/editor') || '/api/events/editor', {
        method:'POST', headers:{'Content-Type':'application/json'}, referrerPolicy:'no-referrer',
        body:JSON.stringify({action, template:known(activeTemplateId), previous:known(previous), format,
          elapsed:start == null ? undefined : Math.round(performance.now() - start)}),
      }).catch(() => {});
    } catch { /* Monitoring is optional during offline editing. */ }
  }

  async function applyTemplateById(templateId, { insertSkeleton = false, silent = false, isBlankFlow = false } = {}) {
    if (!templatesCache.length) await fetchTemplates();
    const tpl = templatesCache.find(t => t.id === templateId);
    if (!tpl) return showToast('That template is unavailable. Your layout is unchanged.', 'warning');

    const previous = activeTemplateId;
    activeTemplateId = tpl.id;
    const sel = document.getElementById('templateSelect');
    if (sel) sel.value = tpl.id;

    applyLayoutConfig(tpl, tpl.id);
    reportEditorEvent('template_selected', {previous});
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

  async function applySelectedTemplateLayout() {
    const select = document.getElementById('templateSelect');
    const next = templatesCache.find(template => template.id === select.value);
    if (!next || templateBusy || next.id === activeTemplateId) return;
    if (!window.CASUAL_DOCS?.isActive()) return showToast('Open the manuscript before applying a template.', 'info');
    const rebuild = canonicalBlocks.length && !next.custom;
    const change = rebuild ? 'Rebuild from original sources? Editor-only changes remain in Versions.'
      : next.custom ? 'Apply this custom layout to the existing text?'
      : 'Original source blocks are unavailable. Keep the edited text and apply layout only? Reimport originals for full restructuring.';
    if (!window.confirm(next.name + ' · ' + change + ' The current draft will be saved.')) {
      select.value = activeTemplateId;
      renderTemplateMeta(getSelectedTemplate());
      return;
    }
    const previous = getLayoutConfig();
    const previousId = activeTemplateId;
    const start = performance.now();
    templateBusy = true;
    let checkpoint, replacing = false;
    const original = CASUAL_DOCS.manuscript?.().doc;
    try {
      checkpoint = await VERSIONS.save('Before template change', {silent:true});
      if (!checkpoint) {
        select.value = previousId;
        return;
      }
      if (rebuild) {
        showLoading('Rebuilding from original source…');
        const input = RESEARCH_WORKFLOW.sourceDraft(next.id,canonicalBlocks,canonicalTitle);
        const result = await RESEARCH_WORKFLOW.structure(input, (pct,msg)=>{
          setLoadingProgress(pct);
          if (msg) setLoadingMsg(msg);
        });
        hideLoading();
        const choices = await RESEARCH_WORKFLOW.reviewSections(result);
        if (choices === null) {
          select.value = previousId;
          renderTemplateMeta(getSelectedTemplate());
          return;
        }
        const draft = RESEARCH_WORKFLOW.applySectionChoices(result,choices);
        const originals = draft.native_docx_source
          ? await RESEARCH_WORKFLOW.projectOriginals(VERSIONS.getActiveProjectId()) : [];
        if (!CASUAL_DOCS.isActive() || CASUAL_DOCS.manuscript().doc !== original)
          throw new Error('The draft changed during review. Save your changes and try again.');
        replacing = true;
        if (!await applyStructuringResult(draft,{originals}))
          throw new Error('The new template could not open. Restoring the saved version.');
      } else {
        applyLayoutConfig(next, next.id);
        CASUAL_DOCS.applyLayout(getLayoutConfig(), true);
      }
      reportEditorEvent('template_switched', {previous:previousId, start});
      if (!rebuild) await VERSIONS.autosave();
      renderTemplateMeta(next);
      renderCitationRuleBox(next);
      showToast(`Applied ${next.name}`, 'success');
    } catch (error) {
      reportEditorEvent('template_failed', {previous:previousId, start});
      applyLayoutConfig(previous, previousId);
      if (replacing && checkpoint?.nativeKey) {
        document.getElementById('docName').textContent = checkpoint.docName;
        await EDITOR.setRawHTML(checkpoint.content,{nativeKey:checkpoint.nativeKey});
      }
      select.value = previousId;
      renderTemplateMeta(getSelectedTemplate());
      showToast(error.message, 'error');
    } finally { templateBusy = false; hideLoading(); }
  }

  async function importWordTemplate(file, options) {
    if (!file) return;
    if (file.size > 4 * 1024 * 1024) return showToast('Choose a Word template under 4 MiB.', 'error');
    const form = new FormData();
    form.append('file', file);
    if (templateBusy) return;
    templateBusy = true;
    showLoading('Checking Word template…');
    try {
      candidateTemplate = await RESEARCH_WORKFLOW.upload('/api/import-template', form, (percent, message) => {
        setLoadingProgress(percent);
        if (message) setLoadingMsg(message);
      }, options);
      const { page, layout, typography, warnings } = candidateTemplate;
      document.getElementById('wordTemplateName').value = file.name.replace(/\.dot?x$|\.docx$/i, '').slice(0, 64);
      document.getElementById('wordTemplateDetails').textContent =
        `${page.width_mm} × ${page.height_mm} mm · ${layout.columns} column(s) · ${typography.docx_font} ${typography.body_size_pt} pt. ${warnings.join(' ')}`;
      document.getElementById('wordTemplateStatus').textContent = '';
      document.getElementById('wordTemplateDialog').showModal();
      const retry = document.getElementById('retryWorkspaceFiles');
      if (retry) retry.hidden = true;
    } catch (error) {
      const retry = document.getElementById('retryWorkspaceFiles');
      if (retry) retry.hidden = false;
      showToast(error.message, 'error');
    } finally { hideLoading(); templateBusy = false; }
  }

  function updateCustomTemplates(next) {
    localStorage.setItem(customTemplateKey, JSON.stringify(next));
    templatesCache = [...templatesCache.filter(template => !template.custom), ...next];
    customTemplates = next;
    populateTemplateSelect(templatesCache);
  }

  function saveWordTemplate(event) {
    event.preventDefault();
    const name = document.getElementById('wordTemplateName').value.trim();
    const status = document.getElementById('wordTemplateStatus');
    if (!candidateTemplate || !name) { status.textContent = 'Enter a template name.'; return; }
    if (customTemplates.some(item => item.name.toLowerCase() === name.toLowerCase())) {
      status.textContent = 'Choose a unique name for this template.'; return;
    }
    if (customTemplates.length >= 30) { status.textContent = 'Remove a template before saving another.'; return; }
    const { warnings, ...layout } = candidateTemplate;
    const template = { ...layout, id:'custom-' + crypto.randomUUID(), name, custom:true,
      sections: templatesCache.find(item => item.id === 'general')?.sections || [],
      compliance_note:warnings.join(' ') };
    try {
      updateCustomTemplates([...customTemplates, template]);
      document.getElementById('templateSelect').value = template.id;
      renderTemplateMeta(template);
      document.getElementById('removeWordTemplate').hidden = false;
      document.getElementById('wordTemplateDialog').close();
      showToast('Template saved. Select Apply template to use it.', 'success');
    } catch { status.textContent = 'The browser could not save this template.'; }
  }

  function removeWordTemplate() {
    const id = document.getElementById('templateSelect').value;
    const template = customTemplates.find(item => item.id === id);
    if (!template || !confirm(`Remove “${template.name}” from your template library?`)) return;
    try {
      updateCustomTemplates(customTemplates.filter(item => item.id !== id));
      document.getElementById('removeWordTemplate').hidden = true;
      showToast('Template removed. Saved manuscripts retain their page settings.', 'success');
    } catch { showToast('The browser could not remove the template.', 'error'); }
  }

  function insertSelectedTemplateSkeleton() {
    if (!window.CASUAL_DOCS?.isActive()) return;
    const template = templatesCache.find(item => item.id === document.getElementById('templateSelect').value);
    const have = new Set(CASUAL_DOCS.outline().map(item => normalizeHeading(item.text)));
    const headings = (template?.sections || []).filter(section => !have.has(normalizeHeading(section.label)));
    if (!headings.length) return showToast('All selected template headings are already present.', 'info');
    CASUAL_DOCS.insertHTML(headings.map(section => `<h2>${escapeHtml(section.label)}</h2>`).join(''), 'append');
    showToast('Missing headings added to the end of the manuscript.', 'success');
  }

  function applyLayoutConfig(cfg = {}, templateId = null) {
    if (!cfg) return;
    currentLayoutConfig = cfg;
    if (templateId) {
      activeTemplateId = templateId;
      const select = document.getElementById('templateSelect');
      if (select) select.value = templateId;
    }

    const p = cfg.page || {};
    const m = p.margins_mm || {};
    const l = cfg.layout || {};
    const hf = cfg.header_footer || {};

    const setVal = (id, val) => { const el = document.getElementById(id); if (el && val !== undefined) el.value = String(val); };
    const setChk = (id, val) => { const el = document.getElementById(id); if (el && val !== undefined) el.checked = Boolean(val); };

    const pageSelect = document.getElementById('pageSizeSelect');
    pageSelect?.querySelector('option[value="Custom"]')?.remove();
    if (pageSelect && p.size === 'Custom') {
      const option = document.createElement('option');
      option.value = 'Custom';
      option.textContent = `${p.width_mm} × ${p.height_mm} mm`;
      pageSelect.append(option);
    }
    setVal('pageSizeSelect', p.size || 'A4');
    setVal('orientationSelect', (p.orientation || 'portrait').toLowerCase());
    setVal('columnLayoutSelect', String(l.columns || 1));
    setVal('marginTopInput', m.top ?? 25.4);
    setVal('marginBottomInput', m.bottom ?? 25.4);
    setVal('marginLeftInput', m.left ?? 25.4);
    setVal('marginRightInput', m.right ?? 25.4);
    setVal('paraSpacingInput', cfg.typography?.paragraph_spacing_pt ?? l.paragraph_spacing_pt ?? 6);
    setVal('headerTextInput', hf.header_text || '');
    setVal('footerTextInput', hf.footer_text || '');
    setChk('showHeaderChk', hf.show_header !== false);
    setChk('showPageNumsChk', hf.show_page_numbers !== false);
    setChk('exportPgNums', hf.show_page_numbers !== false);
    setChk('exportHdrFtr', !!(hf.show_header || hf.show_footer));

    window.EDITOR?.updateWordCount();
  }

  function getLayoutConfig() {
    const base = currentLayoutConfig || getSelectedTemplate() || {};
    const pageSize = document.getElementById('pageSizeSelect')?.value || base.page?.size || 'A4';
    const orientation = (document.getElementById('orientationSelect')?.value || base.page?.orientation || 'portrait').toLowerCase();
    const isLetter = pageSize === 'Letter';
    const isCustom = pageSize === 'Custom' && base.page?.width_mm && base.page?.height_mm;
    const baseW = isCustom ? Math.min(base.page.width_mm, base.page.height_mm) : isLetter ? 215.9 : 210;
    const baseH = isCustom ? Math.max(base.page.width_mm, base.page.height_mm) : isLetter ? 279.4 : 297;
    const cols = parseInt(document.getElementById('columnLayoutSelect')?.value || base.layout?.columns || '1', 10);
    const num = (id, fallback) => {
      const v = parseFloat(document.getElementById(id)?.value);
      return Number.isFinite(v) ? v : fallback;
    };
    const showHeader = document.getElementById('showHeaderChk')?.checked ?? true;
    const showPg = document.getElementById('showPageNumsChk')?.checked ?? true;
    const headerText = document.getElementById('headerTextInput')?.value ?? '';
    const footerText = document.getElementById('footerTextInput')?.value ?? '';
    // The active editor uses the native document package, not the legacy page1 CSS.
    const pageStyle = window.CASUAL_DOCS?.isActive() ? null : document.getElementById('page1')?.style;
    const fontSel = pageStyle?.getPropertyValue('--doc-font') || base.typography?.font_family || 'Georgia, serif';
    const sizeStr = pageStyle?.getPropertyValue('--doc-size') || `${base.typography?.body_size_pt || 11}pt`;
    const bodyPt = parseFloat(sizeStr) || 11;
    const lineSpacing = parseFloat(pageStyle?.getPropertyValue('--doc-line-height') || base.typography?.line_spacing || '1.5');

    return {
      id: activeTemplateId || base.id,
      citation_style: base.citation_style,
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
        ...base.typography,
        font_family: fontSel,
        docx_font: base.typography?.docx_font || fontSel.split(',')[0].replace(/['"]/g, '').trim(),
        body_size_pt: bodyPt,
        heading_sizes_pt: base.typography?.heading_sizes_pt,
        line_spacing: Number.isFinite(lineSpacing) ? lineSpacing : 1.5,
        paragraph_spacing_pt: num('paraSpacingInput', 6),
      },
      layout: {
        ...base.layout,
        columns: cols === 2 ? 2 : 1,
        column_gap_mm: base.layout?.column_gap_mm ?? 6.35,
        paragraph_spacing_pt: num('paraSpacingInput', 6),
      },
      header_footer: {
        ...base.header_footer,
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
    window.EDITOR?.updateWordCount();
    if (window.CASUAL_DOCS?.isActive()) {
      try { CASUAL_DOCS.applyLayout(cfg); }
      catch (error) { showToast(error.message, 'error'); }
    } else window.VERSIONS?.autosave();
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
  async function switchDocumentContext(projectId = null) {
    if (window.VERSIONS?.isDirty() && !await VERSIONS.autosave()) {
      showToast('The current draft could not be saved. Free browser storage before switching documents.', 'error');
      return false;
    }
    rawDocText = '';
    window.EXPERIMENT_RECORDS?.restore(null);
    queuedSourceBlocks = [];
    canonicalBlocks = [];
    currentBlocks = [];
    currentBlockMap = {};
    currentAssignments = {};
    mappingTemplateId = null;
    currentUnassignedIds = [];
    currentAmbiguousIds = [];
    currentDuplicates = [];
    currentMissingSections = [];
    hideTraceBar();
    window.EDITOR?.clearSavedSelection();
    window.UPLOAD?.reset();
    window.AI?.setDocumentContext('', null);
    window.VERSIONS?.setActiveProjectId(projectId);
    window.WorkspaceModes?.setMode('editor');
    window.AI_DOCK?.resetDocumentContext();
    return true;
  }

  async function newBlankDocument() {
    closeMenus();
    if (!await switchDocumentContext()) return;
    setBlankModeVisibility(true);
    setModeBadge('Blank Editor');

    if (window.AI) AI.setDocumentContext('', null);
    if (window.EDITOR) EDITOR.setRawHTML('<p></p>', { recordUndo: false });
    const docName = document.getElementById('docName');
    if (docName) docName.textContent = 'Untitled Document';

    await applyTemplateById('custom_blank', { insertSkeleton: false, silent: true, isBlankFlow: true });
    updateReferencesPanel('');
    renderMappingPanel();
    syncActionButtons(false);
    window.VERSIONS?.autosave();
    showToast('Opened new blank document', 'success');
  }

  // ── Mode C: Import Existing Document ───────────────────────────
  function triggerImportDocument() {
    closeMenus();
    document.getElementById('importDocInput')?.click();
  }

  async function handleImportDocument(file, options) {
    showLoading(`Importing ${file.name}…`);
    setLoadingMsg('Uploading document…');

    const fd = new FormData();
    fd.append('file', file);

    try {
      const data = await RESEARCH_WORKFLOW.upload('/api/import-document', fd, (percentage, message) => {
        setLoadingProgress(percentage);
        if (message || percentage === undefined) setLoadingMsg(message || 'Starting import…');
      }, options);
      const retry = document.getElementById('retryWorkspaceFiles');
      if (retry) retry.hidden = true;
      if (!await switchDocumentContext()) return hideLoading();
      rememberOriginals([{file,name:data.filename || file.name}]);
      if (window.EDITOR) EDITOR.setRawHTML(data.html || '<p></p>', {
        recordUndo: false,
        nativeInput: data.type === 'docx' ? file : undefined,
        nativeBlocks: data.blocks,
      });
      const docName = document.getElementById('docName');
      if (docName && data.title) docName.textContent = data.title;

      currentBlocks = [];
      currentAssignments = {};
      setBlankModeVisibility(true);
      setModeBadge('Imported Doc');
      setDocumentText(data.text || EDITOR.getText(), [], {blocks:data.blocks || []});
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
      const retry = document.getElementById('retryWorkspaceFiles');
      if (retry) retry.hidden = false;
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
  function rememberOriginals(files) {
    if (!files.some(source => source.file)) return;
    RESEARCH_WORKFLOW.addOriginals(VERSIONS.getActiveProjectId(), files)
      .then(() => window.WorkspaceModes?.refreshSources())
      .catch(error => showToast(error.message || 'Original could not be retained in the browser.', 'warning'));
  }

  function setDocumentText(text, files = [], meta = null) {
    rawDocText = text || '';
    if (meta?.append) {
      const offset = [...currentBlocks, ...queuedSourceBlocks].reduce((n,b) => Math.max(n, Number(b.source_index) || 1), 0);
      queuedSourceBlocks = [...queuedSourceBlocks, ...meta.blocks.map(block => ({
        ...block, source_index:offset + (Number(block.source_index) || 1),
      }))];
      switchRightTabByName('mapping');
    } else if (meta?.blocks) {
      canonicalBlocks = structuredClone(meta.blocks);
      canonicalTitle = document.getElementById('docName')?.textContent?.trim() || '';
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
    if (!refsList) return;
    const refs = extractReferences(text || '');
    if (refs.length > 0) {
      refsList.innerHTML = refs.slice(0, 30).map(r =>
        `<div class="ref-item"><div class="citation-ref">Detected Reference</div><div class="citation-text">${escapeHtml(r)}</div></div>`
      ).join('');
    } else refsList.textContent = 'No references detected.';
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
    structuringMode = ['manual','preserve'].includes(mode) ? mode : 'native';
  }

  const normalizeHeading = text => text.toLowerCase().replace(/^([\divx.]+[.)]?\s+)/i, '').trim();
  let structuring = false;

  function structuringTemplate() {
    const template = getMappingTemplate();
    return !template?.sections?.length || template.id === 'custom_blank' || template.custom
      ? templatesCache.find(item => item.id === 'general') : template;
  }

  function destinations(snapshot) {
    const sections = structuringTemplate()?.sections || [];
    return sections.filter(section => !/^(title|references|appendices|appendix|author)/i.test(section.id))
      .map(section => ({
        id: section.id, label: section.label,
        heading: snapshot.blocks.find(block => block.heading && normalizeHeading(block.text) === normalizeHeading(section.label))?.index,
      }));
  }

  function showOrganize(title, message, build) {
    const dialog = document.getElementById('organizeDialog');
    const list = document.getElementById('organizeItems');
    const apply = document.getElementById('organizeApply');
    const status = document.getElementById('organizeStatus');
    document.getElementById('organizeTitle').textContent = title;
    status.textContent = message;
    list.replaceChildren();
    apply.hidden = !build;
    apply.disabled = false;
    apply.onclick = null;
    if (build) build(list, apply, status);
    if (!dialog.open) dialog.showModal();
  }

  async function commitOrganize(snapshot, moves, apply, status) {
    if (!moves.length) { status.textContent = 'Select at least one proposed move.'; return; }
    apply.disabled = true;
    try {
      if (!await VERSIONS.save('Before structuring', {silent:true})) throw new Error('Save a recovery checkpoint before applying these changes.');
      const changed = CASUAL_DOCS.organize(snapshot, moves);
      document.getElementById('organizeDialog').close();
      if (changed) {
        window.EDITOR.updateOutline();
        void VERSIONS.autosave();
      }
      document.getElementById('structureStatus').textContent = changed
        ? 'Manuscript updated. Use Undo or Versions to recover the previous order.' : 'These paragraphs are already in the requested order.';
    } catch (error) { status.textContent = error.message; }
    finally { apply.disabled = false; }
  }

  async function structureResearchContent() {
    if (structuring) return;
    if (!window.CASUAL_DOCS?.isActive()) return showToast('Open a manuscript before structuring.', 'info');
    const snapshot = CASUAL_DOCS.manuscript();
    const candidates = snapshot.blocks.filter(block => block.movable && block.text.length >= 20 &&
      !/^(references|bibliography|works cited|appendix|acknowledg)/i.test(normalizeHeading(block.section)));
    if (!candidates.length) return showOrganize('Engine Structuring', 'There are no eligible manuscript paragraphs to organize.');
    if (candidates.length > 600) return showOrganize('Engine Structuring', 'This manuscript has more than 600 eligible paragraphs. Use Manual Structuring to reorganize selected paragraphs.');
    const targets = destinations(snapshot);
    const button = document.getElementById('structureResearchBtn');
    structuring = button.disabled = true;
    showLoading('Analyzing current manuscript…');
    try {
      const response = await RESEARCH_WORKFLOW.processRequest('/api/structure-preview', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({ template_id: structuringTemplate()?.id || 'general',
          blocks:candidates.map(item => ({ id:`live-${item.index}`, text:item.text })), }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Could not prepare the manuscript preview.');
      if (!CASUAL_DOCS.isActive() || CASUAL_DOCS.manuscript().doc !== snapshot.doc) throw new Error('The manuscript changed during analysis. Run Engine Structuring again.');
      const proposals = [];
      for (const target of targets) {
        for (const id of result.assignments?.[target.id] || []) {
          const item = candidates.find(block => `live-${block.index}` === id);
          const score = result.block_map?.[id]?.confidence ?? 0;
          if (item && normalizeHeading(item.section) !== normalizeHeading(target.label) && (!item.section || score >= 65)) {
            proposals.push({ ...target, index:item.index, text:item.text, previous:item.section, score });
          }
        }
      }
      if (!proposals.length) return showOrganize('Engine Structuring', 'No confident section changes were found.');
      showOrganize('Engine Structuring', 'Review the proposed moves. Each selected paragraph will keep its existing content and formatting.', (list, apply, status) => {
        const choices = proposals.map(move => {
          const row = document.createElement('label');
          const checkbox = Object.assign(document.createElement('input'), { type:'checkbox', checked:true });
          const text = document.createElement('span');
          text.textContent = `${move.previous || 'Unsectioned'} → ${move.label}. ${move.text.slice(0, 145)}`;
          row.append(checkbox, text);
          list.append(row);
          return checkbox;
        });
        apply.onclick = () => commitOrganize(snapshot, proposals.filter((_, index) => choices[index].checked), apply, status);
      });
    } catch (error) { showOrganize('Engine Structuring', error.message); }
    finally { structuring = button.disabled = false; hideLoading(); }
  }

  function manualStructure(requestedIndex) {
    if (!window.CASUAL_DOCS?.isActive()) return showToast('Open a manuscript before structuring.', 'info');
    const snapshot = CASUAL_DOCS.manuscript();
    const candidates = snapshot.blocks.filter(block => block.movable);
    if (!candidates.length) return showOrganize('Manual Structuring', 'Add a manuscript paragraph before assigning sections.');
    const targets = destinations(snapshot);
    const selected = candidates.filter(block => block.selected || block.index === requestedIndex);
    showOrganize('Manual Structuring', 'Choose paragraphs and a destination. To reorder one paragraph, choose a neighbor and position.', (list, apply, status) => {
      const choice = Object.assign(document.createElement('select'), { multiple:true, size:5, className:'input' });
      choice.setAttribute('aria-label', 'Manuscript paragraphs');
      for (const item of candidates) choice.add(new Option(item.text.slice(0, 125), item.index, false, selected.includes(item)));
      const destination = Object.assign(document.createElement('select'), { className:'input' });
      destination.setAttribute('aria-label', 'Move paragraphs to');
      destination.add(new Option('Choose a section', ''));
      targets.forEach((target, index) => destination.add(new Option(target.label, `section-${index}`)));
      destination.add(new Option('Before a paragraph', 'before'));
      destination.add(new Option('After a paragraph', 'after'));
      const neighbor = Object.assign(document.createElement('select'), { className:'input', hidden:true });
      neighbor.setAttribute('aria-label', 'Neighbor paragraph');
      candidates.forEach(item => neighbor.add(new Option(item.text.slice(0, 125), item.index)));
      destination.onchange = () => { neighbor.hidden = !['before', 'after'].includes(destination.value); };
      list.append(choice, destination, neighbor);
      apply.onclick = () => {
        const indices = Array.from(choice.selectedOptions, option => Number(option.value));
        const position = destination.value;
        if (!position) { status.textContent = 'Choose a section or relative position.'; return; }
        if (position.startsWith('section-')) {
          const target = targets[Number(position.slice(8))];
          return commitOrganize(snapshot, indices.map(index => ({ ...target, index })), apply, status);
        }
        if (indices.length !== 1 || indices[0] === Number(neighbor.value)) {
          status.textContent = 'Choose one paragraph and a different neighbor.'; return;
        }
        return commitOrganize(snapshot, [{index:indices[0], relative:Number(neighbor.value), after:position === 'after'}], apply, status);
      };
    });
  }

  async function addSourcesToManuscript() {
    if (structuring || !queuedSourceBlocks.length || !window.CASUAL_DOCS?.isActive()) return;
    const input = queuedSourceBlocks;
    const snapshot = CASUAL_DOCS.manuscript();
    if (!confirm(`Add ${input.length} source blocks to this manuscript?`)) return;
    structuring = true;
    showLoading('Preparing uploaded research…');
    try {
      const blocks = input.map((block,position) => ({ ...block, position, id: 'added-' + crypto.randomUUID() }));
      const result = await AI.structureResearch({ mode:'auto', template_id:structuringTemplate()?.id || 'general', blocks });
      if (!await VERSIONS.save('Before adding research', {silent:true})) return;
      const incoming = new DOMParser().parseFromString(result.assembled_html, 'text/html');
      incoming.querySelectorAll('[data-document-title], .missing-section-placeholder, [data-missing-section]').forEach(node => node.remove());
      for (const section of result.missing_sections || []) {
        incoming.querySelector(`h2[data-section-id="${CSS.escape(section.id)}"]:not([data-block-id])`)?.remove();
      }
      incoming.querySelectorAll('section').forEach(section => {
        if (!section.querySelector('[data-block-id]')) section.remove();
      });
      await CASUAL_DOCS.appendStructured(incoming.body.innerHTML, snapshot);
      restoreResearchState({
        ...getWorkspaceState({includeHTML:false}),
        canonicalBlocks: currentBlocks.length && !canonicalBlocks.length ? [] :
          [...canonicalBlocks, ...blocks.map((block,i)=>({...block,position:canonicalBlocks.length+i}))],
        blocks:[...currentBlocks, ...(result.blocks || blocks)],
        assignments:Object.fromEntries([...new Set([...Object.keys(currentAssignments), ...Object.keys(result.assignments || {})])]
          .map(key => [key, [...(currentAssignments[key] || []), ...(result.assignments?.[key] || [])]])),
      });
      if (queuedSourceBlocks === input) queuedSourceBlocks = [];
      syncActionButtons();
      void VERSIONS.autosave();
      showToast('Research added. Review the new content and its source links.', 'success');
    } catch (error) { showToast(error.message, 'error'); }
    finally { structuring = false; hideLoading(); }
  }

  function applyStructuringResult(res, { keepCollapsed = false, originals = [] } = {}) {
    if (!res) return;
    setBlankModeVisibility(false);
    const usedMode = (res.mode_used || structuringMode || 'native').toLowerCase();
    setStructuringMode(usedMode);
    setModeBadge(usedMode === 'manual' ? 'Manual mapping' : usedMode === 'preserve' ? 'Preserve & Format' : 'Structured draft');

    activeTemplateId = res.template_id || activeTemplateId;
    mappingTemplateId = activeTemplateId;
    const sel = document.getElementById('templateSelect');
    if (sel) sel.value = activeTemplateId;

    if (Array.isArray(res.canonical_blocks)) {
      canonicalBlocks = res.canonical_blocks;
      canonicalTitle = res.canonical_title || '';
    }
    currentBlocks = res.blocks || [];
    currentBlockMap = res.block_map || {};
    if (!Object.keys(currentBlockMap).length && currentBlocks.length) {
      currentBlocks.forEach(b => { currentBlockMap[b.id] = b; });
    }
    currentAssignments = res.assignments || {};
    currentUnassignedIds = res.unassigned_ids || [];
    currentAmbiguousIds = res.ambiguous_ids || [];
    currentDuplicates = Array.isArray(res.duplicates) ? res.duplicates : [];
    currentMissingSections = res.missing_sections || [];

    const wordOriginal = res.native_docx_source && originals.find(source => source.name===res.native_docx_source)?.file;
    if (res.native_docx_source && !wordOriginal) showToast('The original Word package is unavailable. Review the reconstructed draft before exporting.','error');
    if (res.native_package_review) showToast('This mixed-source draft reconstructs Word content. Check notes, drawings, and page furniture against the original files.','warning');
    // The HTML-to-Word bridge reads the layout synchronously when opening.
    if (res.template) applyLayoutConfig(res.template, activeTemplateId);
    const opened = window.EDITOR && EDITOR.setRawHTML(res.assembled_html || '<p></p>',{
      nativeInput:wordOriginal || undefined,
      nativeBlocks:wordOriginal ? currentBlocks : undefined,
    });
    const docName = document.getElementById('docName');
    if (docName && res.title) docName.textContent = res.title;

    if (res.template) {
      renderTemplateMeta(res.template);
      renderCitationRuleBox(res.template);
      if (window.TREE) TREE.renderTemplateSections(res.template, currentAssignments);
    }

    renderMissingSections(currentMissingSections);
    renderMappingPanel();
    if (res.validation) renderValidationReport(res.validation);
    updateReferencesPanel((res.references || []).join('\n') || (EDITOR ? EDITOR.getText() : ''));
    syncActionButtons(true);

    if (!keepCollapsed && (currentUnassignedIds.length > 0 || currentDuplicates.length > 0 || usedMode === 'manual')) {
      switchRightTabByName('mapping');
    }
    return opened;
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
    const tpl = getMappingTemplate();
    const sections = tpl?.sections || [];


    const dupEntries = Array.isArray(currentDuplicates) ? currentDuplicates : [];
    if (dupEl) {
      if (dupEntries.length > 0) {
        dupEl.classList.remove('hidden');
        dupEl.innerHTML = `<strong>Duplicate assignments:</strong> ${dupEntries.map(d => `<code>${escapeHtml(d.block_id || '')}</code> → ${(d.section_ids || []).map(s => escapeHtml(s)).join(', ')}`).join('; ')}. Open Manual Structuring to change the manuscript.`;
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
      const unIds = structuringMode === 'preserve'
        ? currentBlocks.filter(b => b.review_reason).map(b => b.id)
        : currentBlocks.map(b => b.id).filter(id => !(blockToSections[id] || []).length);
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
                ${renderSourceImage(b)}
                <div style="font-size:12px;color:var(--col-text);margin-bottom:4px;">${escapeHtml((b.text || '').slice(0, 140))}${(b.text || '').length > 140 ? '…' : ''}</div>
                ${b.review_reason || info.reason ? `<div class="text-sm text-muted">${escapeHtml(b.review_reason || info.reason)}</div>` : ''}
                ${b.metadata?.pdf_layout ? `<button type="button" class="btn btn-ghost btn-xs" data-block="${escapeHtml(bid)}" onclick="APP.openMappedSource(this.dataset.block)">Compare source</button>` : ''}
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

  function reassignBlock(blockId) {
    const block = window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.manuscript().blocks.find(item => item.blockId === blockId);
    renderMappingPanel();
    if (block?.movable) manualStructure(block.index);
    else showToast('Review this source object in Source Compare. Manual Structuring moves manuscript paragraphs.', 'info');
  }

  function showSourceTrace(source, text = '') {
    const bid = source?.['data-block-id'];
    if (!bid) return hideTraceBar();
    const srcFile = source['data-source'] || 'Source Notes';
    const srcPage = source['data-page'];
    activeTraceBlockId = bid;

    const bar = document.getElementById('traceBar');
    const info = document.getElementById('traceBarInfo');
    if (info) {
      const blk = currentBlockMap[bid];
      const preview = (blk?.text || text).trim().slice(0, 85);
      info.textContent = `Source: ${srcFile}${srcPage ? ` (p.${srcPage})` : ''} · Block ${bid} · "${preview}${preview.length >= 85 ? '…' : ''}"`;
      info.title = info.textContent;
    }
    if (bar) bar.classList.remove('hidden');
    const metadata = currentBlockMap[bid]?.metadata || currentBlocks.find(block => block.id === bid)?.metadata;
    const bbox = source['data-bbox']?.split(',').map(Number);
    window.WorkspaceModes?.trace(srcFile, Number(srcPage), metadata || {bbox});
  }

  async function openResearchDNA() {
    closeMenus();
    const dialog = document.getElementById('researchDNA');
    const input = document.getElementById('dnaFilter');
    const list = document.getElementById('dnaResults');
    const overview = document.getElementById('dnaOverview');
    const counter = document.getElementById('dnaCount');
    counter.textContent = 'Loading original sources…';
    if (!dialog.open) dialog.showModal();
    list.replaceChildren();
    if (overview) overview.replaceChildren();
    const originals = await RESEARCH_WORKFLOW.projectOriginals(VERSIONS.getActiveProjectId()).catch(() => []);
    if (!dialog.open) return;
    const inventory = [...currentBlocks, ...queuedSourceBlocks];
    if (overview) {
      if (!inventory.length) {
        overview.innerHTML = '<div class="empty-state" style="grid-column:1/-1;padding:12px 14px;"><strong>No extracted source evidence yet</strong><span>Upload PDFs, Word drafts, or notes under Sources to inspect Research DNA across sections.</span></div>';
      } else {
        const filesCount = new Set(inventory.map(b => b.filename).filter(Boolean)).size;
        const tablesEq = inventory.filter(b => b.content_type === 'table' || b.content_type === 'equation').length;
        const flagged = inventory.filter(b => b.review_reason || b.review_required).length;
        const assignedCount = Object.values(currentAssignments || {}).reduce((sum, arr) => sum + (Array.isArray(arr) ? arr.length : 0), 0);
        overview.innerHTML = `
          <div class="dna-stat-card"><strong>${filesCount}</strong><span>Source file${filesCount === 1 ? '' : 's'}</span></div>
          <div class="dna-stat-card"><strong>${inventory.length}</strong><span>Source passages</span></div>
          <div class="dna-stat-card"><strong>${assignedCount}</strong><span>Mapped to sections</span></div>
          <div class="dna-stat-card"><strong>${tablesEq}</strong><span>Tables &amp; formulas</span></div>
          <div class="dna-stat-card"><strong>${flagged}</strong><span>Flagged for review</span></div>
        `;
      }
    }
    function render() {
      const query = input.value.trim().toLowerCase();
      const matches = inventory.filter(block => `${block.filename} ${block.page} ${block.content_type || ''} ${block.text}`.toLowerCase().includes(query));
      list.replaceChildren(...matches.slice(0, 80).map(block => {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'btn btn-ghost';
        item.textContent = `${block.filename} · p. ${block.page || 1} · ${(block.text || block.content_type).slice(0, 90)}`;
        item.title = block.review_reason || block.source_location || '';
        item.onclick = () => {
          dialog.close();
          if (!window.CASUAL_DOCS?.isActive() || !CASUAL_DOCS.navigate(block.id, block.text)) {
            showToast('This source passage has no matching location in the active manuscript.', 'info');
          }
          showSourceTrace({ 'data-block-id':block.id, 'data-source':block.filename, 'data-page':block.page }, block.text);
        };
        const row = document.createElement('div');
        row.className = 'dna-row';
        row.append(item);
        const origMatches = originals.filter(source => source.name === block.filename);
        if (origMatches.length === 1) {
          const source = document.createElement('button');
          source.type = 'button';
          source.className = 'btn btn-secondary btn-xs';
          source.textContent = 'Open original';
          source.onclick = () => {
            dialog.close();
            window.WorkspaceModes?.openSource(block.filename, block.page, block.metadata);
          };
          row.append(source);
        }
        return row;
      }));
      counter.textContent = !inventory.length ? 'No sources attached to this manuscript.' : !matches.length ? 'No matching source passages.' : `${Math.min(80, matches.length)} of ${matches.length} source blocks`;
    }
    input.oninput = render;
    input.value = '';
    render();
    if (!dialog.open) dialog.showModal();
    input.focus();
  }

  async function openCitationManager() {
    closeMenus();
    try {
      const { openManager } = await import('/static/casual-docs/dist/citations.js');
      await openManager();
    } catch (error) { showToast(error.message, 'error'); }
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

  function getWorkspaceState({ includeHTML = true } = {}) {
    return {
      templateId: activeTemplateId,
      mappingTemplateId,
      structuringMode,
      blocks: currentBlocks || [],
      canonicalBlocks, canonicalTitle,
      assignments: currentAssignments || {},
      unassignedIds: currentUnassignedIds || [],
      ambiguousIds: currentAmbiguousIds,
      experimentRecords: window.EXPERIMENT_RECORDS?.snapshot(),
      html: includeHTML ? EDITOR.getContent() : undefined,
    };
  }

  function restoreResearchState(state, { clearMissing = false } = {}) {
    if (clearMissing || Object.hasOwn(state || {}, 'experimentRecords')) {
      window.EXPERIMENT_RECORDS?.restore(state?.experimentRecords);
    }
    if (!Array.isArray(state?.blocks) || !state.blocks.length) {
      if (clearMissing) {
        canonicalBlocks = [];
        currentBlocks = [];
        currentBlockMap = {};
        currentAssignments = {};
        currentUnassignedIds = [];
        currentAmbiguousIds = [];
        currentDuplicates = [];
        currentMissingSections = [];
        hideTraceBar();
        setBlankModeVisibility(true);
        renderMappingPanel();
      }
      return;
    }
    canonicalBlocks = Array.isArray(state.canonicalBlocks) ? state.canonicalBlocks : [];
    canonicalTitle = state.canonicalTitle || '';
    currentBlocks = state.blocks;
    currentBlockMap = Object.fromEntries(currentBlocks.map(block => [block.id, block]));
    currentAssignments = state.assignments || {};
    mappingTemplateId = state.mappingTemplateId || activeTemplateId;
    setStructuringMode(state.structuringMode || 'native');
    currentUnassignedIds = Array.isArray(state.unassignedIds) ? state.unassignedIds : [];
    currentAmbiguousIds = Array.isArray(state.ambiguousIds) ? state.ambiguousIds : [];
    setBlankModeVisibility(false);
    const template = getMappingTemplate();
    if (template) window.TREE?.renderTemplateSections(template, currentAssignments);
    renderMappingPanel();
  }

  async function returnToWorkflow() {
    if (VERSIONS.isDirty() || EDITOR.getText().trim() || /<(?:img|table)\b/i.test(EDITOR.getContent())) {
      if (!await VERSIONS.autosave({ force: true })) {
        showToast('Save your draft before returning to source review.', 'error');
        return;
      }
      sessionStorage.setItem('researchai_workflow_project', VERSIONS.getActiveProjectId());
    }
    window.location.href = '/?workflow=1';
  }

  function navigateToCitation(targetLoc = '', snippet = '', section = '') {
    return Boolean(window.CASUAL_DOCS?.isActive() && CASUAL_DOCS.navigate(targetLoc, snippet, section));
  }

  function closeAiPopover() {
    document.getElementById('aiPopover')?.classList.add('hidden');
  }

  let pendingCitationResult = null;

  function applyAiResult() {
    if (pendingCitationResult) {
      const { before, after, textEdits } = pendingCitationResult;
      if (EDITOR.getContent() !== before) {
        closeModal('aiResultModal');
        showToast('The document changed after this preview. Generate a new citation preview.', 'info');
        return;
      }
      try {
        if (window.CASUAL_DOCS?.isActive()) CASUAL_DOCS.replaceTextNodes(textEdits);
        else throw new Error('Open the native document before applying citation changes.');
      } catch (error) {
        showToast(error.message, 'warning');
        return;
      }
      updateReferencesPanel(EDITOR.getText());
      window.VERSIONS?.autosave();
      closeModal('aiResultModal');
      showToast('Citation changes applied (Ctrl+Z to undo).', 'success');
      return;
    }
    const result = AI.getCurrentResult ? AI.getCurrentResult() : '';
    if (!result) { closeModal('aiResultModal'); return; }
    const mode = AI.getInsertMode ? AI.getInsertMode() : 'replace-selection';
    if (window.EDITOR) EDITOR.insertAiResult(result, mode);
    closeModal('aiResultModal');
    showToast('Approved changes applied (Ctrl+Z to undo).', 'success');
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
    const direction = type === 'ieee-apa' ? 'ieee-apa' : 'apa-ieee';
    const modal = document.getElementById('aiResultModal');
    const content = document.getElementById('aiResultContent');
    const title = document.getElementById('aiResultTitle');
    const applyBtn = document.getElementById('applyAiResultBtn');
    const original = EDITOR.getContent();
    pendingCitationResult = null;

    showToast('Converting existing citations deterministically…', 'info');
    try {
      const resp = await (window.RESEARCH_WORKFLOW?.processRequest || fetch)('/api/convert-citations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, direction }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      if (EDITOR.getContent() !== original) throw new Error('The document changed. Generate a new preview.');
      const draft = document.createElement('div');
      draft.innerHTML = original;
      const heading = [...draft.querySelectorAll('h1,h2,h3,h4,h5,h6')].find(el =>
        /^(?:(?:[ivxlcdm]+|\d+)\.?\s+)?(?:references|bibliography|works cited)\s*:?$/i.test(el.textContent.trim()));
      const bodyNodes = [];
      const referenceNodes = [];
      const walker = document.createTreeWalker(draft, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (node.parentElement?.closest('pre,code,.equation-block,.page-break,.missing-placeholder')) continue;
        const reference = (heading && (heading.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING)) ||
          /^\s*\[\d+\]\s+.+\b(?:19|20)\d{2}\b/.test(node.nodeValue);
        (reference ? referenceNodes : bodyNodes).push(node);
      }
      const canNumber = new Map();
      for (const entry of (data.reference_prefixes || [])) {
        const target = referenceNodes.find(node => node.nodeValue.trim() === entry.line);
        canNumber.set(entry.prefix.trim(), { entry, target });
      }
      const substitutions = new Map((data.changes || []).filter(change =>
        !canNumber.has(change.after) || canNumber.get(change.after).target).map(change => [change.before, change.after]));
      const changes = [];
      const textEdits = [];
      if (substitutions.size) {
        const pattern = new RegExp([...substitutions.keys()].sort((a, b) => b.length - a.length)
          .map(value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'g');
        for (const node of bodyNodes) {
          const before = node.nodeValue;
          node.nodeValue = before.replace(pattern, value => {
            const after = substitutions.get(value);
            changes.push([value, after]);
            return after;
          });
          if (before !== node.nodeValue) textEdits.push([before, node.nodeValue]);
        }
      }
      const used = new Set(changes.map(([, after]) => after));
      for (const [number, { entry, target }] of canNumber) {
        if (target && used.has(number)) {
          const before = target.nodeValue;
          target.nodeValue = entry.prefix + before;
          textEdits.push([before, target.nodeValue]);
        }
      }
      pendingCitationResult = { before: original, after: draft.innerHTML, textEdits };
      if (title) title.textContent = `Citation Conversion (${direction.toUpperCase()})`;
      if (content) {
        const note = (data.notes || []).join(' ');
        content.style.opacity = '1';
        content.style.color = 'var(--col-text)';
        const display = changes.map(([before, after]) => `${before} → ${after}`).join('\n');
        const skipped = data.conversions > changes.length ? ' Citations split across formatting or unmatched reference prefixes were left as written.' : '';
        content.textContent = note + skipped + '\n\n' + (display || 'No changes to apply.');
      }
      if (applyBtn) applyBtn.disabled = changes.length === 0;
      modal?.classList.add('open');
    } catch (err) {
      showToast('Citation conversion failed: ' + err.message, 'error');
    }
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

  async function confirmSaveVersion() {
    const name = document.getElementById('versionNameInput')?.value?.trim() || '';
    if (await VERSIONS.save(name)) closeModal('saveVersionModal');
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
    if (!await switchDocumentContext()) return;
    if (window.EDITOR) EDITOR.setMarkdownContent(text, { recordUndo: false });
    const docName = document.getElementById('docName');
    if (docName) docName.textContent = 'Untitled Document';
    setDocumentText(text, [], null);
    if (window.VERSIONS) VERSIONS.autosave();
    closeModal('pasteNotesModal');
    if (input) input.value = '';
    if (runStructuring) {
      setBlankModeVisibility(false);
      switchRightTabByName('mapping');
      showToast('Notes loaded. Choose Engine Structuring to preview section changes.', 'info');
    } else {
      showToast('Notes loaded into editor', 'success');
    }
  }

  async function loadProject(projectId) {
    try {
      const items = await window.VERSIONS.loadProjectsCache();
      const found = items.find(p => String(p.id) === String(projectId));
      if (found) {
        if (!await switchDocumentContext(found.id)) return false;
        const docName = document.getElementById('docName');
        if (docName && found.title) docName.textContent = found.title;
        if (found.layoutConfig) applyLayoutConfig(found.layoutConfig, found.templateId || found.layoutConfig.id);
        if (window.EDITOR) {
          EDITOR.setRawHTML(found.content || '<p></p>', { recordUndo: false, nativeKey: found.nativeKey });
          setDocumentText(EDITOR.getText(), []);
        }
        if (!found.layoutConfig && found.templateId) {
          applyTemplateById(found.templateId, { insertSkeleton: false, silent: true });
        }
        const format = document.getElementById('formatSelect');
        if (format && found.format) format.value = found.format;
        setBlankModeVisibility(true);
        restoreResearchState(found.research);
        setModeBadge('Saved Document');
        renderMappingPanel();
        window.VERSIONS?.autosave();
        return true;
      }
    } catch { /* malformed or unavailable browser storage */ }
    showToast('The saved document could not be opened.', 'error');
    return false;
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
    if (id === 'aiResultModal') pendingCitationResult = null;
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
    toggleFocusMode,
    expandSidebar,
    syncDocumentTitle,
    confirmDialog,
    toggleAiDock,
    retryEditor, downloadRecoverySource,
    toggleFullscreen,
    runDocumentValidation,
    renderValidationReport,
    focusValidationIssue,
    printDocument,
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
    importDocument: handleImportDocument,
    reportEditorEvent,
    applySelectedTemplateLayout,
    importWordTemplate, saveWordTemplate, removeWordTemplate,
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
    manualStructure, addSourcesToManuscript,
    inspectSelectedTraceBlock,
    showSourceTrace,
    openMappedSource(id) {
      const block = currentBlocks.find(item=>item.id===id);
      if (block) window.WorkspaceModes?.openSource(block.filename,block.page,block.metadata);
    },
    openResearchDNA,
    openExperimentRecords() { closeMenus(); window.EXPERIMENT_RECORDS.open(); },
    rememberOriginals,
    openCitationManager,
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
    saveDraft,
    returnToWorkflow,
    renameDocumentPrompt,
    confirmSaveVersion,
    closeModal,
    getWorkspaceState,
    restoreResearchState,
    navigateToCitation,
  };
})();
window.APP = APP;

/* ── Bootstrap on DOM ready ────────────────────────────────────── */
document.addEventListener('DOMContentLoaded', () => {
  const isWorkspace = !!document.getElementById('casualDocsHost');
  const isHome = document.body.classList.contains('home-page');

  if (isWorkspace) {
    APP.init();
  } else if (isHome) {
    APP.initHomePage();
  }
});
