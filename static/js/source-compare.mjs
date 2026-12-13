const fileType = file => file.name.split('.').pop().toLowerCase();
const images = new Set(['png','jpg','jpeg','gif','webp','bmp','avif']);
const textTypes = new Set(['txt','md','markdown','html','htm']);

export function bindSourceCompare() {
  const byId = id => document.getElementById(id);
  const viewport = byId('compareViewport');
  const status = byId('compareStatus');
  const select = byId('compareFile');
  const zoom = byId('compareZoom');
  const previous = byId('comparePrevious');
  const next = byId('compareNext');
  const label = byId('comparePage');
  const picker = byId('compareAttachFiles');
  const positions = new Map();
  let originals = [];
  let project;
  let selected;
  let lastFile;
  let viewer;
  let controller;
  let painting;
  let page = 1;
  let count = 1;
  let tracePage;
  let boxes = [];
  let shown = false;
  let generation = 0;
  let sizeFrame;
  let lastWidth = 0;

  function updateControls() {
    previous.disabled = !viewer || page <= 1;
    next.disabled = !viewer || page >= count;
    zoom.disabled = !viewer;
    byId('compareDownload').disabled = !selected;
    label.textContent = viewer?.paged ? `${viewer.unit || 'Page'} ${page} of ${count}` : '';
  }

  function dropViewer() {
    if (selected) {
      positions.set(selected.id,{page,scrollTop:viewport.scrollTop,scrollLeft:viewport.scrollLeft,zoom:zoom.value});
      lastFile = selected.id;
    }
    painting?.abort();
    controller?.abort();
    viewer = null;
    selected = null;
    viewport.removeAttribute('aria-busy');
    viewport.replaceChildren();
    updateControls();
  }

  async function open(target) {
    shown = true;
    const request = ++generation;
    const nextProject = VERSIONS.getActiveProjectId();
    const entries = await RESEARCH_WORKFLOW.projectOriginals(nextProject);
    if (request !== generation || !shown) return;
    if (project !== nextProject) {
      dropViewer();
      positions.clear();
      lastFile = null;
      project = nextProject;
    }
    originals = entries;
    select.replaceChildren(...(entries.length
      ? entries.map(source => new Option(source.file.name,source.id))
      : [new Option('No originals attached', '')]));
    if (!entries.length) {
      dropViewer();
      status.textContent = 'Add an original document to compare.';
      return;
    }
    const exact = target && uniqueFile(target.name);
    if (exact && await trace(target)) return;
    if (selected && entries.some(item => item.id === selected.id)) { select.value = selected.id; return; }
    await showFile(entries.find(item => item.id === lastFile) || entries[0]);
  }

  function uniqueFile(name) {
    const matches = originals.filter(source => source.name === name);
    return matches.length === 1 ? matches[0] : null;
  }

  async function trace(target) {
    const file = uniqueFile(target.name);
    if (!file || !shown) return false;
    if (file.id === selected?.id && !viewer) return false;
    const numbered = fileType(file.file) === 'pdf';
    const anchor = numbered ? {page:target.page,boxes:target.metadata?.source_rects || [target.metadata?.bbox]} : {};
    if (!selected || file.id !== selected.id || !viewer) await showFile(file,anchor);
    else if (numbered && Number.isInteger(anchor.page) && anchor.page >= 1) {
      tracePage = anchor.page;
      boxes = anchor.boxes;
      page = Math.min(count,tracePage);
      await paint({resetScroll:true});
    }
    return true;
  }

  async function showFile(source, anchor = {}) {
    dropViewer();
    controller = new AbortController();
    const { signal } = controller;
    const old = positions.get(source.id);
    selected = source;
    updateControls();
    select.value = source.id;
    page = (Number.isInteger(anchor.page) && anchor.page >= 1 ? anchor.page : old?.page) || 1;
    tracePage = anchor.page;
    boxes = anchor.boxes || [];
    zoom.value = old?.zoom || 'fit';
    status.textContent = 'Opening original…';
    viewport.setAttribute('aria-busy', 'true');
    const deadline = new AbortController();
    const timer = setTimeout(() => deadline.abort(new Error("This preview took too long. Select the original again or download it.")), 30000);
    try {
      const ready = await makeViewer(source.file,viewport,AbortSignal.any([signal, deadline.signal]));
      if (signal.aborted) return;
      viewer = ready;
      count = ready.count || page;
      await paint({resetScroll:true});
      if (old && !anchor.page && !signal.aborted && ready.unit !== 'Word page') {
        viewport.scrollTop = old.scrollTop;
        viewport.scrollLeft = old.scrollLeft;
      }
    } catch (error) { if (!signal.aborted) status.textContent = error.message; }
    finally { clearTimeout(timer); if (!signal.aborted) viewport.removeAttribute('aria-busy'); }
  }

  async function paint({resetScroll = false} = {}) {
    if (!viewer || !shown || !viewport.clientWidth) return;
    painting?.abort();
    painting = new AbortController();
    const { signal } = painting;
    try {
      page = Math.max(1,Math.min(count,page));
      const result = await viewer.show(page,zoom.value === 'fit' ? 'fit' : Number(zoom.value),
        tracePage === page ? boxes : [],signal);
      if (signal.aborted) return;
      count = Math.max(1,result.count || count);
      if (page>count) { page = count; return paint({resetScroll}); }
      status.textContent = result.message || 'Read-only original';
      if (resetScroll && viewer.unit !== 'Word page') viewport.scrollTop = viewport.scrollLeft = 0;
      updateControls();
    } catch (error) { if (!signal.aborted) status.textContent = error.message; }
  }

  function refreshSize() {
    cancelAnimationFrame(sizeFrame);
    sizeFrame = requestAnimationFrame(() => {
      const width = viewport.clientWidth;
      if (width === lastWidth) return;
      lastWidth = width;
      if (shown && width && zoom.value === 'fit') void paint();
    });
  }
  new ResizeObserver(refreshSize).observe(viewport);
  select.onchange = () => { const item = originals.find(source => source.id === select.value); if (item) void showFile(item); };
  zoom.onchange = () => paint();
  previous.onclick = () => { page--; void paint({resetScroll:true}); };
  next.onclick = () => { page++; void paint({resetScroll:true}); };
  byId('compareDownload').onclick = () => {
    if (!selected) return;
    const href = URL.createObjectURL(selected.file);
    Object.assign(document.createElement('a'), {href, download:selected.file.name}).click();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  };
  byId('compareAttach').onclick = () => picker.click();
  picker.onchange = async () => {
    const files = [...picker.files];
    picker.value = '';
    try {
      if (!files.length) return;
      if (files.some(file => !textTypes.has(fileType(file)) && !images.has(fileType(file)) && !['pdf','docx','csv'].includes(fileType(file)))) {
        throw Error('Choose PDF, DOCX, TXT, Markdown, CSV or a supported raster image.');
      }
      await RESEARCH_WORKFLOW.addOriginals(VERSIONS.getActiveProjectId(),files.map(file => ({file,name:file.name})));
      if (!shown) return;
      await open();
      const last = files.at(-1);
      const chosen = originals.find(source => source.file.name === last.name && source.file.size === last.size);
      if (chosen && chosen.id !== selected?.id) await showFile(chosen);
    } catch (error) { status.textContent = error.message; }
  };
  byId('compareAttach').disabled = picker.disabled = false;
  updateControls();
  return {open,trace,refreshSize,close() { shown = false; ++generation; dropViewer(); }};
}

async function makeViewer(file, viewport, signal) {
  const type = fileType(file);
  const ratio = zoom => zoom === 'fit' ? 1 : zoom;
  if (type === 'pdf') {
    const {openLocalPDF,paintSourceBoxes} = await import('./pdf-preview.mjs');
    const pdf = await openLocalPDF(file,signal);
    return {paged:true,count:pdf.numPages,async show(number,zoom,boxes,paintSignal) {
      const page = await pdf.getPage(number);
      paintSignal.throwIfAborted();
      const bounds = page.getViewport({scale:1});
      const fit = Math.min(1.8,Math.max(.2,(viewport.clientWidth-18)/bounds.width));
      const cssScale = zoom === 'fit' ? fit : zoom;
      const scale = Math.min(cssScale * Math.min(window.devicePixelRatio || 1,2), 1800/Math.max(bounds.width,bounds.height));
      const view = page.getViewport({scale});
      const canvas = document.createElement('canvas');
      canvas.width = Math.ceil(view.width);
      canvas.height = Math.ceil(view.height);
      canvas.style.width = `${Math.round(bounds.width*cssScale)}px`;
      canvas.setAttribute('aria-label',`Original PDF page ${number}`);
      const task = page.render({canvas,viewport:view});
      const cancel = () => task.cancel();
      paintSignal.addEventListener('abort',cancel,{once:true});
      try {
        await task.promise;
        paintSignal.throwIfAborted();
        paintSourceBoxes(canvas,page,view,boxes);
        viewport.replaceChildren(canvas);
      } finally { paintSignal.removeEventListener('abort',cancel); page.cleanup(); }
      return {count:pdf.numPages,message:boxes.some(box => box?.length===4) && !page.rotate ? 'Source region highlighted' : ''};
    }};
  }
  if (type === 'docx') {
    if (!window.CASUAL_DOCS?.viewOriginal) throw Error('Wait for the document editor to finish opening, then select this original again.');
    const container = document.createElement('div');
    container.className = 'compare-docx';
    viewport.replaceChildren(container);
    const docx = await CASUAL_DOCS.viewOriginal(container,file,signal);
    return {paged:true,unit:'Word page',show:(page,zoom) => ({count:docx.show(page,zoom)})};
  }
  if (images.has(type)) {
    const resource = URL.createObjectURL(file);
    signal.addEventListener('abort',() => URL.revokeObjectURL(resource),{once:true});
    const img = document.createElement('img');
    img.src = resource;
    img.alt = file.name;
    img.className = 'compare-image';
    await img.decode();
    signal.throwIfAborted();
    if (img.naturalWidth*img.naturalHeight > 24_000_000) throw Error('This image exceeds the 24-megapixel preview limit.');
    viewport.replaceChildren(img);
    return {show(_page,zoom) {
      img.style.width = `${zoom === 'fit' ? Math.min(img.naturalWidth,viewport.clientWidth-18) : img.naturalWidth*zoom}px`;
      return {};
    }};
  }
  if (type === 'csv') {
    const {csvPage} = await import('/static/casual-docs/dist/source-csv.js');
    let cachedPage, cached;
    return {paged:true,unit:'Rows page',async show(page,zoom,_boxes,paintSignal) {
      const size = 80;
      if (cachedPage !== page) {
        cached = await csvPage(file,page,size,paintSignal);
        paintSignal.throwIfAborted();
        cachedPage = page;
      }
      const table = document.createElement('table');
      table.className = 'compare-table';
      table.ariaLabel = 'Original CSV records';
      table.style.fontSize = `${14*ratio(zoom)}px`;
      const wide = cached.rows.some(row => row.length>100);
      for (const row of cached.rows) {
        const record = table.insertRow();
        for (const value of row.slice(0,100)) record.insertCell().textContent = value;
      }
      viewport.replaceChildren(table);
      return {count:Math.ceil(cached.total/size),message:`${cached.total} CSV records${wide ? ' · First 100 columns displayed' : ''}${cached.malformed ? ' · Malformed records shown as parsed' : ''}`};
    }};
  }
  if (!textTypes.has(type)) throw Error('This original format is unavailable for preview.');
  const raw = await file.text();
  const text = ['html','htm'].includes(type) ? new DOMParser().parseFromString(EDITOR.sanitizeHtml(raw), 'text/html').body.textContent : raw;
  const lines = text.split(/\r\n|\r|\n/);
  signal.throwIfAborted();
  const size = 140;
  return {paged:true,unit:'Text page',count:Math.ceil(lines.length/size),show(page,zoom) {
    const text = document.createElement('pre');
    text.className = 'compare-text';
    text.style.fontSize = `${14*ratio(zoom)}px`;
    text.textContent = lines.slice((page-1)*size,page*size).join('\n');
    viewport.replaceChildren(text);
    return {count:Math.ceil(lines.length/size),message:type === 'txt' ? 'Original text' : 'Original Markdown source'};
  }};
}
