# STRUCTURA Companion

This optional Manifest V3 extension opens ChatGPT or Gemini alongside the research workspace. Chrome 155 and later expose the native Split View API. If the browser cannot create a split, the companion opens an adjacent tab and prompts you to pair it manually.

## Installation

1. Open `chrome://extensions/` and enable **Developer mode**.
2. Select **Load unpacked**, then choose this repository’s `browser-extension` directory.
3. Open or refresh STRUCTURA at `http://127.0.0.1:5050/workspace` or `http://localhost:5050/workspace`.
4. Choose **AI Companion** above the manuscript, or use the extension toolbar popup with the workspace tab active.

Developer mode enables loading unpacked extensions. Check that the STRUCTURA card is enabled and reload the workspace after installation or extension updates. Use Chrome 155 or later for the native API, and confirm success when STRUCTURA reports **Native Split View active**. Clicking a provider before the extension connects uses its ordinary website link.

Sign in on the provider’s website as usual. Copy and paste between the panes manually. The companion uses tab metadata to confirm the layout and recognizes provider tabs by URL. It has no provider content script and does not transmit the document.

For a deployed site, add its exact origin to `workspaceOrigins` in `background.js`, and add its matching pattern to `host_permissions` and `content_scripts[0].matches` in `manifest.json`. Reload the extension and refresh the workspace.

## Manual Split View

In Chrome with Split View support, open the provider tab and use **Add tab to new split view** in its tab context menu. Select the research workspace as the other tab. Browsers without a split command can display the app and provider in separately arranged windows.

[Chrome extension Split View API](https://developer.chrome.com/docs/extensions/reference/api/tabs#method-createSplit) · [Chrome manual Split View help](https://support.google.com/chrome/answer/16971124)
