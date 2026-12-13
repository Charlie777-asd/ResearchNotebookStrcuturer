import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');

/**
 * Minimal W3C-compatible DOM & DOMParser implementation for testing
 * frontend modules (editor.js, versions.js, export.js) without external packages.
 */
function createMiniDom() {
  const Node = { ELEMENT_NODE: 1, TEXT_NODE: 3, COMMENT_NODE: 8, DOCUMENT_FRAGMENT_NODE: 11 };
  const NodeFilter = { SHOW_TEXT: 4, FILTER_ACCEPT: 1, FILTER_REJECT: 2 };

  class MiniNode {
    constructor(nodeType, nodeName) {
      this.nodeType = nodeType;
      this.nodeName = nodeName;
      this.childNodes = [];
      this.parentNode = null;
    }
    get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
    get firstChild() { return this.childNodes[0] || null; }
    get firstElementChild() { return this.childNodes.find(c => c.nodeType === 1) || null; }
    get children() { return this.childNodes.filter(c => c.nodeType === 1); }
    appendChild(child) {
      if (child.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
        const list = [...child.childNodes];
        for (const c of list) this.appendChild(c);
        child.childNodes = [];
        return child;
      }
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = this;
      this.childNodes.push(child);
      return child;
    }
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx >= 0) {
        this.childNodes.splice(idx, 1);
        child.parentNode = null;
      }
      return child;
    }
    replaceChild(newChild, oldChild) {
      const idx = this.childNodes.indexOf(oldChild);
      if (idx < 0) return oldChild;
      if (newChild.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
        const list = [...newChild.childNodes];
        for (const c of list) c.parentNode = this;
        this.childNodes.splice(idx, 1, ...list);
        newChild.childNodes = [];
      } else {
        if (newChild.parentNode) newChild.parentNode.removeChild(newChild);
        newChild.parentNode = this;
        this.childNodes.splice(idx, 1, newChild);
      }
      oldChild.parentNode = null;
      return oldChild;
    }
    replaceWith(rep) {
      if (this.parentNode) this.parentNode.replaceChild(rep, this);
    }
    remove() {
      if (this.parentNode) this.parentNode.removeChild(this);
    }
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    }
    normalize() {
      const out = [];
      for (const c of this.childNodes) {
        if (c.nodeType === Node.TEXT_NODE) {
          if (!c.nodeValue) continue;
          if (out.length && out[out.length - 1].nodeType === Node.TEXT_NODE) {
            out[out.length - 1].nodeValue += c.nodeValue;
            continue;
          }
        } else if (c.nodeType === Node.ELEMENT_NODE) {
          c.normalize();
        }
        out.push(c);
      }
      this.childNodes = out;
    }
    cloneNode(deep = false) {
      const copy = this._shallowClone();
      if (deep) {
        for (const c of this.childNodes) copy.appendChild(c.cloneNode(true));
      }
      return copy;
    }
  }

  class MiniText extends MiniNode {
    constructor(val = '') {
      super(Node.TEXT_NODE, '#text');
      this.nodeValue = String(val);
    }
    get textContent() { return this.nodeValue; }
    set textContent(v) { this.nodeValue = String(v); }
    _shallowClone() { return new MiniText(this.nodeValue); }
  }

  class MiniComment extends MiniNode {
    constructor(val = '') {
      super(Node.COMMENT_NODE, '#comment');
      this.nodeValue = val;
    }
    _shallowClone() { return new MiniComment(this.nodeValue); }
  }

  class MiniFragment extends MiniNode {
    constructor() { super(Node.DOCUMENT_FRAGMENT_NODE, '#document-fragment'); }
    _shallowClone() { return new MiniFragment(); }
  }

  const VOID_TAGS = new Set(['BR', 'HR', 'IMG', 'INPUT']);

  class MiniElement extends MiniNode {
    constructor(tagName) {
      super(Node.ELEMENT_NODE, tagName.toUpperCase());
      this.tagName = tagName.toUpperCase();
      this._attrs = new Map();
      this.style = {
        setProperty(k, v) { this[k] = v; }
      };
      this.value = '';
      this.checked = true;
      this._listeners = new Map();
    }
    get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
    get attributes() {
      return Array.from(this._attrs.entries()).map(([name, value]) => ({ name, value }));
    }
    setAttribute(k, v) { this._attrs.set(k.toLowerCase(), String(v)); }
    getAttribute(k) { return this._attrs.has(k.toLowerCase()) ? this._attrs.get(k.toLowerCase()) : null; }
    removeAttribute(k) { this._attrs.delete(k.toLowerCase()); }
    get id() { return this.getAttribute('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get className() { return this.getAttribute('class') || ''; }
    set className(v) { this.setAttribute('class', v); }
    get classList() {
      const self = this;
      const getSet = () => new Set((self.className || '').split(/\s+/).filter(Boolean));
      const save = (s) => { self.className = Array.from(s).join(' '); };
      return {
        add(c) { const s = getSet(); s.add(c); save(s); },
        remove(c) { const s = getSet(); s.delete(c); save(s); },
        toggle(c, force) {
          const s = getSet();
          const has = s.has(c);
          const next = force !== undefined ? Boolean(force) : !has;
          if (next) s.add(c); else s.delete(c);
          save(s);
          return next;
        },
        contains(c) { return getSet().has(c); }
      };
    }
    addEventListener(ev, fn) {
      if (!this._listeners.has(ev)) this._listeners.set(ev, []);
      this._listeners.get(ev).push(fn);
    }
    scrollIntoView() { }
    focus() { }
    select() { }
    click() { }
    closest(selector) {
      const parts = selector.split(',').map(s => s.trim().toLowerCase());
      let cur = this;
      while (cur && cur.nodeType === 1) {
        for (const p of parts) {
          if (p === 'mark.find-highlight' && cur.tagName === 'MARK' && cur.classList.contains('find-highlight')) return cur;
          if (p === cur.tagName.toLowerCase()) return cur;
        }
        cur = cur.parentNode;
      }
      return null;
    }
    querySelectorAll(selector) {
      const sels = selector.split(',').map(s => s.trim().toLowerCase());
      const out = [];
      const walk = (n) => {
        for (const c of n.childNodes) {
          if (c.nodeType === 1) {
            for (const s of sels) {
              if (s === '*') {
                out.push(c); break;
              } else if (s.startsWith('.')) {
                if (c.classList.contains(s.slice(1))) { out.push(c); break; }
              } else if (s === 'mark.find-highlight') {
                if (c.tagName === 'MARK' && c.classList.contains('find-highlight')) { out.push(c); break; }
              } else if (c.tagName.toLowerCase() === s) {
                out.push(c); break;
              }
            }
            walk(c);
          }
        }
      };
      walk(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    get textContent() {
      return this.childNodes.map(c => c.textContent).join('');
    }
    set textContent(v) {
      this.childNodes = v ? [new MiniText(v)] : [];
      if (this.childNodes[0]) this.childNodes[0].parentNode = this;
    }
    get innerText() {
      const lines = [];
      const walk = (n) => {
        if (n.nodeType === 3) { lines.push(n.nodeValue); return; }
        if (n.nodeType !== 1) return;
        if (n.tagName === 'BR') { lines.push('\n'); return; }
        const block = /^(H[1-6]|P|DIV|LI|TR|BLOCKQUOTE|PRE)$/.test(n.tagName);
        for (const c of n.childNodes) walk(c);
        if (block) lines.push('\n');
      };
      walk(this);
      return lines.join('').trim();
    }
    get innerHTML() {
      return this.childNodes.map(serializeNode).join('');
    }
    set innerHTML(html) {
      this.childNodes = [];
      const parsed = parseHtmlIntoFragment(String(html || ''));
      this.appendChild(parsed);
    }
    _shallowClone() {
      const el = new MiniElement(this.tagName);
      for (const [k, v] of this._attrs.entries()) el._attrs.set(k, v);
      return el;
    }
  }

  function escapeAttr(s) {
    return String(s).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function escapeTxt(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function serializeNode(n) {
    if (n.nodeType === Node.TEXT_NODE) return escapeTxt(n.nodeValue);
    if (n.nodeType === Node.COMMENT_NODE) return `<!--${n.nodeValue}-->`;
    if (n.nodeType !== Node.ELEMENT_NODE) return '';
    const attrs = Array.from(n._attrs.entries())
      .map(([k, v]) => ` ${k}="${escapeAttr(v)}"`)
      .join('');
    const tag = n.tagName.toLowerCase();
    if (VOID_TAGS.has(n.tagName)) return `<${tag}${attrs}>`;
    return `<${tag}${attrs}>${n.childNodes.map(serializeNode).join('')}</${tag}>`;
  }

  function decodeEntities(str) {
    return str
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'")
      .replace(/&amp;/g, '&');
  }

  function parseHtmlIntoFragment(html) {
    const root = new MiniFragment();
    const stack = [root];
    const tokenRe = /<!--([\s\S]*?)-->|<\/([a-zA-Z0-9]+)\s*>|<([a-zA-Z0-9]+)((?:\s+[^\s=/>]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*\/?>|([^<]+)/g;
    let m;
    while ((m = tokenRe.exec(html)) !== null) {
      if (m[1] !== undefined) {
        stack[stack.length - 1].appendChild(new MiniComment(m[1]));
      } else if (m[2]) {
        const closeTag = m[2].toUpperCase();
        for (let i = stack.length - 1; i > 0; i--) {
          if (stack[i].tagName === closeTag) {
            stack.length = i;
            break;
          }
        }
      } else if (m[3]) {
        const tag = m[3].toUpperCase();
        const el = new MiniElement(tag);
        const attrStr = m[4] || '';
        const attrRe = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
        let am;
        while ((am = attrRe.exec(attrStr)) !== null) {
          el.setAttribute(am[1], decodeEntities(am[2] ?? am[3] ?? am[4] ?? ''));
        }
        stack[stack.length - 1].appendChild(el);
        const selfClosing = VOID_TAGS.has(tag) || m[0].endsWith('/>');
        if (!selfClosing) stack.push(el);
      } else if (m[5]) {
        stack[stack.length - 1].appendChild(new MiniText(decodeEntities(m[5])));
      }
    }
    return root;
  }

  const elementsById = new Map();
  function registerEl(id, tag = 'div') {
    const el = new MiniElement(tag);
    el.id = id;
    elementsById.set(id, el);
    return el;
  }

  const document = {
    body: new MiniElement('body'),
    createElement: (tag) => new MiniElement(tag),
    createTextNode: (t) => new MiniText(t),
    createDocumentFragment: () => new MiniFragment(),
    getElementById: (id) => elementsById.get(id) || null,
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => { },
    createTreeWalker(root, whatToShow, filter) {
      const nodes = [];
      const walk = (n) => {
        for (const c of n.childNodes) {
          if (c.nodeType === Node.TEXT_NODE && (whatToShow & NodeFilter.SHOW_TEXT)) {
            if (!filter || filter.acceptNode(c) === NodeFilter.FILTER_ACCEPT) {
              nodes.push(c);
            }
          }
          if (c.nodeType === Node.ELEMENT_NODE) walk(c);
        }
      };
      walk(root);
      let idx = -1;
      return {
        nextNode() {
          idx++;
          return idx < nodes.length ? nodes[idx] : null;
        }
      };
    }
  };

  class DOMParser {
    parseFromString(html) {
      const body = new MiniElement('body');
      body.innerHTML = html;
      return {
        body,
        createDocumentFragment: () => new MiniFragment()
      };
    }
  }

  return { Node, NodeFilter, document, DOMParser, registerEl, elementsById };
}

function loadFrontendEnv() {
  const dom = createMiniDom();
  const storage = new Map();
  const localStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k)
  };
  const downloads = [];
  const blobs = [];

  // Register workspace DOM elements used by editor.js, versions.js, export.js
  dom.registerEl('editorContent', 'div');
  dom.registerEl('docName', 'div').textContent = 'Quantum Paper';
  dom.registerEl('formatSelect', 'select').value = 'ieee';
  dom.registerEl('wordCount', 'span');
  dom.registerEl('charCount', 'span');
  dom.registerEl('page1', 'div');
  dom.registerEl('pageZoomWrap', 'div');
  dom.registerEl('fontFamilySelect', 'select');
  dom.registerEl('fontSizeSelect', 'select');
  dom.registerEl('lineSpacingSelect', 'select');
  dom.registerEl('zoomSelect', 'select');
  dom.registerEl('statusZoomSelect', 'select');
  dom.registerEl('statusPageInfo', 'span');
  dom.registerEl('headerRight', 'span');
  dom.registerEl('docOutline', 'div');
  dom.registerEl('findBar', 'div');
  dom.registerEl('findInput', 'input');
  dom.registerEl('replaceInput', 'input');
  dom.registerEl('findCount', 'span');
  dom.registerEl('versionsList', 'div');
  const autosaveWrap = dom.registerEl('autosaveStatus', 'div');
  const dot = dom.document.createElement('div');
  dot.className = 'ws-autosave-dot';
  const span = dom.document.createElement('span');
  span.textContent = 'Saved';
  autosaveWrap.appendChild(dot);
  autosaveWrap.appendChild(span);
  dom.registerEl('exportTOC', 'input').checked = true;
  dom.registerEl('exportRefs', 'input').checked = true;
  dom.registerEl('exportPgNums', 'input').checked = true;
  dom.registerEl('exportHdrFtr', 'input').checked = true;
  dom.registerEl('toast', 'div');

  const sandbox = {
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Node: dom.Node,
    NodeFilter: dom.NodeFilter,
    DOMParser: dom.DOMParser,
    document: dom.document,
    localStorage,
    URL: {
      createObjectURL: (b) => { blobs.push(b); return 'blob:mock'; },
      revokeObjectURL: () => { }
    },
    Blob: class MockBlob {
      constructor(parts, opts) { this.text = parts.join(''); this.type = opts?.type || ''; }
    },
    window: {
      getSelection: () => ({ rangeCount: 0, isCollapsed: true, removeAllRanges() { }, addRange() { } }),
      confirm: () => true
    },
    confirm: () => true,
    escapeHtml(str) {
      if (typeof str !== 'string') return '';
      return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    },
    showToast() { },
    fetch: async () => ({ ok: true, json: async () => ({}) })
  };
  sandbox.window.window = sandbox.window;
  sandbox.globalThis = sandbox;

  // Intercept anchor downloads in export.js
  const origCreateEl = dom.document.createElement;
  dom.document.createElement = (tag) => {
    const el = origCreateEl(tag);
    if (tag.toLowerCase() === 'a') {
      el.click = () => downloads.push({ filename: el.download, content: blobs[blobs.length - 1]?.text || '' });
    }
    return el;
  };

  vm.createContext(sandbox);
  for (const file of ['editor.js', 'versions.js', 'export.js']) {
    const code = fs.readFileSync(path.join(ROOT, 'static', 'js', file), 'utf8');
    // Expose top-level const EDITOR/VERSIONS/EXPORT onto sandbox
    vm.runInContext(code + `\nwindow.${file === 'editor.js' ? 'EDITOR' : file === 'versions.js' ? 'VERSIONS' : 'EXPORT'} = ${file === 'editor.js' ? 'EDITOR' : file === 'versions.js' ? 'VERSIONS' : 'EXPORT'};`, sandbox);
  }
  sandbox.EDITOR = sandbox.window.EDITOR;
  sandbox.VERSIONS = sandbox.window.VERSIONS;
  sandbox.EXPORT = sandbox.window.EXPORT;
  sandbox.window.EDITOR = sandbox.EDITOR;
  sandbox.window.VERSIONS = sandbox.VERSIONS;

  return { sandbox, dom, downloads, localStorage };
}

test('EDITOR.sanitizeHtml strips XSS vectors while preserving safe research formatting', () => {
  const { sandbox } = loadFrontendEnv();
  const dirty = `
    <h1>Title</h1>
    <p onclick="alert(1)">Text with <strong>bold</strong> and <a href="javascript:alert(2)">bad link</a></p>
    <script>window.pwned = true;</script>
    <img src="data:image/png;base64,iVBORw0KGgo=" onerror="alert(3)" alt="fig">
    <img src="javascript:alert(4)" alt="badimg">
    <table><tr><th>A</th></tr><tr><td>1</td></tr></table>
  `;
  const clean = sandbox.EDITOR.sanitizeHtml(dirty);
  assert.doesNotMatch(clean, /<script/i);
  assert.doesNotMatch(clean, /onclick=/i);
  assert.doesNotMatch(clean, /onerror=/i);
  assert.doesNotMatch(clean, /javascript:/i);
  assert.match(clean, /<h1>Title<\/h1>/);
  assert.match(clean, /<strong>bold<\/strong>/);
  assert.match(clean, /data:image\/png;base64,iVBORw0KGgo=/);
  assert.match(clean, /<table>/);
});

test('Markdown migration stages headings and formatting for the native bridge', () => {
  const { sandbox } = loadFrontendEnv();
  let queued;
  sandbox.window.CASUAL_DOCS = {isActive: () => false, load: (...args) => { queued = args; }};
  sandbox.EDITOR.setMarkdownContent('# Main Title\n\n## Methodology\n\nWe used **copper** sulfate.\n\n- Step 1\n- Step 2');
  assert.match(queued[0], /<h1>Main Title<\/h1>/);
  assert.match(queued[0], /<h2>Methodology<\/h2>/);
  assert.match(queued[0], /<strong>copper<\/strong>/);
  assert.match(queued[0], /<ul>/);
  sandbox.EDITOR.setRawHTML('<p>Previously saved draft</p>', {nativeKey:'saved-key'});
  assert.equal(queued[1].nativeKey, 'saved-key');
});

test('AI insertion and history commands target the active native document', () => {
  const { sandbox } = loadFrontendEnv();
  const calls = [];
  let active = true;
  sandbox.window.CASUAL_DOCS = {
    isActive:() => active, insert:(...args) => calls.push(args),
    undo:() => calls.push(['undo']), redo:() => calls.push(['redo']),
  };
  sandbox.EDITOR.insertAiResult('## Discussion', 'append-section');
  sandbox.EDITOR.undo();
  sandbox.EDITOR.redo();
  active = false;
  sandbox.EDITOR.insertAiResult('Should not be inserted', 'append');
  assert.deepEqual(calls, [['## Discussion','append'], ['undo'], ['redo']]);
});

test('EXPORT DOM-based Markdown & LaTeX honor headings, tables, and export options', () => {
  const { sandbox, dom, downloads } = loadFrontendEnv();
  sandbox.EDITOR.setRawHTML(
    '<h2>1. Introduction</h2><p>Thermal <strong>effect</strong> &amp; rate.</p>' +
    '<table><tr><th>T</th><th>R</th></tr><tr><td>20</td><td>1.2</td></tr></table>' +
    '<h2>References</h2><p>[1] Paper A</p>'
  );

  const nativeHTML = () => sandbox.EDITOR.getContent();
  sandbox.window.CASUAL_DOCS = { isActive:() => false, load() {} };
  sandbox.EDITOR.getCleanHTML = nativeHTML;
  dom.elementsById.get('exportTOC').checked = true;
  dom.elementsById.get('exportRefs').checked = false;
  dom.elementsById.get('exportHdrFtr').checked = false;

  sandbox.EXPORT.toMarkdown();
  const mdFile = downloads.pop();
  assert.match(mdFile.filename, /\.md$/);
  assert.match(mdFile.content, /## Table of Contents/);
  assert.match(mdFile.content, /## 1\. Introduction/);
  assert.match(mdFile.content, /\*\*effect\*\*/);
  assert.match(mdFile.content, /\| T \| R \|/);
  assert.doesNotMatch(mdFile.content, /\[1\] Paper A/);

  sandbox.EXPORT.toLaTeX();
  const texFile = downloads.pop();
  assert.match(texFile.filename, /\.tex$/);
  assert.match(texFile.content, /\\tableofcontents/);
  assert.match(texFile.content, /\\section\{1\. Introduction\}/);
  assert.match(texFile.content, /\\textbf\{effect\} \\& rate/);
  assert.match(texFile.content, /\\begin\{tabular\}/);
  assert.doesNotMatch(texFile.content, /\\bibliography\{references\}/);

  sandbox.EDITOR.setRawHTML('<table><tr><th colspan="2">Trial</th><th>Value</th></tr>' +
    '<tr><td rowspan="2">α</td><td>007</td><td>1.25<br>mg</td></tr><tr><td>008</td><td>-3.10</td></tr></table>');
  sandbox.EXPORT.toTXT();
  const plain = downloads.pop();
  assert.match(plain.content,/Trial\t\tValue\nα\t007\t1\.25\\nmg\n\t008\t-3\.10/);
});

test('portable exports use the active paper, preserve citations and avoid repeated titles', () => {
  const { sandbox, dom, downloads } = loadFrontendEnv();
  const cfg = {id:'acm',page:{width_mm:215.9,height_mm:279.4,margins_mm:{left:18,right:18,top:18,bottom:18}},
    layout:{columns:2,column_gap_mm:6.3},typography:{body_size_pt:10,line_spacing:1.2,paragraph_spacing_pt:4}};
  sandbox.APP = sandbox.window.APP = {getLayoutConfig:()=>cfg};
  sandbox.window.CASUAL_DOCS = {isActive:()=>false,load(){}};
  sandbox.EDITOR.getCleanHTML = () => '<h1>Edited Title</h1>\n<p data-author="true">Byline</p>\n<h2 data-section-id="results">Results</h2><p>4.56 [1]</p>';
  dom.elementsById.get('exportTOC').checked = false;
  for (const format of ['toLaTeX','toTXT','toHTML','toMarkdown']) {
    sandbox.EXPORT[format]();
    const file = downloads.pop().content;
    assert.equal(file.split('Edited Title').length,2);
    assert.ok(file.includes('4.56 [1]'));
    if (format === 'toLaTeX') {
      assert.ok(file.includes('\\setlength{\\columnsep}{6.3mm}'));
      assert.ok(file.includes('\\twocolumn['));
      assert.ok(file.includes('paperwidth=215.9mm'));
      assert.ok(file.indexOf('Byline') < file.indexOf('\\section*{Results}'));
    }
  }
});

test('guided uploads show filenames, actual word counts, and full editable previews', async () => {
  const { sandbox, dom } = loadFrontendEnv();
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8'), sandbox);
  const initial = dom.registerEl('gwInitialFileInput', 'input');
  const add = dom.registerEl('gwAddFileInput', 'input');
  const queued = dom.registerEl('gwStep1QueuedChips');
  dom.registerEl('gwRetryFiles', 'button');
  const preview = dom.registerEl('gwExtractedPreview');
  const counts = ['gwFileCount', 'gwBlockCount', 'gwWordCount'].map(id => dom.registerEl(id));
  ['gwStepNum', 'gwStepTitle', 'gwReviewFileChips'].forEach(id => dom.registerEl(id));

  const longText = 'Repeated observation. '.repeat(100) + 'Final TXT sentence.';
  const firstBatch = [
    ['study.pdf', 'PDF source text.', 3],
    ['study.docx', '| Result |\n| --- |\n| 4.5 mg |', 4],
    ['study.txt', longText, 203],
    ['study.md', '# Markdown heading\n\n<marker> preserved.', 4],
    ['study.csv', 'trial,result\nsample,confirmed', 4],
  ];
  const batches = [firstBatch, [
    ['study.txt', 'First matching name.', 3],
    ['study.txt', 'Second matching name.', 3],
  ]];
  const toasts = [];
  sandbox.showToast = (message, type) => toasts.push({ message, type });
  sandbox.IntersectionObserver = class {};
  sandbox.FormData = FormData;
  sandbox.URLSearchParams = URLSearchParams;
  sandbox.location = { search: '' };
  sandbox.performance = { getEntriesByType: () => [] };
  sandbox.window.addEventListener = () => {};
  sandbox.setTimeout = () => {};
  sandbox.fetch = async (url, options) => {
    if (url !== '/api/upload-multi') return { json: async () => ({}) };
    const batch = batches.shift();
    assert.equal(options.method, 'POST');
    assert.deepEqual(options.body.getAll('files'), batch.map(([name]) => name));
    return {
      ok: true,
      json: async () => ({
        files: batch.map(([filename, , word_count], i) => ({
          index: i + 1, filename, word_count, status: 'ok', pages: 1,
        })),
        blocks: batch.map(([filename, text, word_count], i) => ({
          id: `B${i + 1}`, source_index: i + 1, filename, text, word_count, page: 1,
          ...(filename.endsWith('.pdf') ? {
            content_type: 'figure',
            image_data: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC',
          } : {}),
        })),
        merged_text_preview: longText.slice(0, 2000),
      }),
    };
  };
  sandbox.RESEARCH_WORKFLOW = sandbox.window.RESEARCH_WORKFLOW = {
    url: path => path,
    savedFiles: async () => [],
    access: async () => undefined,
    upload: async (url, form) => (await sandbox.fetch(url, { method: 'POST', body: form })).json(),
  };
  sandbox.document.addEventListener = (event, fn) => {
    if (event === 'DOMContentLoaded') sandbox.onReady = fn;
  };
  const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], sandbox);
  await sandbox.onReady();

  await initial._listeners.get('change')[0]({ target: { files: firstBatch.map(([name]) => name) } });
  for (const [name, , words] of firstBatch) {
    assert.ok(queued.textContent.includes(`${name} (${words} words)`), name);
  }
  await sandbox.gwNextStep();
  assert.deepEqual(counts.map(el => el.textContent), ['5', '5', '218']);
  assert.deepEqual(preview.querySelectorAll('textarea').map(el => el.textContent), firstBatch.map(([, text]) => text));
  assert.match(preview.querySelector('img').getAttribute('src'), /^data:image\/png;base64,/);
  for (const [name] of firstBatch) assert.ok(preview.textContent.includes(name), name);

  await add._listeners.get('change')[0]({ target: { files: ['study.txt', 'study.txt'] } });
  assert.deepEqual(counts.map(el => el.textContent), ['7', '7', '224']);
  assert.deepEqual(preview.querySelectorAll('textarea').slice(-2).map(el => el.textContent),
    ['First matching name.', 'Second matching name.']);
  sandbox.removeStep2Source(5);
  assert.deepEqual(counts.map(el => el.textContent), ['6', '6', '221']);
  assert.equal(preview.querySelectorAll('textarea').at(-1).textContent, 'Second matching name.');
  assert.equal(preview.querySelectorAll('textarea')[2].textContent, longText);
  sandbox.updateBlockText(4, 'café,βeta\n---');
  assert.equal(counts[2].textContent, '219');
  sandbox.gwPrevStep();
  await sandbox.gwNextStep();
  assert.deepEqual(counts.map(el => el.textContent), ['6', '6', '219']);
  assert.equal(preview.querySelectorAll('textarea')[4].textContent, 'café,βeta\n---');
  assert.equal(preview.querySelectorAll('textarea').at(-1).textContent, 'Second matching name.');
  assert.deepEqual(toasts.map(({ message, type }) => [message, type]), [
    ['Added 5 file(s)', 'success'], ['Added 2 file(s)', 'success'],
  ]);
});

test('outline nests actual heading levels without treating bold body text as a heading', () => {
  const { sandbox, dom } = loadFrontendEnv();
  sandbox.EDITOR.setRawHTML('<h1 data-document-title="true">Study</h1><h2>Methods</h2><h4>Sampling</h4><p><strong>Investigation:</strong> Author credit</p><h2>Results</h2>');
  const sources = sandbox.EDITOR.getContent();
  sandbox.window.CASUAL_DOCS = {
    isActive:() => true, html:() => sources, outline:() => [{level:0,text:'Study'},{level:2,text:'Methods'},{level:4,text:'Sampling'},{level:2,text:'Results'}],
  };
  sandbox.EDITOR.updateOutline();
  const outline = dom.elementsById.get('docOutline');
  assert.equal(outline.querySelectorAll('ul').length, 3);
  assert.deepEqual(outline.querySelectorAll('button').map(el => [el.getAttribute('data-level'), el.textContent]), [
    ['0', 'Study'], ['2', 'Methods'], ['4', 'Sampling'], ['2', 'Results'],
  ]);
  assert.match(sandbox.EDITOR.getContent(), /Investigation:<\/strong> Author credit/);
});

test('editorial shell retains cinematic motion, workflow entry points and workspace controls', () => {
  const indexHtml = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  const wsHtml = fs.readFileSync(path.join(ROOT, 'workspace.html'), 'utf8');
  const wsCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'workspace.css'), 'utf8');
  const homeCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'home.css'), 'utf8');
  const stylesCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'styles.css'), 'utf8');
  const editorialCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'editorial.css'), 'utf8');
  const appJs = fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8');

  // Public illustrations, research desk and guided workflow
  assert.doesNotMatch(indexHtml, /id="videoIntroOverlay"/);
  assert.doesNotMatch(indexHtml, /id="introVideo"/);
  assert.match(indexHtml, /class="hero-artwork-img" src="\/static\/images\/workflow-research-v2\.webp"/);
  assert.equal(indexHtml.match(/class="workflow-artwork-img" src="\/static\/images\/hero-research-v2\.webp"/g)?.length, 1);
  assert.match(indexHtml, /id="structureModeBtn"/);
  assert.match(indexHtml, /id="importModeBtn"/);
  assert.match(indexHtml, /id="tryExampleBtn"/);
  assert.match(indexHtml, /id="gwInitialFileInput"/);
  assert.match(indexHtml, /id="gwPasteInput"/);
  assert.match(indexHtml, /id="samplesGrid"/);
  assert.match(indexHtml, /id="templatesGrid"/);
  assert.match(indexHtml, /id="projectsGrid"/);
  assert.match(indexHtml, /id="guidedWorkflowModal"/);
  assert.match(indexHtml, /gwTemplateCardsGrid/);
  assert.match(indexHtml, /class="brand-loader"/);
  assert.match(indexHtml, /escapeHtml\(String\(p\.title/);
  assert.doesNotMatch(indexHtml, /editorial-research\.webp/);
  assert.match(indexHtml, /class="hero-architecture"/);
  assert.match(indexHtml, /id="asciiOpeningLoader"/);
  assert.match(indexHtml, /id="gwSelectedPreview"/);
  assert.match(wsHtml, /id="exportSubmit"/);
  assert.match(stylesCss, /--surface-canvas:\s*#F3EFE6/i);
  assert.match(stylesCss, /--forest:\s*#29483E/i);
  assert.match(editorialCss, /@keyframes brand-stack/);
  assert.match(stylesCss, /@media \(prefers-reduced-motion: reduce\)/);
  assert.match(homeCss, /\.hero-preview/);
  assert.match(homeCss, /\.upload-banner/);
  assert.match(wsHtml, /class="brand-loader"/);
  for (const html of [indexHtml,wsHtml]) {
    assert.match(html,/\bSTRUCTURA\b/);
    assert.doesNotMatch(html,/ResearchAI|Casual Docs|Native RLE/);
  }
  // Workspace: collapsed sidebars by default, 8 menus (File..Tools..Research..Help), AI Dock, Ruler, bottom status bar, overflow toolbar
  assert.match(wsHtml, /class="workspace-shell left-collapsed right-collapsed"/);
  assert.match(wsHtml, /id="wsMenubar"/);
  assert.match(wsHtml, /id="menu-tools"/);
  assert.match(wsHtml, /id="menu-research"/);
  assert.match(wsHtml, /id="toggleAiDockBtn"/);
  assert.match(wsHtml, /id="rtab-ai"/);
  assert.match(wsHtml, /id="rpanel-ai"/);
  assert.match(wsHtml, /id="dockModeAskBtn"/);
  assert.match(wsHtml, /id="dockModePlanBtn"/);
  assert.doesNotMatch(wsHtml, /dockModeAgentBtn|aiAgentPane/);
  assert.match(wsHtml, /https:\/\/chatgpt\.com/);
  assert.match(wsHtml, /https:\/\/gemini\.google\.com/);
  assert.doesNotMatch(wsHtml, /gemini_byok|Integration Pending|Optional Preview \(Gemini\)/);
  assert.doesNotMatch(indexHtml, /Optional Gemini|gwOptGeminiBtn|Re-run with Gemini/);
  assert.match(wsHtml, /id="tab-validation"/);
  assert.match(wsHtml, /id="casualDocsHost"/);
  assert.doesNotMatch(wsHtml, /editorContent|switchEditor|\/pagination\.js/);
  assert.match(wsHtml, /id="equationModal"/);
  assert.match(wsHtml, /id="specialCharsModal"/);
  assert.match(wsHtml, /static\/js\/ai-dock\.js/);
  assert.match(wsHtml, /id="editorRecovery"/);
  assert.match(wsHtml, /id="wsStatusBar"/);
  assert.match(wsHtml, /id="orientationSelect"/);
  assert.match(wsHtml, /id="toggleLeftSidebarBtn"/);
  assert.match(wsHtml, /id="toggleRightSidebarBtn"/);
  assert.match(wsHtml, /mobileLeftBtn/);
  assert.match(wsHtml, /mobileRightBtn/);
  assert.match(wsCss, /\.ws-left\.mobile-open/);
  assert.match(wsCss, /\.ws-right\.mobile-open/);
  assert.match(wsCss, /@media print/);
  assert.match(appJs, /closeMobilePanels\(\)/);
  assert.match(appJs, /mode === 'structured'/);
  assert.match(appJs, /menu-dropdown\.open/);
  assert.match(appJs, /beforeunload/);
});

test('clean output, zoom and page break use the native SDK facade', () => {
  const { sandbox } = loadFrontendEnv();
  const calls = [];
  sandbox.window.CASUAL_DOCS = {
    isActive:() => true,
    html:clean => clean ? '<p>Growth was 4.2 mm.</p>' : '<p data-block-id="src1">Growth was 4.2 mm.</p>',
    zoom:scale => calls.push(scale), insertPageBreak:() => calls.push('break'),
  };
  sandbox.EDITOR.setZoom(1.25);
  sandbox.EDITOR.insertPageBreak();
  assert.deepEqual(calls,[1.25,'break']);
  assert.match(sandbox.EDITOR.getContent(), /data-block-id/);
  assert.doesNotMatch(sandbox.EDITOR.getCleanHTML(), /data-block-id/);
});

/** Regression test: template dropdown change updates editor headings, not just metadata */
test('template selection updates editor headings to match destination template schema', () => {
  const { sandbox, dom } = loadFrontendEnv();

  // Initialize APP module to access template functions
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8'), sandbox);
  sandbox.onReady();

  // Set up a document with content in IEEE template
  sandbox.EDITOR.setRawHTML(`<h1>Test Paper</h1>
    <h2 data-section-id="abstract">Abstract</h2>
    <p>This study presents a novel approach to renewable energy storage.</p>
    <h2 data-section-id="introduction">I. Introduction</h2>
    <p>The problem is significant for sustainable development.</p>
    <h2 data-section-id="methodology">III. Methodology</h2>
    <p>We used a novel experimental method to test the hypothesis.</p>
    <h2 data-section-id="results">V. Results</h2>
    <p>The results show positive outcomes for the proposed method.</p>
    <h2 data-section-id="conclusion">VII. Conclusion</h2>
    <p>The work is complete and the conclusions are drawn.</p>`);

  // Verify initial IEEE headings
  let initialContent = sandbox.EDITOR.getContent();
  assert.match(initialContent, /I\. Introduction/);
  assert.match(initialContent, /V\. Results/);
  assert.match(initialContent, /VII\. Conclusion/);

  // Switch to APA template via the template select
  // Find and trigger the change event on templateSelect
  const templateSelect = dom.elementsById.get('templateSelect');
  assert.exists(templateSelect, 'templateSelect should exist');

  // Set APA as the selected template
  templateSelect.value = 'apa';
  // Trigger change event
  if (templateSelect._listeners && templateSelect._listeners.change) {
    templateSelect._listeners.change.forEach(fn => fn({ target: templateSelect }));
  } else {
    // Manual dispatch
    const event = new Event('change');
    templateSelect.dispatchEvent(event);
  }

  // Wait for any async processing
  await new Promise(resolve => setTimeout(resolve, 50));

  // Verify headings changed to APA format
  let afterSwitch = sandbox.EDITOR.getContent();
  
  // APA should have: Abstract, Keywords, Introduction, Literature Review, Method, Results, Discussion, References, Appendix
  assert.match(afterSwitch, /Abstract/);
  assert.match(afterSwitch, /Keywords/);
  assert.match(afterSwitch, /Introduction/);
  assert.match(afterSwitch, /Literature Review/);
  assert.match(afterSwitch, /Method/);
  assert.match(afterSwitch, /Results/);
  assert.match(afterSwitch, /Discussion/);
  assert.match(afterSwitch, /References/);
  assert.match(afterSwitch, /Appendix/);

  // IEEE-specific headings should be gone
   assert.doesNotMatch(afterSwitch, /I\. Introduction/);
   assert.doesNotMatch(afterSwitch, /V\. Results/);
   assert.doesNotMatch(afterSwitch, /VII\. Conclusion/);

  // Content preservation: the research text should still be there
  assert.match(afterSwitch, /renewable energy storage/);
  assert.match(afterSwitch, /positive outcomes/);

  // Switch back to IEEE and verify reversibility
  templateSelect.value = 'ieee';
  if (templateSelect._listeners && templateSelect._listeners.change) {
    templateSelect._listeners.change.forEach(fn => fn({ target: templateSelect }));
  } else {
    const event = new Event('change');
    templateSelect.dispatchEvent(event);
  }
  await new Promise(resolve => setTimeout(resolve, 50));

  let backToIEEE = sandbox.EDITOR.getContent();
  assert.match(backToIEEE, /I\. Introduction/);
  assert.match(backToIEEE, /V\. Results/);
  assert.match(backToIEEE, /VII\. Conclusion/);
  assert.match(backToIEEE, /renewable energy storage/);

  showToast('Template switching regression test PASSED', 'success');
});
