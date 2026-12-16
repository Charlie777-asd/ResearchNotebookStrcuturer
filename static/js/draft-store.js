/* Shared by the desk and editor. Keep the schema in sync with casual-docs/editor.mjs. */
window.DraftStore = (() => {
  const PROJECTS = 'researchai_projects';
  const VERSIONS = 'researchai_versions';
  const LIMIT = 5;
  let database;
  let queue = Promise.resolve();

  function open() {
    return database ??= new Promise((resolve, reject) => {
      const request = indexedDB.open('researchai_native_documents', 2);
      request.onupgradeneeded = () => {
        const db = request.result;
        for (const name of ['projects', 'versions', 'docx']) {
          if (!db.objectStoreNames.contains(name)) db.createObjectStore(name, name === 'docx' ? {} : { keyPath: 'id' });
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    }).catch(error => { database = undefined; throw error; });
  }

  function result(request) {
    return new Promise((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }

  function unique(rows) {
    const ids = new Set();
    return rows.filter(row => row?.id != null).sort((a,b) => (b.timestamp || 0) - (a.timestamp || 0))
      .filter(row => {
        const id = String(row.id);
        if (ids.has(id)) return false;
        ids.add(id);
        return true;
      });
  }

  // Store full structured clones, including binary packages, before changing any legacy library.
  async function archive(db, projects, versions) {
    const keys = [...new Set([...projects, ...versions].map(row => row.nativeKey).filter(Boolean))];
    const store = db.transaction('docx').objectStore('docx');
    const packages = await Promise.all(keys.map(async key => [key, await result(store.get(key))]));
    const originals = await Promise.all(projects.map(async row =>
      [row.id, await RESEARCH_WORKFLOW.readOriginals(row.id)]));
    await RESEARCH_WORKFLOW.backupLibrary({projects, versions, packages, originals});
  }

  // Abort the IDB transaction on quota errors. If IDB itself aborts, restore both mirrors.
  function commit(db, before, projects, versions, obsolete, nativeRows, savedPackages) {
    const after = [JSON.stringify(projects), JSON.stringify(versions.map(({id, name, projectId, timestamp}) =>
      ({id, name, projectId, timestamp})))];
    const keys = [PROJECTS, VERSIONS];
    const changed = [];
    return new Promise((resolve, reject) => {
      const tx = db.transaction(['projects', 'versions', 'docx'], 'readwrite');
      tx.oncomplete = resolve;
      tx.onabort = () => {
        try {
          for (const i of changed) {
            if (before[i] === null) localStorage.removeItem(keys[i]);
            else localStorage.setItem(keys[i], before[i]);
          }
        } finally { reject(tx.error || new Error('Could not save local documents')); }
      };
      try {
        for (const [name, rows] of [['projects', projects], ['versions', versions]]) {
          const store = tx.objectStore(name);
          const keep = new Set(rows.map(row => row.id));
          for (const old of nativeRows[name]) if (!keep.has(old.id)) store.delete(old.id);
          for (const row of rows) if (!nativeRows[name].includes(row)) store.put(row);
        }
        const packages = tx.objectStore('docx');
        const referenced = new Set([...projects, ...versions].map(row => row.nativeKey));
        for (const [key, value] of savedPackages) if (value && referenced.has(key)) packages.put(value, key);
        for (const row of obsolete) {
          if (row.nativeKey && !referenced.has(row.nativeKey)) packages.delete(row.nativeKey);
        }
        for (const i of [0, 1]) {
          if (after[i] === before[i]) continue;
          localStorage.setItem(keys[i], after[i]);
          changed.push(i);
        }
      } catch { tx.abort(); }
    });
  }

  async function update({item, version, remove, restore, valid} = {}) {
    const db = await open();
    const tx = db.transaction(['projects', 'versions']);
    const [documents, snapshots] = await Promise.all(['projects', 'versions'].map(
      name => result(tx.objectStore(name).getAll())));
    const before = [localStorage.getItem(PROJECTS), localStorage.getItem(VERSIONS)];
    const [legacy, history] = before.map(raw => JSON.parse(raw || '[]'));
    if (!Array.isArray(legacy) || !Array.isArray(history)) throw new Error('Invalid local library');
    const all = unique([...documents, ...legacy]);
    const past = unique([...snapshots, ...history]);
    let savedPackages = [];
    let savedVersions = [];
    if (all.length > LIMIT) await archive(db, all, past);
    if (restore != null) {
      const backup = await RESEARCH_WORKFLOW.backupLibrary();
      const old = backup.projects.find(row => row.id === restore);
      if (!old || all.some(row => row.id === restore)) throw new Error('Draft already present or missing');
      item = {...old, timestamp: Date.now(), updated: new Date().toLocaleDateString()};
      savedPackages = backup.packages;
      savedVersions = backup.versions.filter(row => row.projectId === restore);
      const originals = new Map(backup.originals).get(restore);
      if (originals?.length) await RESEARCH_WORKFLOW.addOriginals(restore, originals);
    }
    // Keep rapid saves ordered even when the clock returns the same millisecond.
    if (item) item.timestamp = Math.max(item.timestamp || Date.now(), (Number(all[0]?.timestamp) || 0) + 1);
    const ordered = item ? [item, ...all.filter(row => String(row.id) !== String(item.id))] : all;
    const projects = ordered.filter(row => row.id !== remove).slice(0, LIMIT);
    const retained = new Set(projects.map(row => String(row.id)));
    const removed = new Set(all.filter(row => !retained.has(String(row.id))).map(row => String(row.id)));
    const versions = unique([version, ...savedVersions, ...past]).filter(row => !removed.has(String(row.projectId)));
    const obsolete = [...documents, ...legacy, ...snapshots, ...history];
    if (valid && !valid()) return null;
    if (item || version || removed.size || before[0] !== JSON.stringify(projects) ||
        projects.length !== documents.length || versions.length !== snapshots.length) {
      await commit(db, before, projects, versions, obsolete, {projects:documents, versions:snapshots}, savedPackages);
      // Originals belong to a separate database. Never touch the tab's unsaved review or upload.
      for (const id of removed) {
        try { await RESEARCH_WORKFLOW.removeOriginals(id); }
        catch { window.showToast?.('Draft saved, but an older source file could not be removed.', 'warning'); }
      }
    }
    return {projects, versions};
  }

  function run(options) {
    const task = () => update(options);
    if (navigator.locks) return navigator.locks.request('structura-local-library', task);
    queue = queue.catch(() => {}).then(task);
    return queue;
  }
  return {run, limit: LIMIT};
})();
