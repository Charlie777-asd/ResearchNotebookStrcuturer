(() => {
  const dialog = document.getElementById('experimentRecords');
  const contents = document.getElementById('experimentContents');
  const status = document.getElementById('experimentStatus');
  const versions = document.getElementById('experimentVersion');
  const extractButton = document.getElementById('extractExperiments');
  const reportButton = document.getElementById('downloadReproducibility');
  const fields = ['hypothesis', 'procedure', 'parameters', 'results', 'conclusions'];
  let state;
  let previous;
  let pair;
  let pending;
  let epoch = 0;

  function element(tag, text, className) {
    const result = document.createElement(tag);
    if (text) result.textContent = text;
    if (className) result.className = className;
    return result;
  }

  function button(text, click, style = 'ghost') {
    const result = element('button', text, 'btn btn-' + style + ' btn-xs');
    result.type = 'button';
    result.onclick = click;
    return result;
  }

  const title = value => value.charAt(0).toUpperCase() + value.slice(1);
  const valueText = item => item.value + (item.unit ? ' ' + item.unit : '') +
    (item.phase !== 'unspecified' ? ' · ' + item.phase : '');

  function setBusy(value) {
    extractButton.disabled = value;
    reportButton.disabled = value || !state?.experiments.length;
    versions.disabled = value || !state?.experiments.length;
    contents.setAttribute('aria-busy', String(value));
  }

  async function send(operation, body, signal) {
    const response = await RESEARCH_WORKFLOW.request('/api/experiment-records/' + operation, {
      method:'POST', signal, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'The experiment records service is unavailable.');
    return result;
  }

  async function work(message, operation) {
    if (pending) return;
    const controller = new AbortController();
    const generation = epoch;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(25000)]);
    pending = controller;
    status.textContent = message;
    setBusy(true);
    try {
      const result = await operation(signal);
      return generation === epoch ? result : undefined;
    } catch (error) {
      if (generation === epoch) status.textContent = signal.aborted ?
        'Experiment records took too long to load. Try again.' : error.message;
    } finally {
      if (pending === controller) {
        pending = null;
        setBusy(false);
      }
    }
  }

  function evidenceList(entries, label = 'Evidence Inspector') {
    if (!entries?.length) return null;
    const disclosure = element('details');
    disclosure.append(element('summary', label + ' (' + entries.length + ')'));
    for (const ref of entries) {
      const row = element('div', '', 'experiment-evidence');
      const location = [ref.filename, 'Source ' + ref.source_id, 'Block ' + ref.block_id,
        ref.page && 'Page ' + ref.page, ref.passage, ref.table_cell && 'Table cell ' + ref.table_cell.join(', ')].filter(Boolean);
      row.append(element('p', location.join(' · ')), element('blockquote', ref.excerpt));
      row.append(element('small', [ref.method || 'Original passage', 'Review: ' + ref.source_status, ref.reason].filter(Boolean).join(' · ')));
      row.append(button('Open in Source Compare', () => {
        dialog.close();
        WorkspaceModes.openSource(ref.filename, ref.page, ref.region);
      }));
      disclosure.append(row);
    }
    return disclosure;
  }

  function editForm(record, run, field, item, section) {
    const modifier = element('form', '', 'experiment-edit');
    modifier.setAttribute('aria-label', 'Edit ' + field);
    const name = element('input'); name.type = 'text'; name.maxLength = 80; name.required = true;
    name.value = item?.name || field;
    const value = element('textarea'); value.rows = 2; value.maxLength = 4000; value.required = true;
    value.value = item?.value || '';
    const unit = element('input'); unit.type = 'text'; unit.maxLength = 50; unit.value = item?.unit || '';
    for (const [label, input] of [['Name', name], ['Value', value], ['Unit', unit]]) {
      const wrapper = element('label', label);
      input.className = 'input';
      wrapper.append(input);
      modifier.append(wrapper);
    }
    const save = element('button', 'Save manual value', 'btn btn-primary btn-xs');
    save.type = 'submit';
    modifier.append(save, button('Cancel', () => modifier.remove()));
    modifier.onsubmit = async event => {
      event.preventDefault();
      if (!value.value.trim() || !name.value.trim()) return;
      const coordinate = [record.id, run.id, field].join(':');
      const trail = state.edits[coordinate] || [];
      if (trail.length >= 100) {
        status.textContent = 'This field has reached its revision limit. Save the current report before creating a fresh record.';
        return;
      }
      const entry = { target:item?.id || crypto.randomUUID(), name:name.value.trim(), value:value.value.trim(),
        unit:unit.value.trim(), at:new Date().toISOString(), basis:item?.prior_evidence || item?.evidence || [] };
      state = { ...state, edits:{...state.edits, [coordinate]:[...trail, entry]} };
      modifier.remove();
      const saved = await persist();
      await refresh();
      if (!saved) status.textContent = 'Changes are open in memory. Use the workspace save command to retry.';
    };
    section.querySelector('.experiment-edit')?.remove();
    section.append(modifier);
    value.focus();
  }

  async function persist() {
    window.CASUAL_DOCS?.markResearchChanged();
    VERSIONS.markDirty();
    return VERSIONS.autosave({force:true});
  }

  function comparisonPanel(comparison) {
    const details = element('details');
    details.append(element('summary', (comparison.kind === 'version' ? 'Saved version · ' : 'Runs · ') +
      comparison.from + ' → ' + comparison.to));
    if (!comparison.changes.length) details.append(element('p', 'Neither record has comparable values.'));
    const list = element('ul');
    for (const change of comparison.changes) {
      const before = change.before.map(valueText).join('; ') || 'Unspecified';
      const after = change.after.map(valueText).join('; ') || 'Unspecified';
      list.append(element('li', title(change.status) + ' · ' + change.name + ' · ' + before + ' → ' + after));
    }
    details.append(list);
    return details;
  }

  function render(review) {
    contents.replaceChildren();
    if (!state?.experiments.length) {
      contents.append(element('p', 'No experiment records yet. Organize original notes and use Extract from originals.'));
      return;
    }
    for (const record of state.experiments) {
      const article = element('article', '', 'experiment-card');
      article.append(element('h3', record.label), element('small', 'Experiment ID ' + record.id));
      const identity = evidenceList(record.identity, 'Experiment identity');
      if (identity) article.append(identity);
      const identified = record.runs.filter(run => run.identified);
      if (identified.length > 2) {
        const selectRun = label => {
          const labelEl = element('label', label);
          const select = element('select'); select.className = 'input';
          select.append(...identified.map(run => new Option(run.label, run.id)));
          labelEl.append(select);
          return [labelEl, select];
        };
        const [leftLabel, left] = selectRun('Earlier run');
        const [rightLabel, right] = selectRun('Later run');
        right.selectedIndex = identified.length - 1;
        const options = element('div', '', 'experiment-actions');
        options.append(leftLabel, rightLabel, button('Compare runs', () => {
          if (left.value === right.value) { status.textContent = 'Choose two different runs.'; return; }
          pair = {experiment_id:record.id, left:left.value, right:right.value};
          void refresh();
        }));
        article.append(options);
      }
      for (const run of record.runs) {
        const item = element('details', '', 'experiment-run');
        item.open = true;
        item.append(element('summary', run.label + (run.phase === 'unspecified' ? '' : ' · ' + run.phase)),
          element('small', 'Run ID ' + run.id));
        const identity = evidenceList(run.identity, 'Run identity');
        if (identity) item.append(identity);
        const reports = review.runs[run.id];
        for (const field of fields) {
          const region = element('section', '', 'experiment-field');
          region.append(element('h4', title(field)));
          const entries = reports.fields[field];
          if (!entries.length) region.append(element('p', 'Unspecified'));
          for (const candidate of entries) {
            const block = element('div');
            block.append(element('p', (['parameters','results'].includes(field) ? candidate.name + ' · ' : '') +
              valueText(candidate) + ' · ' + title(candidate.origin)));
            block.append(element('small', candidate.validation));
            for (const [refs, name] of [[candidate.evidence,'Evidence Inspector'], [candidate.prior_evidence,'Evidence for the prior value']]) {
              const disclosure = evidenceList(refs, name);
              if (disclosure) block.append(disclosure);
            }
            if (candidate.revision_history?.length) {
              const history = element('details');
              history.append(element('summary', 'Manual revision history'));
              const list = element('ol');
              for (const entry of candidate.revision_history) list.append(element('li', entry.at + ' · ' + entry.value + ' ' + entry.unit));
              history.append(list);
              block.append(history);
            }
            block.append(button('Edit ' + (candidate.name || field), () => editForm(record, run, field, candidate, region)));
            region.append(block);
          }
          if (!entries.length || ['parameters','results'].includes(field))
            region.append(button('Add ' + field, () => editForm(record, run, field, null, region)));
          item.append(region);
        }
        const validation = element('section', '', 'experiment-validation');
        validation.append(element('h4', 'Validation'), element('p',
          reports.complete_fields + '/5 fields supplied. Completeness measures documentation. Scientific validity requires review.'));
        for (const missing of reports.missing)
          validation.append(element('p', title(missing.field) + ' · ' + missing.prompt));
        for (const conflict of reports.conflicts) {
          validation.append(element('p', 'Unresolved conflict · ' + conflict.name + ' · ' +
            conflict.candidates.map(valueText).join(' / ')));
          const linked = evidenceList(conflict.candidates.flatMap(entry => entry.evidence), 'Conflicting source excerpts');
          if (linked) validation.append(linked);
        }
        for (const kind of ['ambiguous','unsupported']) {
          const linked = evidenceList(reports[kind], title(kind) + ' source passages');
          if (linked) validation.append(linked);
        }
        item.append(validation);
        article.append(item);
      }
      const evolution = review.comparisons.filter(comparison => comparison.experiment_id === record.id);
      if (evolution.length) {
        article.append(element('h4', 'Experiment evolution'));
        for (const comparison of evolution) article.append(comparisonPanel(comparison));
      }
      contents.append(article);
    }
  }

  async function refresh(report = false) {
    if (!state?.experiments.length) { render({}); setBusy(false); return; }
    await work(report ? 'Preparing reproducibility report…' : 'Checking evidence and record changes…', async signal => {
      const reviewed = await send('review', { snapshot:state, previous, pair, report }, signal);
      signal.throwIfAborted();
      if (report) EXPORT.downloadText(reviewed.report, 'STRUCTURA-reproducibility.txt');
      else render(reviewed);
      status.textContent = report ? 'Report downloaded.' : 'Experiment records ready.';
    });
  }

  extractButton.onclick = async () => {
    const workspace = APP.getWorkspaceState({includeHTML:false});
    if (!workspace.blocks.length) {
      status.textContent = 'No source passages available. Prepare or add original research notes first.';
      return;
    }
    if (state?.experiments.length && !confirm('Refresh records from current originals? Manual revision history will be kept.')) return;
    const result = await work('Extracting source-linked experiment records…', signal => {
      const blocks = workspace.blocks.map(({id, text, filename, source_index, page, source_location, status,
        content_type, assigned_section, detected_heading, evidence_role, table_cells, metadata}) => ({
        id, text, filename, source_index, page, source_location, status, content_type, assigned_section,
        detected_heading, evidence_role, table_cells, metadata:{bbox:metadata?.bbox, source_rects:metadata?.source_rects,
          table_cells:metadata?.table_cells},
      }));
      return send('extract', {blocks, assignments:workspace.assignments}, signal);
    });
    if (!result) return;
    state = {...result, edits:state?.edits || {}};
    previous = pair = undefined;
    const saved = await persist();
    await refresh();
    if (!saved) status.textContent = 'Records are open in memory. Use the workspace save command to retry.';
    else if (!state.experiments.length) status.textContent = 'No experiment fields could be linked to these original notes.';
  };

  versions.onchange = async () => {
    previous = undefined;
    const option = versions.selectedOptions[0];
    const generation = epoch;
    if (option?.value) {
      try {
        const record = VERSIONS.getVersions().find(item => item.id === option.value);
        const result = await CASUAL_DOCS.readSavedResearch(record?.nativeKey);
        if (generation !== epoch || versions.value !== option.value) return;
        previous = result?.experimentRecords;
        if (!previous?.experiments?.length) { status.textContent = 'That version has no experiment records.'; return; }
      } catch { status.textContent = 'Could not read the saved record version.'; return; }
    }
    await refresh();
  };

  reportButton.onclick = () => refresh(true);
  dialog.addEventListener('close', () => {
    epoch++;
    pending?.abort();
    pending = null;
  });
  window.EXPERIMENT_RECORDS = {
    async open() {
      if (!window.CASUAL_DOCS?.isActive()) {
        showToast('Open a manuscript before reviewing experiment records.', 'warning');
        return;
      }
      previous = pair = undefined;
      versions.replaceChildren(new Option('Current records', ''));
      contents.replaceChildren();
      status.textContent = 'Opening experiment records…';
      dialog.showModal();
      const generation = epoch;
      await VERSIONS.loadVersionsCache();
      if (generation !== epoch || !dialog.open) return;
      versions.append(...VERSIONS.getVersions().filter(item => item.nativeKey)
        .map(item => new Option(item.name, item.id)));
      status.textContent = '';
      setBusy(false);
      void refresh();
    },
    snapshot: () => state,
    restore(next) {
      if (next === state) return;
      epoch++;
      pending?.abort();
      pending = null;
      state = next?.experiments ? next : undefined;
      previous = pair = undefined;
      if (dialog.open) dialog.close();
    },
  };
})();
