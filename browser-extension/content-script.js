(() => {
  if (!['/workspace', '/workspace.html'].includes(location.pathname)) return;

  const origin = location.origin;
  const providers = new Set(['chatgpt', 'gemini']);
  const actions = new Set(['GET_CAPABILITIES', 'OPEN_SPLIT_VIEW', 'EXIT_SPLIT_VIEW']);

  window.addEventListener('message', event => {
    const message = event.data;
    if (event.source !== window || event.origin !== origin || message?.source !== 'research-notebook-app') return;
    if (typeof message.requestId !== 'string' || message.requestId.length > 64) return;
    const { action, provider } = message.payload || {};
    if (!actions.has(action) || (action === 'OPEN_SPLIT_VIEW' && !providers.has(provider))) return;

    chrome.runtime.sendMessage({ action, provider }, result => {
      const runtimeError = chrome.runtime.lastError;
      window.postMessage({
        source: 'research-notebook-split-extension',
        requestId: message.requestId,
        payload: runtimeError ? { ok: false, error: runtimeError.message } : result,
      }, origin);
    });
  });
  window.postMessage({ source: 'research-notebook-split-extension', type: 'READY' }, origin);
})();
