const root = new URL('../pdf-tools', import.meta.url).href;
let library;
let ocrScript;

export async function openLocalPDF(file, signal) {
  const pdfjs = await (library ??= import(`${root}/pdfjs/pdf.mjs`).catch(error => { library = null; throw error; }));
  signal?.throwIfAborted();
  pdfjs.GlobalWorkerOptions.workerSrc = `${root}/pdfjs/pdf.worker.mjs`;
  const data = await file.arrayBuffer();
  signal?.throwIfAborted();
  const task = pdfjs.getDocument({data,isEvalSupported:false,disableFontFace:false,
    cMapUrl:`${root}/pdfjs/cmaps/`,cMapPacked:true,wasmUrl:`${root}/pdfjs/wasm/`,
    standardFontDataUrl:`${root}/pdfjs/standard_fonts/`,maxImageSize:16_000_000});
  signal?.addEventListener('abort', () => { void task.destroy().catch(() => {}); }, {once:true});
  return task.promise;
}

export function paintSourceBoxes(canvas, page, viewport, boxes) {
  if (page.rotate || !boxes?.length) return;
  const context = canvas.getContext('2d');
  context.fillStyle = '#6254c729';
  context.strokeStyle = '#6254c7';
  for (const box of boxes) {
    if (box?.length !== 4 || !box.every(Number.isFinite)) continue;
    const [x0,y0,x1,y1] = box;
    const [a,b] = viewport.convertToViewportPoint(page.view[0]+x0,page.view[3]-y1);
    const [c,d] = viewport.convertToViewportPoint(page.view[0]+x1,page.view[3]-y0);
    const rectangle = [Math.min(a,c),Math.min(b,d),Math.abs(c-a),Math.abs(d-b)];
    context.fillRect(...rectangle);
    context.strokeRect(...rectangle);
  }
}

function loadOCR() {
  return ocrScript ??= new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = `${root}/ocr/tesseract.min.js`;
    script.onload = () => resolve(window.Tesseract);
    script.onerror = () => { ocrScript = null; script.remove(); reject(new Error('OCR assets could not be loaded.')); };
    document.head.append(script);
  });
}

export async function previewPDF(file, onReviewedText, { page: initialPage = 1, bbox } = {}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'source-pdf-preview';
  dialog.ariaLabel = 'Original PDF';
  dialog.innerHTML = `<div class="source-pdf-actions"><button type="button" data-prev>Previous</button>
    <span role="status" data-status>Opening PDF…</span><button type="button" data-next>Next</button>
    <button type="button" data-close>Close</button></div><canvas aria-label="Source page"></canvas>
    <div class="source-pdf-actions"><button type="button" data-ocr>Read scan text</button></div>
    <div data-review hidden><label>Review OCR against the original before adding it
    <textarea rows="5" class="input"></textarea></label><button type="button" data-add>Add reviewed text</button></div>`;
  document.body.append(dialog);
  dialog.showModal();
  const get = selector => dialog.querySelector(selector);
  const canvas = get('canvas');
  const status = get('[data-status]');
  let pdf, renderTask, worker, closed = false, pageNumber = 1, running = false;
  const controller = new AbortController();
  dialog.addEventListener('close', () => {
    closed = true;
    renderTask?.cancel();
    controller.abort();
    void worker?.terminate().catch(() => {});
    canvas.width = 0;
    dialog.remove();
  }, { once: true });
  get('[data-close]').onclick = () => dialog.close();
  const controls = ['[data-prev]', '[data-next]', '[data-ocr]'].map(get);
  function update() {
    controls[0].disabled = running || !pdf || pageNumber === 1;
    controls[1].disabled = running || !pdf || pageNumber === pdf.numPages;
    controls[2].disabled = running || !pdf;
  }
  update();

  async function render(target) {
    running = true;
    update();
    try {
      const page = await pdf.getPage(target);
      if (closed) return;
      const bounds = page.getViewport({ scale: 1 });
      const view = page.getViewport({ scale: Math.min(1.8, 1700 / Math.max(bounds.width, bounds.height)) });
      canvas.width = Math.ceil(view.width);
      canvas.height = Math.ceil(view.height);
      renderTask = page.render({ canvas, viewport: view });
      await renderTask.promise;
      renderTask = null;
      if (target === initialPage && bbox) paintSourceBoxes(canvas, page, view, [bbox]);
      page.cleanup();
      pageNumber = target;
      status.textContent = `Page ${pageNumber} of ${pdf.numPages}`;
      get('[data-review]').hidden = true;
    } catch (error) { if (!closed) status.textContent = error.message; }
    finally { running = false; update(); }
  }

  get('[data-prev]').onclick = () => render(pageNumber - 1);
  get('[data-next]').onclick = () => render(pageNumber + 1);
  get('[data-ocr]').onclick = async () => {
    if (running) return;
    running = true;
    update();
    status.textContent = 'Loading local OCR…';
    try {
      const tesseract = await loadOCR();
      if (closed) return;
      worker ??= await tesseract.createWorker('eng', 1, {
        langPath: `${root}/ocr`, workerPath: `${root}/ocr/worker.min.js`,
        corePath: `${root}/ocr/tesseract-core-lstm.wasm.js`, workerBlobURL: false,
        logger: event => { if (!closed && event.status === 'recognizing text') status.textContent = `Reading page ${pageNumber} · ${Math.round(event.progress * 100)}%`; }
      });
      if (closed) { await worker.terminate(); return; }
      const { data } = await worker.recognize(canvas);
      if (closed) return;
      get('textarea').value = data.text;
      get('[data-review]').hidden = false;
      get('[data-add]').hidden = !onReviewedText;
      status.textContent = `Page ${pageNumber} · OCR needs review`;
    } catch (error) { if (!closed) status.textContent = `OCR unavailable. ${error.message}`; }
    finally { running = false; update(); }
  };
  get('[data-add]').onclick = () => {
    const text = get('textarea').value.trim();
    if (text && onReviewedText) { onReviewedText(text, pageNumber); dialog.close(); }
  };
  try {
    pdf = await openLocalPDF(file, controller.signal);
    if (!closed) await render(Math.min(pdf.numPages, Math.max(1, initialPage)));
  } catch (error) { if (!closed) status.textContent = `Could not preview this PDF. ${error.message}`; }
}
