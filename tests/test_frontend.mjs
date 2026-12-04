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

test('EDITOR.setMarkdownContent vs setRawHTML and VERSIONS restore preserve HTML structure', () => {
  const { sandbox, dom } = loadFrontendEnv();
  sandbox.EDITOR.init();
  sandbox.VERSIONS.init();

  sandbox.EDITOR.setMarkdownContent('# Main Title\n\n## Methodology\n\nWe used **copper** sulfate.\n\n- Step 1\n- Step 2');
  const firstHtml = sandbox.EDITOR.getContent();
  assert.match(firstHtml, /<h1>Main Title<\/h1>/);
  assert.match(firstHtml, /<h2>Methodology<\/h2>/);
  assert.match(firstHtml, /<strong>copper<\/strong>/);
  assert.match(firstHtml, /<ul>/);

  // Save version and mutate editor, then restore
  const v = sandbox.VERSIONS.save('Snap 1');
  sandbox.EDITOR.setRawHTML('<p>Temporary change</p>');
  sandbox.VERSIONS.restore(v.id);

  const restored = sandbox.EDITOR.getContent();
  assert.match(restored, /<h1>Main Title<\/h1>/);
  assert.match(restored, /<h2>Methodology<\/h2>/);
  assert.doesNotMatch(restored, /<p><h1>/);
  assert.equal(dom.elementsById.get('autosaveStatus').querySelector('span').textContent, 'Saved');
});

test('EDITOR safe DOM find & replace does not corrupt HTML tags or attributes', () => {
  const { sandbox, dom } = loadFrontendEnv();
  sandbox.EDITOR.init();
  // Search term "class" appears both in text AND in HTML attribute `class="equation"`
  sandbox.EDITOR.setRawHTML('<p>This class of crystal has <span class="equation">class_x = 1</span> and another class note.</p>');

  dom.elementsById.get('findInput').value = 'class';
  dom.elementsById.get('replaceInput').value = 'group';

  sandbox.EDITOR.findNext();
  assert.equal(dom.elementsById.get('findCount').textContent, '1 of 3');

  sandbox.EDITOR.replaceOne();
  const afterOne = sandbox.EDITOR.getContent();
  assert.match(afterOne, /class="equation"/, 'HTML attribute class="equation" must remain intact');
  assert.match(afterOne, /This group of crystal/);

  sandbox.EDITOR.replaceAll();
  const afterAll = sandbox.EDITOR.getContent();
  assert.match(afterAll, /class="equation"/, 'replaceAll must not corrupt HTML attribute');
  assert.match(afterAll, /This group of crystal/);
  assert.match(afterAll, /another group note/);
});

test('EDITOR.insertAiResult works cleanly even with no editor selection', () => {
  const { sandbox } = loadFrontendEnv();
  sandbox.EDITOR.init();
  sandbox.EDITOR.setRawHTML('<h1>Paper</h1><p>Intro text.</p>');
  sandbox.EDITOR.clearSavedSelection();

  sandbox.EDITOR.insertAiResult('## Discussion\n\nObserved growth supports the **hypothesis**.', 'append-section');
  const html = sandbox.EDITOR.getContent();
  assert.match(html, /<h2>Discussion<\/h2>/);
  assert.match(html, /<strong>hypothesis<\/strong>/);
});

test('EXPORT DOM-based Markdown & LaTeX honor headings, tables, and export options', () => {
  const { sandbox, dom, downloads } = loadFrontendEnv();
  sandbox.EDITOR.setRawHTML(
    '<h2>1. Introduction</h2><p>Thermal <strong>effect</strong> &amp; rate.</p>' +
    '<table><tr><th>T</th><th>R</th></tr><tr><td>20</td><td>1.2</td></tr></table>' +
    '<h2>References</h2><p>[1] Paper A</p>'
  );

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
});

test('HTML, CSS & JS static integration checks (restored Experience A hero & animations, guided workflow, 7-menu collapsed workspace)', () => {
  const indexHtml = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  const wsHtml = fs.readFileSync(path.join(ROOT, 'workspace.html'), 'utf8');
  const wsCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'workspace.css'), 'utf8');
  const homeCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'home.css'), 'utf8');
  const stylesCss = fs.readFileSync(path.join(ROOT, 'static', 'css', 'styles.css'), 'utf8');
  const appJs = fs.readFileSync(path.join(ROOT, 'static', 'js', 'app.js'), 'utf8');

  // Homepage Experience A: original animated hero + 3D preview, 3 primary actions, examples/templates/projects, 4-step guided workflow (no startup video overlay)
  assert.doesNotMatch(indexHtml, /id="videoIntroOverlay"/);
  assert.doesNotMatch(indexHtml, /id="introVideo"/);
  assert.match(indexHtml, /class="hero-preview"/);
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
  assert.match(indexHtml, /class="loading-book"/);
  assert.match(indexHtml, /escapeHtml\(String\(p\.title/);
  // Original palette & animations preserved with reduced-motion accessibility guard
  assert.match(stylesCss, /--col-primary:\s*#2563EB/);
  assert.match(stylesCss, /@keyframes page-flip/);
  assert.match(stylesCss, /@media \(prefers-reduced-motion: reduce\)/);
  assert.match(homeCss, /\.hero-preview/);
  assert.match(homeCss, /\.upload-banner/);
  assert.match(wsHtml, /class="loading-book"/);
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
  assert.match(wsHtml, /id="dockModeAgentBtn"/);
  assert.match(wsHtml, /id="aiAgentPane"/);
  assert.match(wsHtml, /https:\/\/chatgpt\.com/);
  assert.match(wsHtml, /https:\/\/gemini\.google\.com/);
  assert.doesNotMatch(wsHtml, /gemini_byok|Integration Pending|Optional Preview \(Gemini\)/);
  assert.doesNotMatch(indexHtml, /Optional Gemini|gwOptGeminiBtn|Re-run with Gemini/);
  assert.match(wsHtml, /id="tab-validation"/);
  assert.match(wsHtml, /id="editorRuler"/);
  assert.match(wsHtml, /id="equationModal"/);
  assert.match(wsHtml, /id="specialCharsModal"/);
  assert.match(wsHtml, /static\/js\/ai-dock\.js/);
  assert.match(wsHtml, /id="toolbarMoreBtn"/);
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

test('EDITOR formatting controls, zoom sync, landscape layout, page break, and getCleanHTML', () => {
  const { sandbox, dom, downloads } = loadFrontendEnv();
  sandbox.EDITOR.init();
  sandbox.EDITOR.setRawHTML(
    '<h2>1. Results</h2>' +
    '<p class="structured-block" data-block-id="src1_p1_b1" data-source-file="lab.txt">Growth was <mark class="find-highlight">4.2</mark> mm.</p>' +
    '<div class="page-break"><span class="page-break-label">Page Break</span></div>' +
    '<p>Second page line.</p>'
  );

  // Word + page count status bar (excludes visual page-break UI label)
  assert.equal(dom.elementsById.get('wordCount').textContent, '9');
  assert.match(dom.elementsById.get('statusPageInfo').textContent, /^2 pages/);

  // Zoom & bottom status bar zoom sync
  sandbox.EDITOR.setZoom(1.25);
  assert.equal(dom.elementsById.get('zoomSelect').value, '1.25');
  assert.equal(dom.elementsById.get('statusZoomSelect').value, '1.25');
  assert.equal(dom.elementsById.get('pageZoomWrap').style['--doc-zoom'], '1.25');

  // Landscape orientation swaps page width & min-height
  sandbox.EDITOR.applyLayoutConfig({
    page: { size: 'Letter', orientation: 'landscape', width_mm: 215.9, height_mm: 279.4, margins_mm: { top: 20, right: 20, bottom: 20, left: 20 } },
    typography: { font_family: 'Times New Roman, serif', body_size_pt: 12, line_spacing: 2 },
    layout: { columns: 2, paragraph_spacing_pt: 8 }
  });
  const page1 = dom.elementsById.get('page1');
  assert.equal(page1.style['--doc-font'], 'Times New Roman, serif');
  assert.equal(page1.style['--doc-size'], '12pt');
  assert.equal(dom.elementsById.get('fontSizeSelect').value, '12pt');
  assert.ok(parseInt(page1.style['--page-width'], 10) > parseInt(page1.style['--page-min-height'], 10));

  // Clipboard, SelectAll & RTF export API surface present
  assert.equal(typeof sandbox.EDITOR.selectAll, 'function');
  assert.equal(typeof sandbox.EDITOR.clipboardCut, 'function');
  assert.equal(typeof sandbox.EXPORT.toRTF, 'function');

  // Clean HTML strips UI markers and keeps semantic HTML
  const cleanHtml = sandbox.EDITOR.getCleanHTML();
  assert.doesNotMatch(cleanHtml, /page-break-label/);
  assert.doesNotMatch(cleanHtml, /find-highlight/);
  assert.doesNotMatch(cleanHtml, /data-block-id/);
  assert.match(cleanHtml, /Growth was 4\.2 mm\./);

  // Clean Markdown export drops "Page Break" UI label
  sandbox.EXPORT.toMarkdown();
  const md = downloads.pop().content;
  assert.doesNotMatch(md, /Page Break/);
  assert.match(md, /Growth was 4\.2 mm\./);
});
