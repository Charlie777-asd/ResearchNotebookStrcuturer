const banner = document.getElementById('extStatusBanner');
const exit = document.getElementById('btnExitSplit');
const buttons = {
  chatgpt: document.getElementById('btnChatGPT'),
  gemini: document.getElementById('btnGemini'),
};

function render(result) {
  const names = { chatgpt: 'ChatGPT', gemini: 'Gemini' };
  for (const [provider, button] of Object.entries(buttons)) {
    button.disabled = !result.ok;
    button.textContent = result.nativeSplitSupported ? 'Split View with ' + names[provider] : 'Open ' + names[provider] + ' in a tab';
  }
  exit.hidden = !result.canExit;
  banner.textContent = result.error ||
    (result.mode === 'manual_tab_opened' ? 'AI tab opened. Use Chrome’s tab menu to pair it manually.' :
      result.inSplitView ? 'Native Split View active.' :
        result.nativeSplitSupported ? 'Native Split View available.' : 'Use the browser’s tab menu to set up Split View.');
  banner.className = 'ext-status ' + (result.inSplitView ? 'ok' : result.error ? 'warn' : '');
}

async function send(action, provider) {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    render(await chrome.runtime.sendMessage({ action, provider, tabId: tab?.id }));
  } catch {
    render({ ok: false, error: 'The companion could not reach this workspace tab.' });
  }
}

for (const [provider, button] of Object.entries(buttons)) {
  button.addEventListener('click', () => send('OPEN_SPLIT_VIEW', provider));
}
exit.addEventListener('click', () => send('EXIT_SPLIT_VIEW'));
send('GET_CAPABILITIES');