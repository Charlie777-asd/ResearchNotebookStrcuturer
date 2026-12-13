/**
 * ai-dock.js — Independent RLE AI Dock Controller
 *
 * Modes:
 *   - Ask  : Document-grounded Q&A via RLE Hybrid Retrieval (+ optional Qwen phrasing)
 *   - Plan : Categorized validation checklist (Navigate, Mark reviewed, Dismiss)
 *   - Agent: Coming Soon preview (explicitly non-interactive composer)
 * Footer:
 *   - External AI Workspace (official ChatGPT / Gemini web Split View links)
 */

const AI_DOCK = (() => {
  let currentMode = 'ask'; // 'ask' | 'plan' | 'agent'
  let contextScope = 'current_document';
  let attachedSelection = '';
  let isStreaming = false;
  let activeAbortController = null;
  let planItemsState = {}; // id -> { reviewed: bool, dismissed: bool }
  let lastPlanData = null;
  let planRequest = 0;
  let initialized = false;

  function _escape(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function _captureLiveSelection() {
    return (window.EDITOR?.getSavedSelectionText?.() || '').trim();
  }

  function _extractCurrentParagraph() { return EDITOR.getCurrentParagraphText().trim(); }
  function _extractCurrentSection() { return EDITOR.getCurrentSectionText().trim(); }

  function _resolveScopeContext(scope) {
    const liveSel = _captureLiveSelection();
    if (liveSel) attachedSelection = liveSel;
    if (scope === 'selected_text') {
      return { text: attachedSelection, label: attachedSelection ? `Selected Text (${attachedSelection.length} chars)` : 'No active selection — select text in the editor' };
    }
    if (scope === 'current_paragraph') {
      const p = _extractCurrentParagraph() || attachedSelection;
      return { text: p, label: p ? `Current Paragraph (${p.length} chars)` : 'Place cursor inside a paragraph' };
    }
    if (scope === 'current_section') {
      const s = _extractCurrentSection() || attachedSelection;
      return { text: s, label: s ? `Current Section (${s.length} chars)` : 'Place cursor inside a section' };
    }
    if (scope === 'source_documents') {
      const st = window.APP?.getWorkspaceState?.() || {};
      const n = (st.blocks || []).length;
      return { text: '', label: n ? `Using ${n} source passages` : 'No sources uploaded yet' };
    }
    return { text: '', label: 'Using this draft' };
  }

  function setMode(mode) {
    if (!['ask', 'plan'].includes(mode)) return;
    currentMode = mode;

    document.querySelectorAll('.ai-dock-mode-btn').forEach(btn => {
      const active = btn.dataset.dockMode === mode;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });

    const panes = {
      ask: document.getElementById('aiAskPane'),
      plan: document.getElementById('aiPlanPane'),
    };
    Object.entries(panes).forEach(([k, el]) => {
      if (!el) return;
      el.classList.toggle('hidden', k !== mode);
      el.classList.toggle('active', k === mode);
    });

    if (mode === 'plan' && !lastPlanData) {
      generatePlan();
    }
  }

  function onScopeChange(scope) {
    contextScope = scope || 'current_document';
    const info = _resolveScopeContext(contextScope);
    const notice = document.getElementById('aiDockContextNotice');
    if (notice) notice.innerHTML = `<span>${_escape(info.label)}</span>`;
  }

  function askWithSelection(selText) {
    if (!selText) return;
    attachedSelection = selText;
    contextScope = 'selected_text';
    const selEl = document.getElementById('aiDockContextScope');
    if (selEl) selEl.value = 'selected_text';
    onScopeChange('selected_text');
    document.getElementById('aiDockPromptInput')?.focus();
  }

  function askPreset(promptText) {
    setMode('ask');
    const input = document.getElementById('aiDockPromptInput');
    if (input) input.value = promptText;
    sendPrompt();
  }

  function newConversation() {
    activeAbortController?.abort();
    activeAbortController = null;
    _setStreamingState(false);
    const msgs = document.getElementById('aiDockMessages');
    if (!msgs) return;
    msgs.innerHTML = `
      <div class="ai-dock-msg ai-dock-msg-system">
        <strong>What would you like to find?</strong><p>Ask about this draft or the sources you uploaded.</p>
      </div>
    `;
  }

  function stopGeneration() {
    if (activeAbortController) activeAbortController.abort();
  }

  function resetDocumentContext() {
    newConversation();
    attachedSelection = '';
    onScopeChange('current_document');
    const select = document.getElementById('aiDockContextScope');
    if (select) select.value = 'current_document';
    planItemsState = {};
    lastPlanData = null;
    planRequest++;
    const list = document.getElementById('aiPlanList');
    if (list) list.textContent = '';
    const stats = document.getElementById('aiPlanStats');
    if (stats) stats.textContent = '';
    const button = document.getElementById('aiPlanGenerateBtn');
    if (button) {
      button.disabled = false;
      button.textContent = 'Generate Plan';
    }
  }

  function _setStreamingState(active) {
    isStreaming = active;
    const stopBtn = document.getElementById('aiDockStopBtn');
    const sendBtn = document.getElementById('aiDockSendBtn');
    if (stopBtn) stopBtn.classList.toggle('hidden', !active);
    if (sendBtn) sendBtn.disabled = active;
  }

  function _renderAssistantResult(container, data) {
    const answerText = data.answer || 'No grounded answer found.';
    const modeLabel = 'Answers from your sources';
    const citations = Array.isArray(data.citations) ? data.citations : [];

    const bodyDiv = document.createElement('div');
    bodyDiv.className = 'ai-dock-msg-body';
    bodyDiv.innerHTML = _escape(answerText).replace(/\n/g, '<br>');
    container.appendChild(bodyDiv);

    if (citations.length) {
      const citeBar = document.createElement('div');
      citeBar.className = 'ai-dock-citations';
      citations.forEach((c) => {
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = 'ai-dock-cite-chip';
        const label = [c.section, c.source && c.source !== 'Editor Document' ? c.source : '', c.page > 1 ? `p.${c.page}` : '']
          .filter(Boolean).join(' · ') || c.id || 'Source';
        chip.textContent = label;
        chip.title = c.snippet || 'Jump to source location in document';
        chip.onclick = () => {
          const jumped = window.APP?.navigateToCitation?.(c.block_id || c.section, c.snippet, c.section);
          if (!jumped) showToast?.(`Source: ${label}${c.snippet ? ' · ' + c.snippet : ''}`, 'info');
        };
        citeBar.appendChild(chip);
      });
      container.appendChild(citeBar);
    }

    const metaNote = document.createElement('div');
    metaNote.style.cssText = 'font-size:10.5px;color:var(--col-text-light);margin-top:6px;';
    metaNote.textContent = `Source: ${modeLabel}`;
    container.appendChild(metaNote);

    const bar = document.createElement('div');
    bar.className = 'ai-dock-approval-bar';

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn btn-ghost btn-xs';
    copyBtn.textContent = 'Copy';
    copyBtn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(answerText);
        showToast?.('Answer copied to clipboard', 'success');
      } catch {
        showToast?.('Copy unavailable in this browser context', 'info');
      }
    };

    bar.appendChild(copyBtn);
    if (data.found === false) {
      container.appendChild(bar);
      return;
    }
    const insertBtn = document.createElement('button');
    insertBtn.type = 'button';
    insertBtn.className = 'btn btn-secondary btn-xs';
    insertBtn.textContent = 'Insert at Cursor';
    insertBtn.onclick = () => _requestConfirmationInsert(bar, answerText, 'cursor');

    const appendBtn = document.createElement('button');
    appendBtn.type = 'button';
    appendBtn.className = 'btn btn-ghost btn-xs';
    appendBtn.textContent = 'Append';
    appendBtn.onclick = () => _requestConfirmationInsert(bar, answerText, 'append');

    bar.appendChild(insertBtn);
    bar.appendChild(appendBtn);
    container.appendChild(bar);
  }

  function _requestConfirmationInsert(bar, textToApply, targetMode) {
    const existingConfirm = bar.querySelector('.ai-dock-confirm-inline');
    if (existingConfirm) existingConfirm.remove();

    const confirmWrap = document.createElement('div');
    confirmWrap.className = 'ai-dock-confirm-inline';
    confirmWrap.style.cssText = 'display:flex;align-items:center;gap:6px;width:100%;margin-top:5px;padding:6px 8px;background:var(--col-gold-soft);border:1px solid var(--col-gold-border);border-radius:6px;font-size:11px;';

    const msg = document.createElement('span');
    msg.textContent = targetMode === 'cursor' ? 'Confirm insert at cursor?' : 'Confirm append to document end?';

    const yesBtn = document.createElement('button');
    yesBtn.type = 'button';
    yesBtn.className = 'btn btn-primary btn-xs';
    yesBtn.textContent = 'Confirm';
    yesBtn.onclick = () => {
      if (!window.CASUAL_DOCS?.isActive()) return showToast('Open the document before inserting.', 'error');
      EDITOR.insertAiResult(textToApply, targetMode === 'cursor' ? 'insert-after' : 'append');
      confirmWrap.remove();
      showToast?.('Inserted into document (Ctrl+Z to undo)', 'success');
    };

    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'btn btn-ghost btn-xs';
    cancelBtn.textContent = 'Cancel';
    cancelBtn.onclick = () => confirmWrap.remove();

    confirmWrap.appendChild(msg);
    confirmWrap.appendChild(yesBtn);
    confirmWrap.appendChild(cancelBtn);
    bar.appendChild(confirmWrap);
  }

  async function sendPrompt() {
    if (isStreaming) return;
    const input = document.getElementById('aiDockPromptInput');
    const msgs = document.getElementById('aiDockMessages');
    const question = (input?.value || '').trim();
    if (!question || !msgs) return;
    if (!window.CASUAL_DOCS?.isActive()) return showToast('Open the manuscript before asking a question.', 'info');

    const scopeInfo = _resolveScopeContext(contextScope);
    if (['selected_text', 'current_paragraph', 'current_section'].includes(contextScope) && !scopeInfo.text) {
      showToast?.(scopeInfo.label, 'error');
      return;
    }

    const userMsg = document.createElement('div');
    userMsg.className = 'ai-dock-msg ai-dock-msg-user';
    userMsg.textContent = question;
    msgs.appendChild(userMsg);
    input.value = '';

    const assistantMsg = document.createElement('div');
    assistantMsg.className = 'ai-dock-msg ai-dock-msg-assistant';
    assistantMsg.innerHTML = '<span class="assistant-pending">Searching your sources…</span>';
    msgs.appendChild(assistantMsg);
    msgs.scrollTop = msgs.scrollHeight;

    _setStreamingState(true);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(new Error('Search timed out. Try again.')), 30000);
    activeAbortController = controller;

    try {
      const st = window.APP?.getWorkspaceState?.() || {};
      const resp = await fetch(window.RESEARCH_WORKFLOW?.url('/api/ai-dock/ask') || '/api/ai-dock/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          question,
          context_scope: contextScope,
          attached_context: scopeInfo.text,
          template_id: st.templateId?.startsWith('custom-') ? 'general' : st.templateId || 'general',
          blocks: st.blocks || [],
          assignments: st.assignments || {},
          unassigned_ids: st.unassignedIds || [],
          ambiguous_ids: st.ambiguousIds || [],
          html: st.html || '',
          use_qwen: false,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      assistantMsg.innerHTML = '';
      _renderAssistantResult(assistantMsg, data);
    } catch (err) {
      if (err.name === 'AbortError') {
        assistantMsg.textContent = 'Generation cancelled by user.';
      } else {
        assistantMsg.textContent = `Could not answer. ${err.message}`;
      }
    } finally {
      clearTimeout(timeout);
      if (activeAbortController === controller) {
        _setStreamingState(false);
        activeAbortController = null;
      }
      msgs.scrollTop = msgs.scrollHeight;
    }
  }

  async function generatePlan() {
    const btn = document.getElementById('aiPlanGenerateBtn');
    const listEl = document.getElementById('aiPlanList');
    const statsEl = document.getElementById('aiPlanStats');
    if (!listEl || btn?.disabled) return;
    if (!window.CASUAL_DOCS?.isActive()) { listEl.textContent = 'Open the manuscript to generate its checklist.'; return; }
    const request = ++planRequest;

    if (btn) { btn.disabled = true; btn.textContent = 'Analyzing…'; }
    try {
      const st = window.APP?.getWorkspaceState?.() || {};
      const resp = await fetch(window.RESEARCH_WORKFLOW?.url('/api/ai-dock/plan') || '/api/ai-dock/plan', {
        method: 'POST',
        signal: AbortSignal.timeout(30000),
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_id: st.templateId?.startsWith('custom-') ? 'general' : st.templateId || 'general',
          blocks: st.blocks || [],
          assignments: st.assignments || {},
          unassigned_ids: st.unassignedIds || [],
          ambiguous_ids: st.ambiguousIds || [],
          html: st.html || '',
          use_qwen: false,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      if (request !== planRequest) return;
      const activeIds = new Set(Object.values(data.categories || {}).flat().map(item => item.id));
      planItemsState = Object.fromEntries(Object.entries(planItemsState).filter(([id]) => activeIds.has(id)));
      lastPlanData = data;
      if (btn) btn.textContent = 'Regenerate Plan';
      renderPlan(data, statsEl, listEl);
    } catch (err) {
      if (request !== planRequest) return;
      if (btn) btn.textContent = 'Generate Plan';
      listEl.innerHTML = `<div class="ai-dock-msg ai-dock-msg-system">Unable to generate plan: ${_escape(err.message)}</div>`;
    } finally {
      if (btn && request === planRequest) btn.disabled = false;
    }
  }

  function renderPlan(data, statsEl, listEl) {
    const cats = data.categories || {};
    const groupDefs = [
      ['critical_issues', 'Critical Issues'],
      ['recommended_improvements', 'Recommended Improvements'],
      ['formatting_improvements', 'Formatting Improvements'],
      ['additional_suggestions', 'Additional Suggestions'],
    ];
    let totalActive = 0;
    groupDefs.forEach(([key]) => {
      (cats[key] || []).forEach(item => {
        if (!planItemsState[item.id]?.dismissed) totalActive += 1;
      });
    });

    if (statsEl) {
      statsEl.textContent = (data.readiness || []).map(item => `${item.label} ${item.pending}`).join(' · ')
        || `${totalActive} active validation finding(s)`;
    }

    listEl.innerHTML = '';
    if (totalActive === 0) {
      const remaining = Object.values(cats).flat().length;
      listEl.textContent = remaining ? 'The current findings have been dismissed.' : 'No validation findings for the current document.';
      return;
    }

    groupDefs.forEach(([key, label]) => {
      const items = (cats[key] || []).filter(i => !planItemsState[i.id]?.dismissed);
      if (!items.length) return;
      const gTitle = document.createElement('div');
      gTitle.className = 'ai-plan-group-title';
      gTitle.textContent = `${label} (${items.length})`;
      listEl.appendChild(gTitle);

      items.forEach(item => {
        const isReviewed = Boolean(planItemsState[item.id]?.reviewed);
        const card = document.createElement('div');
        card.className = `ai-plan-card severity-${_escape(item.severity || 'info')}${isReviewed ? ' reviewed' : ''}`;
        card.innerHTML = `
          <div style="display:flex;justify-content:space-between;gap:6px;">
            <strong>${_escape(item.title)}</strong>
            <span style="font-size:10px;color:var(--col-text-light);">${_escape(item.location || 'Document')}</span>
          </div>
          <div style="color:var(--col-text-2);margin-top:3px;">${_escape(item.description)}</div>
          ${item.resolution ? `<div style="margin-top:4px;font-size:11px;color:var(--col-primary);"><strong>Fix:</strong> ${_escape(item.resolution)}</div>` : ''}
        `;
        const actBar = document.createElement('div');
        actBar.className = 'ai-plan-actions';

        const navBtn = document.createElement('button');
        navBtn.type = 'button';
        navBtn.className = 'btn btn-secondary btn-xs';
        navBtn.textContent = 'Navigate';
        navBtn.onclick = () => {
          const locations = (item.location || '').split(',').map(location => location.trim()).filter(Boolean);
          if (locations.some(location => window.APP?.navigateToCitation?.(location))) return;
          if (['source_preservation', 'unassigned_blocks', 'missing_required_sections', 'empty_optional_sections'].includes(item.code)) {
            window.APP?.switchRightTabByName?.('mapping');
            return;
          }
          if (window.CASUAL_DOCS?.isActive()) {
            CASUAL_DOCS.focus();
            return;
          }
          showToast?.(`Review: ${item.location || 'Document'}`, 'info');
        };

        const revBtn = document.createElement('button');
        revBtn.type = 'button';
        revBtn.className = 'btn btn-ghost btn-xs';
        revBtn.textContent = isReviewed ? 'Reviewed ✓' : 'Mark reviewed';
        revBtn.onclick = () => {
          planItemsState[item.id] = { ...(planItemsState[item.id] || {}), reviewed: !isReviewed };
          renderPlan(lastPlanData, statsEl, listEl);
        };

        const disBtn = document.createElement('button');
        disBtn.type = 'button';
        disBtn.className = 'btn btn-ghost btn-xs';
        disBtn.textContent = 'Dismiss';
        disBtn.onclick = () => {
          planItemsState[item.id] = { ...(planItemsState[item.id] || {}), dismissed: true };
          renderPlan(lastPlanData, statsEl, listEl);
        };

        actBar.appendChild(navBtn);
        actBar.appendChild(revBtn);
        actBar.appendChild(disBtn);
        card.appendChild(actBar);
        listEl.appendChild(card);
      });
    });
  }

  async function copyDocExcerpt() {
    const sel = _captureLiveSelection() || (window.EDITOR?.getText?.() || '').trim();
    if (!sel) {
      showToast?.('Nothing in the document yet to copy.', 'info');
      return;
    }
    const excerpt = sel.slice(0, 6000);
    try {
      await navigator.clipboard.writeText(excerpt);
      showToast?.(`Copied ${excerpt.length} chars to clipboard for external AI Split View.`, 'success');
    } catch {
      showToast?.('Clipboard unavailable in this browser context.', 'info');
    }
  }

  function initCompanion() {
    const notice = document.getElementById('companionSplitStatus');
    if (!notice) return;
    const origin = window.location.origin;
    const links = document.querySelectorAll('[data-companion-provider]');
    const exit = document.getElementById('exitCompanionSplit');
    const help = document.getElementById('companionHelp');
    const names = { chatgpt: 'ChatGPT', gemini: 'Gemini' };
    const manual = 'Open an AI tab, then pair it with the workspace using your browser’s tab menu or arrange both windows side by side.';
    const pending = new Map();
    let installed = false;
    let busy = false;
    let manualTabOpened = false;
    let manualReason = '';

    window.addEventListener('message', event => {
      if (event.source !== window || event.origin !== origin || event.data?.source !== 'research-notebook-split-extension') return;
      if (event.data.type === 'READY' && window.crypto?.randomUUID) refresh();
      pending.get(event.data.requestId)?.(event.data.payload);
    });

    function request(action, provider) {
      return new Promise(resolve => {
        const requestId = window.crypto.randomUUID();
        const finish = result => {
          clearTimeout(timeout);
          pending.delete(requestId);
          resolve(result);
        };
        const timeout = setTimeout(() => finish(null), action === 'GET_CAPABILITIES' ? 2500 : 9000);
        pending.set(requestId, finish);
        window.postMessage({ source: 'research-notebook-app', requestId, payload: { action, provider } }, origin);
      });
    }

    function render(result) {
      installed = Boolean(result?.ok);
      if (result?.mode === 'manual_tab_opened') { manualTabOpened = true; manualReason = result.reason || ''; }
      if (result?.inSplitView || !installed) manualTabOpened = false;
      for (const link of links) {
        const label = names[link.dataset.companionProvider];
        link.textContent = result?.nativeSplitSupported ? 'Split View with ' + label : 'Open ' + label + ' ↗';
      }
      exit.hidden = !result?.canExit;
      if (help && result?.inSplitView) help.open = false;
      if (manualTabOpened) {
        notice.textContent = `AI tab opened. ${manualReason || 'Pair the tabs using your browser’s Split View menu or arrange separate windows.'}`;
      } else if (result?.inSplitView && result.activeProvider) {
        notice.textContent = 'Native Split View active with ' + names[result.activeProvider] + '.';
      } else {
        notice.textContent = result?.nativeSplitSupported ? 'Use your existing AI account. The workspace stays open.' :
          result?.ok ? 'Companion connected. Open an AI tab, then pair the tabs using your browser’s Split View menu.' : `Companion extension not detected. ${manual}`;
      }
    }

    async function run(action, provider) {
      if (busy) return;
      busy = true;
      notice.textContent = action === 'EXIT_SPLIT_VIEW' ? 'Separating browser tabs…' : 'Opening companion…';
      try {
        const result = await request(action, provider);
        if (result?.ok) render(result);
        else {
          if (!result) render(null);
          notice.textContent = result?.error || 'The companion did not respond. Select a provider again to open its website in a tab.';
        }
      } finally {
        busy = false;
      }
    }

    for (const link of links) {
      link.addEventListener('click', event => {
        if (!installed || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        run('OPEN_SPLIT_VIEW', link.dataset.companionProvider);
      });
    }
    exit.addEventListener('click', () => run('EXIT_SPLIT_VIEW'));
    let refreshGeneration = 0;
    const refresh = async () => {
      if (busy) return;
      const generation = ++refreshGeneration;
      const result = await request('GET_CAPABILITIES');
      if (!busy && generation === refreshGeneration && (result || !installed)) render(result);
    };
    if (window.crypto?.randomUUID) {
      document.addEventListener('research-companion-open', () => {
        void refresh();
        setTimeout(() => { if (!installed && !document.getElementById('companionPanel')?.hidden) void refresh(); },1400);
      });
      window.addEventListener('focus', refresh);
      window.addEventListener('load', refresh, { once: true });
      refresh();
    }
  }


  function init() {
    if (initialized) return;
    initialized = true;
    const input = document.getElementById('aiDockPromptInput');
    if (input) {
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault();
          sendPrompt();
        }
      });
    }
    onScopeChange(contextScope);
    initCompanion();
  }

  return {
    init,
    setMode,
    onScopeChange,
    askWithSelection,
    askPreset,
    newConversation,
    resetDocumentContext,
    sendPrompt,
    stopGeneration,
    generatePlan,
    copyDocExcerpt,
  };
})();
window.AI_DOCK = AI_DOCK;
document.addEventListener('DOMContentLoaded', () => { AI_DOCK.init(); });
