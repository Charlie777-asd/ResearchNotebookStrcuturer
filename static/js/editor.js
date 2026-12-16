/** Content import utilities and workspace commands for the native editor. */
const EDITOR = (() => {
  const get = id => document.getElementById(id);
  const active = () => window.CASUAL_DOCS?.isActive() ? window.CASUAL_DOCS : null;
  let staged = { html: '<p></p>', options: {} };
  let stagedText = '';
  let footer;
  let savedSelection;
  let launched = false;

  const ALLOWED_TAGS = new Set([
    'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
    'P', 'BR', 'HR', 'STRONG', 'B', 'EM', 'I', 'U', 'S', 'STRIKE',
    'SUB', 'SUP', 'UL', 'OL', 'LI', 'BLOCKQUOTE', 'PRE', 'CODE',
    'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD',
    'SPAN', 'DIV', 'MARK', 'A', 'IMG'
  ]);
  const ALLOWED_ATTRS = new Set([
    'href', 'src', 'alt', 'title', 'class', 'style', 'width', 'height', 'id',
    'contenteditable', 'colspan', 'rowspan', 'target', 'rel',
    'data-block-id', 'data-source', 'data-page', 'data-section', 'data-missing-section', 'data-section-id', 'data-document-title', 'data-author', 'data-span',
    'data-bbox', 'data-source-crop', 'data-keep-next', 'data-keep-lines', 'data-figure-caption', 'data-formula', 'data-source-footer', 'data-algorithm-line', 'data-line-number'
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
          if (name === 'id' && !/^ra_[a-f0-9]{32}$/.test(val)) child.removeAttribute('id');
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


  function setRawHTML(html, options = {}) {
    staged = { html: sanitizeHtml(html), options };
    const source = new DOMParser().parseFromString(staged.html, 'text/html');
    stagedText = source.body.textContent;
    savedSelection = undefined;
    const opened = window.CASUAL_DOCS?.load(staged.html, staged.options);
    updateWordCount();
    return opened;
  }

  function launch() {
    // Only the FIRST launch consumes the staged document. retryEditor() calls
    // start()->launch() on every init, and without this guard a recovery/
    // `?start=project-*` load staged before the editor bundle arrives is
    // re-loaded as an (already-opened) doc -- or worse, an empty staged doc
    // overwrites the restored content. Once launched, later calls are no-ops
    // (CASUAL_DOCS.retry() handles recovery of a failed open separately).
    if (launched) return undefined;
    launched = true;
    return window.CASUAL_DOCS.load(staged.html, staged.options);
  }
  function discardStaged() { staged = { html: '', options: {} }; stagedText = ''; }
  function getContent() { return active()?.html() ?? staged.html; }
  function getText() { return active()?.text() ?? stagedText; }
  function selection() { return active()?.selection() || {}; }
  function saveSelection() { if (active()) savedSelection = active().selectionBookmark(); }
  function restoreSelection() {
    if (!active()) return false;
    active().restoreBookmark(savedSelection);
    return true;
  }
  function close(id) { window.APP.closeModal(id); }
  function open(id) {
    if (!active()) return;
    saveSelection();
    get(id)?.classList.add('open');
  }

  function updateWordCount() {
    const text = getText().trim();
    const words = (text.match(/[\p{L}\p{N}_]+/gu) || []).length;
    if (get('wordCount')) get('wordCount').textContent = words.toLocaleString();
    if (get('charCount')) get('charCount').textContent = text.length.toLocaleString();
    const pages = active()?.pageCount();
    const layout = window.APP?.getLayoutConfig();
    if (get('statusPageInfo')) get('statusPageInfo').textContent = pages
      ? `${pages} page${pages === 1 ? '' : 's'} · ${layout?.page?.size || 'A4'} · ${layout?.layout?.columns || 1} col` : '';
    return words;
  }

  function updateOutline() {
    const outline = get('docOutline');
    if (!outline) return;
    const native = active();
    const headings = native?.outline() || [];
    if (headings.length === 0) {
      outline.innerHTML = '<p class="empty-state">Apply a heading style to add it to the outline.</p>';
      return;
    }

    outline.innerHTML = '';
    const root = document.createElement('ul');
    root.className = 'outline-list';
    outline.appendChild(root);
    const ancestors = [];
    headings.forEach(h => {
      while (ancestors.length && ancestors.at(-1).level >= h.level) ancestors.pop();
      const parent = ancestors.at(-1);
      if (parent && !parent.children) {
        parent.children = document.createElement('ul');
        parent.entry.appendChild(parent.children);
      }
      const entry = document.createElement('li');
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'outline-item';
      item.setAttribute('data-level', String(h.level));
      item.innerHTML = `<span class="outline-indicator" aria-hidden="true"></span><span>${escapeHtml(h.text)}</span>`;
      item.onclick = () => {
        if (!h.paraId || !native.scrollToParagraph(h.paraId)) native.navigate('', h.text);
        window.APP?.closeMobilePanels?.();
      };
      entry.appendChild(item);
      (parent?.children || root).appendChild(entry);
      ancestors.push({ level: h.level, entry });
    });
  }


  function insertImage() {
    if (!active()) return;
    saveSelection();
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/png,image/jpeg,image/gif,image/webp';
    input.onchange = () => {
      const file = input.files[0];
      if (!file) return;
      if (!/^image\/(png|jpeg|gif|webp)$/.test(file.type) || file.size > 12 * 1024 * 1024) {
        showToast('Choose a PNG, JPEG, GIF, or WebP image up to 12 MiB.', 'error');
        return;
      }
      const reader = new FileReader();
      reader.onerror = () => showToast('The image could not be read.', 'error');
      reader.onload = () => {
        if (restoreSelection()) active().insertHTML(`<img src="${reader.result}" alt="${escapeHtml(file.name)}">`);
      };
      reader.readAsDataURL(file);
    };
    input.click();
  }

  function confirmInsertTable() {
    if (!restoreSelection()) return;
    const rows = Math.max(1, Math.min(50, Number(get('tableRows').value) || 3));
    const cols = Math.max(1, Math.min(20, Number(get('tableCols').value) || 3));
    const caption = get('tableCaption').value.trim();
    const headers = Array.from({length:cols}, (_, index) => `<th>Column ${index + 1}</th>`).join('');
    const body = `<tr>${'<td>&nbsp;</td>'.repeat(cols)}</tr>`.repeat(rows - 1);
    active().insertHTML(`${caption ? `<p><em>${escapeHtml(caption)}</em></p>` : ''}<table><tr>${headers}</tr>${body}</table>`);
    close('tableModal');
  }

  function insertEquation() {
    if (!active()) return;
    saveSelection();
    const equation = active().equationSelection();
    get('equationInput').value = equation?.latex || '';
    get('equationDisplay').checked = Boolean(equation?.display);
    get('equationPreview').textContent = '';
    open('equationModal');
    get('equationInput').focus();
  }

  async function confirmInsertEquation() {
    const latex = get('equationInput').value.trim();
    if (!latex || !restoreSelection()) return;
    try {
      await active().insertEquation(latex, get('equationDisplay').checked);
      close('equationModal');
    } catch (error) { showToast(error.message, 'error'); }
  }

  function insertHyperlink() {
    if (!active()) return;
    footer = active().footerLink();
    get('linkTextInput').value = footer?.text || selection().selectedText || '';
    get('linkTextInput').readOnly = Boolean(footer);
    get('linkUrlInput').value = footer?.href || 'https://';
    open('linkModal');
  }

  function confirmInsertHyperlink() {
    if (!active()) return;
    const url = get('linkUrlInput').value.trim();
    if (!/^(https?:\/\/|mailto:)[^\s]+$/i.test(url)) {
      showToast('Enter a valid HTTP, HTTPS, or email link.', 'error');
      return;
    }
    if (footer) {
      if (!active().replaceFooterLink(footer.href, url)) return showToast('Select the footer link again.', 'error');
    } else if (restoreSelection()) {
      const label = get('linkTextInput').value.trim() || url;
      active().insertHTML(`<a href="${escapeHtml(url)}">${escapeHtml(label)}</a>`);
    }
    close('linkModal');
  }

  return {
    sanitizeHtml, markdownToHtml, launch, discardStaged, getContent, getText, setRawHTML,
    setMarkdownContent: (text, options) => setRawHTML(markdownToHtml(text), options),
    getCleanHTML: () => active()?.html(true) ?? '',
    getSelectedText: () => selection().selectedText || '',
    getSavedSelectionText: () => selection().selectedText || '',
    getCurrentParagraphText: () => selection().paragraphText || '',
    getCurrentSectionText: () => active()?.sectionText() || '',
    saveSelection, restoreSelection, clearSavedSelection: () => { savedSelection = undefined; },
    insertAiResult: (text, mode) => active()?.insert(text, mode === 'append-section' ? 'append' : mode),
    updateWordCount, updateOutline,
    undo: () => active()?.undo(), redo: () => active()?.redo(),
    setZoom: value => active()?.zoom(value),
    insertImage, insertTable: () => open('tableModal'), confirmInsertTable,
    insertEquation, confirmInsertEquation, insertHyperlink, confirmInsertHyperlink,
    insertPageBreak: () => active()?.insertPageBreak(),
    openSpecialCharsModal: () => open('specialCharsModal'),
    insertSpecialChar: value => { if (restoreSelection()) active().insertText(value); close('specialCharsModal'); },
  };
})();
window.EDITOR = EDITOR;
