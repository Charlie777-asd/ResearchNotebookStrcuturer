/**
 * upload.js — Multi-file drag-and-drop upload handler
 * AI Research Workspace
 */

const UPLOAD = (() => {
  let uploadedFiles = [];
  let mergedText = '';
  let sessionId = null;
  let sessionToken = null;

  // ── Setup drag and drop ──────────────────────────────────────
  function init() {
    const zone = document.getElementById('sidebarUploadZone');
    const input = document.getElementById('sidebarFileInput');
    if (!zone) return;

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

  async function handleFiles(files) {
    if (!files || files.length === 0) return;
    const fileArray = Array.from(files);

    showLoading('Uploading files…');
    setLoadingProgress(10);
    setLoadingMsg('Reading uploaded documents...');

    const formData = new FormData();
    fileArray.forEach(f => formData.append('files', f));

    try {
      setLoadingProgress(30);
      setLoadingMsg('Extracting text from documents...');

      const response = await fetch('/api/upload-multi', { method: 'POST', body: formData });
      const data = await response.json();

      if (!response.ok || data.error) throw new Error(data.error || `HTTP ${response.status}`);

      uploadedFiles = data.files || [];
      sessionId = data.session_id || null;
      sessionToken = data.session_token || null;
      mergedText = buildMergedText(data.merged_text || data.merged_text_preview, uploadedFiles);

      setLoadingProgress(60);
      setLoadingMsg('Building semantic document graph...');

      renderFileCards(uploadedFiles);
      showToast(`✅ ${uploadedFiles.filter(f => f.status === 'ok').length} file(s) processed — ${(data.total_words || 0).toLocaleString()} words`, 'success');
      if (data.truncated) {
        showToast(`⚠️ Uploaded text exceeded ${(data.total_chars || 0).toLocaleString()} char session cap and was truncated.`, 'warning');
      }

      // Enable AI actions
      const analyzeBtn = document.getElementById('analyzeBtn');
      const restructureBtn = document.getElementById('restructureBtn');
      const generateBtn = document.getElementById('generateBtn');
      if (analyzeBtn) analyzeBtn.disabled = false;
      if (restructureBtn) restructureBtn.disabled = false;
      if (generateBtn) generateBtn.disabled = false;

      // Store for app
      if (window.APP) {
        APP.setDocumentText(mergedText, uploadedFiles, { sessionId, sessionToken });
      }

      setLoadingProgress(80);
      setLoadingMsg('Analyzing research structure...');

      // Auto-run structure analysis
      setTimeout(async () => {
        try {
          if (window.APP) await APP.runStructureAnalysis();
        } catch (e) { /* non-fatal */ }
        hideLoading();
      }, 800);

    } catch (err) {
      hideLoading();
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
      card.innerHTML = `
        <div class="uploaded-file-icon">${getFileIcon(f.filename)}</div>
        <div class="uploaded-file-info">
          <div class="uploaded-file-name">${escapeHtml(f.filename)}</div>
          <div class="uploaded-file-meta">${ok ? `${escapeHtml((f.type || 'FILE').toUpperCase())} · ${(f.word_count || 0).toLocaleString()} words · ${f.pages || 1} page(s)` : escapeHtml(f.error || 'Error processing')}</div>
        </div>
        <div class="uploaded-file-status ${ok ? 'status-ok' : 'status-err'}">${ok ? 'OK' : 'ERR'}</div>`;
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
  function getSession() { return { sessionId, sessionToken }; }

  return { init, handleFiles, getMergedText, getFiles, getSession };
})();
window.UPLOAD = UPLOAD;
