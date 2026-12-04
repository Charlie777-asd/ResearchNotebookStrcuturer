/**
 * editor.js — Rich Text Editor Engine
 * AI Research Workspace
 */

const EDITOR = (() => {
  let findMatches = [];
  let findIndex = -1;
  let lastSearchTerm = '';
  let lastRange = null;
  let currentHighlightColor = '#FFF8E7';
  let undoStack = [];
  let redoStack = [];
  let autoSaveTimer = null;
  let undoDebounceTimer = null;

  const ALLOWED_TAGS = new Set([
    'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
    'P', 'BR', 'HR', 'STRONG', 'B', 'EM', 'I', 'U', 'S', 'STRIKE',
    'SUB', 'SUP', 'UL', 'OL', 'LI', 'BLOCKQUOTE', 'PRE', 'CODE',
    'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD',
    'SPAN', 'DIV', 'MARK', 'A', 'IMG'
  ]);
  const ALLOWED_ATTRS = new Set([
    'href', 'src', 'alt', 'title', 'class', 'style',
    'contenteditable', 'colspan', 'rowspan', 'target', 'rel',
    'data-block-id', 'data-source', 'data-page', 'data-section', 'data-missing-section', 'data-section-id'
  ]);

  function sanitizeHtml(dirtyHtml) {
    if (typeof dirtyHtml !== 'string' || !dirtyHtml.trim()) return '';
    if (typeof DOMParser === 'undefined') return escapeHtml(dirtyHtml);

    const parser = new DOMParser();
    const doc = parser.parseFromString(dirtyHtml, 'text/html');

    function cleanNode(node) {
      const children = Array.from(node.childNodes);
      for (const child of children) {
        if (child.nodeType === Node.COMMENT_NODE) {
          child.remove();
          continue;
        }
        if (child.nodeType !== Node.ELEMENT_NODE) continue;

        const tag = child.tagName.toUpperCase();
        if (!ALLOWED_TAGS.has(tag)) {
          if (['SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'SVG', 'MATH', 'LINK', 'META'].includes(tag)) {
            child.remove();
          } else {
            cleanNode(child);
            const frag = doc.createDocumentFragment();
            while (child.firstChild) frag.appendChild(child.firstChild);
            child.replaceWith(frag);
          }
          continue;
        }

        for (const attr of Array.from(child.attributes)) {
          const name = attr.name.toLowerCase();
          const val = attr.value || '';
          if (name.startsWith('on') || !ALLOWED_ATTRS.has(name)) {
            child.removeAttribute(attr.name);
            continue;
          }
          if (name === 'href') {
            const trimmed = val.trim().toLowerCase();
            if (!(trimmed.startsWith('http://') || trimmed.startsWith('https://') || trimmed.startsWith('mailto:') || trimmed.startsWith('#'))) {
              child.removeAttribute('href');
            }
          }
          if (name === 'src') {
            const trimmed = val.trim();
            const lower = trimmed.toLowerCase();
            const safeImgData = /^data:image\/(png|jpeg|jpg|gif|webp);base64,[a-z0-9+/=]+$/i.test(trimmed);
            if (!(lower.startsWith('http://') || lower.startsWith('https://') || safeImgData)) {
              child.removeAttribute('src');
            }
          }
          if (name === 'style') {
            const lower = val.toLowerCase();
            if (lower.includes('expression(') || lower.includes('javascript:') || lower.includes('url(')) {
              child.removeAttribute('style');
            }
          }
        }
        if (tag === 'A' && child.getAttribute('target') === '_blank') {
          child.setAttribute('rel', 'noopener noreferrer');
        }
        cleanNode(child);
      }
    }

    cleanNode(doc.body);
    return doc.body.innerHTML;
  }

  function formatInlineMarkdown(escapedLine) {
    return escapedLine
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/\*(.+?)\*/g, '<em>$1</em>');
  }

  function markdownToHtml(md) {
    if (typeof md !== 'string' || !md.trim()) return '';

    const codeBlocks = [];
    let normalized = md.replace(/\r\n/g, '\n');
    normalized = normalized.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, _lang, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push(`<pre class="code-block"><code>${escapeHtml(code.trimEnd())}</code></pre>`);
      return `\n@@CODEBLOCK_${idx}@@\n`;
    });

    const lines = normalized.split('\n');
    const htmlParts = [];
    let inUl = false;
    let inOl = false;

    const closeLists = () => {
      if (inUl) { htmlParts.push('</ul>'); inUl = false; }
      if (inOl) { htmlParts.push('</ol>'); inOl = false; }
    };

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (!trimmed) {
        closeLists();
        continue;
      }

      const cbMatch = trimmed.match(/^@@CODEBLOCK_(\d+)@@$/);
      if (cbMatch) {
        closeLists();
        htmlParts.push(codeBlocks[parseInt(cbMatch[1], 10)] || '');
        continue;
      }

      if (/^---+$/.test(trimmed)) {
        closeLists();
        htmlParts.push('<hr>');
        continue;
      }

      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        closeLists();
        const level = Math.min(4, hMatch[1].length);
        htmlParts.push(`<h${level}>${formatInlineMarkdown(escapeHtml(hMatch[2]))}</h${level}>`);
        continue;
      }

      const ulMatch = trimmed.match(/^[-*+]\s+(.+)$/);
      if (ulMatch) {
        if (inOl) { htmlParts.push('</ol>'); inOl = false; }
        if (!inUl) { htmlParts.push('<ul>'); inUl = true; }
        htmlParts.push(`<li>${formatInlineMarkdown(escapeHtml(ulMatch[1]))}</li>`);
        continue;
      }

      const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
      if (olMatch) {
        if (inUl) { htmlParts.push('</ul>'); inUl = false; }
        if (!inOl) { htmlParts.push('<ol>'); inOl = true; }
        htmlParts.push(`<li>${formatInlineMarkdown(escapeHtml(olMatch[1]))}</li>`);
        continue;
      }

      closeLists();
      if (trimmed.startsWith('> ')) {
        htmlParts.push(`<blockquote>${formatInlineMarkdown(escapeHtml(trimmed.slice(2)))}</blockquote>`);
      } else {
        htmlParts.push(`<p>${formatInlineMarkdown(escapeHtml(trimmed))}</p>`);
      }
    }
    closeLists();

    return sanitizeHtml(htmlParts.join('\n'));
  }

  function pushUndoSnapshot() {
    const content = document.getElementById('editorContent');
    if (!content) return;
    const html = content.innerHTML;
    if (undoStack[undoStack.length - 1] !== html) {
      undoStack.push(html);
      if (undoStack.length > 100) undoStack.shift();
      redoStack = [];
    }
  }

  // ── Init ─────────────────────────────────────────────────────
  function init() {
    const content = document.getElementById('editorContent');
    if (!content) return;

    undoStack = [content.innerHTML];

    // Keyboard shortcuts
    content.addEventListener('keydown', handleKeydown);
    content.addEventListener('input', onInput);
    content.addEventListener('mouseup', onSelectionChange);
    content.addEventListener('keyup', onSelectionChange);

    // Paste — strip rich formatting from external sources
    content.addEventListener('paste', (e) => {
      e.preventDefault();
      const text = e.clipboardData.getData('text/plain');
      insertPlainTextAtSelection(text);
      onInput();
    });

    // Initial word count
    updateWordCount();
  }

  function insertPlainTextAtSelection(text) {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return;
    const range = sel.getRangeAt(0);
    range.deleteContents();
    const node = document.createTextNode(text);
    range.insertNode(node);
    range.setStartAfter(node);
    range.collapse(true);
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function handleKeydown(e) {
    const content = document.getElementById('editorContent');
    // Ctrl/Cmd shortcuts
    if ((e.ctrlKey || e.metaKey)) {
      switch (e.key.toLowerCase()) {
        case 'b': e.preventDefault(); format('bold'); break;
        case 'i': e.preventDefault(); format('italic'); break;
        case 'u': e.preventDefault(); format('underline'); break;
        case 'f':
        case 'h': e.preventDefault(); toggleFindBar(); break;
        case 'z': e.preventDefault(); e.shiftKey ? redo() : undo(); break;
        case 'y': e.preventDefault(); redo(); break;
        case 's':
          e.preventDefault();
          if (window.VERSIONS) VERSIONS.autosave();
          if (window.APP && typeof APP.saveVersion === 'function' && e.shiftKey) {
            APP.saveVersion();
          } else {
            showToast('Saved locally', 'success');
          }
          break;
        case 'p':
          e.preventDefault();
          if (window.APP && typeof APP.printDocument === 'function') APP.printDocument();
          else window.print?.();
          break;
        case 'enter':
          e.preventDefault();
          insertPageBreak();
          break;
        case '\\':
          e.preventDefault();
          if (window.APP && typeof APP.toggleSidebar === 'function') APP.toggleSidebar('left');
          break;
      }
    }

    // Tab indentation
    if (e.key === 'Tab') {
      e.preventDefault();
      document.execCommand('insertHTML', false, '&nbsp;&nbsp;&nbsp;&nbsp;');
    }
  }

  function onInput() {
    if (window.VERSIONS) VERSIONS.markDirty();
    const words = updateWordCount() || 0;
    if (window.APP && typeof APP.syncActionButtons === 'function') {
      APP.syncActionButtons(words > 0);
    }

    clearTimeout(undoDebounceTimer);
    undoDebounceTimer = setTimeout(() => {
      pushUndoSnapshot();
    }, 400);

    clearTimeout(autoSaveTimer);
    autoSaveTimer = setTimeout(() => {
      if (window.VERSIONS) VERSIONS.autosave();
      updateWordCount();
      updateOutline();
    }, 1500);
  }

  function onSelectionChange() {
    updateToolbarState();
    showAiButton();
  }

  // ── Formatting ───────────────────────────────────────────────
  function format(command, value = null) {
    document.execCommand(command, false, value);
    document.getElementById('editorContent')?.focus();
    updateToolbarState();
  }

  function setHeading(tag) {
    if (!tag) {
      format('formatBlock', 'p');
    } else {
      format('formatBlock', tag);
    }
    document.getElementById('headingSelect').value = tag;
  }

  function toggleHighlight() {
    format('hiliteColor', currentHighlightColor);
  }

  function removeFormatting() {
    format('removeFormat');
    format('formatBlock', 'p');
  }

  function increaseIndent() { format('indent'); }
  function decreaseIndent() { format('outdent'); }

  function selectAll() {
    const content = document.getElementById('editorContent');
    if (!content) return;
    content.focus();
    const range = document.createRange();
    range.selectNodeContents(content);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(range);
  }

  async function clipboardCut() {
    const txt = getSelectedText();
    if (!txt) { showToast('Select text to cut', 'info'); return; }
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(txt);
    } catch { /* fallback to execCommand below */ }
    document.execCommand('cut');
    pushUndoSnapshot();
  }

  async function clipboardCopy() {
    const txt = getSelectedText();
    if (!txt) { showToast('Select text to copy', 'info'); return; }
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(txt);
        showToast('Copied selection', 'success');
        return;
      }
    } catch { /* fallback */ }
    document.execCommand('copy');
  }

  async function clipboardPaste() {
    const content = document.getElementById('editorContent');
    content?.focus();
    if (navigator.clipboard?.readText) {
      try {
        const text = await navigator.clipboard.readText();
        if (text) {
          restoreSelection();
          insertPlainTextAtSelection(text);
          onInput();
          return;
        }
      } catch {
        showToast('Clipboard access requires Ctrl+V inside the document', 'info');
        return;
      }
    }
    showToast('Press Ctrl+V directly inside the editor to paste', 'info');
  }

  function updateToolbarState() {
    const cmds = ['bold', 'italic', 'underline', 'strikeThrough'];
    cmds.forEach(cmd => {
      const btn = document.getElementById(`tb-${cmd.toLowerCase().replace('strikethrough', 'strike')}`);
      if (btn) btn.classList.toggle('active', document.queryCommandState(cmd));
    });
  }

  // ── Table Insert ─────────────────────────────────────────────
  function insertTable() {
    document.getElementById('tableModal')?.classList.add('open');
  }

  function confirmInsertTable() {
    const rows = parseInt(document.getElementById('tableRows')?.value || '3');
    const cols = parseInt(document.getElementById('tableCols')?.value || '3');
    const caption = document.getElementById('tableCaption')?.value || '';

    let html = '';
    if (caption) {
      html += `<p style="text-align:center;font-style:italic;font-size:10pt;margin-bottom:4px;">${escapeHtml(caption)}</p>`;
    }
    html += '<table>';
    // Header row
    html += '<tr>' + Array(cols).fill(0).map((_, i) => `<th>Column ${i + 1}</th>`).join('') + '</tr>';
    // Data rows
    for (let r = 0; r < rows - 1; r++) {
      html += '<tr>' + Array(cols).fill(0).map(() => '<td>&nbsp;</td>').join('') + '</tr>';
    }
    html += '</table><p></p>';

    restoreSelection();
    format('insertHTML', html);
    APP.closeModal('tableModal');
    showToast('✅ Table inserted');
  }

  // ── Image Insert ─────────────────────────────────────────────
  function insertImage() {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.onchange = (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = (ev) => {
        const html = `<img src="${ev.target.result}" alt="Research figure" style="max-width:100%;border-radius:4px;margin:8px 0;" /><p></p>`;
        restoreSelection();
        format('insertHTML', html);
      };
      reader.readAsDataURL(file);
    };
    input.click();
  }

  // ── Equation & Special Character Insert ──────────────────────
  function insertEquation() {
    saveSelection();
    document.getElementById('equationModal')?.classList.add('open');
    setTimeout(() => document.getElementById('equationInput')?.focus(), 60);
  }

  function confirmInsertEquation() {
    const eq = document.getElementById('equationInput')?.value?.trim() || '';
    if (!eq) return;
    const html = `<div class="equation-block" contenteditable="false">${escapeHtml(eq)}</div><p></p>`;
    restoreSelection();
    format('insertHTML', html);
    APP.closeModal('equationModal');
    const inp = document.getElementById('equationInput');
    if (inp) inp.value = '';
    pushUndoSnapshot();
    showToast('✅ Equation inserted');
  }

  function openSpecialCharsModal() {
    saveSelection();
    document.getElementById('specialCharsModal')?.classList.add('open');
  }

  function insertSpecialChar(ch) {
    if (!ch) return;
    restoreSelection();
    format('insertText', ch);
    APP.closeModal('specialCharsModal');
    pushUndoSnapshot();
  }

  // ── Code Block ───────────────────────────────────────────────
  function insertCodeBlock() {
    const html = '<pre><code>// Paste your code here\n</code></pre><p></p>';
    restoreSelection();
    format('insertHTML', html);
    showToast('✅ Code block inserted');
  }

  // ── Typography, Colors, Spacing, Zoom, Hyperlinks, Page Break ─
  function applyInlineStyleToSelection(styleProp, styleVal) {
    const content = document.getElementById('editorContent');
    if (!content) return false;
    let sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || !content.contains(sel.anchorNode)) {
      if (restoreSelection()) sel = window.getSelection();
    }
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed || !content.contains(sel.anchorNode)) {
      return false;
    }
    const range = sel.getRangeAt(0);
    const span = document.createElement('span');
    span.style[styleProp] = styleVal;
    try {
      range.surroundContents(span);
    } catch {
      const frag = range.extractContents();
      span.appendChild(frag);
      range.insertNode(span);
    }
    sel.removeAllRanges();
    const newRange = document.createRange();
    newRange.selectNodeContents(span);
    sel.addRange(newRange);
    pushUndoSnapshot();
    if (window.VERSIONS) VERSIONS.markDirty();
    return true;
  }

  function setFontFamily(font) {
    if (!applyInlineStyleToSelection('fontFamily', font)) {
      const page = document.getElementById('page1');
      if (page) page.style.setProperty('--doc-font', font);
    }
  }

  function setFontSize(size) {
    if (!applyInlineStyleToSelection('fontSize', size)) {
      const page = document.getElementById('page1');
      if (page) page.style.setProperty('--doc-size', size);
    }
  }

  function setTextColor(color) {
    if (!applyInlineStyleToSelection('color', color)) {
      format('foreColor', color);
    }
  }

  function setHighlightColor(color) {
    currentHighlightColor = color;
    if (!applyInlineStyleToSelection('backgroundColor', color)) {
      format('hiliteColor', color);
    }
  }

  function setLineSpacing(val) {
    const page = document.getElementById('page1');
    if (page) page.style.setProperty('--doc-line-height', String(val));
  }

  function setZoom(zoomFactor) {
    const wrap = document.getElementById('pageZoomWrap');
    const z = Math.max(0.5, Math.min(2.0, Number(zoomFactor) || 1));
    if (wrap) wrap.style.setProperty('--doc-zoom', String(z));
    const sel = document.getElementById('zoomSelect');
    if (sel) sel.value = String(z);
    const statusSel = document.getElementById('statusZoomSelect');
    if (statusSel) statusSel.value = String(z);
  }

  function insertHyperlink() {
    saveSelection();
    const selText = getSelectedText().trim();
    const textInput = document.getElementById('linkTextInput');
    const urlInput = document.getElementById('linkUrlInput');
    if (textInput) textInput.value = selText || '';
    if (urlInput) urlInput.value = 'https://';
    document.getElementById('linkModal')?.classList.add('open');
    setTimeout(() => (selText ? urlInput : textInput)?.focus(), 60);
  }

  function confirmInsertHyperlink() {
    const text = document.getElementById('linkTextInput')?.value?.trim() || 'Link';
    const url = document.getElementById('linkUrlInput')?.value?.trim() || '';
    if (!/^https?:\/\/|^mailto:/i.test(url)) {
      showToast('⚠️ Please enter a valid http://, https://, or mailto: URL', 'error');
      return;
    }
    const html = `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(text)}</a>`;
    restoreSelection();
    format('insertHTML', html);
    APP.closeModal('linkModal');
    showToast('✅ Hyperlink inserted');
  }

  function insertPageBreak() {
    const html = '<div class="page-break" contenteditable="false"><span class="page-break-label">Page Break</span></div><p><br></p>';
    restoreSelection();
    format('insertHTML', html);
    pushUndoSnapshot();
    showToast('✅ Page break inserted');
  }

  function applyLayoutConfig(cfg = {}) {
    const page = document.getElementById('page1');
    if (!page) return;
    const p = cfg.page || {};
    const t = cfg.typography || {};
    const l = cfg.layout || {};
    const hf = cfg.header_footer || {};
    const margins = p.margins_mm || {};

    const mmToPx = (mm) => `${Math.round(Number(mm) * 3.7795)}px`;
    let wMm = Number(p.width_mm || 210);
    let hMm = Number(p.height_mm || 297);
    const orient = String(p.orientation || 'portrait').toLowerCase();
    if (orient === 'landscape' && wMm < hMm) {
      [wMm, hMm] = [hMm, wMm];
    } else if (orient === 'portrait' && wMm > hMm) {
      [wMm, hMm] = [hMm, wMm];
    }
    page.style.setProperty('--page-width', mmToPx(wMm));
    page.style.setProperty('--page-min-height', mmToPx(hMm));
    if (margins.top !== undefined) page.style.setProperty('--page-pad-top', mmToPx(margins.top));
    if (margins.right !== undefined) page.style.setProperty('--page-pad-right', mmToPx(margins.right));
    if (margins.bottom !== undefined) page.style.setProperty('--page-pad-bottom', mmToPx(margins.bottom));
    if (margins.left !== undefined) page.style.setProperty('--page-pad-left', mmToPx(margins.left));

    if (t.font_family) {
      page.style.setProperty('--doc-font', t.font_family);
      const fs = document.getElementById('fontFamilySelect');
      if (fs) fs.value = t.font_family;
    }
    if (t.body_size_pt) {
      page.style.setProperty('--doc-size', `${t.body_size_pt}pt`);
      const fsz = document.getElementById('fontSizeSelect');
      if (fsz) fsz.value = `${t.body_size_pt}pt`;
    }
    if (t.line_spacing) {
      page.style.setProperty('--doc-line-height', String(t.line_spacing));
      const ls = document.getElementById('lineSpacingSelect');
      if (ls) ls.value = String(t.line_spacing);
    }
    if (t.paragraph_spacing_pt !== undefined) {
      page.style.setProperty('--doc-para-spacing', `${t.paragraph_spacing_pt}pt`);
    }
    if (l.columns) {
      page.style.setProperty('--doc-columns', String(l.columns));
      page.style.setProperty('--doc-col-gap', mmToPx(l.column_gap_mm || 4.2));
    }

    const hdrBar = document.getElementById('pageHeaderBar');
    const hdrLeft = document.getElementById('headerLeft');
    const hdrRight = document.getElementById('headerRight');
    const ftrLeft = document.getElementById('footerLeft');
    const ftrCenter = document.getElementById('footerCenter');

    if (hdrBar) hdrBar.style.display = hf.show_header === false ? 'none' : 'flex';
    if (hdrLeft && hf.header_text !== undefined) hdrLeft.textContent = hf.header_text || 'Untitled Document';
    const orientLabel = orient === 'landscape' ? 'Landscape' : 'Portrait';
    if (hdrRight) hdrRight.textContent = `${p.size || 'A4'} ${orientLabel} · ${l.columns || 1}-col`;
    if (ftrLeft && hf.footer_text !== undefined) ftrLeft.textContent = hf.footer_text || '';
    if (ftrCenter) ftrCenter.style.display = hf.show_page_numbers === false ? 'none' : '';
    updateWordCount();
  }

  // ── Find & Replace (Safe DOM Text-Node Matching) ──────────────
  function toggleFindBar() {
    const bar = document.getElementById('findBar');
    if (!bar) return;
    bar.classList.toggle('hidden');
    if (!bar.classList.contains('hidden')) {
      document.getElementById('findInput')?.focus();
    } else {
      clearHighlights();
    }
  }

  function closeFindBar() {
    document.getElementById('findBar')?.classList.add('hidden');
    clearHighlights();
  }

  function clearHighlights() {
    const content = document.getElementById('editorContent');
    if (!content) return;
    const marks = content.querySelectorAll('mark.find-highlight');
    marks.forEach(mark => {
      const parent = mark.parentNode;
      if (!parent) return;
      parent.replaceChild(document.createTextNode(mark.textContent || ''), mark);
      parent.normalize();
    });
    findMatches = [];
    findIndex = -1;
    lastSearchTerm = '';
  }

  function findAll() {
    const term = document.getElementById('findInput')?.value || '';
    clearHighlights();
    if (!term.trim()) {
      updateFindCount(0, 0);
      return [];
    }
    lastSearchTerm = term;
    const content = document.getElementById('editorContent');
    if (!content) return [];

    const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.nodeValue) return NodeFilter.FILTER_REJECT;
        const parent = node.parentElement;
        if (!parent || parent.closest('mark.find-highlight, script, style')) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      }
    });

    const textNodes = [];
    let current;
    while ((current = walker.nextNode())) {
      textNodes.push(current);
    }

    const regex = new RegExp(escapeRegex(term), 'gi');
    const matches = [];

    for (const textNode of textNodes) {
      const value = textNode.nodeValue;
      regex.lastIndex = 0;
      if (!regex.test(value)) continue;
      regex.lastIndex = 0;

      const frag = document.createDocumentFragment();
      let lastIdx = 0;
      let match;
      while ((match = regex.exec(value)) !== null) {
        if (match.index > lastIdx) {
          frag.appendChild(document.createTextNode(value.slice(lastIdx, match.index)));
        }
        const mark = document.createElement('mark');
        mark.className = 'find-highlight';
        mark.style.background = '#FFF176';
        mark.style.borderRadius = '2px';
        mark.textContent = match[0];
        frag.appendChild(mark);
        matches.push(mark);
        lastIdx = match.index + match[0].length;
        if (match[0].length === 0) break;
      }
      if (lastIdx < value.length) {
        frag.appendChild(document.createTextNode(value.slice(lastIdx)));
      }
      textNode.parentNode.replaceChild(frag, textNode);
    }

    findMatches = matches;
    updateFindCount(0, matches.length);
    return findMatches;
  }

  function findNext() {
    const term = document.getElementById('findInput')?.value || '';
    const matches = (findMatches.length && term === lastSearchTerm) ? findMatches : findAll();
    if (matches.length === 0) {
      updateFindCount(0, 0);
      return;
    }
    findIndex = (findIndex + 1) % matches.length;
    scrollToMatch(findIndex, matches);
  }

  function findPrev() {
    const term = document.getElementById('findInput')?.value || '';
    const matches = (findMatches.length && term === lastSearchTerm) ? findMatches : findAll();
    if (matches.length === 0) {
      updateFindCount(0, 0);
      return;
    }
    findIndex = (findIndex - 1 + matches.length) % matches.length;
    scrollToMatch(findIndex, matches);
  }

  function scrollToMatch(idx, matches) {
    matches.forEach((m, i) => {
      m.style.background = i === idx ? '#FF9800' : '#FFF176';
    });
    const target = matches[idx];
    if (target) {
      target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    updateFindCount(idx, matches.length);
  }

  function updateFindCount(idx = 0, total = 0) {
    const el = document.getElementById('findCount');
    if (el) el.textContent = total > 0 ? `${idx + 1} of ${total}` : 'No results';
  }

  function replaceOne() {
    const term = document.getElementById('findInput')?.value || '';
    const replacement = document.getElementById('replaceInput')?.value ?? '';
    if (!term.trim()) return;

    if (findMatches.length === 0) {
      const found = findAll();
      if (found.length === 0) return;
      findIndex = 0;
    }
    if (findIndex < 0 || findIndex >= findMatches.length) {
      findIndex = 0;
    }

    const target = findMatches[findIndex];
    if (target && target.parentNode) {
      const parent = target.parentNode;
      parent.replaceChild(document.createTextNode(replacement), target);
      parent.normalize();
      pushUndoSnapshot();
      if (window.VERSIONS) VERSIONS.markDirty();
      updateWordCount();
      updateOutline();

      const prevIndex = findIndex;
      const remaining = findAll();
      if (remaining.length > 0) {
        findIndex = prevIndex % remaining.length;
        scrollToMatch(findIndex, remaining);
      } else {
        findIndex = -1;
        updateFindCount(0, 0);
      }
      showToast('✅ Replaced 1 occurrence');
    }
  }

  function replaceAll() {
    const term = document.getElementById('findInput')?.value || '';
    const replacement = document.getElementById('replaceInput')?.value ?? '';
    if (!term.trim()) return;

    clearHighlights();
    const content = document.getElementById('editorContent');
    if (!content) return;

    const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.nodeValue) return NodeFilter.FILTER_REJECT;
        const parent = node.parentElement;
        if (!parent || parent.closest('script, style')) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });

    const textNodes = [];
    let current;
    while ((current = walker.nextNode())) {
      textNodes.push(current);
    }

    const regex = new RegExp(escapeRegex(term), 'gi');
    let count = 0;
    for (const node of textNodes) {
      regex.lastIndex = 0;
      const newVal = node.nodeValue.replace(regex, () => {
        count++;
        return replacement;
      });
      if (newVal !== node.nodeValue) {
        node.nodeValue = newVal;
      }
    }
    content.normalize();
    pushUndoSnapshot();
    if (window.VERSIONS) VERSIONS.markDirty();
    updateWordCount();
    updateOutline();
    updateFindCount(0, 0);
    showToast(`✅ Replaced ${count} occurrence(s)`);
  }

  function escapeRegex(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  // ── Undo / Redo ──────────────────────────────────────────────
  function undo() {
    const content = document.getElementById('editorContent');
    if (!content || undoStack.length < 2) { document.execCommand('undo'); return; }
    redoStack.push(undoStack.pop());
    const prev = undoStack[undoStack.length - 1];
    if (prev !== undefined) {
      content.innerHTML = prev;
      updateWordCount();
    }
  }

  function redo() {
    const content = document.getElementById('editorContent');
    if (!content || redoStack.length === 0) { document.execCommand('redo'); return; }
    const next = redoStack.pop();
    content.innerHTML = next;
    undoStack.push(next);
    updateWordCount();
  }

  // ── Selection helpers ────────────────────────────────────────
  function saveSelection() {
    const sel = window.getSelection();
    const content = document.getElementById('editorContent');
    if (sel && sel.rangeCount > 0 && content && content.contains(sel.anchorNode)) {
      lastRange = sel.getRangeAt(0).cloneRange();
    }
  }

  function restoreSelection() {
    const sel = window.getSelection();
    const content = document.getElementById('editorContent');
    if (!sel || !lastRange || !content || !content.contains(lastRange.commonAncestorContainer)) {
      return false;
    }
    sel.removeAllRanges();
    sel.addRange(lastRange);
    return true;
  }

  function clearSavedSelection() {
    lastRange = null;
  }

  function getSelectedText() {
    return window.getSelection()?.toString() || '';
  }

  function preserveSelection() {
    saveSelection();
  }

  function getSavedSelectionText() {
    const active = getSelectedText();
    if (active && active.trim()) return active;
    return lastRange ? (lastRange.toString() || '') : '';
  }

  function getCurrentParagraphText() {
    const content = document.getElementById('editorContent');
    if (!content) return '';
    let node = window.getSelection()?.anchorNode || lastRange?.startContainer;
    if (!node || !content.contains(node)) return '';
    if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
    const block = node?.closest?.('p, li, blockquote, pre, td, th, h1, h2, h3, h4');
    return (block && content.contains(block)) ? (block.innerText || block.textContent || '') : '';
  }

  function getCurrentSectionText() {
    const content = document.getElementById('editorContent');
    if (!content) return '';
    let node = window.getSelection()?.anchorNode || lastRange?.startContainer;
    if (!node || !content.contains(node)) return getText();
    if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
    let cur = node?.closest?.('h1, h2, h3, h4, p, ul, ol, table, div');
    if (!cur) return getText();
    // Walk backward to nearest heading
    let startEl = cur;
    while (startEl && !/^H[1-3]$/.test(startEl.tagName)) {
      startEl = startEl.previousElementSibling;
    }
    const collected = [];
    let scan = startEl || content.firstElementChild;
    while (scan) {
      if (scan !== startEl && /^H[1-2]$/.test(scan.tagName)) break;
      const t = (scan.innerText || scan.textContent || '').trim();
      if (t) collected.push(t);
      scan = scan.nextElementSibling;
    }
    return collected.join('\n\n') || getText();
  }

  // ── Word & Character Count ───────────────────────────────────
  function updateWordCount() {
    const content = document.getElementById('editorContent');
    const el = document.getElementById('wordCount');
    const charEl = document.getElementById('charCount');
    if (!content || !el) return 0;
    const text = getText();
    const trimmed = text.trim();
    const words = trimmed ? trimmed.split(/\s+/).filter(w => w.length > 0).length : 0;
    el.textContent = words.toLocaleString();
    if (charEl) charEl.textContent = trimmed.length.toLocaleString();
    const pageInfoEl = document.getElementById('statusPageInfo');
    if (pageInfoEl) {
      const breaks = content.querySelectorAll('.page-break').length;
      const pages = 1 + breaks;
      const hdrRight = document.getElementById('headerRight')?.textContent || 'A4 Portrait · 1-col';
      pageInfoEl.textContent = `${pages} page${pages > 1 ? 's' : ''} · ${hdrRight}`;
    }
    return words;
  }

  // ── AI Button on paragraph ───────────────────────────────────
  function showAiButton() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) return;
    saveSelection();
  }

  // ── Document Outline ─────────────────────────────────────────
  function updateOutline() {
    const content = document.getElementById('editorContent');
    const outline = document.getElementById('docOutline');
    if (!content || !outline) return;

    const headings = content.querySelectorAll('h1, h2, h3');
    if (headings.length === 0) {
      outline.innerHTML = '<div style="font-size:13px;color:var(--col-text-muted);text-align:center;padding:16px 0;">Outline will appear as you write.</div>';
      return;
    }

    outline.innerHTML = '';
    headings.forEach((h, i) => {
      const level = h.tagName.toLowerCase();
      const item = document.createElement('button');
      item.className = `outline-item ${level}`;
      item.setAttribute('role', 'button');
      item.innerHTML = `<div class="outline-indicator"></div>${escapeHtml(h.textContent.trim() || `Section ${i + 1}`)}`;
      item.onclick = () => {
        h.scrollIntoView({ behavior: 'smooth', block: 'center' });
        h.style.outline = '2px solid var(--col-accent)';
        setTimeout(() => h.style.outline = '', 1500);
      };
      outline.appendChild(item);
    });
  }

  // ── Set / Insert Content ─────────────────────────────────────
  function setRawHTML(html, { recordUndo = true } = {}) {
    const content = document.getElementById('editorContent');
    if (!content) return;
    content.innerHTML = sanitizeHtml(html);
    updateWordCount();
    updateOutline();
    if (recordUndo) pushUndoSnapshot();
  }

  function setMarkdownContent(md, { recordUndo = true } = {}) {
    const content = document.getElementById('editorContent');
    if (!content) return;
    content.innerHTML = markdownToHtml(md);
    updateWordCount();
    updateOutline();
    if (recordUndo) pushUndoSnapshot();
  }

  function setContent(html) {
    setRawHTML(html);
  }

  function insertAiResult(resultText, mode = 'replace-selection') {
    const content = document.getElementById('editorContent');
    if (!content || !resultText) return;

    const cleanHtml = markdownToHtml(resultText);
    const holder = document.createElement('div');
    holder.innerHTML = cleanHtml;
    const frag = document.createDocumentFragment();
    const firstInserted = holder.firstElementChild;
    while (holder.firstChild) frag.appendChild(holder.firstChild);

    if ((mode === 'replace-selection' || mode === 'insert-after') && restoreSelection()) {
      const sel = window.getSelection();
      if (sel && sel.rangeCount > 0) {
        const range = sel.getRangeAt(0);
        if (mode === 'replace-selection') {
          range.deleteContents();
        } else {
          range.collapse(false);
        }
        if (frag.childNodes.length === 1 && frag.childNodes[0].nodeName === 'P') {
          const innerFrag = document.createDocumentFragment();
          while (frag.childNodes[0].firstChild) innerFrag.appendChild(frag.childNodes[0].firstChild);
          range.insertNode(innerFrag);
        } else {
          range.insertNode(frag);
        }
        sel.collapseToEnd();
      }
    } else {
      content.appendChild(frag);
      if (firstInserted) {
        firstInserted.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }

    pushUndoSnapshot();
    updateWordCount();
    updateOutline();
    if (window.VERSIONS) VERSIONS.autosave();
  }

  function appendContent(text) {
    const content = document.getElementById('editorContent');
    if (!content) return;
    content.innerHTML += sanitizeHtml(text);
    updateWordCount();
  }

  function getContent() {
    return document.getElementById('editorContent')?.innerHTML || '';
  }

  /**
   * Return clean publication HTML with editor-only highlights, page-break labels,
   * UI controls, and internal source-mapping attributes stripped out.
   */
  function getCleanHTML() {
    const content = document.getElementById('editorContent');
    if (!content) return '';
    const clone = content.cloneNode(true);

    clone.querySelectorAll('mark.find-highlight').forEach(mark => {
      mark.replaceWith(document.createTextNode(mark.textContent || ''));
    });
    clone.querySelectorAll('.ui-only, .source-badge, button').forEach(el => el.remove());
    clone.querySelectorAll('.page-break').forEach(pb => {
      pb.innerHTML = '';
    });
    clone.querySelectorAll('*').forEach(el => {
      ['data-block-id', 'data-source', 'data-source-file', 'data-page', 'data-source-page', 'data-section', 'data-missing-section', 'data-section-id', 'contenteditable']
        .forEach(attr => el.removeAttribute(attr));
      el.classList?.remove('structured-block', 'trace-active');
    });
    clone.normalize();
    return clone.innerHTML;
  }

  function getText() {
    const content = document.getElementById('editorContent');
    if (!content) return '';
    if (!content.querySelector('.page-break')) {
      return content.innerText || content.textContent || '';
    }
    const clone = content.cloneNode(true);
    clone.querySelectorAll('.page-break').forEach(el => el.remove());
    return clone.innerText || clone.textContent || '';
  }

  return {
    init,
    sanitizeHtml, markdownToHtml,
    format, setHeading, toggleHighlight, removeFormatting,
    increaseIndent, decreaseIndent, selectAll, clipboardCut, clipboardCopy, clipboardPaste,
    setFontFamily, setFontSize, setTextColor, setHighlightColor, setLineSpacing, setZoom,
    insertHyperlink, confirmInsertHyperlink, insertPageBreak, applyLayoutConfig,
    insertTable, confirmInsertTable,
    insertImage,
    insertEquation, confirmInsertEquation,
    openSpecialCharsModal, insertSpecialChar,
    insertCodeBlock,
    toggleFindBar, closeFindBar,
    findNext, findPrev, replaceOne, replaceAll,
    undo, redo,
    setContent, setRawHTML, setMarkdownContent, insertAiResult,
    appendContent, getContent, getCleanHTML, getText,
    updateWordCount, updateOutline,
    saveSelection, preserveSelection, restoreSelection, clearSavedSelection,
    getSelectedText, getSavedSelectionText, getCurrentParagraphText, getCurrentSectionText
  };
})();
window.EDITOR = EDITOR;
