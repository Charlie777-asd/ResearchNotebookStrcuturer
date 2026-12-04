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

  function _escape(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function _captureLiveSelection() {
    const sel = window.getSelection?.();
    if (sel && !sel.isCollapsed && (sel.toString() || '').trim()) {
      return sel.toString().trim();
    }
    return (window.EDITOR?.getSelectedText?.() || window.EDITOR?.getSavedSelectionText?.() || '').trim();
  }

  function _extractCurrentParagraph() {
    const edPara = (window.EDITOR?.getCurrentParagraphText?.() || '').trim();
    if (edPara) return edPara;
    const sel = window.getSelection?.();
    const node = sel?.anchorNode;
    if (!node) return '';
    const el = (node.nodeType === 3 ? node.parentElement : node)?.closest?.('p, li, div, h1, h2, h3');
    return (el?.textContent || '').trim();
  }

  function _extractCurrentSection() {
    const edSec = (window.EDITOR?.getCurrentSectionText?.() || '').trim();
    if (edSec) return edSec;
    const sel = window.getSelection?.();
    const node = sel?.anchorNode;
    const editor = document.getElementById('editorContent');
    if (!node || !editor) return '';
    let cur = (node.nodeType === 3 ? node.parentElement : node);
    while (cur && cur !== editor && !cur.classList?.contains('tpl-section-heading')) {
      cur = cur.previousElementSibling || cur.parentElement;
    }
    if (!cur || cur === editor) return _extractCurrentParagraph();
    const texts = [cur.textContent || ''];
    let sib = cur.nextElementSibling;
    while (sib && !sib.classList?.contains('tpl-section-heading')) {
      texts.push(sib.textContent || '');
      sib = sib.nextElementSibling;
    }
    return texts.join('\n\n').trim();
  }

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
      return { text: '', label: n ? `Uploaded Sources (${n} extracted blocks via RLE)` : 'No uploaded source blocks yet' };
    }
    return { text: '', label: 'Grounded in Current Document via RLE' };
  }

  function setMode(mode) {
    if (!['ask', 'plan', 'agent'].includes(mode)) return;
    currentMode = mode;

    document.querySelectorAll('.ai-dock-mode-btn').forEach(btn => {
      const active = btn.dataset.dockMode === mode;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });

    const panes = {
      ask: document.getElementById('aiAskPane'),
      plan: document.getElementById('aiPlanPane'),
      agent: document.getElementById('aiAgentPane'),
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
    const msgs = document.getElementById('aiDockMessages');
    if (!msgs) return;
    msgs.innerHTML = `
      <div class="ai-dock-msg ai-dock-msg-system">
        <strong>Ask Mode (Document Q&amp;A):</strong> Answers are grounded strictly in your open document and uploaded sources using local RLE retrieval—never external AI APIs.
      </div>
    `;
  }

  function stopGeneration() {
    if (activeAbortController) activeAbortController.abort();
    fetch('/api/ai-dock/ask/cancel', { method: 'POST' }).catch(() => {});
    _setStreamingState(false);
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
    const modeLabel = data.used_qwen ? 'RLE Hybrid + Qwen 0.5B' : 'RLE Native Retrieval';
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
          const jumped = window.APP?.navigateToCitation?.(c.section || c.id, c.snippet || '');
          if (!jumped) showToast?.(`Located reference: ${label}`, 'info');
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

    bar.appendChild(copyBtn);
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
      const editorEl = document.getElementById('editorContent');
      if (!editorEl) return;
      if (window.EDITOR?.insertAiResult) {
        EDITOR.insertAiResult(textToApply, targetMode === 'cursor' ? 'replace-selection' : 'append');
      } else {
        const p = document.createElement('p');
        p.textContent = textToApply;
        editorEl.appendChild(p);
        EDITOR?.updateWordCount?.();
      }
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
    assistantMsg.innerHTML = '<span style="color:var(--col-text-light);">Retrieving grounded passages via RLE…</span>';
    msgs.appendChild(assistantMsg);
    msgs.scrollTop = msgs.scrollHeight;

    _setStreamingState(true);
    activeAbortController = new AbortController();

    try {
      const st = window.APP?.getWorkspaceState?.() || {};
      const resp = await fetch('/api/ai-dock/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: activeAbortController.signal,
        body: JSON.stringify({
          question,
          context_scope: contextScope,
          attached_context: scopeInfo.text,
          template_id: st.templateId || 'general',
          blocks: st.blocks || [],
          assignments: st.assignments || {},
          unassigned_ids: st.unassignedIds || [],
          html: st.html || '',
          use_qwen: true,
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
        assistantMsg.textContent = `RLE Ask error: ${err.message}`;
      }
    } finally {
      _setStreamingState(false);
      activeAbortController = null;
      msgs.scrollTop = msgs.scrollHeight;
    }
  }

  async function generatePlan() {
    const btn = document.getElementById('aiPlanGenerateBtn');
    const listEl = document.getElementById('aiPlanList');
    const statsEl = document.getElementById('aiPlanStats');
    if (!listEl) return;

    if (btn) { btn.disabled = true; btn.textContent = 'Analyzing…'; }
    try {
      const st = window.APP?.getWorkspaceState?.() || {};
      const resp = await fetch('/api/ai-dock/plan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_id: st.templateId || 'general',
          blocks: st.blocks || [],
          assignments: st.assignments || {},
          unassigned_ids: st.unassignedIds || [],
          html: st.html || '',
          use_qwen: false,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      lastPlanData = data;
      if (btn) btn.textContent = 'Regenerate Plan';
      renderPlan(data, statsEl, listEl);
    } catch (err) {
      if (btn) btn.textContent = 'Generate Plan';
      listEl.innerHTML = `<div class="ai-dock-msg ai-dock-msg-system">Unable to generate plan: ${_escape(err.message)}</div>`;
    } finally {
      if (btn) btn.disabled = false;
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
      statsEl.textContent = `${data.template_name || 'Document'} · ${totalActive} active item(s) · ${data.valid ? 'Ready' : 'Action Recommended'}`;
    }

    listEl.innerHTML = '';
    if (totalActive === 0) {
      listEl.innerHTML = `
        <div class="ai-dock-msg ai-dock-msg-system" style="border-color:rgba(16,185,129,0.35);background:rgba(16,185,129,0.08);color:#065F46;">
          <strong>No blocking validation issues detected.</strong> Required template sections, hierarchy, and citations passed checks.
        </div>
      `;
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
          const ok = window.APP?.navigateToCitation?.(item.location, '');
          if (!ok) showToast?.(`Review section: ${item.location || 'Document'}`, 'info');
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

  async function unloadModels() {
    try {
      const res = await fetch('/api/ai-dock/unload', { method: 'POST' });
      const data = await res.json();
      if (res.ok) {
        showToast?.('Unloaded MiniLM/Qwen models from memory.', 'success');
        window.APP?.checkHealth?.();
      } else {
        showToast?.(data.error || 'Unload failed', 'error');
      }
    } catch {
      showToast?.('Could not reach backend to unload models.', 'error');
    }
  }

  function init() {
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
  }

  return {
    init,
    setMode,
    onScopeChange,
    askWithSelection,
    askPreset,
    newConversation,
    sendPrompt,
    stopGeneration,
    generatePlan,
    copyDocExcerpt,
    unloadModels,
  };
})();
window.AI_DOCK = AI_DOCK;
document.addEventListener('DOMContentLoaded', () => { AI_DOCK.init(); });
