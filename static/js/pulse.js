/* Feedback is optional. No document or session data leaves the editor. */
(() => {
  const trigger = document.getElementById('feedbackFloat');
  const popup = document.getElementById('feedbackPopup');
  const form = document.getElementById('feedbackForm');
  const submit = form.querySelector('[type=submit]');
  const status = form.querySelector('[role=status]');
  const comment = form.elements.comment;
  trigger.onclick = () => {
    if (document.body.dataset.view === 'home') popup.showModal();
  };
  popup.querySelector('.feedback-close').onclick = () => popup.close();
  popup.onclose = () => {
    if (!submit.disabled) status.textContent = '';
    if (trigger.offsetWidth) trigger.focus({preventScroll: true});
  };
  comment.oninput = () => comment.setCustomValidity('');
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const data = new FormData(form);
    const payload = { name: data.get('name').trim(), rating: Number(data.get('rating')), comment: comment.value.trim() };
    if (payload.comment.length < 10) {
      comment.setCustomValidity('Please enter at least 10 characters, excluding surrounding spaces.');
      comment.reportValidity();
      return;
    }
    submit.disabled = true;
    status.textContent = 'Sending…';
    try {
      const response = await RESEARCH_WORKFLOW.request('/api/pulse/feedback', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify(payload), signal: AbortSignal.timeout(90000),
      });
      const result = await response.json();
      if (response.status === 201 && result.id) {
        form.reset();
        status.textContent = 'Thank you. Your feedback was saved privately.';
      } else {
        status.textContent = result.error || 'Feedback could not be confirmed. Please try again later.';
      }
    } catch {
      status.textContent = 'Feedback could not be confirmed. Please try again later.';
    } finally {
      submit.disabled = false;
    }
  };
})();
