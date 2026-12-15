/* A tab's source review can outlive navigation to the editor. */
window.RESEARCH_WORKFLOW = (() => {
  let database;
  let activeOperation;
  let lastUpload;
  const originalWrites = new Map();

  const backend = document.querySelector('meta[name="research-api-origin"]');
  const catalog = backend?.dataset?.catalog;
  const preview = Boolean(catalog && !backend.content);

  function url(path) {
    if (!path.startsWith('/api/')) return path;
    if (preview) throw new Error('Preview mode. This action requires the STRUCTURA backend.');
    return backend?.content ? new URL(path, backend.content).href : path;
  }

  async function request(path, options = {}) {
    const read = (options.method || 'GET') === 'GET';
    const canPreview = catalog && read && ['/api/templates','/api/samples','/api/health'].includes(path);
    if (!canPreview) return send(path, options);
    if (!preview) {
      const timeout = AbortSignal.timeout(8000);
      const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
      try {
        const response = await send(path, {...options, signal});
        if (response.ok && response.headers.get('content-type')?.includes('application/json')) return response;
      } catch {
        options.signal?.throwIfAborted();
      }
    }
    if (path === '/api/templates') return fetch(catalog, {signal:options.signal});
    if (path === '/api/samples') return Response.json({samples:[]});
    return Response.json({status:'offline'}, {status:503});
  }

  async function send(path, options) {
    const endpoint = url(path);
    // A lost POST response does not tell us whether an upload or feedback
    // submission succeeded. Only retry safe reads. Status polling has its own budget.
    if ((options.method || 'GET') !== 'GET' || path.endsWith('/status')) return fetch(endpoint, options);
    for (let attempt = 0; ; attempt++) {
      try {
        const response = await fetch(endpoint, options);
        if (attempt === 2 || ![502,503,504].includes(response.status)) return response;
      } catch (error) {
        if (attempt === 2 || options.signal?.aborted) throw error;
      }
      await delay(2000 * (attempt + 1), options.signal);
    }
  }
  function open() {
    database ??= new Promise((resolve, reject) => {
      const request = indexedDB.open('researchai_workflow', 1);
      request.onupgradeneeded = () => request.result.createObjectStore('drafts');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    return database;
  }

  async function access(field, value) {
    let id = sessionStorage.getItem('researchai_workflow_tab');
    if (!id && value === undefined) return undefined;
    if (!id) {
      id = crypto.randomUUID?.() || Date.now().toString(36) + Math.random().toString(36).slice(2);
      sessionStorage.setItem('researchai_workflow_tab', id);
    }
    return stored(id + ':' + field, value);
  }

  async function stored(key, value) {
    const db = await open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('drafts', value === undefined ? 'readonly' : 'readwrite');
      const store = tx.objectStore('drafts');
      const request = value === undefined ? store.get(key) : store.put(value, key);
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = tx.onerror = () => reject(tx.error || request.error);
    });
  }

  function backupLibrary(value) {
    return stored('retention:pre-limit', value);
  }

  async function removeOriginals(project) {
    await originalWrites.get(project);
    const db = await open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('drafts', 'readwrite');
      tx.objectStore('drafts').delete(originalKey(project));
      tx.oncomplete = resolve;
      tx.onabort = () => reject(tx.error);
    });
  }

  const readOriginals = project => stored(originalKey(project));
  const originalKey = project => `originals:${project}`;

  async function projectOriginals(project) {
    await originalWrites.get(project);
    const existing = await stored(originalKey(project));
    if (existing) return existing;
    if (sessionStorage.getItem('researchai_workflow_project') === project) {
      const review = await access('review').catch(() => null);
      const previous = (review?.sources || []).filter(source => source.original)
        .map(source => ({file:source.original,name:source.name}));
      if (previous.length) {
        await addOriginals(project,previous);
        return (await stored(originalKey(project))) || [];
      }
    }
    return [];
  }

  function addOriginals(project, additions) {
    const previous = originalWrites.get(project) || Promise.resolve();
    const write = previous.catch(() => {}).then(async () => {
      const current = (await stored(originalKey(project))) || [];
      const known = new Set(current.map(source => source.id));
      let bytes = current.reduce((total, source) => total + source.file.size, 0);
      for (const { file, name } of additions) {
        if (!(file instanceof Blob)) continue;
        const id = JSON.stringify([name, file.name, file.size, file.lastModified]);
        if (known.has(id)) continue;
        bytes += file.size;
        if (current.length >= 20 || bytes > 50 * 1024 * 1024) {
          throw new Error('The browser can keep 20 originals totaling 50 MiB per document. Keep your local copies.');
        }
        current.push({ id, name, file });
        known.add(id);
      }
      await stored(originalKey(project), current);
    }).finally(() => { if (originalWrites.get(project) === write) originalWrites.delete(project); });
    originalWrites.set(project, write);
    return write;
  }

  function transfer(path, form, progress, signal, key) {
    return new Promise((resolve, reject) => {
      signal.throwIfAborted();
      const request = new XMLHttpRequest();
      request.open('POST', url(path));
      if (key) request.setRequestHeader('X-Submission-Id', key);
      request.responseType = 'json';
      request.upload.onprogress = event => {
        if (event.lengthComputable) progress(100 * event.loaded / event.total);
      };
      request.upload.onload = () => progress();
      request.onload = () => {
        if (request.status < 200 || request.status >= 300) {
          const error = new Error(request.response?.error || `Upload failed (HTTP ${request.status})`);
          error.status = request.status;
          reject(error);
        } else if (request.response) {
          resolve(request.response);
        } else reject(new Error('The server returned an empty upload response.'));
      };
      request.onerror = () => reject(new Error('The upload connection was interrupted.'));
      const abort = () => request.abort();
      request.onabort = () => reject(signal.reason);
      request.onloadend = () => signal.removeEventListener('abort', abort);
      signal.addEventListener('abort', abort, { once: true });
      request.timeout = 120000;
      request.ontimeout = () => reject(new Error('The service is starting or the upload timed out. Retry from the saved file.'));
      request.send(form);
    });
  }

  async function responseJSON(response) {
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      const error = new Error(data?.error || 'The service is unavailable or warming up. Retry shortly.');
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function delay(ms, signal) {
    return new Promise((resolve, reject) => {
      signal?.throwIfAborted();
      const timer = setTimeout(() => {
        signal?.removeEventListener('abort', abort);
        resolve();
      }, ms);
      function abort() {
        clearTimeout(timer);
        reject(signal.reason);
      }
      signal?.addEventListener('abort', abort, { once: true });
    });
  }

  async function whenAvailable(attempt, progress = () => {}, signal) {
    // Retry only explicit admission refusals. A lost POST might already be running.
    for (let tries = 0; ; tries++) {
      signal?.throwIfAborted();
      try {
        return await attempt();
      } catch (error) {
        if (signal?.aborted) throw signal.reason;
        if (error.status === 429) {
          if (tries >= 4) throw new Error('The parser is busy. Your work is safe. Retry in a minute.');
          progress(undefined, 'Waiting for the parser…');
          await delay(8000, signal);
          continue;
        }
        if ([502,503,504].includes(error.status) && !/memory|limit/i.test(error.message))
          throw new Error('The service is starting or temporarily unavailable. Retry shortly.');
        if (error instanceof TypeError) throw new Error('Connection interrupted. Check your network and retry from the saved source.');
        throw error;
      }
    }
  }

  function waitingNotice(operation, message) {
    if (!document.body || Array.from(document.querySelectorAll('[data-cancel-research]'))
        .some(button=>button.getClientRects().length)) return;
    if (!operation.notice) {
      const notice = document.createElement('aside');
      notice.className = 'queue-notice';
      const status = document.createElement('span');
      status.setAttribute('role','status');
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = 'Cancel processing';
      button.onclick = cancel;
      notice.append(status,button);
      document.body.append(notice);
      operation.notice = notice;
    }
    operation.notice.firstChild.textContent = message;
  }

  async function result(job, progress, operation, raw = false) {
    if (typeof job?.id !== 'string' || !job.id || typeof job.token !== 'string' || !job.token) {
      throw new Error('The parser did not return a job ID. Retry from the saved source.');
    }
    const path = '/api/jobs/' + encodeURIComponent(job.id);
    const headers = { 'X-Job-Token': job.token };
    const { signal } = operation.controller;
    operation.job = job;
    let failures = 0;
    const get = (segment, timeout) => request(path + segment, {
      headers, cache: 'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(timeout)]),
    }).then(responseJSON);
    const deadline = Date.now() + 1260000;
    while (Date.now() < deadline) {
      let state;
      try {
        state = await get('/status', 15000);
        failures = 0;
      } catch (error) {
        signal.throwIfAborted();
        if (error.status === 404 || ++failures > 4) throw error;
        progress(undefined, 'Reconnecting to the parser…');
        await delay(1800 * failures, signal);
        continue;
      }
      if (state.state === "queued") {
        const wait = state.eta_seconds > 0 ? 'Estimated wait ~' + state.eta_seconds + ' s' : 'Estimating wait…';
        const label = 'Queue position ' + state.queue_position + ' · ' + state.requests_ahead + ' ahead · ' + wait;
        progress(undefined, label);
        waitingNotice(operation, label);
        await delay(3000, signal);
        continue;
      }
      if (operation.notice) operation.notice.firstChild.textContent = 'Processing…';
      const { page, pages, stage, filename } = state.progress || {};
      const hasPageProgress = Number.isInteger(pages) && pages > 0 && Number.isInteger(page) && page >= 0 && page <= pages;
      progress(hasPageProgress ? 100 * page / pages : undefined,
        hasPageProgress ? `${filename || stage || "PDF"} · page ${page} of ${pages}` : stage || 'Processing…');
      if (state.state === 'ready') {
        if (raw) return request(path + '/result', { headers, cache: 'no-store',
          signal: AbortSignal.any([signal, AbortSignal.timeout(60000)]) });
        return get('/result', 45000);
      }
      if (state.state === 'cancelled' || state.state === 'failed') throw Object.assign(new Error(state.error || 'Processing stopped.'), {terminal:true});
      if (state.state !== 'starting' && state.state !== 'running') throw new Error('The parser returned an invalid job status. Retry from the saved source.');
      await delay(state.elapsed_ms < 1000 ? 350 : 1350, signal);
    }
    throw new Error('The job is taking too long. Your file is still available to retry.');
  }

  async function runOperation(run) {
    if (activeOperation) throw new Error('Wait for the current operation or cancel it before starting another.');
    const operation = { controller: new AbortController() };
    activeOperation = operation;
    const buttons = document.querySelectorAll('[data-cancel-research]');
    buttons.forEach(button => { button.hidden = false; });
    try {
      return await run(operation, operation.controller.signal);
    } finally {
      operation.notice?.remove();
      activeOperation = null;
      buttons.forEach(button => { button.hidden = true; });
    }
  }

  async function cancel() {
    if (!activeOperation) return;
    const { controller, job } = activeOperation;
    controller.abort(new Error('Processing cancelled. Your sources are available to retry.'));
    if (job) {
      try {
        await request(`/api/jobs/${encodeURIComponent(job.id)}/status`, {
          method: 'DELETE', headers: { 'X-Job-Token': job.token }, signal: AbortSignal.timeout(10000),
        }).then(responseJSON);
      } catch { window.showToast?.('The parser could not confirm cancellation. Retry when the connection returns.', 'warning'); }
    }
  }

  // A tab stores opaque receipts only. The random submission secret is independent
  // of the document hash, so another user with identical input cannot claim a job.
  const receipts = new Map();
  function receipt(slot, value) {
    try {
      if (value === undefined) return JSON.parse(sessionStorage.getItem(slot)) || receipts.get(slot);
      if (value) sessionStorage.setItem(slot, JSON.stringify(value));
      else sessionStorage.removeItem(slot);
    } catch { /* Private browsing may block storage. */ }
    if (value !== undefined) value ? receipts.set(slot,value) : receipts.delete(slot);
    return receipts.get(slot);
  }

  async function submit(kind, signature, operation, progress, post, raw = false) {
    const slot = 'structura-job-' + (backend?.content || '') + ':' + kind;
    const signal = operation.controller.signal;
    const previous = receipt(slot);
    const resume = signature && previous?.signature === signature;
    const record = resume ? previous : { signature, key: window.crypto?.randomUUID?.().replaceAll('-', '') };
    receipt(slot, record);
    try {
      if (!record.job) {
        const payload = await whenAvailable(() => post(record.key), progress, signal);
        if (raw && payload.status !== 202) {
          if (![502,503,504].includes(payload.status)) receipt(slot,null);
          return payload;
        }
        record.job = raw ? await responseJSON(payload) : payload;
        receipt(slot,record);
      }
      const data = await result(record.job, progress, operation, raw);
      receipt(slot,null);
      return data;
    } catch (error) {
      if (signal.aborted || error.terminal || [400,404,408,413,422].includes(error.status)) receipt(slot,null);
      if (error.status === 404) throw new Error('The job expired or the service restarted. Retry from your saved source.');
      throw error;
    }
  }

  async function fingerprint(body) {
    if (!window.crypto?.subtle) return null;
    const bytes = new TextEncoder().encode(body);
    const hash = await window.crypto.subtle.digest('SHA-256',bytes);
    return Array.from(new Uint8Array(hash), n=>n.toString(16).padStart(2,'0')).join('');
  }

  // Older backends and local Flask return an immediate response. The supervised
  // service returns a private ticket so a waiter never occupies a Gunicorn thread.
  function processRequest(path, options, progress = () => {}) {
    return runOperation(async (operation, signal) => {
      const abort = () => { if (activeOperation === operation) void cancel(); };
      options.signal?.throwIfAborted();
      options.signal?.addEventListener('abort',abort,{once:true});
      try {
        return await submit(path, await fingerprint(options.body), operation, progress, async key => {
          const response = await request(path,{...options,
            headers:{...options.headers, Prefer:'respond-async', ...(key && {'X-Submission-Id':key})},
            signal:AbortSignal.any([signal,AbortSignal.timeout(120000)])});
          if (response.status === 429) return responseJSON(response);
          return response;
        },true);
      } finally { options.signal?.removeEventListener('abort',abort); }
    });
  }

  async function upload(path, form, progress = () => {}, { retry = false } = {}) {
    return runOperation(async (operation, signal) => {
      const kind = path.endsWith('/import-document') ? 'import' : path.endsWith('/import-template') ? 'template' : 'upload';
      const files = Array.from(form.values());
      if (files.length > 20 || files.reduce((n,f)=>n+f.size,0) > 50 * 1024**2)
        throw new Error('Choose up to 20 files totaling 50 MiB per upload.');
      const previous = retry && (lastUpload || await access('last-upload').catch(() => null));
      const signature = previous?.kind === kind ? previous.signature : window.crypto?.randomUUID?.();
      lastUpload = { path, kind, files, signature };
      try { await access('last-upload', lastUpload); }
      catch { window.showToast?.('Browser storage is full or unavailable. Keep this tab open to retry.', 'warning'); }
      return submit(kind,signature,operation,progress,
        key=>transfer('/api/jobs/' + kind,form,progress,signal,key));
    });
  }

  async function savedFiles() {
    return (lastUpload || await access('last-upload').catch(() => undefined))?.files || [];
  }

  async function retryUpload(handler) {
    const saved = lastUpload || await access('last-upload').catch(() => undefined);
    if (saved?.files?.length) return handler(saved.files,saved.kind);
  }

  async function structure(payload, progress = () => {}) {
    return runOperation(async (operation, signal) => {
      const body = JSON.stringify({...payload, reuse_input_images:true});
      const draft = await submit('structure',await fingerprint(body),operation,progress,key =>
        request('/api/jobs/structure', {
          method:'POST', headers:{'Content-Type':'application/json', ...(key && {'X-Submission-Id':key})},
          body, signal:AbortSignal.any([signal,AbortSignal.timeout(120000)]),
        }).then(responseJSON));
      for (const block of draft.blocks || []) {
        if (!Number.isInteger(block.input_image_index)) continue;
        const input = payload.blocks?.[block.input_image_index];
        if (!input?.image_data || input.id !== block.id)
          throw new Error('Could not match an image to its source. Retry from the saved files.');
        block.image_data = input.image_data;
        delete block.input_image_index;
      }
      return draft;
    });
  }

  function sourceDraft(template_id, blocks, title = '') {
    // Preserve the native manuscript in the general import flow. Explicit
    // academic targets always classify the original blocks in target order.
    return {mode:template_id === 'general' && blocks.every(b=>/\.docx$/i.test(b.filename || b.source_file))
      ? 'auto' : 'native', template_id, blocks, title};
  }

  function sectionCoverage(result) {
    const byId = new Map((result.blocks || []).map(b=>[b.id,b]));
    const normalize = s => String(s || '').trim().toLowerCase()
      .replace(/^(?:chapter\s+\d+[:.]?\s+|(?:[ivxlcdm]+|\d+(?:\.\d+)*)[.)]\s+)/i,'').replace(/[:.\s]+$/g,'');
    return (result.template?.sections || []).map(section => {
      const detected = (result.assignments?.[section.id] || []).some(id => {
        const b = byId.get(id) || result.block_map?.[id];
        if (!b || b.is_heading_only || b.source_only || b.generated || b.status === 'duplicate' ||
            /^(heading|section_heading|document_title|placeholder)$/.test(b.content_type)) return false;
        const text = normalize(b.text);
        return !!(b.image_data || b.formula || b.table_cells?.flat().some(cell=>normalize(typeof cell === 'object' ? cell?.text : cell)) ||
          (text && text !== normalize(section.label) && !text.startsWith('[missing:')));
      });
      return {...section,detected};
    });
  }

  function reviewSections(result) {
    const sections = sectionCoverage(result);
    if (!sections.length) return Promise.resolve([]);
    return new Promise(resolve => {
      const missing = sections.filter(s=>!s.detected);
      const count = sections.length - missing.length;
      const dialog = document.createElement('dialog');
      dialog.className = 'section-review';
      dialog.setAttribute('aria-labelledby','section-review-title');
      const add = (tag,text,parent=dialog) => {
        const el = document.createElement(tag);
        el.textContent = text;
        parent.append(el);
        return el;
      };
      const heading = add('h2','Template Section Review');
      heading.id = 'section-review-title';
      heading.tabIndex = -1;
      add('strong',result.template.name);
      add('p',Math.round(100*count/sections.length) + '% section coverage · ' + sections.length +
        ' total · ' + count + ' detected · ' + missing.length + ' missing · ' +
        sections.filter(s=>!s.required).length + ' optional');
      const choices = [];
      const button = (label,fn,group) => {
        const b = add('button',label,group);
        b.type = 'button';
        b.onclick = fn;
        return b;
      };
      const toggle = add('div','');
      const list = add('ol','');
      for (const section of sections) {
        const row = add('li','',list);
        const label = add(section.detected ? 'div' : 'label','',row);
        if (!section.detected) {
          const input = add('input','',label);
          input.type = 'checkbox';
          input.checked = !!section.required && !result.native_docx_source;
          choices.push([section.id,input]);
        }
        add('span',section.label,label);
        add('small',(section.detected ? 'Detected' : 'Missing') + (section.required ? '' : ' · Optional'),label);
      }
      if (choices.length) {
        button('Select all missing',()=>choices.forEach(([,input])=>input.checked=true),toggle);
        button('Deselect all missing',()=>choices.forEach(([,input])=>input.checked=false),toggle);
        add('p','Insert selected missing headings with empty, editable paragraphs.' +
          (result.native_docx_source ? ' Inserting headings rebuilds the Word layout. Continue without them to keep the original package.' : ''));
      }
      const actions = add('footer','');
      const finish = value => { dialog.close(); dialog.remove(); resolve(value); };
      button('Back',()=>finish(null),actions);
      if (choices.length) button('Continue without missing headings',()=>finish([]),actions);
      button('Continue to Editor',()=>finish(choices.filter(([,c])=>c.checked).map(([id])=>id)),actions).className = 'primary';
      dialog.addEventListener('cancel',event=>{event.preventDefault();finish(null);});
      document.body.append(dialog);
      dialog.showModal();
      heading.focus();
    });
  }

  function applySectionChoices(result, selected) {
    const doc = new DOMParser().parseFromString(result.assembled_html || '', 'text/html');
    const sections = sectionCoverage(result);
    const headings = new Map();
    doc.querySelectorAll('[data-missing-section]').forEach(node=>node.remove());
    doc.querySelectorAll('h2[data-section-id]:not([data-block-id])').forEach(node=>{
      const id = node.dataset.sectionId;
      if (sections.some(s=>s.id===id && !s.detected)) node.remove();
      else if (!headings.has(id)) headings.set(id,node);
    });
    let next = doc.querySelector('[data-section-id="publication_metadata"],[data-unassigned-section]');
    for (const section of [...sections].reverse()) {
      if (section.detected) {
        next = headings.get(section.id) || next;
        continue;
      }
      if (!selected.includes(section.id)) continue;
      const heading = doc.createElement('h2');
      heading.dataset.sectionId = section.id;
      heading.textContent = section.label;
      const paragraph = doc.createElement('p');
      paragraph.append(doc.createElement('br'));
      if (next) next.before(heading,paragraph);
      else doc.body.append(heading,paragraph);
      next = heading;
    }
    return {...result,missing_sections:sections.filter(s=>!s.detected),assembled_html:doc.body.innerHTML,
      native_docx_source:selected.length ? undefined : result.native_docx_source};
  }
  return { processRequest, sourceDraft, sectionCoverage, reviewSections, applySectionChoices, preview, access, upload, structure, savedFiles, retryUpload, request, url, cancel, whenAvailable, projectOriginals, addOriginals, readOriginals, removeOriginals, backupLibrary };
})();
