import { Cite, plugins, util } from '@citation-js/core';
import '@citation-js/plugin-bibtex';
import '@citation-js/plugin-ris';
import '@citation-js/plugin-csl';

const styles = new Set(['apa', 'vancouver']);

export function parseReferences(text, format) {
  const type = format === 'ris' ? '@ris/file' : '@bibtex/text';
  const entries = new Cite(text, { forceType:type }).data;
  if (!entries.length || entries.length > 500 || entries.some(entry => !entry.title?.trim())) {
    throw new Error('Import 1–500 reference records with titles. Check the bibliography file.');
  }
  return entries;
}

export function formatReferences(entries, sequence, style) {
  if (!styles.has(style)) throw Error('Unsupported citation style.');
  const byId = new Map(entries.map(entry => [entry.id, entry]));
  const ids = [...new Set(sequence)];
  if (ids.some(id => !byId.has(id))) throw Error('Some citations lack library records. Restore their records before renumbering.');
  if (!ids.length) return { labels:[], bibliography:'' };
  if (sequence.length > 500) throw Error('Manage at most 500 citations per document.');
  const engine = plugins.config.get('@csl').engine(util.downgradeCsl(ids.map(id => byId.get(id))), style, 'en-US', 'text');
  const clusters = sequence.map(id => ({ citationItems:[{id}], properties:{noteIndex:0} }));
  const labels = engine.rebuildProcessorState(clusters, 'text', []).map(cluster => cluster[2]);
  engine.setOutputFormat('html');
  engine.opt.development_extensions.wrap_url_and_doi = true;
  const [params, rows] = engine.makeBibliography();
  const bibliography = params.bibstart + rows.join('') + params.bibend;
  return { labels, bibliography };
}

export async function openManager() {
  const sdk = window.CASUAL_DOCS;
  if (!sdk?.isActive()) throw Error('Open the Document Editor to manage citations.');
  const project = window.VERSIONS.getActiveProjectId();
  if (!project) throw Error('Save the document to open its citation library.');
  const storageKey = 'researchai:citation-library:' + project;
  const initial = JSON.parse(localStorage.getItem(storageKey) || '{}');
  let entries = initial.entries || [];
  const dialog = document.getElementById('citationManager');
  const file = dialog.querySelector('#citationFile');
  const library = dialog.querySelector('#citationLibrary');
  const style = dialog.querySelector('#citationStyle');
  const status = dialog.querySelector('#citationStatus');
  const preview = dialog.querySelector('#citationBibliography');
  style.value = styles.has(initial.style) ? initial.style : 'apa';
  function keep(next) {
    const json = JSON.stringify({ entries:next, style:style.value });
    if (json.length > 750000) throw Error('This document’s citation library exceeds the storage limit.');
    localStorage.setItem(storageKey, json);
    entries = next;
  }
  const identify = entry => entry.DOI?.trim().toLowerCase() || JSON.stringify([entry.title, entry.author, entry.issued]);
  const format = ids => formatReferences(entries, ids, style.value);
  function report(action) {
    try { action(); }
    catch (error) { status.textContent = error.message; }
  }
  function render() {
    library.replaceChildren(...entries.map(entry => new Option(entry.title, entry.id)));
    dialog.querySelector('#insertManagedCitation').disabled = !entries.length;
    status.textContent = `${entries.length} imported reference${entries.length === 1 ? '' : 's'}`;
  }
  file.onchange = async () => {
    const selected = file.files[0];
    file.value = '';
    if (!selected) return;
    try {
      if (selected.size > 512 * 1024 || !/\.(bib|ris)$/i.test(selected.name)) throw Error('Choose a BibTeX or RIS file under 512 KiB.');
      const imported = parseReferences(await selected.text(), /\.ris$/i.test(selected.name) ? 'ris' : 'bib');
      const next = [...entries];
      const existing = new Set(next.map(identify));
      for (const entry of imported) {
        const key = identify(entry);
        if (existing.has(key)) continue;
        next.push({ ...entry, id:crypto.randomUUID() });
        existing.add(key);
      }
      if (next.length > 500) throw Error('Keep at most 500 records in a document library.');
      keep(next);
      render();
    } catch (error) { status.textContent = error.message; }
  };
  style.onchange = () => report(() => { keep(entries); preview.replaceChildren(); });
  dialog.querySelector('#insertManagedCitation').onclick = () => report(() => {
    if (!library.value) return;
    sdk.updateCitations(library.value, ids => format(ids).labels);
    preview.replaceChildren();
    status.textContent = 'Citation inserted and managed citations updated.';
  });
  dialog.querySelector('#renumberCitations').onclick = () => report(() => {
    sdk.updateCitations(null, ids => format(ids).labels);
    preview.replaceChildren();
    status.textContent = 'Managed citations updated in document order.';
  });
  function bibliography() {
    const html = format(sdk.citationIds()).bibliography;
    if (!html) throw Error('Insert at least one managed citation first.');
    return window.EDITOR.sanitizeHtml(html);
  }
  dialog.querySelector('#previewBibliography').onclick = () => report(() => { preview.innerHTML = bibliography(); });
  dialog.querySelector('#appendBibliography').onclick = () => report(() => {
    if (sdk.outline().some(heading => /^(references|bibliography|works cited)$/i.test(heading.text))) {
      throw Error('The manuscript already has a reference section. Use the preview to update it manually.');
    }
    const holder = document.createElement('div');
    holder.innerHTML = bibliography();
    const paragraphs = [...holder.querySelectorAll('.csl-entry')].map(entry => {
      const left = entry.querySelector('.csl-left-margin');
      const right = entry.querySelector('.csl-right-inline');
      return `<p>${left && right ? left.innerHTML+' '+right.innerHTML : entry.innerHTML}</p>`;
    });
    if (!paragraphs.length) throw Error('No bibliography entries could be generated.');
    sdk.insertHTML(`<h2>References</h2>${paragraphs.join('')}`, 'append');
    status.textContent = 'Bibliography appended from the cited records.';
  });
  preview.replaceChildren();
  render();
  if (!dialog.open) dialog.showModal();
}
