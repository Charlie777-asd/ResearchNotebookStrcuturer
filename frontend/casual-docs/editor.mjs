import React from 'react';
import {pageGeometry, columnWidth, paragraphLayout, fitGrid, runningMatter, sectionPlan} from './template-layout.mjs';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';
import { DOMParser as ParseHTML, DOMSerializer, Fragment } from 'prosemirror-model';
import { NodeSelection, Selection } from 'prosemirror-state';
import { DocxEditor } from '@casualoffice/docs/react';
import '@casualoffice/docs/styles.css';
import 'material-symbols/outlined.css';

const host = document.getElementById('casualDocsHost');
const root = createRoot(host);
let editor = { current: null };
const shell = host.closest('.ws-editor');
const writes = new Map();
let sources = {};
let active = false;
let revision = 0;
let timer;
let saveTimer;
let nativeKey;
let database;
let lastPrune = 0;
let failedOpen;
let opening = false;
let fit = true;
let manualZoom = 1;
let fullSave = false;
let originalPackage;
let footerCandidate;
let footerChanges = new Map();
let footerPaintObserver;
const busy = document.getElementById('editorLoading');

function setBusy(label) {
  shell.classList.toggle('casual-editor-loading', Boolean(label));
  busy.dataset.stage = 'document';
  busy.querySelector('.editor-loading-label').textContent = label;
  busy.hidden = !label;
  busy.classList.toggle('working', Boolean(label));
}

function storage() {
  database ??= new Promise((resolve, reject) => {
    const request = indexedDB.open('researchai_native_documents', 2);
    request.onupgradeneeded = (event) => {
      const db = request.result;
      if (!db.objectStoreNames.contains('docx')) db.createObjectStore('docx');
      if (!db.objectStoreNames.contains('projects')) db.createObjectStore('projects', { keyPath: 'id' });
      if (!db.objectStoreNames.contains('versions')) db.createObjectStore('versions', { keyPath: 'id' });
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => { database = undefined; reject(request.error); };
    request.onblocked = () => { database = undefined; reject(new Error('Browser storage is blocked by another tab.')); };
  });
  return database;
}

async function record(key, value) {
  const db = await storage();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('docx', value ? 'readwrite' : 'readonly');
    const store = tx.objectStore('docx');
    const request = value ? store.put(value, key) : store.get(key);
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = tx.onerror = () => reject(tx.error || request.error);
  });
}

async function recordProject(key, value) {
  const db = await storage();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('projects', value ? 'readwrite' : 'readonly');
    const store = tx.objectStore('projects');
    const request = value ? store.put(value) : store.get(key);
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = tx.onerror = () => reject(tx.error || request.error);
  });
}

async function getAllProjects() {
  const db = await storage();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('projects', 'readonly');
    const store = tx.objectStore('projects');
    const request = store.getAll();
    tx.oncomplete = () => resolve(request.result || []);
    tx.onerror = () => reject(tx.error || request.error);
  });
}

async function recordVersion(key, value) {
  const db = await storage();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('versions', value ? 'readwrite' : 'readonly');
    const store = tx.objectStore('versions');
    const request = value ? store.put(value) : store.get(key);
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = tx.onerror = () => reject(tx.error || request.error);
  });
}

async function getAllVersions() {
  const db = await storage();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('versions', 'readonly');
    const store = tx.objectStore('versions');
    const request = store.getAll();
    tx.oncomplete = () => resolve(request.result || []);
    tx.onerror = () => reject(tx.error || request.error);
  });
}

async function pruneDrafts(retained) {
  const now = Date.now();
  if (now - lastPrune < 600000) return;
  lastPrune = now;
  const db = await storage();
  const cursor = db.transaction('docx', 'readwrite').objectStore('docx').openCursor();
  cursor.onsuccess = () => {
    const item = cursor.result;
    if (!item) return;
    if (item.value.createdAt && now - item.value.createdAt > 86400000 && !retained.has(item.key)) item.delete();
    item.continue();
  };
}

function view() {
  return editor.current?.getEditorRef()?.getView();
}

function outline() {
  const headings = [];
  view().state.doc.forEach(node => {
    if (!node.isTextblock) return;
    const { styleId, paraId, outlineLevel } = node.attrs;
    const style = /^Heading\s*([1-9])$/i.exec(styleId || '');
    const title = styleId === 'Title' || sourceOf(node)?.['data-document-title'] === 'true';
    const level = title ? 0 : node.type.name === 'heading' ? node.attrs.level :
      style ? Number(style[1]) : Number.isInteger(outlineLevel) ? outlineLevel + 1 : null;
    const text = node.textContent.trim();
    if (text && Number.isInteger(level) && level >= 0 && level <= 9) headings.push({ level, text, paraId });
  });
  return headings;
}

function activate(value) {
  active = value;
  shell.classList.toggle('casual-editor-active', value);
  host.inert = !value;
  host.setAttribute('aria-busy', String(opening));
}

// A keyboard or browser bar changes height, not the paper scale. Never write
// layout from the observer that is measuring the editor.
let observedGallery;
let fitFrame;
const widths = new WeakMap();
const resize = new ResizeObserver(entries => {
  for (const {target, contentRect} of entries) {
    if (widths.get(target) === contentRect.width) continue;
    widths.set(target, contentRect.width);
    if (!active || !fit || !contentRect.width || fitFrame != null) continue;
    fitFrame = requestAnimationFrame(() => {
      fitFrame = undefined;
      positionPages();
    });
  }
});
resize.observe(host);

function positionPages() {
  const api = editor.current;
  if (!active || !api || !host.clientWidth) return;
  const gallery = host.querySelector('.paged-editor__pages');
  if (gallery !== observedGallery) {
    if (observedGallery) resize.unobserve(observedGallery);
    observedGallery = gallery;
    if (gallery) resize.observe(gallery);
  }
  // offsetWidth includes the gallery gutters and excludes the zoom transform.
  const width = gallery?.offsetWidth;
  if (!width) return;
  const scale = fit ? Math.min(1, Math.max(0.25, (host.clientWidth - 16) / width)) : manualZoom;
  const current = api.getZoom();
  const zoom = fit && Math.abs(current - scale) <= 0.005 ? current : scale;
  for (const [name, value] of [['--casual-page-width', width], ['--casual-scroll-width', width * zoom]]) {
    if (host.style.getPropertyValue(name) !== `${value}px`) host.style.setProperty(name, `${value}px`);
  }
  // Commit the transform and its scroll bounds in the same paint.
  if (current !== zoom) flushSync(() => api.setZoom(zoom));
}

function zoom(factor) {
  fit = !Number.isFinite(factor);
  if (!fit) manualZoom = factor;
  positionPages();
}

async function documentBytes(forDownload = false) {
  if (originalPackage) {
    if (originalPackage instanceof Blob) return originalPackage.arrayBuffer();
    return originalPackage instanceof Uint8Array ? originalPackage.slice().buffer : originalPackage;
  }
  const targets = forDownload ? bookmarkTargets() : new Map();
  const edits = new Map(footerChanges);
  // Start serialization while the requested editor is still mounted. The
  // workspace can open the next project while validation and storage finish.
  const [packageTools, exported] = await Promise.all([
    import('/static/js/source-docx-package.mjs'),
    editor.current.export(fullSave ? { selective: false } : undefined),
  ]);
  const { validateSourceDocx, rewriteFooterRelationships } = packageTools;
  let buffer = exported;
  if (buffer && edits.size) {
    const updates = await rewriteFooterRelationships(buffer,edits);
    if (updates.size) {
      const { updateMultipleFiles } = await import('@casualoffice/docs/core');
      buffer = await updateMultipleFiles(buffer,updates);
    }
  }
  if (!buffer) return buffer;
  if (!targets.size) return validateSourceDocx(buffer);
  // Document Editor keeps clickable references but can drop the bookmark markers
  // when reserializing a changed paragraph. Restore them to the same para IDs.
  const { parseDocx, repackDocx } = await import('@casualoffice/docs/core');
  const document = await parseDocx(buffer);
  const paragraphs = document.package.document.content.filter(block => block.type === 'paragraph');
  const existing = paragraphs.flatMap(p => p.content.filter(item => item.type === 'bookmarkStart'));
  const names = new Set(existing.map(item => item.name));
  let id = Math.max(0,...existing.map(item => item.id));
  let repaired = false;
  for (const paragraph of paragraphs) {
    for (const target of targets.get(paragraph.paraId)?.names || []) {
      if (names.has(target)) continue;
      id++;
      paragraph.content.unshift({type:'bookmarkStart',id,name:target});
      paragraph.content.push({type:'bookmarkEnd',id});
      names.add(target);
      repaired = true;
    }
  }
  return validateSourceDocx(repaired ? await repackDocx(document) : buffer);
}

host.addEventListener('pointerdown', event => {
  if (event.target.closest('button')) return;
  const anchor = event.target.closest('a[href]');
  footerCandidate = anchor?.closest('.layout-page-footer, [data-style-id="Footer"]')
    ? {href:anchor.getAttribute('href'),text:anchor.textContent} : undefined;
},true);

host.addEventListener('click',event => {
  if (!footerCandidate || !event.target.closest('button[title="Insert link"]')) return;
  event.preventDefault();
  event.stopPropagation();
  window.EDITOR.insertHyperlink();
},true);

function replaceFooterLink(previous, replacement) {
  const api = editor.current;
  const current = api.getContent();
  const live = api.getEditorRef().getDocument().package.document;
  const footers = new Map();
  let found = false;
  for (const [id,footer] of current.package.footers || []) {
    const content = footer.content.map(p => p.type==='paragraph' ? {...p,content:p.content.map(item => {
      if (item.type!=='hyperlink' || item.href!==previous || !item.rId) return item;
      found = true;
      return {...item,href:replacement};
    })} : p);
    footers.set(id,{...footer,content});
  }
  if (!found) return false;
  for (const [source,target] of footerChanges) if (target===previous) footerChanges.set(source,replacement);
  footerChanges.set(previous,replacement);
  footerCandidate = undefined;
  api.setContent({...current,package:{...current.package,document:live,footers}});
  const paint = () => {
    for (const anchor of host.querySelectorAll('.layout-page-footer a[href], [data-style-id="Footer"] a[href]')) {
      const url = footerChanges.get(anchor.getAttribute('href'));
      if (url && anchor.getAttribute('href')!==url) anchor.setAttribute('href',url);
    }
  };
  if (!footerPaintObserver) {
    footerPaintObserver = new MutationObserver(paint);
    footerPaintObserver.observe(host,{childList:true,subtree:true});
  }
  paint();
  changed(revision);
  return true;
}

function bookmarkTargets() {
  const targets = new Map();
  const wordMarks = new Map();
  const valid = name=>/^[A-Za-z_][\w.-]{0,63}$/.test(name || '');
  for (const paragraph of editor.current.getContent()?.package.document.content || []) {
    if (paragraph.type !== 'paragraph' || !paragraph.paraId) continue;
    const names = paragraph.content.filter(item=>item.type==='bookmarkStart' && valid(item.name)).map(item=>item.name);
    if (names.length) wordMarks.set(paragraph.paraId,names);
  }
  view().state.doc.descendants((node, position) => {
    const paraId = node.attrs.paraId;
    const source = sources[paraId];
    const names = [...new Set([...(source?.word_bookmarks || []),source?.['data-word-bookmark'],...(wordMarks.get(paraId) || [])].filter(valid))];
    if (node.isTextblock && names.length) targets.set(paraId,{names,position});
  });
  return targets;
}

host.addEventListener('click', event => {
  const name = event.target.closest?.('a[href^="#"]')?.getAttribute('href').slice(1);
  if (!name || !active) return;
  for (const [id, target] of bookmarkTargets()) {
    if (!target.names.includes(name)) continue;
    event.preventDefault();
    editor.current.scrollToParaId(id);
    break;
  }
});

function printDocument() {
  const targets = bookmarkTargets();
  const footerLinks = new Map(footerChanges);
  const equations = new Map();
  view().state.doc.descendants((node, position) => {
    const encoded = sources[node.attrs.paraId]?.['data-formula'];
    if (encoded && node.isTextblock && node.firstChild?.type.name==='math' && !node.firstChild.attrs.latex) {
      try { equations.set(position,JSON.parse(encoded)); } catch {}
    }
  });
  const open = window.open;
  // The SDK materializes all virtual pages in its print window. Add source
  // destinations after that layout and before the same print call.
  window.open = function (...args) {
    const popup = open.apply(this,args);
    if (popup) {
      const print = popup.print;
      popup.print = function () {
        const namedSizes = new Map();
        for (const page of popup.document.querySelectorAll('.layout-page')) {
          const { width, height } = page.style;
          if (!/^\d+(?:\.\d+)?px$/.test(width) || !/^\d+(?:\.\d+)?px$/.test(height)) continue;
          const size = `${width} ${height}`;
          if (!namedSizes.has(size)) namedSizes.set(size,`structura-sheet-${namedSizes.size+1}`);
          page.style.page = namedSizes.get(size);
        }
        if (namedSizes.size) {
          const styles = popup.document.createElement('style');
          styles.textContent = Array.from(namedSizes,([size,name])=>`@page ${name} { size: ${size}; margin: 0; }`).join('\n');
          popup.document.head.append(styles);
        }
        for (const { names, position } of targets.values()) {
          const paragraph = popup.document.querySelector(`.layout-paragraph[data-pm-start="${position}"]`);
          if (!paragraph) continue;
          for (const [index,name] of names.entries()) {
            if (popup.document.getElementById(name)) continue;
            const line = paragraph.querySelectorAll('.layout-line')[index] || paragraph;
            if (!line.id) line.id = name;
            else {
              const anchor = popup.document.createElement('span');
              anchor.id = name;
              anchor.style.position = 'absolute';
              line.prepend(anchor);
            }
          }
        }
        for (const [position, tree] of equations) {
          const math = popup.document.querySelector(`.layout-paragraph[data-pm-start="${position}"] math`);
          if (math) {
            math.setAttribute('display','block');
            math.replaceChildren(sourceMathMarkup(tree,popup.document));
          }
        }
        for (const anchor of popup.document.querySelectorAll('.layout-page-footer a[href]')) {
          const replacement = footerLinks.get(anchor.getAttribute('href'));
          if (replacement) anchor.setAttribute('href',replacement);
        }
        return print.call(this);
      };
    }
    return popup;
  };
  try {
    return editor.current.print();
  } finally {
    window.open = open;
  }
}

function sourceMathMarkup(tree, document) {
  const [kind, ...parts] = tree;
  const element = (tag, ...children) => {
    const node = document.createElementNS('http://www.w3.org/1998/Math/MathML',tag);
    node.append(...children);
    return node;
  };
  const markup = entry => sourceMathMarkup(entry,document);
  if (kind === 'row') return element('mrow',...parts.map(markup));
  if (kind === 'root') return element('msqrt',markup(parts[0]));
  if (kind === 'fraction') return element('mfrac',...parts.map(markup));
  if (kind === 'text') {
    const [text, variant] = parts;
    const tag = /^\d+$/.test(text) ? 'mn' : /^\p{L}$/u.test(text) ? 'mi' : 'mo';
    let visible = text;
    if (variant==='bold' && /^[A-Za-z]$/.test(text)) {
      visible = String.fromCodePoint((text<'a' ? 0x1d400-65 : 0x1d41a-97)+text.charCodeAt(0));
    } else if (variant==='script' && /^[A-Z]$/.test(text)) {
      visible = ({B:'ℬ',E:'ℰ',F:'ℱ',H:'ℋ',I:'ℐ',L:'ℒ',M:'ℳ',R:'ℛ'})[text]
        || String.fromCodePoint(0x1d49c+text.charCodeAt(0)-65);
    }
    const token = element(tag,visible);
    if (tag==='mi' && variant==='plain') token.setAttribute('mathvariant','normal');
    if (tag==='mo') token.setAttribute('stretchy','false');
    return token;
  }
  const [base, sub, sup] = parts;
  if (kind === 'limits') {
    const operator = element('mo',base);
    if (sub && sup) return element('munderover',operator,markup(sub),markup(sup));
    if (sub || sup) return element(sub ? 'munder' : 'mover',operator,markup(sub || sup));
    return operator;
  }
  if (sub && sup) return element('msubsup',markup(base),markup(sub),markup(sup));
  return element(sub ? 'msub' : 'msup',markup(base),markup(sub || sup));
}

function syncPageSettings() {
  const props = editor.current.getContent()?.package.document?.finalSectionProperties;
  if (!props?.pageWidth || !props?.pageHeight) return;
  const cfg = window.APP.getLayoutConfig();
  const mm = twips => Math.round(twips * 25.4 / 144) / 10;
  const width = mm(props.pageWidth);
  const height = mm(props.pageHeight);
  const short = Math.min(width, height);
  const long = Math.max(width, height);
  const size = short === 210 && long === 297 ? 'A4' : short === 215.9 && long === 279.4 ? 'Letter' : 'Custom';
  window.APP.applyLayoutConfig({
    ...cfg,
    page: { ...cfg.page, size, width_mm: width, height_mm: height, orientation: width > height ? 'landscape' : 'portrait',
      margins_mm: {
        top: mm(props.marginTop ?? 1440), bottom: mm(props.marginBottom ?? 1440),
        left: mm(props.marginLeft ?? 1440), right: mm(props.marginRight ?? 1440),
      },
    },
    layout: { ...cfg.layout, columns: props.columnCount || 1, column_gap_mm: mm(props.columnSpace ?? 360) },
  });
}

function fitTable(table, width) {
  const total = table.columnWidths?.reduce((sum, column) => sum + column, 0);
  if (!total || total <= width) return table;
  const ratio = width / total;
  const fit = value => Math.floor(value * ratio);
  const format = current => current?.width?.type === 'dxa'
    ? { ...current, width: { ...current.width, value: fit(current.width.value) } }
    : current;
  return {
    ...table, formatting: format(table.formatting),
    columnWidths: table.columnWidths.map(fit),
    rows: table.rows.map(row => ({
      ...row, cells: row.cells.map(cell => ({ ...cell, formatting: format(cell.formatting) })),
    })),
  };
}

function applyLayout(config, typography = false) {
  const api = editor.current;
  const document = api.getContent();
  const paged = api.getEditorRef();
  const edited = paged?.getDocument()?.package.document;
  if (!document?.package.document || !edited) throw new Error('The editor is still opening');
  const { layout, typography: type } = config;
  const geometry = pageGeometry(config);
  const columns = geometry.columnCount;
  const original = document.package.document;
  const final = original.finalSectionProperties || {};
  const { from, to } = paged.getState().selection;
  const hasTitle = contentHasTitle();
  const state = paged.getState();
  const roles = [];
  const spans = new Set();
  let currentRole = '';
  let titleEnd = 0;
  state.doc.forEach((node, position, index) => {
    const source = sourceOf(node);
    if (/^Heading/.test(node.attrs.styleId || '')) currentRole = source?.['data-section-id'] || '';
    const role = source?.['data-section'] || source?.['data-section-id'] || currentRole;
    roles.push(role);
    if (source?.['data-span'] === 'all') spans.add(index);
    if (hasTitle && index === titleEnd+1 && (source?.['data-author'] ||
        ['author','authors','affiliation','publication_metadata'].includes(role))) titleEnd = index;
  });
  // Older packages have a standalone, empty section-break paragraph after the title.
  const firstBoundary = edited.content.findIndex(block => block.sectionProperties);
  if (firstBoundary === titleEnd+1 && !state.doc.maybeChild(firstBoundary)?.textContent) titleEnd++;
  const addTitleBoundary = hasTitle && (columns > 1 || layout.title_page) &&
    state.doc.childCount > titleEnd+1 && (firstBoundary < 0 || firstBoundary > titleEnd);
  const {bodyGeometry, content: planned} = sectionPlan(config, edited.content, final, {
    hasTitle, titleEnd, addTitleBoundary, typography, spans,
  });
  let content = planned;
  // The SDK consumes both the paragraph section breaks and the derived
  // section list. Rebuild that list from the newly formatted content so the
  // layout and serializer share the same page geometry.
  const sections = [];
  let sectionStartIndex = 0;
  const addSection = (end, properties) => {
    const originalSection = original.sections?.[Math.max(0,sections.length-Number(addTitleBoundary))];
    const width = columnWidth(properties);
    const blocks = content.slice(sectionStartIndex,end)
      .map(block=>block.type === 'table' ? fitTable(block,width) : block);
    sections.push({ ...originalSection, properties, content: blocks });
    sectionStartIndex = end;
  };
  content.forEach((block,index) => {
    if (block.sectionProperties) addSection(index+1,block.sectionProperties);
  });
  addSection(content.length,bodyGeometry);
  content = sections.flatMap(section=>section.content);
  const styleDefinitions = document.package.styles;
  const font = type.docx_font;
  const sizes = type.heading_sizes_pt || {};
  const spacing = { spaceAfter: Math.round(type.paragraph_spacing_pt * 20) };
  const styles = styleDefinitions && {
    ...styleDefinitions,
    styles: styleDefinitions.styles.map(style => {
      const heading = /^Heading([1-6])\b/i.exec(style.styleId);
      if (!heading && style.styleId !== 'Normal' && style.styleId !== 'Title') return style;
      const pointSize = heading ? sizes['h' + heading[1]] : style.styleId === 'Title' ? sizes.h1 : type.body_size_pt;
      return {
        ...style,
        pPr: { ...style.pPr, ...spacing, ...(typography && { lineSpacing: Math.round(type.line_spacing * 240) }) },
        rPr: typography && font ? {
          ...style.rPr, fontFamily: { ascii: font, hAnsi: font },
          ...(pointSize && { fontSize: Math.round(pointSize * 2) }),
        } : style.rPr,
      };
    }),
  };
  fullSave = true;
  originalPackage = undefined;
  nativeKey = null;
  window.VERSIONS.markDirty();
  // Project changed boundaries first. The SDK may keep an existing editor view
  // when its document text matches. Its change event still carries the old
  // package, so commit the new final section after that event has flushed.
  const transaction = state.tr;
  const limit = columnWidth(bodyGeometry);
  const maxHeight = (geometry.pageHeight - geometry.marginTop - geometry.marginBottom) / 15;
  state.doc.forEach((node, position, index) => {
    const added = index === titleEnd && addTitleBoundary;
    const blockLimit = spans.has(index) ? geometry.pageWidth-geometry.marginLeft-geometry.marginRight : limit;
    const attrs = {...node.attrs};
    if (planned[index]?.sectionProperties) attrs._sectionProperties = planned[index].sectionProperties;
    if (node.type.name === 'paragraph') {
      attrs.spaceAfter = spacing.spaceAfter;
      if (typography) {
        const next = paragraphLayout(config, attrs.styleId, roles[index], hasTitle && index === titleEnd+1 && layout.title_page);
        if (attrs.numPr) {
          delete next.indentFirstLine;
          delete next.indentLeft;
          delete next.hangingIndent;
        }
        next.defaultTextFormatting = {...attrs.defaultTextFormatting, ...next.defaultTextFormatting};
        Object.assign(attrs,next);
      }
    } else if (node.type.name === 'table') {
      attrs.columnWidths = fitGrid(attrs.columnWidths, blockLimit);
      if (attrs.widthType === 'dxa' && attrs.width > blockLimit) attrs.width = blockLimit;
    }
    if (added || attrs._sectionProperties || node.type.name === 'paragraph' || node.type.name === 'table')
      transaction.setNodeMarkup(position, undefined, attrs);
    node.descendants((child, offset) => {
      const start = position + offset + 1;
      if (child.type.name === 'image' && child.attrs.width && child.attrs.height && !child.attrs.wrapType) {
        const ratio = Math.min(1, blockLimit / 15 / child.attrs.width, maxHeight / child.attrs.height);
        if (ratio < 1) transaction.setNodeMarkup(start, undefined, {
          ...child.attrs, width:child.attrs.width * ratio, height:child.attrs.height * ratio,
        });
      }
      if (!typography || !child.isText || node.type.name !== 'paragraph') return;
      // Update only typographic marks. Preserve links, equations, citations and emphasis.
      const defaults = attrs.defaultTextFormatting;
      for (const mark of child.marks) {
        const kind = mark.type.name;
        if (kind !== 'fontFamily' && kind !== 'fontSize') continue;
        const value = kind === 'fontSize' ? {size:defaults.fontSize} : defaults.fontFamily;
        transaction.addMark(start, start + child.nodeSize, mark.type.create(value));
      }
    });
  });
  if (transaction.docChanged) flushSync(() => paged.dispatch(transaction.setMeta('addToHistory',false)));
  // Read edited nodes back before updating the package, including manual edits
  // that were never present in the initially imported document.
  if (transaction.docChanged) {
    const live = paged.getDocument()?.package.document?.content;
    if (live?.length === content.length) {
      content = live.map((block,index) => ({...block, sectionProperties:content[index].sectionProperties}));
      let offset = 0;
      for (const section of sections) {
        const end = offset + section.content.length;
        section.content = content.slice(offset,end).map(block => block.type === 'table'
          ? fitTable(block, columnWidth(section.properties)) : block);
        offset = end;
      }
      content = sections.flatMap(section => section.content);
    }
  }
  flushSync(() => api.setContent({ ...document, package: {
    ...document.package, styles, ...runningMatter(document.package, config.header_footer, state.doc.firstChild?.textContent),
    document: { ...original, content, sections, finalSectionProperties: bodyGeometry },
  } }));
  const epoch = revision;
  requestAnimationFrame(() => {
    if (epoch !== revision) return;
    const current = api.getEditorRef();
    const size = current.getState().doc.content.size;
    current.setSelection(Math.min(from, size), Math.min(to, size));
    current.relayout();
    changed(epoch);
    positionPages();
  });
}

function contentHasTitle() {
  const first = view().state.doc.firstChild;
  return Boolean(first && (first.attrs.styleId === 'Title' || sourceOf(first)?.['data-document-title']));
}

async function viewOriginal(container, file, signal) {
  const { validateSourceDocx } = await import('/static/js/source-docx-package.mjs');
  const buffer = await validateSourceDocx(file);
  signal.throwIfAborted();
  const original = createRoot(container);
  const handle = React.createRef();
  const stopLinks = event => { if (event.target.closest('a')) event.preventDefault(); };
  container.addEventListener('click', stopLinks, true);
  signal.addEventListener('abort', () => { original.unmount(); container.removeEventListener('click',stopLinks,true); }, {once:true});
  let failure;
  original.render(React.createElement(DocxEditor, {
    ref:handle, documentBuffer:buffer, chrome:'embedded', documentMode:'viewing', readOnly:true,
    ai:{enabled:false}, features:{toolbar:false,titleBar:false,menuBar:false,statusBar:false,
      zoomControl:false,panelRail:false,outline:false,printButton:false,ruler:false},
    onError:error => { failure = error; },
  }));
  for (let attempt = 0; attempt < 150; attempt++) {
    signal.throwIfAborted();
    if (failure) throw failure;
    const api = handle.current?.getEditorRef();
    if (api?.getLayout()?.pages?.length) return {
      show(page, zoom) {
        const layout = api.getLayout();
        const scale = zoom === 'fit' ? Math.min(1, (container.clientWidth-14)/layout.pageSize.w) : zoom;
        handle.current.setZoom(Math.max(.2,scale));
        api.scrollToPage(Math.min(page,layout.pages.length));
        return layout.pages.length;
      },
    };
    await new Promise(resolve => setTimeout(resolve,40));
  }
  throw Error('The original Word document could not be laid out.');
}

function sourceOf(node) {
  if (sources[node.attrs?.paraId]) return sources[node.attrs.paraId];
  let source;
  node.descendants(child => {
    if (source) return false;
    source = sources[child.attrs?.paraId];
  });
  return source;
}

function html(clean = false) {
  const current = view();
  const container = document.createElement('div');
  const serializer = DOMSerializer.fromSchema(current.state.schema);
  current.state.doc.forEach(node => {
    const source = sourceOf(node);
    if (source?.page_break || node.type.name === 'pageBreak') {
      container.append(Object.assign(document.createElement('div'), { className: 'page-break' }));
      return;
    }
    let element = serializer.serializeNode(node, { document });
    if (element.nodeType === Node.ELEMENT_NODE) {
      const heading = /^Heading\s*([1-6])$/i.exec(node.attrs?.styleId || '');
      const title = source?.['data-document-title'] || node.attrs?.styleId === 'Title';
      if (element.tagName === 'P' && (heading || title)) {
        const replacement = document.createElement(title ? 'h1' : `h${heading[1]}`);
        for (const attribute of Array.from(element.attributes)) replacement.setAttribute(attribute.name, attribute.value);
        replacement.append(...element.childNodes);
        element = replacement;
      }
      if (title) element.setAttribute('data-document-title', 'true');
      const mathNodes = [];
      node.descendants(child => { if (child.type.name === 'math') mathNodes.push(child); });
      const spans = element.querySelectorAll('span.docx-math');
      for (const [index, span] of spans.entries()) {
        const math = mathNodes[index];
        const encoded = source?.['data-formula'];
        let latex = math?.attrs.latex;
        if (!latex && encoded) {
          try { latex = sourceFormulaLatex(JSON.parse(encoded)); } catch {}
        }
        latex ||= math?.attrs.plainText;
        if (latex) span.textContent = latex;
        span.classList.add('equation');
      }
      if (mathNodes.length === 1 && node.childCount === 1 && node.firstChild?.type.name === 'math'
          && (source?.['data-formula'] || mathNodes[0].attrs.display === 'block')) {
        element.classList.add('equation-block');
      }
      if (source) {
        for (const [key, value] of Object.entries(source)) {
          if (key === 'data-formula' && node.firstChild?.attrs?.latex) continue;
          if ((!clean && key.startsWith('data-')) || ['data-source-crop', 'data-keep-next', 'data-section-id', 'data-section', 'data-author', 'data-span', 'data-figure-caption'].includes(key)) {
            element.setAttribute(key, value);
          }
        }
      }
    }
    container.append(element);
  });
  return window.EDITOR.sanitizeHtml(container.innerHTML);
}

function selection() {
  return editor.current?.getSelection() || {};
}

function sectionText() {
  const { state } = view();
  const blocks = [];
  state.doc.forEach(node => blocks.push(node));
  const heading = node => node.type.name === 'heading' || /^Heading[1-6]$/i.test(node.attrs?.styleId || '');
  let first = Math.min(state.selection.$from.index(0), blocks.length - 1);
  while (first > 0 && !heading(blocks[first])) first--;
  let end = first + 1;
  while (end < blocks.length && !heading(blocks[end])) end++;
  return blocks.slice(Math.max(0, first), end).map(node => node.textContent).join('\n\n');
}

function manuscript() {
  const { doc, selection } = view().state;
  let section = '';
  const blocks = [];
  doc.forEach((node, offset, index) => {
    const source = sourceOf(node);
    const style = node.attrs?.styleId || '';
    const heading = node.type.name === 'heading' || /^Heading\s*\d/i.test(style) || Number.isInteger(node.attrs?.outlineLevel);
    const title = /^Title$/i.test(style) || source?.['data-document-title'] === 'true';
    const text = node.textContent.trim();
    if (heading && !title) section = text;
    let drawing = false;
    node.descendants(item => { if (/image|drawing|picture/i.test(item.type.name)) drawing = true; });
    const boundary = Boolean(node.attrs?._sectionProperties || node.attrs?.pageBreakBefore);
    const movable = node.isTextblock && Boolean(text) && !heading && !title && !drawing && !boundary &&
      !/^caption/i.test(style) && !/^\s*(?:table|figure|fig\.|algorithm)\s+[\dIVX]+\s*[:.]/i.test(text) &&
      !source?.['data-figure-caption'];
    blocks.push({ index, text, heading: heading && !title, section, movable, boundary,
      blockId: source?.['data-block-id'], selected: offset < selection.to && offset + node.nodeSize > selection.from });
  });
  return { doc, blocks };
}

function organize(snapshot, moves) {
  const current = view();
  if (!current || current.state.doc !== snapshot.doc) throw new Error('The manuscript changed. Generate a fresh preview.');
  const { state } = current;
  const entries = snapshot.blocks.map(block => ({ ...block, node: state.doc.child(block.index) }));
  const byId = new Map(entries.map(entry => [entry.index, entry]));
  const next = entries.filter(entry => !moves.some(move => move.index === entry.index));
  const headings = new Map();
  for (const move of moves) {
    const entry = byId.get(move.index);
    if (!entry?.movable) throw new Error('Select complete manuscript paragraphs to organize.');
    if (move.relative !== undefined) {
      const anchor = next.indexOf(byId.get(move.relative));
      if (anchor < 0) throw new Error('Select a valid neighboring paragraph.');
      next.splice(anchor + Number(move.after), 0, entry);
      continue;
    }
    let heading = byId.get(move.heading) || headings.get(move.label);
    if (!heading) {
      const paragraph = state.schema.nodes.paragraph.create({ styleId:'Heading2', outlineLevel:1,
        paraId: crypto.randomUUID().replace(/-/g, '').slice(0, 8).toUpperCase() }, state.schema.text(move.label));
      heading = { heading:true, node:paragraph };
      headings.set(move.label, heading);
      const tail = next.at(-1);
      next.splice(next.length - Number(Boolean(tail?.boundary)), 0, heading);
    }
    let end = next.indexOf(heading) + 1;
    while (end < next.length && !next[end].heading && !next[end].boundary) end++;
    next.splice(end, 0, entry);
  }
  if (next.length === entries.length && next.every((entry, index) => entry === entries[index])) return false;
  fullSave = true;
  const tr = state.tr.replaceWith(0, state.doc.content.size, Fragment.fromArray(next.map(entry => entry.node)));
  current.dispatch(tr);
  return true;
}

async function appendStructured(content, snapshot) {
  const signal = AbortSignal.timeout(60000);
  const built = await bridge(content, signal);
  const { validateSourceDocx } = await import('/static/js/source-docx-package.mjs');
  const buffer = await validateSourceDocx(built.docx);
  const preview = document.createElement('div');
  preview.className = 'editor-merge-preview';
  preview.setAttribute('aria-hidden', 'true');
  preview.inert = true;
  document.body.append(preview);
  const mergeRoot = createRoot(preview);
  const ref = React.createRef();
  try {
    let failure;
    const onError = error => { failure = error; };
    mergeRoot.render(React.createElement(OpenBoundary, {onError}, React.createElement(DocxEditor, {
      ref, documentBuffer:buffer, chrome:'minimal', readOnly:true, ai:{enabled:false}, onError,
    })));
    let imported;
    while (!imported) {
      signal.throwIfAborted();
      if (failure) throw failure;
      imported = ref.current?.getEditorRef()?.getView()?.state.doc;
      if (!imported) await new Promise(resolve => setTimeout(resolve, 50));
    }
    const current = view();
    if (!current || current.state.doc !== snapshot.doc) throw new Error('The manuscript changed while sources were being prepared. Review and retry.');
    const { state } = current;
    const linkedSources = {};
    const relabel = value => {
      const attrs = value.attrs;
      if (attrs?.paraId) {
        const previous = attrs.paraId;
        attrs.paraId = crypto.randomUUID().replace(/-/g, '').slice(0, 8).toUpperCase();
        if (built.sources?.[previous]) linkedSources[attrs.paraId] = built.sources[previous];
        delete attrs._sectionProperties;
      }
      value.content?.forEach(relabel);
      return value;
    };
    const blocks = imported.toJSON().content.map(value => state.schema.nodeFromJSON(relabel(value)));
    if (!blocks.length) throw new Error('No usable content was found in the selected sources.');
    sources = { ...sources, ...linkedSources };
    fullSave = true;
    current.dispatch(state.tr.insert(state.doc.content.size, Fragment.fromArray(blocks)));
  } finally {
    mergeRoot.unmount();
    preview.remove();
  }
}

function insert(markdown, mode) {
  insertHTML(window.EDITOR.markdownToHtml(markdown), mode);
}

function insertHTML(content, mode) {
  const current = view();
  const holder = document.createElement('div');
  holder.innerHTML = window.EDITOR.sanitizeHtml(content);
  const { state } = current;
  const parser = ParseHTML.fromSchema(state.schema);
  let tr = state.tr;
  if (mode === 'append') tr = tr.setSelection(Selection.atEnd(state.doc));
  if (mode === 'insert-after') tr = tr.setSelection(Selection.near(state.doc.resolve(state.selection.to), 1));
  tr = tr.replaceSelection(parser.parseSlice(holder));
  if (!tr.docChanged) return;
  // Insertions can introduce paragraph boundaries with no native package ID.
  // Serialize the full package so those edits survive a research-only save.
  fullSave = true;
  current.dispatch(tr.scrollIntoView());
  changed(revision);
  current.focus();
}

function currentEquation(state) {
  const { selection } = state;
  const { node, $from } = selection;
  if (node?.type.name === 'math') return {node, position:selection.from};
  const parent = $from.parent;
  if (!parent?.isTextblock) return null;
  let offset = 0;
  for (let i = 0; i < parent.childCount; i++) {
    const child = parent.child(i);
    if (child.type.name === 'math') return {node:child, position:$from.start() + offset};
    offset += child.nodeSize;
  }
  return null;
}

function equationSelection() {
  const {state} = view();
  const match = currentEquation(state);
  if (!match) return null;
  const {node} = match;
  const encoded = sourceOf(state.selection.$from.parent)?.['data-formula'];
  let latex = node.attrs.latex;
  if (!latex && encoded) {
    try { latex = sourceFormulaLatex(JSON.parse(encoded)); } catch {}
  }
  return latex ? {latex, display: Boolean(encoded) || node.attrs.display==='block'} : null;
}

function sourceFormulaLatex(node) {
  const [kind, ...parts] = node;
  if (kind === 'row') return parts.map(sourceFormulaLatex).join('');
  if (kind === 'fraction') return `\\frac{${sourceFormulaLatex(parts[0])}}{${sourceFormulaLatex(parts[1])}}`;
  if (kind === 'root') return `\\sqrt{${sourceFormulaLatex(parts[0])}}`;
  const glyphs = {'∑':'\\sum ','⋃':'\\bigcup ','‖':'\\Vert ','−':'-','∈':'\\in ','{':'\\{','}':'\\}'};
  if (kind === 'text') {
    const [text, variant] = parts;
    const value = glyphs[text] || text;
    if (variant === 'bold') return `\\mathbf{${value}}`;
    if (variant === 'script') return `\\mathcal{${value}}`;
    return variant === 'plain' && /^[a-z]$/i.test(value) ? `\\mathrm{${value}}` : value;
  }
  const [base, sub, sup] = parts;
  return (kind === 'limits' ? glyphs[base] : `{${sourceFormulaLatex(base)}}`)
    + (sub ? `_{${sourceFormulaLatex(sub)}}` : '') + (sup ? `^{${sourceFormulaLatex(sup)}}` : '');
}

async function insertEquation(latex, display) {
  const current = view();
  const state = current.state;
  const { renderNotation } = await import('./scientific-math.mjs');
  if (view()!==current || !state.doc.eq(current.state.doc) || !state.selection.eq(current.state.selection)) {
    throw Error('The editor selection changed. Select the equation or insertion point again.');
  }
  const rendered = new DOMParser().parseFromString(renderNotation(latex,display),'text/html').querySelector('math');
  rendered.querySelectorAll('annotation').forEach(node => node.remove());
  const node = state.schema.nodes.math?.create({latex,display:display?'block':'inline',plainText:latex,
    mathml:new XMLSerializer().serializeToString(rendered)});
  if (!node) throw Error('Native equation editing is unavailable.');
  const tr = state.tr;
  const match = currentEquation(state);
  if (match) {
    tr.setSelection(NodeSelection.create(state.doc,match.position));
  } else if (!state.selection.empty) {
    tr.setSelection(Selection.near(state.doc.resolve(state.selection.to),1));
  }
  if (display && !match) {
    const paragraph = state.schema.nodes.paragraph.create(null,node);
    tr.replaceSelectionWith(paragraph,false);
  } else tr.replaceSelectionWith(node,false);
  current.dispatch(tr.scrollIntoView());
  current.focus();
}

function replaceTextNodes(edits) {
  const current = view();
  const matches = new Map(edits.map(([before]) => [before, []]));
  current.state.doc.descendants((node, position) => {
    if (node.isText) matches.get(node.text)?.push({ node, position });
  });
  const updates = edits.map(([before, after]) => {
    const hits = matches.get(before);
    if (hits.length !== 1) throw new Error('Some citation edits could not be matched to a unique text run.');
    return { ...hits[0], after };
  });
  if (new Set(updates.map(update => update.position)).size !== updates.length) {
    throw new Error('Overlapping citation edits need manual review.');
  }
  const tr = current.state.tr;
  for (const { node, position, after } of updates.sort((left, right) => right.position - left.position)) {
    tr.replaceWith(position, position + node.nodeSize, current.state.schema.text(after, node.marks));
  }
  if (tr.docChanged) current.dispatch(tr);
}

const citationAnchor = /^#ra-cite-([0-9a-f-]{36}):[0-9a-f-]{36}$/;

function citationRanges(doc) {
  const ranges = [];
  doc.descendants((node, pos) => {
    if (!node.isText) return;
    const link = node.marks.find(mark => mark.type.name === 'hyperlink');
    const id = citationAnchor.exec(link?.attrs.href || '')?.[1];
    if (!id) return;
    const previous = ranges.at(-1);
    if (previous?.href === link.attrs.href && previous.end === pos) previous.end += node.nodeSize;
    else ranges.push({ id, href:link.attrs.href, start:pos, end:pos+node.nodeSize, marks:node.marks });
  });
  return ranges;
}

function updateCitations(newId, format) {
  const current = view();
  const { state } = current;
  const tr = state.tr;
  if (newId) {
    if (!state.selection.empty) tr.setSelection(Selection.near(state.doc.resolve(state.selection.to), 1));
    const link = state.schema.marks.hyperlink;
    if (!link) throw new Error('The editor does not support citation anchors.');
    const href = `#ra-cite-${newId}:${crypto.randomUUID()}`;
    tr.replaceSelectionWith(state.schema.text('[…]', [link.create({ href })]), false);
  }
  const ranges = citationRanges(tr.doc);
  const labels = format(ranges.map(range => range.id));
  for (const [index, range] of Array.from(ranges.entries()).reverse()) {
    if (tr.doc.textBetween(range.start, range.end) !== labels[index]) {
      tr.replaceWith(range.start, range.end, state.schema.text(labels[index], range.marks));
    }
  }
  if (tr.docChanged) current.dispatch(tr.scrollIntoView());
}

function navigate(id, snippet, section) {
  const entry = id && Object.entries(sources).find(([, source]) => source['data-block-id'] === id ||
    source['data-section-id'] === id || id.split(/\s+/).includes(source['data-block-id']));
  const query = (snippet || section || '').trim().slice(0, 60);
  const anchor = entry?.[0] || (query && editor.current.findInDocument(query, { limit: 1 })[0]?.paraId);
  return Boolean(anchor && editor.current.scrollToParaId(anchor));
}

function changed(epoch) {
  if (!active || epoch !== revision) return;
  originalPackage = undefined;
  nativeKey = null;
  window.EDITOR.updateWordCount();
  window.VERSIONS.markDirty();
  window.APP.syncActionButtons(Boolean(view().state.doc.textContent.trim()));
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    if (active && epoch === revision) {
      window.EDITOR.updateOutline();
      window.VERSIONS.autosave();
    }
  }, 900);
}

function capture() {
  if (!active) return undefined;
  if (nativeKey) return nativeKey;
  const key = crypto.randomUUID?.() || Date.now().toString(36) + Math.random().toString(36).slice(2);
  const anchors = sources;
  const research = window.VERSIONS.researchSnapshot();
  const done = documentBytes()
    .then(docx => {
      if (!docx) throw new Error('DOCX serialization failed');
      return record(key, { docx, sources: anchors, research, createdAt:Date.now() }).then(() => true);
    })
    .catch(error => {
      if (nativeKey === key) nativeKey = null;
      window.showToast?.('The native DOCX could not be saved. Download a copy before closing.', 'error');
      console.error(error);
      return false;
    })
    .finally(() => writes.delete(key));
  writes.set(key, done);
  nativeKey = key;
  return key;
}

async function bridge(content, signal) {
  const workflow = window.RESEARCH_WORKFLOW;
  const body = JSON.stringify({
      editor_bridge: true,
      title: document.getElementById('docName').textContent,
      format: document.getElementById('formatSelect')?.value,
      html: content,
      layout_config: window.APP.getLayoutConfig(),
  });
  async function convert() {
    const response = await (workflow?.processRequest || fetch)('/api/export/docx', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal, body,
    }, (_,message)=>{ if (message) setBusy(message); });
    if (!response.ok) {
      const message = response.status === 413
        ? 'The Word conversion reached its size or memory limit. Reduce large images and retry from your saved source.'
        : 'The document conversion failed. Your saved source is available to retry.';
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return response.json();
  }
  const result = await convert();
  if (typeof result?.docx !== 'string' || !result.docx || result.docx.length > 45 * 1024 * 1024) {
    throw new Error('The server did not return a usable Word package.');
  }
  if (result.text_repairs?.count) window.showToast?.('Uncertain characters were marked. Compare them with the original.', 'warning');
  return { docx: Uint8Array.fromBase64
    ? Uint8Array.fromBase64(result.docx)
    : Uint8Array.from(atob(result.docx), char => char.charCodeAt(0)), sources: result.sources };
}

class OpenBoundary extends React.Component {
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error) { this.props.onError(error); }
  render() { return this.state?.failed ? null : this.props.children; }
}

let conversion;
let finishOpen;
function load(content, { nativeKey: key, nativeInput, nativeBlocks = [], persist = false } = {}) {
  clearTimeout(timer);
  clearTimeout(saveTimer);
  cancelAnimationFrame(fitFrame);
  fitFrame = undefined;
  if (observedGallery) resize.unobserve(observedGallery);
  observedGallery = undefined;
  conversion?.abort();
  finishOpen?.(false);
  let complete;
  const done = new Promise(resolve=>{ complete = resolve; });
  finishOpen = complete;
  host.style.removeProperty('--casual-page-width');
  host.style.removeProperty('--casual-scroll-width');
  host.scrollTop = host.scrollLeft = 0;
  const epoch = ++revision;
  root.render(null);
  editor = { current: null };
  failedOpen = undefined;
  document.getElementById('editorRecovery').hidden = true;
  opening = true;
  activate(false);
  setBusy('Opening document…');
  nativeKey = null;
  fullSave = false;
  originalPackage = undefined;
  footerCandidate = undefined;
  footerPaintObserver?.disconnect();
  footerPaintObserver = undefined;
  footerChanges = new Map();
  window.VERSIONS.openingDocument();
  conversion = new AbortController();
  const controller = conversion;
  const { signal } = controller;
  timer = setTimeout(async () => {
    const deadline = setTimeout(() => controller.abort(new Error('Document opening timed out')), 1350000);
    const interrupted = new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason), {once:true}));
    interrupted.catch(() => {});
    try {
      if (key && writes.has(key)) await Promise.race([writes.get(key), interrupted]);
      const saved = key && await Promise.race([record(key), interrupted]);
      if (key && !saved?.docx && !nativeInput) throw new Error('The saved Word package is unavailable.');
      const blank = !key && !nativeInput && !content.replace(/<[^>]*>/g, '').trim() && !/<(?:img|table)\b/i.test(content);
      const payload = nativeInput ? { docx: nativeInput } : saved || (blank ? {} : await bridge(content, signal));
      const { validateSourceDocx } = await Promise.race([import('/static/js/source-docx-package.mjs'), interrupted]);
      const buffer = payload.docx && await Promise.race([validateSourceDocx(payload.docx), interrupted]);
      if (epoch !== revision) return;
      const emptyDoc = blank ? (await import('@casualoffice/docs/core')).createEmptyDocument() : undefined;
      if (epoch !== revision) return;
      // Mount the new paginated view only after its typeface and source
      // images are ready. The new epoch owns all measurements and breaks.
      const font = window.APP.getLayoutConfig()?.typography?.docx_font;
      if (font && document.fonts) await Promise.race([document.fonts.load('12pt ' + JSON.stringify(font)).catch(()=>[]),interrupted]);
      if (document.fonts) await Promise.race([document.fonts.ready,interrupted]);
      if (epoch !== revision) return;
      sources = payload.sources || {};
      let error;
      const nextEditor = React.createRef();
      const onError = failure => { error = failure || new Error('The Document Editor could not read the document'); };
      root.render(React.createElement(OpenBoundary, {key:epoch,onError}, React.createElement(DocxEditor, {
        ref: nextEditor, documentBuffer: buffer, document: emptyDoc,
        chrome: 'embedded', documentMode: 'editing', ai: { enabled: false },
        features: { titleBar: false, menuBar: false, statusBar: false, zoomControl: false, panelRail: false, outline: false, printButton: false },
        onChange: () => changed(epoch),
        onError,
        onSelectionChange: () => {
          if (active && epoch === revision) {
            const current = selection();
            window.APP.showSourceTrace(sources[current.paraId], current.paragraphText);
          }
        },
      })));
      // The native ref can report layout before the ready event fires.
      for (let attempt = 0; attempt < 300 && epoch === revision; attempt++) {
        signal.throwIfAborted();
        if (error) throw error;
        const editorRef = nextEditor.current?.getEditorRef();
        const doc = editorRef?.getView()?.state.doc;
        if (doc && editorRef.getLayout()?.pages?.length) {
          let hasContent = Boolean(doc.textContent.trim());
          if (!hasContent) doc.descendants(node => {
            if (/image|drawing|picture|math|table/i.test(node.type.name)) hasContent = true;
          });
          if (!hasContent && (window.EDITOR.getText().trim() || /<(?:img|table)\b/i.test(content))) {
            if (attempt < 20) {
              await new Promise(resolve => setTimeout(resolve,50));
              continue;
            }
            throw new Error('Document Editor opened without the source content.');
          }
          await Promise.race([Promise.all([document.fonts?.ready,
            ...Array.from(host.querySelectorAll('img'), image=>image.decode().catch(()=>{}))]),interrupted]);
          await new Promise(resolve=>requestAnimationFrame(resolve));
          if (epoch !== revision) return;
          if (error) throw error;
          editor = nextEditor;
          if (nativeInput || saved) originalPackage = buffer;
          if (nativeInput && nativeBlocks.length) {
            const byId = new Map(nativeBlocks.filter(b => b.metadata?.source_para_id)
              .map(b => [b.metadata.source_para_id,b]));
            const unique = new Map();
            for (const block of nativeBlocks) {
              if (block.text?.length < 8 || !block.text) continue;
              const text = block.text.replace(/\s+/g,' ').trim();
              unique.set(text,unique.has(text) ? null : block);
            }
            view().state.doc.descendants(node => {
              const id = node.attrs.paraId;
              if (!node.isTextblock || !id) return;
              const block = byId.get(id) || unique.get(node.textContent.replace(/\s+/g,' ').trim());
              if (!block) return;
              sources[id] = {'data-block-id':block.id,'data-source':block.filename,'data-page':block.page,
                'data-section':block.assigned_section || '', ...(block.content_type==='document_title' && {'data-document-title':'true'}),
                ...(block.metadata?.formula && {'data-formula':JSON.stringify(block.metadata.formula)}),
                ...(block.metadata?.link_target && {'data-word-bookmark':block.metadata.link_target})};
            });
          }
          nativeKey = saved ? key : null;
          opening = false;
          activate(true);
          setBusy('');
          document.getElementById('statusZoomSelect').value = fit ? 'fit' : String(manualZoom);
          if (nativeInput) syncPageSettings();
          if (blank) applyLayout(window.APP.getLayoutConfig());
          positionPages();
          window.EDITOR.discardStaged();
          window.EDITOR.updateWordCount();
          window.EDITOR.updateOutline();
          if (saved) {
            window.APP.restoreResearchState(saved.research);
            window.VERSIONS.loadedDocument(true);
            if (persist) void window.VERSIONS.autosave({force:true});
          } else {
            window.VERSIONS.loadedDocument(false);
            if (!blank) await window.VERSIONS.autosave({force:true});
          }
          complete(epoch === revision);
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 50));
      }
      if (epoch === revision) throw new Error('The editor did not finish loading');
    } catch (error) {
      if (epoch !== revision) return;
      root.render(null);
      opening = false;
      failedOpen = { content, nativeKey: key, nativeInput, nativeBlocks, persist };
      activate(false);
      setBusy('');
      const recovery = document.getElementById('editorRecovery');
      recovery.hidden = false;
      recovery.querySelector('#editorRecoveryMessage').textContent = signal.aborted
        ? 'The document took too long to open. Retry, download a recovery copy, or open a saved version.'
        : 'STRUCTURA could not open this document. Retry, download a recovery copy, or open a saved version.';
      recovery.querySelector('#recoverDraftCopy').hidden = !key || !content.trim();
      window.VERSIONS.loadedDocument(false, 'recovery');
      complete(false);
      console.warn('Document open failed', error);
    } finally {
      clearTimeout(deadline);
    }
  }, 0);
  return done;
}

function retry() {
  if (failedOpen) {
    const { content, ...options } = failedOpen;
    load(content, options);
  }
}

function recoverCopy() {
  if (!failedOpen?.content) return;
  window.VERSIONS.setActiveProjectId(null);
  document.getElementById('docName').textContent += ' (recovered copy)';
  window.EDITOR.setRawHTML(failedOpen.content);
}

window.CASUAL_DOCS = {
  load, capture, retry, recoverCopy, pruneDrafts, selection, sectionText, manuscript, organize, appendStructured, insert, html, navigate, outline, replaceTextNodes,
  citationIds: () => citationRanges(view().state.doc).map(range => range.id),
  updateCitations, insertHTML, insertEquation, equationSelection,
  whenSaved: key => writes.get(key),
  isSaving: () => active && writes.has(nativeKey),
  isOpening: () => opening,
  start: () => { if (!revision) window.EDITOR.launch(); },
  isActive: () => active,
  text: () => view().state.doc.textBetween(0, view().state.doc.content.size, '\n', node => {
    if (node.type.name === 'hardBreak') return '\n';
    return node.attrs?.latex || '';
  }),
  pageCount: () => editor.current.getEditorRef()?.getLayout()?.pages?.length,
  documentBytes, applyLayout, viewOriginal,
  selectionBookmark: () => ({ epoch: revision, doc: view().state.doc, bookmark: view().state.selection.getBookmark() }),
  restoreBookmark(saved) {
    const current = view();
    if (saved?.epoch === revision && saved.doc === current.state.doc) {
      current.dispatch(current.state.tr.setSelection(saved.bookmark.resolve(current.state.doc)));
    }
    current.focus();
  },
  insertText(value) {
    const current = view();
    current.dispatch(current.state.tr.insertText(value).scrollIntoView());
  },
  insertPageBreak() {
    const current = view();
    const { state } = current;
    const paragraph = state.schema.nodes.paragraph.create({pageBreakBefore: true});
    const after = state.selection.$to.after(1);
    const tr = state.tr.insert(after, paragraph);
    current.dispatch(tr.setSelection(Selection.near(tr.doc.resolve(after + 1))).scrollIntoView());
    current.focus();
  },
  footerLink: () => footerCandidate,
  replaceFooterLink,
  print: printDocument,
  zoom,
  scrollToParagraph: paraId => editor.current.scrollToParaId(paraId),
  focus: () => editor.current.focus(),
  openCommands() {
    editor.current.focus();
    const mac = /Mac/i.test(navigator.platform);
    // Open the SDK's existing palette through its Ctrl/Cmd+Shift+P shortcut.
    document.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'P', code: 'KeyP', shiftKey: true, ctrlKey: !mac, metaKey: mac, cancelable: true,
    }));
  },
  openFindReplace(replace = true) {
    editor.current.focus();
    const mac = /Mac/i.test(navigator.platform);
    document.dispatchEvent(new KeyboardEvent('keydown', {
      key: replace ? 'h' : 'f',
      code: replace ? 'KeyH' : 'KeyF',
      ctrlKey: !mac,
      metaKey: mac,
      bubbles: true,
      cancelable: true,
    }));
  },
  undo: () => editor.current.undo(),
  redo: () => editor.current.redo(),
  markResearchChanged() { nativeKey = null; },
  async readSavedResearch(key) {
    if (!key) return null;
    if (writes.has(key)) await writes.get(key);
    return (await record(key))?.research || null;
  },
  recordProject, getAllProjects,
  recordVersion, getAllVersions,
};
host.addEventListener('keydown', event => {
  if (!active || !(event.ctrlKey || event.metaKey)) return;
  const key = event.key.toLowerCase();
  if (key === 'p' && event.shiftKey) return;
  if (key !== 'p' && key !== 's') return;
  event.preventDefault();
  event.stopPropagation();
  if (key === 'p') window.APP.printDocument();
  else if (event.shiftKey) window.APP.saveVersion();
  else window.APP.saveDraft();
}, true);
