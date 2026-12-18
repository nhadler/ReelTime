/**
 * @fileoverview Select All checkboxes for lists of checkboxes.
 *
 * A checkbox with data-select-all="name" ticks or clears every enabled
 * checkbox named `name` in its form, and shows mixed when only some are
 * ticked. Used by the conform page's cues on older picture.
 */

/**
 * @param {!HTMLFormElement} form
 * @param {string} name
 * @return {!Array<!HTMLInputElement>}
 */
function boxesFor(form, name) {
  return [...form.querySelectorAll('input[type=checkbox]')].filter(
    (box) => box.name === name && !box.disabled,
  );
}

document.addEventListener('change', (event) => {
  const target = event.target;
  if (!(target instanceof HTMLInputElement) || !target.form) {
    return;
  }
  if (target.dataset.selectAll) {
    for (const box of boxesFor(target.form, target.dataset.selectAll)) {
      box.checked = target.checked;
    }
    target.indeterminate = false;
    return;
  }
  const all = target.form.querySelector(
    `[data-select-all="${CSS.escape(target.name)}"]`,
  );
  if (all) {
    const boxes = boxesFor(target.form, all.dataset.selectAll);
    const ticked = boxes.filter((box) => box.checked).length;
    all.checked = ticked === boxes.length;
    all.indeterminate = ticked > 0 && ticked < boxes.length;
  }
});

function showImportSelection(form) {
  const summary = form.querySelector('[data-import-summary]');
  if (!summary) {
    return;
  }
  const rows = boxesFor(form, 'include').filter((box) => box.checked);
  const added = rows.filter((box) => box.dataset.action === 'new').length;
  const changes = [`Import ${added} new`, `update ${rows.length - added}`];
  const missing = form.querySelector('[name=missing]:checked');
  if (missing && missing.value !== 'leave') {
    const count = boxesFor(form, 'missing_ids').filter(
      (box) => box.checked,
    ).length;
    changes.push(
      `${missing.value === 'omit' ? 'omit' : 'deactivate'} ${count} missing`,
    );
  }
  summary.textContent = changes.join(', ');
}

document.addEventListener('click', (event) => {
  const button = event.target.closest('[data-import-select]');
  if (button) {
    const choice = button.dataset.importSelect;
    for (const box of boxesFor(button.form, 'include')) {
      box.checked = choice === 'all' || box.dataset.action === choice;
    }
    showImportSelection(button.form);
  }
});

document.addEventListener('change', (event) => {
  if (event.target.form?.matches('.import')) {
    showImportSelection(event.target.form);
  }
});

document.addEventListener('htmx:afterSwap', (event) => {
  if (event.target.id === 'import-preview') {
    showImportSelection(event.target.closest('form'));
  }
});
