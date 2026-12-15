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

  function transfer(path, form, progress, signal) {
    return new Promise((resolve, reject) => {
      signal.throwIfAborted();
      const request = new XMLHttpRequest();
      request.open('POST', url(path));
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

  async function result(job, progress, operation) {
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
    const deadline = Date.now() + 360000;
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
      const { page, pages, stage, filename } = state.progress || {};
      const hasPageProgress = Number.isInteger(pages) && pages > 0 && Number.isInteger(page) && page >= 0 && page <= pages;
      progress(hasPageProgress ? 100 * page / pages : undefined,
        hasPageProgress ? `${filename || stage || "PDF"} · page ${page} of ${pages}` : stage || 'Processing…');
      if (state.state === 'ready') return get('/result', 45000);
      if (state.state === 'cancelled' || state.state === 'failed') throw new Error(state.error || 'Processing stopped.');
      if (state.state !== 'starting' && state.state !== 'running') throw new Error('The parser returned an invalid job status. Retry from the saved source.');
      await delay(1350, signal);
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

  async function upload(path, form, progress = () => {}, { retry = false } = {}) {
    return runOperation(async (operation, signal) => {
      const kind = path.endsWith('/import-document') ? 'import' : path.endsWith('/import-template') ? 'template' : 'upload';
      const files = Array.from(form.values());
      if (files.length > 20 || files.reduce((n,f)=>n+f.size,0) > 50 * 1024**2)
        throw new Error('Choose up to 20 files totaling 50 MiB per upload.');
      lastUpload = { path, kind, files };
      try { await access('last-upload', lastUpload); }
      catch { window.showToast?.('Browser storage is full or unavailable. Keep this tab open to retry.', 'warning'); }
      if (retry) {
        const pending = await access('last-job').catch(() => null);
        if (pending?.job && pending.kind === kind) {
          try {
            const resumed = await result(pending.job, progress, operation);
            await access('last-job', null).catch(() => {});
            return resumed;
          } catch (error) {
            signal.throwIfAborted();
            if (error.status !== 404 && !/cancelled|timed out|memory limit|processing failed/i.test(error.message)) throw error;
          }
        }
      }
      await access('last-job', { kind }).catch(() => {});
      const job = await whenAvailable(() => transfer('/api/jobs/' + kind, form, progress, signal), progress, signal);
      operation.job = job;
      await access('last-job', { job, kind }).catch(() => {});
      let parsed;
      try {
        parsed = await result(job, progress, operation);
      } catch (error) {
        // A deterministic rejection cannot be fixed by fetching the same result.
        if (error.status === 400 || error.status === 413 || error.status === 422)
          await access('last-job', null).catch(() => {});
        throw error;
      }
      await access('last-job', null).catch(() => {});
      return parsed;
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
      const job = await whenAvailable(() => request('/api/jobs/structure', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({...payload, reuse_input_images:true}), signal: AbortSignal.any([signal, AbortSignal.timeout(120000)]),
      }).then(responseJSON), progress, signal);
      const draft = await result(job, progress, operation);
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

  return { preview, access, upload, structure, savedFiles, retryUpload, request, url, cancel, whenAvailable, projectOriginals, addOriginals, readOriginals, removeOriginals, backupLibrary };
})();
