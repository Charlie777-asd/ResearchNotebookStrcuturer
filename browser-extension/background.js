const providers = {
  chatgpt: 'https://chatgpt.com/',
  gemini: 'https://gemini.google.com/',
};
const workspaceOrigins = new Set(); // Add exact trusted HTTPS workspace origins for a hosted build.
const workspacePaths = new Set(['/workspace', '/workspace.html']);
const busyTabs = new Set();
const extensionApi = globalThis.chrome;

function isWorkspace(url) {
  try {
    const page = new URL(url);
    const loopback = page.protocol === 'http:' && ['localhost','127.0.0.1'].includes(page.hostname);
    return (loopback || workspaceOrigins.has(page.origin)) && workspacePaths.has(page.pathname);
  } catch {
    return false;
  }
}

function providerForTab(tab) {
  return Object.keys(providers).find(key =>
    [tab?.pendingUrl, tab?.url].some(url => url && url.startsWith(providers[key]))) || null;
}

function hasNativeApi(tab) {
  return typeof extensionApi.tabs.createSplit === 'function' && Number.isInteger(tab.splitViewId);
}

function isSplit(tab) {
  return Number.isInteger(tab.splitViewId) && tab.splitViewId >= 0;
}

async function statusFor(appTab) {
  const inSplitView = isSplit(appTab);
  const peers = inSplitView ? await chrome.tabs.query({ windowId: appTab.windowId }) : [];
  const peer = peers.find(tab => tab.id !== appTab.id && tab.splitViewId === appTab.splitViewId);
  const key = `companion:${appTab.id}`;
  const saved = (await chrome.storage.session.get(key))[key];
  const ownedPeer = peer && saved?.tabId === peer.id;
  const activeProvider = providerForTab(peer) || (ownedPeer ? saved.provider : null);
  return {
    ok: true,
    nativeSplitSupported: hasNativeApi(appTab),
    inSplitView,
    activeProvider,
    canExit: Boolean(peer && activeProvider && typeof chrome.tabs.unsplit === 'function'),
  };
}

async function openCompanion(appTab, provider) {
  const url = Object.hasOwn(providers, provider) && providers[provider];
  if (!url) throw new Error('Choose ChatGPT or Gemini.');

  const status = await statusFor(appTab);
  if (status.inSplitView && status.activeProvider === provider) {
    return { ok: true, mode: 'native_split_view', ...status };
  }
  if (status.inSplitView) {
    if (!status.canExit) throw new Error('Separate the current Split View using the browser’s tab menu first.');
    await chrome.tabs.unsplit(appTab.splitViewId);
    appTab = await chrome.tabs.get(appTab.id);
  }
  const tabOptions = { windowId:appTab.windowId, index:appTab.index + 1, pinned:Boolean(appTab.pinned), active:false };
  let companion;
  const key = `companion:${appTab.id}`;
  const previous = (await chrome.storage.session.get(key))[key];
  if (previous?.provider === provider) {
    const existing = await chrome.tabs.get(previous.tabId).catch(() => null);
    if (existing?.windowId === appTab.windowId && providerForTab(existing) === provider && !isSplit(existing)) companion = existing;
  }
  let reason = 'This browser does not expose the native Split View API.';
  if (hasNativeApi(appTab)) {
    try {
      if (!companion && appTab.groupId < 0 && !appTab.pinned) {
        companion = await chrome.tabs.create({ ...tabOptions, splitWithTabId:appTab.id, url:'about:blank' });
      } else {
        companion ||= await chrome.tabs.create({ ...tabOptions, url:'about:blank' });
        if (appTab.groupId >= 0 && companion.groupId !== appTab.groupId) {
          await chrome.tabs.group({ tabIds:[companion.id], groupId:appTab.groupId });
        }
        appTab = await chrome.tabs.get(appTab.id);
        await chrome.tabs.move(companion.id, {index:appTab.index + 1});
        await chrome.tabs.createSplit([appTab.id, companion.id]);
      }
      const [workspace, peer] = await Promise.all([chrome.tabs.get(appTab.id), chrome.tabs.get(companion.id)]);
      if (!isSplit(workspace) || peer.splitViewId !== workspace.splitViewId) throw Error('Chrome did not report a paired tab.');
      await chrome.tabs.update(companion.id, {url});
      await chrome.storage.session.set({[key]:{tabId:companion.id,provider}});
      return { ...await statusFor(workspace), mode:'native_split_view', activeProvider:provider };
    } catch (error) {
      console.warn('Native Split View unavailable for this workspace tab', error.message);
      reason = 'The browser could not pair these tabs. Use its tab menu or arrange separate windows.';
    }
  }
  if (companion) await chrome.tabs.update(companion.id, {url});
  else companion = await chrome.tabs.create({ ...tabOptions, url });
  await chrome.storage.session.set({[key]:{tabId:companion.id,provider}});
  const current = await statusFor(await chrome.tabs.get(appTab.id));
  return { ...current, mode:'manual_tab_opened', reason };

}

async function handleMessage(message, sender) {
  const fromPopup = sender.url === chrome.runtime.getURL('popup.html');
  const tabId = fromPopup ? message.tabId : sender.tab?.id;
  if (!Number.isInteger(tabId) || (!fromPopup && sender.frameId !== 0)) {
    throw new Error('Open the STRUCTURA workspace to use the companion.');
  }
  const appTab = await chrome.tabs.get(tabId);
  if (!isWorkspace(appTab.url) || (!fromPopup && !isWorkspace(sender.url))) {
    throw new Error('Open the STRUCTURA workspace to use the companion.');
  }
  switch (message.action) {
    case 'GET_CAPABILITIES':
      return statusFor(appTab);
    case 'OPEN_SPLIT_VIEW':
      if (busyTabs.has(appTab.id)) throw new Error('The companion is already opening for this workspace.');
      busyTabs.add(appTab.id);
      try { return await openCompanion(appTab, message.provider); }
      finally { busyTabs.delete(appTab.id); }
    case 'EXIT_SPLIT_VIEW': {
      const status = await statusFor(appTab);
      if (!status.canExit) throw new Error('Use the browser’s tab menu to separate this Split View.');
      await chrome.tabs.unsplit(appTab.splitViewId);
      const result = await statusFor(await chrome.tabs.get(appTab.id));
      if (result.inSplitView) throw new Error('Chrome still reports a split. Separate it from the tab menu.');
      return result;
    }
    default:
      throw new Error('Unknown companion action.');
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  handleMessage(message, sender).then(sendResponse, error => sendResponse({ ok: false, error: error.message }));
  return true;
});

chrome.tabs.onRemoved.addListener(tabId => { void chrome.storage.session.remove(`companion:${tabId}`); });
