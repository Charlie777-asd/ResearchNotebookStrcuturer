/**
 * ai-dock.js — Modular Optional Integrated AI Dock Controller
 *
 * Completely independent from the Native Research Structuring Engine.
 * Supports ChatGPT and Gemini modular provider adapters with strict consent,
 * honest availability states, zero implicit app credits, and explicit approval
 * before inserting or replacing any editor text.
 */

const AI_DOCK = (() => {
  let providers = [];
  let selectedProviderId = 'gemini_byok';
  let dockTokens = {}; // ephemeral per-session token keyed by provider_id (memory-only)
  let attachedScope = 'none';
  let attachedText = '';
  let activeAbortController = null;
  let lastResponseText = '';

  function _escape(s) {
    return typeof escapeHtml === 'function' ? escapeHtml(String(s || '')) : String(s || '');
  }

  function currentProvider() {
    return providers.find(p => p.id === selectedProviderId) || null;
  }

  async function init() {
    await refreshProviders();
    bindDockEvents();
    updateContextBadge();
  }

  function bindDockEvents() {
    const sel = document.getElementById('aiDockProviderSelect');
    if (sel) {
      sel.addEventListener('change', () => {
        selectedProviderId = sel.value;
        renderProviderUI();
      });
    }
    const input = document.getElementById('aiDockPromptInput');
    if (input) {
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault();
          sendPrompt();
        }
      });
    }
  }

  async function refreshProviders() {
    try {
      const headers = {};
      const tok = dockTokens[selectedProviderId];
      if (tok) headers['X-Dock-Token'] = tok;
      const res = await fetch(`/api/ai-dock/providers?provider_id=${encodeURIComponent(selectedProviderId)}`, { headers });
      const data = await res.json();
      providers = data.providers || [];
      if (!providers.some(p => p.id === selectedProviderId) && providers.length) {
        selectedProviderId = providers[0].id;
      }
      renderProviderUI();
    } catch {
      const box = document.getElementById('aiDockStateBanner');
      if (box) {
        box.textContent = 'Connection error checking AI providers. Native structuring remains 100% available.';
      }
    }
  }

  function renderProviderUI() {
    const provSel = document.getElementById('aiDockProviderSelect');
    if (provSel && providers.length) {
      provSel.innerHTML = providers.map(p => (
        `<option value="${_escape(p.id)}" ${p.id === selectedProviderId ? 'selected' : ''}>${_escape(p.name)}</option>`
      )).join('');
    }

    const p = currentProvider();
    const stateBadge = document.getElementById('aiDockStateBadge');
    const stateBanner = document.getElementById('aiDockStateBanner');
    const keyRow = document.getElementById('aiDockKeyConnectRow');
    const disconnectBtn = document.getElementById('aiDockDisconnectBtn');
    const modelWrap = document.getElementById('aiDockModelWrap');
    const modelSel = document.getElementById('aiDockModelSelect');
    const sendBtn = document.getElementById('aiDockSendBtn');
    const promptInput = document.getElementById('aiDockPromptInput');

    if (!p) return;

    const isConnected = p.state === 'connected';
    const isByokReady = p.id === 'gemini_byok' && !isConnected;

    if (stateBadge) {
      stateBadge.textContent = p.state_label || p.state;
      stateBadge.className = `ai-dock-badge state-${_escape(p.state)}`;
    }
    if (stateBanner) {
      const docsHtml = p.docs_url
        ? ` <a href="${_escape(p.docs_url)}" target="_blank" rel="noopener noreferrer" style="color:var(--col-primary);font-weight:600;">Official Docs ↗</a>`
        : '';
      stateBanner.innerHTML = `${_escape(p.policy_note || '')}${docsHtml}`;
    }

    if (keyRow) keyRow.classList.toggle('hidden', !isByokReady);
    if (disconnectBtn) disconnectBtn.classList.toggle('hidden', !isConnected);
    if (modelWrap) modelWrap.classList.toggle('hidden', !isConnected);

    if (modelSel && isConnected) {
      const models = p.models || [];
      modelSel.innerHTML = models.map(m => `<option value="${_escape(m)}">${_escape(m)}</option>`).join('');
    }

    if (sendBtn) sendBtn.disabled = !isConnected;
    if (promptInput) {
      promptInput.disabled = !isConnected;
      promptInput.placeholder = isConnected
        ? 'Ask about structure, clarity, or explicitly attached text…'
        : (p.eligible ? 'Connect your account / key above to enable chat…' : 'Provider unavailable (see official policy above)…');
    }
  }

  async function connectAccount() {
    const p = currentProvider();
    if (!p) return;
    if (p.id !== 'gemini_byok') {
      showToast(p.policy_note || 'This provider is not currently available.', 'warning');
      return;
    }

    const input = document.getElementById('aiDockApiKeyInput');
    const apiKey = input?.value?.trim() || '';
    if (!apiKey) {
      showToast('Enter your Google AI Studio API key first.', 'error');
      return;
    }

    const stateBadge = document.getElementById('aiDockStateBadge');
    if (stateBadge) {
      stateBadge.textContent = 'Connecting…';
      stateBadge.className = 'ai-dock-badge state-connecting';
    }

    try {
      const res = await fetch('/api/ai-dock/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider_id: 'gemini_byok', api_key: apiKey }),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.error || 'Connection failed', 'error');
        await refreshProviders();
        return;
      }
      dockTokens.gemini_byok = data.dock_token;
      if (input) input.value = ''; // purge visible input immediately
      showToast(`Connected cleanly (${data.account_label}). Ephemeral memory only.`, 'success');
      await refreshProviders();
    } catch (err) {
      showToast('Connection failed: ' + err.message, 'error');
      await refreshProviders();
    }
  }

  async function disconnectAccount() {
    const tok = dockTokens[selectedProviderId] || '';
    try {
      await fetch('/api/ai-dock/disconnect', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(tok ? { 'X-Dock-Token': tok } : {}),
        },
        body: JSON.stringify({ dock_token: tok }),
      });
    } catch { /* best-effort cleanup */ }
    delete dockTokens[selectedProviderId];
    lastResponseText = '';
    showToast('Account disconnected and credential cleared.', 'info');
    await refreshProviders();
  }

  function attachContext(scope) {
    if (!window.EDITOR) return;
    let snippet = '';
    if (scope === 'selection') {
      snippet = (EDITOR.getSavedSelectionText ? EDITOR.getSavedSelectionText() : EDITOR.getSelectedText()) || '';
      if (!snippet.trim()) {
        showToast('Highlight text inside the document first.', 'info');
        return;
      }
    } else if (scope === 'paragraph') {
      snippet = EDITOR.getCurrentParagraphText ? EDITOR.getCurrentParagraphText() : EDITOR.getSelectedText();
      if (!snippet.trim()) {
        showToast('Place your cursor inside a paragraph first.', 'info');
        return;
      }
    } else if (scope === 'section') {
      snippet = EDITOR.getCurrentSectionText ? EDITOR.getCurrentSectionText() : EDITOR.getText();
      if (!snippet.trim()) {
        showToast('No section content found around cursor.', 'info');
        return;
      }
    } else if (scope === 'document') {
      snippet = EDITOR.getText() || '';
      if (!snippet.trim()) {
        showToast('Document is empty.', 'info');
        return;
      }
    } else {
      attachedScope = 'none';
      attachedText = '';
      updateContextBadge();
      return;
    }

    attachedScope = scope;
    attachedText = snippet;
    updateContextBadge();
  }

  function clearAttachedContext() {
    attachedScope = 'none';
    attachedText = '';
    updateContextBadge();
  }

  function updateContextBadge() {
    const el = document.getElementById('aiDockContextNotice');
    if (!el) return;
    if (attachedScope === 'none' || !attachedText) {
      el.innerHTML = '<span>No document text attached (prompt only).</span>';
      return;
    }
    const labels = {
      selection: 'Selected Text',
      paragraph: 'Current Paragraph',
      section: 'Current Section',
      document: 'Entire Document',
    };
    const pName = currentProvider()?.name || 'External Provider';
    el.innerHTML = `
      <span>Will transmit <strong>${_escape(labels[attachedScope] || attachedScope)}</strong> (${attachedText.length.toLocaleString()} chars) to ${_escape(pName)}</span>
      <button type="button" class="btn btn-ghost btn-xs" onclick="AI_DOCK.clearAttachedContext()">✕ Detach</button>
    `;
  }

  function newConversation() {
    const list = document.getElementById('aiDockMessages');
    if (list) {
      list.innerHTML = `
        <div class="ai-dock-msg ai-dock-msg-system">
          Started a new conversation. Output stays isolated here until you approve inserting or replacing document text.
        </div>`;
    }
    lastResponseText = '';
  }

  function stopGeneration() {
    if (activeAbortController) {
      activeAbortController.abort();
      activeAbortController = null;
      const stopBtn = document.getElementById('aiDockStopBtn');
      const sendBtn = document.getElementById('aiDockSendBtn');
      if (stopBtn) stopBtn.classList.add('hidden');
      if (sendBtn) sendBtn.disabled = false;
    }
  }

  async function sendPrompt() {
    const p = currentProvider();
    if (!p || p.state !== 'connected') {
      showToast('Connect an eligible provider account first.', 'error');
      return;
    }
    const input = document.getElementById('aiDockPromptInput');
    const prompt = input?.value?.trim() || '';
    if (!prompt) return;

    const list = document.getElementById('aiDockMessages');
    if (!list) return;

    // Preserve current cursor/selection before UI steals focus
    if (window.EDITOR && EDITOR.preserveSelection) EDITOR.preserveSelection();

    const userMsg = document.createElement('div');
    userMsg.className = 'ai-dock-msg ai-dock-msg-user';
    userMsg.textContent = prompt;
    list.appendChild(userMsg);

    if (input) input.value = '';

    const assistantWrap = document.createElement('div');
    assistantWrap.className = 'ai-dock-msg ai-dock-msg-assistant';
    const textDiv = document.createElement('div');
    textDiv.className = 'ai-dock-msg-body streaming';
    textDiv.textContent = '';
    assistantWrap.appendChild(textDiv);
    list.appendChild(assistantWrap);
    assistantWrap.scrollIntoView({ behavior: 'smooth', block: 'end' });

    const stopBtn = document.getElementById('aiDockStopBtn');
    const sendBtn = document.getElementById('aiDockSendBtn');
    if (stopBtn) stopBtn.classList.remove('hidden');
    if (sendBtn) sendBtn.disabled = true;

    activeAbortController = new AbortController();
    let full = '';
    const model = document.getElementById('aiDockModelSelect')?.value || '';

    try {
      const resp = await fetch('/api/ai-dock/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Dock-Token': dockTokens[p.id] || '',
        },
        body: JSON.stringify({
          provider_id: p.id,
          model,
          message: prompt,
          context_scope: attachedScope,
          attached_context: attachedText,
        }),
        signal: activeAbortController.signal,
      });

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
        throw new Error(errData.error || `HTTP ${resp.status}`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() || '';
        for (const ln of lines) {
          if (!ln.startsWith('data: ')) continue;
          try {
            const payload = JSON.parse(ln.slice(6));
            if (payload.error) throw new Error(payload.error);
            if (payload.token) {
              full += payload.token;
              textDiv.textContent = full;
              assistantWrap.scrollIntoView({ behavior: 'smooth', block: 'end' });
            }
          } catch (e) {
            if (e.message && !e.message.includes('JSON')) throw e;
          }
        }
      }
      textDiv.classList.remove('streaming');
      lastResponseText = full;
      appendApprovalBar(assistantWrap, full);
    } catch (err) {
      textDiv.classList.remove('streaming');
      if (err.name === 'AbortError') {
        lastResponseText = full;
        if (full) appendApprovalBar(assistantWrap, full);
      } else {
        textDiv.style.color = 'var(--col-danger)';
        textDiv.textContent = `❌ ${err.message}`;
      }
    } finally {
      activeAbortController = null;
      if (stopBtn) stopBtn.classList.add('hidden');
      if (sendBtn) sendBtn.disabled = false;
    }
  }

  function appendApprovalBar(container, text) {
    if (!text.trim()) return;
    const bar = document.createElement('div');
    bar.className = 'ai-dock-approval-bar';

    const copyBtn = document.createElement('button');
    copyBtn.className = 'btn btn-ghost btn-xs';
    copyBtn.textContent = 'Copy';
    copyBtn.onclick = () => {
      navigator.clipboard?.writeText(text).then(() => showToast('Copied response', 'success')).catch(() => showToast('Copy failed', 'error'));
    };

    const insertBtn = document.createElement('button');
    insertBtn.className = 'btn btn-ghost btn-xs';
    insertBtn.textContent = 'Insert at Cursor';
    insertBtn.onclick = () => {
      if (window.EDITOR && EDITOR.insertAiResult) {
        EDITOR.insertAiResult(text, 'insert-after');
        showToast('Inserted approved AI text (Ctrl+Z to undo)', 'success');
      }
    };

    const replaceBtn = document.createElement('button');
    replaceBtn.className = 'btn btn-ghost btn-xs';
    replaceBtn.textContent = 'Replace Selection';
    replaceBtn.onclick = () => {
      if (!window.EDITOR) return;
      const sel = EDITOR.getSavedSelectionText ? EDITOR.getSavedSelectionText() : EDITOR.getSelectedText();
      if (!sel.trim()) {
        showToast('No active selection to replace cleanly.', 'warning');
        return;
      }
      EDITOR.insertAiResult(text, 'replace-selection');
      showToast('Replaced selected text (Ctrl+Z to undo)', 'success');
    };

    const appendBtn = document.createElement('button');
    appendBtn.className = 'btn btn-ghost btn-xs';
    appendBtn.textContent = 'Append';
    appendBtn.onclick = () => {
      if (window.EDITOR) {
        EDITOR.insertAiResult(text, 'append-end');
        showToast('Appended approved AI text (Ctrl+Z to undo)', 'success');
      }
    };

    bar.append(copyBtn, insertBtn, replaceBtn, appendBtn);
    container.appendChild(bar);
  }

  return {
    init,
    refreshProviders,
    connectAccount,
    disconnectAccount,
    attachContext,
    clearAttachedContext,
    newConversation,
    stopGeneration,
    sendPrompt,
  };
})();
window.AI_DOCK = AI_DOCK;

