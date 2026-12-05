const fields = ['invoice_number', 'invoice_date', 'supplier_name', 'customer_name', 'subtotal',
  'tax', 'total', 'currency', 'line_items'];
const itemFields = ['description', 'quantity', 'unit_price', 'amount'];
const title = (key) => key.replaceAll('_', ' ').replace(/^./, (c) => c.toUpperCase());
const pretty = (value) => value == null ? '—' : typeof value === 'object'
  ? (Array.isArray(value) ? `${value.length} rows` : JSON.stringify(value)) : String(value);
const size = (bytes) => bytes < 1024 ? `${bytes} B` : bytes < 1024 ** 2
  ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`;

function element(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else if (['value', 'checked', 'disabled', 'hidden'].includes(key)) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((child) => child != null));
  return node;
}

export function mountWorkspace(root) {
  const el = element;
  let token = sessionStorage.getItem('docledger-token') || '';
  const base = window.DOCLEDGER_API || '';
  const state = { docs: [], selected: null, offset: 0, more: false, work: false };
  let poll, searchTimer, listVersion = 0, detailVersion = 0, comparisonVersion = 0;
  let disposed = false;

  async function request(path, options = {}) {
    const response = await fetch(base + '/api' + path, {
      ...options,
      headers: { Authorization: `Bearer ${token}`, ...options.headers },
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }

  const notice = el('p', { class: 'notice', role: 'status', 'aria-live': 'polite' });
  function notify(text, error = false) {
    notice.textContent = text;
    notice.classList.toggle('error', error);
  }
  const tokenInput = el('input', { type: 'password', placeholder: 'Workspace access token',
    'aria-label': 'Workspace access token', autocomplete: 'current-password', required: '' });
  const auth = el('form', { class: 'auth', onsubmit: async (event) => {
    event.preventDefault();
    token = tokenInput.value.trim();
    sessionStorage.removeItem('docledger-token');
    state.offset = 0;
    state.selected = null;
    detailVersion++;
    comparisonVersion++;
    comparison.hidden = true;
    renderDetail();
    if (await refresh(true)) {
      sessionStorage.setItem('docledger-token', token);
      tokenInput.value = '';
      notify('Workspace connected.');
    } else {
      token = '';
    }
  } }, tokenInput, el('button', { class: 'button primary' }, 'Connect'));
  const search = el('input', { type: 'search', placeholder: 'Search filenames, invoice IDs, or text',
    'aria-label': 'Search documents', oninput: () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(resetSearch, 250);
    } });
  const mode = el('select', { 'aria-label': 'Search mode', onchange: resetSearch },
    el('option', { value: 'keyword' }, 'Keyword'), el('option', { value: 'semantic' }, 'Semantic'));
  const status = el('select', { 'aria-label': 'Processing status', onchange: resetSearch },
    ['','queued','processing','completed','failed'].map((name) => el('option', { value: name }, title(name || 'All statuses'))));
  function resetSearch() {
    state.offset = 0;
    refresh(true);
  }
  const rows = el('div', { class: 'rows', 'aria-label': 'Documents' });
  const counts = el('p', { class: 'muted list-count' });
  const prev = el('button', { class: 'button secondary', onclick: () => {
    state.offset = Math.max(0, state.offset - 50);
    refresh(true);
  } }, 'Previous');
  const next = el('button', { class: 'button secondary', onclick: () => {
    state.offset += 50;
    refresh(true);
  } }, 'Next');
  const detail = el('aside', { class: 'panel detail', 'aria-label': 'Document details' });
  const comparison = el('section', { class: 'comparison', hidden: true, 'aria-label': 'Comparison results' });
  const fileInput = el('input', { id: 'files', type: 'file', multiple: '', hidden: true,
    accept: '.pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv', onchange: () => {
      const files = [...fileInput.files];
      fileInput.value = '';
      upload(files);
    } });
  const pick = el('button', { class: 'button primary', onclick: () => fileInput.click() }, 'Choose files');
  const drop = el('div', { class: 'drop', ondragover: (event) => {
    event.preventDefault();
    drop.classList.add('over');
  }, ondragleave: () => drop.classList.remove('over'), ondrop: (event) => {
    event.preventDefault();
    drop.classList.remove('over');
    upload([...event.dataTransfer.files]);
  } }, el('span', { class: 'upload-symbol', 'aria-hidden': 'true' }, '↑'),
  el('div', {}, el('h2', {}, 'Add documents'),
    el('p', {}, 'Drop files here or browse. PDF, JPG, PNG, TIFF, XLSX, XLS and CSV.'),
    el('small', {}, 'Up to 100 MB per file.')), fileInput, pick);
  root.replaceChildren(
    el('header', { class: 'top' }, el('div', { class: 'shell top-inner' },
      el('div', { class: 'brand' }, el('span', { class: 'mark', 'aria-hidden': 'true' }, 'D'),
        el('span', {}, 'DocLedger')), auth)),
    el('main', { class: 'shell' },
      el('div', { class: 'intro' }, el('h1', {}, 'Document workspace'),
        el('p', {}, 'Extract invoice data, resolve validation findings, and compare source documents.')),
      drop, notice, comparison,
      el('div', { class: 'grid' },
        el('section', { class: 'panel collection', 'aria-label': 'Document collection' },
          el('div', { class: 'collection-head' }, el('h2', {}, 'Documents'), counts),
          el('div', { class: 'filters' }, search, mode, status), rows,
          el('div', { class: 'pager' }, prev, next)),
        detail)));

  function badge(doc) {
    const stage = doc.needs_review ? 'review' : doc.status;
    return el('span', { class: `badge ${stage}` },
      stage === 'review' ? 'Needs review' : title(stage));
  }

  function renderList() {
    counts.textContent = state.docs.length ? `${state.offset + 1}–${state.offset + state.docs.length}` : '';
    prev.disabled = !state.offset;
    next.disabled = !state.more;
    if (!state.docs.length) {
      rows.replaceChildren(el('div', { class: 'empty' },
        el('strong', {}, token ? 'No documents found' : 'Connect to view documents'),
        el('p', {}, token ? 'Upload a file or change the active filters.' : 'Enter your workspace token above.')));
      return;
    }
    rows.replaceChildren(...state.docs.map((doc) => {
      const row = el('button', { type: 'button', class: `row ${state.selected?.id === doc.id ? 'active' : ''}`,
        'aria-pressed': String(state.selected?.id === doc.id), onclick: () => select(doc.id) },
      el('span', { class: 'file-type', 'aria-hidden': 'true' }, doc.suffix.slice(1).toUpperCase()),
      el('span', { class: 'row-label' }, el('strong', {}, doc.name),
        el('small', {}, [doc.invoice_number, size(doc.size_bytes),
          doc.units_total && doc.status === 'processing' ? `${doc.units_done}/${doc.units_total}` : null].filter(Boolean).join(' · '))),
      badge(doc));
      return row;
    }));
  }

  async function refresh(explicit = false) {
    if (!token || disposed) return false;
    const version = ++listVersion;
    const params = new URLSearchParams({ q: search.value, mode: mode.value, status: status.value, offset: state.offset });
    try {
      const result = await request('/documents?' + params);
      if (version !== listVersion || disposed) return false;
      state.docs = result.documents;
      state.more = result.has_more;
      renderList();
      if (state.selected && ['queued','processing'].includes(state.selected.status)) select(state.selected.id, true);
      return true;
    } catch (error) {
      if (explicit && version === listVersion) notify(error.message, true);
      return false;
    }
  }

  async function upload(files) {
    if (!files.length) return;
    if (!token) return notify('Connect to the workspace before uploading.', true);
    if (state.work) return notify('An upload is already in progress.', true);
    state.work = true;
    pick.disabled = true;
    const failures = [];
    let queued = 0;
    try {
      for (const [index, file] of files.entries()) {
        notify(`Uploading ${index + 1} of ${files.length} · ${file.name}`);
        try {
          await request('/documents?name=' + encodeURIComponent(file.name), {
            method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
          });
          queued++;
        } catch (error) {
          failures.push(`${file.name} · ${error.message}`);
        }
      }
      state.offset = 0;
      await refresh();
      notify(`${queued} queued.${failures.length ? ' ' + failures.join(' / ') : ''}`, !!failures.length);
    } finally {
      state.work = false;
      pick.disabled = false;
    }
  }

  async function select(id, background = false) {
    const version = ++detailVersion;
    if (!background) {
      comparisonVersion++;
      comparison.hidden = true;
    }
    try {
      const doc = await request('/documents/' + id);
      if (disposed || version !== detailVersion) return;
      state.selected = doc;
      renderList();
      renderDetail();
    } catch (error) {
      if (version === detailVersion && !background) notify(error.message, true);
    }
  }

  function itemTable(items) {
    if (!items.length) return el('p', { class: 'muted' }, 'No line items extracted.');
    return el('div', { class: 'table-wrap' }, el('table', {},
      el('thead', {}, el('tr', {}, itemFields.map((field) => el('th', { scope: 'col' }, title(field))))),
      el('tbody', {}, items.map((item) => el('tr', {}, itemFields.map((field) => el('td', {}, pretty(item[field]))))))));
  }

  function editor(doc) {
    const inputs = Object.fromEntries(fields.slice(0, -1).map((field) => [
      field, el('input', { value: doc.result[field] ?? '', 'aria-label': title(field),
        ...( ['subtotal','tax','total'].includes(field) ? { inputmode: 'decimal' } : {} ) }),
    ]));
    const itemRows = el('div', { class: 'edit-items' });
    function add(item = {}) {
      const controls = itemFields.map((field) => el('input', { value: item[field] ?? '',
        placeholder: title(field), 'aria-label': `Line item ${title(field).toLowerCase()}` }));
      const row = el('div', { class: 'edit-row' }, controls, el('button',
        { type: 'button', class: 'button secondary', 'aria-label': 'Remove line item', onclick: () => row.remove() }, '×'));
      itemRows.append(row);
    }
    doc.result.line_items.forEach(add);
    const submit = el('button', { class: 'button primary' }, 'Save corrections');
    return el('form', { class: 'editor', onsubmit: async (event) => {
      event.preventDefault();
      submit.disabled = true;
      const result = {};
      for (const [field, input] of Object.entries(inputs)) {
        const previous = doc.result[field] == null ? '' : String(doc.result[field]);
        if (input.value.trim() !== previous) result[field] = input.value.trim() || null;
      }
      const lineItems = [...itemRows.children].map((row) => Object.fromEntries(
        [...row.querySelectorAll('input')].map((input, index) => [itemFields[index], input.value.trim()])));
      const previous = doc.result.line_items.map((row) => Object.fromEntries(itemFields.map((field) =>
        [field, row[field] == null ? '' : String(row[field])])));
      if (JSON.stringify(lineItems) !== JSON.stringify(previous)) result.line_items = lineItems;
      if (!Object.keys(result).length) {
        notify('No values changed.');
        submit.disabled = false;
        return;
      }
      try {
        await request('/documents/' + doc.id, { method: 'PATCH',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ revision: doc.revision, result }) });
        if (state.selected?.id === doc.id) await select(doc.id);
        await refresh();
        notify('Corrections saved and validation rerun.');
      } catch (error) {
        notify(error.message, true);
        submit.disabled = false;
      }
    } }, el('div', { class: 'kv' }, Object.entries(inputs).map(([field, input]) =>
      el('label', {}, el('span', {}, title(field)), input))),
    el('h3', {}, 'Line items'), itemRows,
    el('div', { class: 'actions' }, el('button', { type: 'button', class: 'button secondary', onclick: () => add() },
      'Add line'), submit));
  }

  function compareWidget(doc) {
    const selectBox = el('select', { 'aria-label': 'Comparison document', required: '' },
      el('option', { value: '' }, 'Choose a completed document'));
    const copy = el('code', {}, doc.id);
    return el('details', {}, el('summary', {}, 'Compare documents'),
      el('p', { class: 'muted' }, 'Select a result from the current list or paste its document ID.'),
      el('p', { class: 'muted' }, 'This document ID ', copy),
      (() => {
        for (const candidate of state.docs.filter((item) => item.id !== doc.id && item.status === 'completed')) {
          selectBox.append(el('option', { value: candidate.id }, candidate.name));
        }
        const other = el('input', { placeholder: 'Other document ID', 'aria-label': 'Other document ID' });
        selectBox.required = false;
        return el('form', { class: 'compare-form', onsubmit: async (event) => {
          event.preventDefault();
          const version = ++comparisonVersion;
          const target = other.value.trim() || selectBox.value;
          if (!target) return notify('Choose a comparison document.', true);
          try {
            const result = await request('/compare?' + new URLSearchParams({ left: doc.id, right: target }));
            if (version !== comparisonVersion) return;
            comparison.hidden = false;
            comparison.replaceChildren(el('div', { class: 'collection-head' },
              el('h2', {}, 'Cross-verification'), el('button', { class: 'button secondary', onclick: () => {
                comparison.hidden = true;
              } }, 'Close')),
              el('div', { class: 'table-wrap' }, el('table', {},
                el('thead', {}, el('tr', {}, ['Field','Current document','Comparison document','Finding'].map(
                  (text) => el('th', { scope: 'col' }, text)))),
                el('tbody', {}, result.fields.map((row) => el('tr', {}, el('td', {}, title(row.field)),
                  el('td', {}, pretty(row.left)), el('td', {}, pretty(row.right)), el('td', {}, title(row.status))))))));
            comparison.scrollIntoView({ block: 'nearest' });
          } catch (error) {
            if (version === comparisonVersion) notify(error.message, true);
          }
        } }, selectBox, other, el('button', { class: 'button primary' }, 'Run comparison'));
      })());
  }

  function renderDetail() {
    const doc = state.selected;
    if (!doc) {
      detail.replaceChildren(el('div', { class: 'empty' }, el('strong', {}, 'Select a document'),
        el('p', {}, 'Review extracted fields, processing history, and source text here.')));
      return;
    }
    const content = [el('div', { class: 'detail-head' }, badge(doc), el('h2', {}, doc.name),
      el('p', { class: 'muted' }, [size(doc.size_bytes), doc.duration_ms == null ? null : `${(doc.duration_ms / 1000).toFixed(2)} s`,
        doc.engine ? `Engine: ${doc.engine}` : null].filter(Boolean).join(' · ')))];
    if (doc.status === 'failed') {
      content.push(el('p', { class: 'finding' }, doc.error), el('button', { class: 'button secondary',
        onclick: async () => {
          try {
            await request('/documents/' + doc.id + '/retry', { method: 'POST' });
            await select(doc.id);
            await refresh();
            notify('Job queued again.');
          } catch (error) { notify(error.message, true); }
        } }, 'Retry processing'));
    } else if (doc.status !== 'completed') {
      content.push(el('p', {}, doc.units_total
        ? `${doc.units_done} / ${doc.units_total} pages, sheets or frames read` : 'Waiting for document processing.'));
      if (doc.units_total) content.push(el('progress', { max: doc.units_total, value: doc.units_done, 'aria-label': 'Units read' }));
    } else {
      if (doc.issues.length) content.push(el('div', { class: 'finding' }, el('h3', {}, 'Validation findings'),
        el('ul', {}, doc.issues.map((issue) => el('li', {}, issue))),
        doc.duplicates.map((match) => el('button', { class: 'button secondary', onclick: () => select(match.id) }, match.name))));
      content.push(el('h3', {}, 'Extracted fields'), el('dl', { class: 'kv' },
        fields.slice(0, -1).map((field) => el('div', {}, el('dt', {}, title(field)), el('dd', {}, pretty(doc.result[field]))))),
      el('details', {}, el('summary', {}, `Line items (${doc.result.line_items.length})`), itemTable(doc.result.line_items)),
      el('details', {}, el('summary', {}, 'Correct extracted values'), editor(doc)),
      compareWidget(doc),
      el('details', {}, el('summary', {}, 'Source text preview'),
        doc.text_truncated ? el('p', { class: 'muted' }, 'Showing the first 40,000 characters.') : null,
        el('pre', {}, doc.text_preview)));
    }
    content.push(el('details', {}, el('summary', {}, 'Processing history'),
      el('ul', { class: 'timeline' }, doc.history.map((event) => el('li', {}, el('strong', {}, title(event.action)),
        ' · ', event.message, el('small', {}, new Date(event.created_at).toLocaleString()))))));
    detail.replaceChildren(...content);
  }
  renderList();
  renderDetail();
  if (token) refresh(true);
  poll = setInterval(refresh, 2500);
  return () => { disposed = true; clearInterval(poll); clearTimeout(searchTimer); };
}

