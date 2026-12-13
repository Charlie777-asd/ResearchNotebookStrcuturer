/**
 * upload.js — Multi-file drag-and-drop upload handler
 * AI Research Workspace
 */

const UPLOAD = (() => {
  let uploadedFiles = [];
  let sourceBlocks = [];
  let mergedText = '';
  let sessionId = null;
  let sessionToken = null;
  let originals = [];

  // ── Setup drag and drop ──────────────────────────────────────
  function init() {
    const zone = document.getElementById('sidebarUploadZone');
    const input = document.getElementById('sidebarFileInput');
    const retry = document.getElementById('retryWorkspaceFiles');
    if (!zone) return;
    if (retry) {
      retry.addEventListener('click', () => RESEARCH_WORKFLOW.retryUpload((files, kind) => kind === 'import'
        ? APP.importDocument(files[0], { retry: true }) : kind === 'template'
          ? APP.importWordTemplate(files[0], { retry: true }) : handleFiles(files, { retry: true })));
      RESEARCH_WORKFLOW.access('last-job').then(job => { retry.hidden = !job; }).catch(() => {});
    }

    zone.addEventListener('dragover', (e) => {
      e.preventDefault();
      zone.classList.add('dragover');
    });
    zone.addEventListener('dragleave', () => zone.classList.remove('dragover'));
    zone.addEventListener('drop', (e) => {
      e.preventDefault();
      zone.classList.remove('dragover');
      handleFiles(e.dataTransfer.files);
    });
    if (input) {
      input.addEventListener('change', (e) => {
        handleFiles(e.target.files);
        input.value = '';
      });
    }
  }

  function getFileIcon(filename) {
    const ext = filename.split('.').pop().toLowerCase();
    const icons = { pdf: '📑', docx: '📝', doc: '📝', txt: '📄', md: '🗒️', rtf: '📃', zip: '🗜️' };
    return icons[ext] || '📄';
  }

  async function handleFiles(files, options) {
    if (!files || files.length === 0) return;
    const fileArray = Array.from(files);

    showLoading('Uploading files…');
    setLoadingMsg('Transferring files…');

    const formData = new FormData();
    fileArray.forEach(f => formData.append('files', f));

    try {
      const data = await RESEARCH_WORKFLOW.upload('/api/upload-multi', formData, (percentage, message) => {
        setLoadingProgress(percentage);
        if (message || percentage === undefined) setLoadingMsg(message || 'Starting extraction…');
      }, options);

      uploadedFiles = data.files || [];
      originals = fileArray;
      sourceBlocks = data.blocks || [];
      sessionId = data.session_id || null;
      sessionToken = data.session_token || null;
      mergedText = buildMergedText(data.merged_text || data.merged_text_preview, uploadedFiles);

      setLoadingMsg('Extracted ' + sourceBlocks.length + ' source blocks…');

      renderFileCards(uploadedFiles);
      const retry = document.getElementById('retryWorkspaceFiles');
      if (retry) retry.hidden = true;
      const okFiles = uploadedFiles.filter(f => f.status === 'ok');
      window.APP?.rememberOriginals?.(okFiles.map(f => ({file:fileArray[f.index-1],name:f.filename})));
      const allWarnings = uploadedFiles.flatMap(f => f.warnings || []);
      const failures = uploadedFiles.length - okFiles.length;
      showToast(`${okFiles.length} file(s) processed · ${sourceBlocks.length} source blocks${failures ? ` · ${failures} file(s) need review` : ''}`, failures ? 'warning' : 'success');
      if (allWarnings.length > 0) {
        showToast(`⚠️ Notice: ${allWarnings[0]}`, 'warning');
      }
      if (data.truncated) {
        showToast(`⚠️ Uploaded text exceeded ${(data.total_chars || 0).toLocaleString()} char session cap and was truncated.`, 'warning');
      }

      window.APP?.setDocumentText(mergedText, uploadedFiles, { sessionId, sessionToken, blocks: sourceBlocks, append:true });
      hideLoading();

    } catch (err) {
      hideLoading();
      const retry = document.getElementById('retryWorkspaceFiles');
      if (retry) retry.hidden = false;
      showToast('❌ Upload error: ' + err.message, 'error');
      console.error('Upload error:', err);

      // Show error in file cards
      fileArray.forEach(f => {
        renderErrorFileCard(f.name, err.message);
      });
    }
  }

  function buildMergedText(fullText, files) {
    return fullText || files.map(f => `[Source: ${f.filename}]`).join('\n');
  }

  function renderFileCards(files) {
    const container = document.getElementById('uploadedFiles');
    if (!container) return;
    container.innerHTML = '';
    files.forEach(f => {
      const card = document.createElement('div');
      card.className = 'uploaded-file-item';
      const ok = f.status === 'ok';
      const warnHtml = (f.warnings && f.warnings.length)
        ? `<div style="font-size:10.5px;color:var(--col-warning);margin-top:2px;">⚠ ${escapeHtml(f.warnings[0])}</div>`
        : '';
      card.innerHTML = `
        <div class="uploaded-file-icon">${getFileIcon(f.filename)}</div>
        <div class="uploaded-file-info">
          <div class="uploaded-file-name">${escapeHtml(f.filename)}</div>
          <div class="uploaded-file-meta">${ok ? `${escapeHtml((f.type || 'FILE').toUpperCase())} · ${(f.word_count || 0).toLocaleString()} words · ${f.pages || 1} page(s)` : escapeHtml(f.error || 'Error processing')}</div>
          ${warnHtml}
        </div>
        <div class="uploaded-file-status ${ok ? 'status-ok' : 'status-err'}">${ok ? 'OK' : 'ERR'}</div>`;
      const source = originals[f.index - 1];
      if (source && /\.pdf$/i.test(source.name)) {
        const preview = document.createElement('button');
        preview.type = 'button';
        preview.className = 'btn btn-secondary btn-xs';
        preview.textContent = 'Preview original';
        preview.onclick = async () => {
          try { await (await import('/static/js/pdf-preview.mjs')).previewPDF(source); }
          catch (error) { showToast(error.message, 'error'); }
        };
        card.querySelector('.uploaded-file-info').append(preview);
      }
      container.appendChild(card);
    });
  }

  function renderErrorFileCard(filename, error) {
    const container = document.getElementById('uploadedFiles');
    if (!container) return;
    const card = document.createElement('div');
    card.className = 'uploaded-file-item';
    card.innerHTML = `
      <div class="uploaded-file-icon">${getFileIcon(filename)}</div>
      <div class="uploaded-file-info">
        <div class="uploaded-file-name">${escapeHtml(filename)}</div>
        <div class="uploaded-file-meta" style="color:var(--col-danger);">${escapeHtml(error)}</div>
      </div>
      <div class="uploaded-file-status status-err">ERR</div>`;
    container.appendChild(card);
  }

  function getMergedText() { return mergedText; }
  function getFiles() { return uploadedFiles; }
  function getBlocks() { return sourceBlocks; }
  function getSession() { return { sessionId, sessionToken }; }

  function reset() {
    uploadedFiles = [];
    originals = [];
    sourceBlocks = [];
    mergedText = '';
    sessionId = null;
    sessionToken = null;
    renderFileCards([]);
  }

  return { init, handleFiles, getMergedText, getFiles, getBlocks, getSession, reset };
})();
window.UPLOAD = UPLOAD;
