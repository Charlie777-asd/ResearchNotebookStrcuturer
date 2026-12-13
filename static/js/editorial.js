/* Shared application chrome. Template images are first pages rendered by the PDF exporter. */
window.ResearchUI = (() => {
  const categories = {
    ieee: 'Papers', apa: 'Papers', acm: 'Papers', general: 'Papers',
    literature_review: 'Reviews', thesis: 'Reviews',
    technical_report: 'Reports', university_report: 'Reports', case_study: 'Reports',
    custom_blank: 'Blank',
  };

  function icon(name) {
    return `<svg class="ui-icon" aria-hidden="true"><use href="/static/images/ui.svg#${name}"/></svg>`;
  }

  function preview(template, eager = false) {
    const id = String(template.id).replace(/[^a-z0-9_]/g, '');
    return `<img class="paper-preview" src="/static/images/templates/${id}.webp" alt="" ${eager ? '' : 'loading="lazy"'} decoding="async">`;
  }

  function renderCategories(container, templates, selected, onSelect) {
    if (!container) return;
    const values = ['All', ...new Set(templates.map(template => categories[template.id]).filter(Boolean))];
    container.replaceChildren(...values.map(value => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = value;
      button.setAttribute('aria-pressed', String(value === selected));
      button.onclick = () => {
        onSelect(value);
        Array.from(container.children).find(child => child.textContent === value)?.focus();
      };
      return button;
    }));
  }

  document.addEventListener('keydown', event => {
    if (event.key !== 'Tab') return;
    const modal = Array.from(document.querySelectorAll('.modal-backdrop.open')).at(-1);
    if (!modal) return;
    const controls = Array.from(modal.querySelectorAll(
      'a[href], button, input, select, textarea, summary, [contenteditable="true"]',
    )).filter(control => !control.disabled && control.tabIndex >= 0 && control.getClientRects().length > 0);
    if (!controls.length) return;
    const first = controls[0];
    const last = controls.at(-1);
    const current = document.activeElement;
    if (!modal.contains(current) || (event.shiftKey ? current === first : current === last)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  });

  return { icon, preview, renderCategories, category: template => categories[template.id] || 'Papers' };
})();
