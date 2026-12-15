import { element, table } from './dom.js';
import { createRelationshipGraph, relationKey } from './relationship-graph.js';
import { compareSnapshots } from './snapshot-diff.js';

const $ = id => document.getElementById(id);
const state = { connection: '', snapshot: null, tab: 'relations', selected: null, loading: false };
const qualified = (schema, name) => `${schema}.${name}`;
const count = (number, noun) => `${number.toLocaleString()} ${noun}${number === 1 ? '' : 's'}`;
const graph = createRelationshipGraph($('graph-panel'), {
  onFocus: id => { state.selected = id; },
  onSuggest: (source, schema) => post('join-suggestions', { connection: state.connection, source, schema })
});

function showStatus(id, message, isError = false) {
  const node = $(id);
  node.textContent = message;
  node.hidden = !message;
  node.classList.toggle('error', isError);
}

function section(parent, label, ...children) {
  if (!children.length) return;
  const group = element('section', null, 'detail-section');
  group.append(element('h4', label), ...children);
  parent.append(group);
}

function entry(title, subtitle, ...contents) {
  const node = element('details', null, 'object-entry');
  const heading = element('summary');
  heading.append(element('strong', title), element('span', subtitle, 'muted'));
  node.append(heading, ...contents);
  return node;
}

function withinSchema(objects) {
  const filter = $('schema-filter').value;
  return filter ? objects.filter(object => object.schema === filter) : objects;
}

async function post(path, value) {
  const response = await fetch(`/api/${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

async function loadSchema(connection) {
  if (state.loading) return;
  state.loading = true;
  $('connect').disabled = true;
  $('database').disabled = true;
  showStatus('connection-status', 'Reading the catalog and sampling JSON columns…');
  try {
    const { snapshot, databases } = await post('schema', { connection });
    state.connection = connection;
    state.snapshot = snapshot;
    state.selected = null;
    $('workspace').hidden = false;
    $('connection').value = '';
    $('connection').type = 'password';
    $('secret-toggle').textContent = 'Show';
    $('secret-toggle').setAttribute('aria-pressed', 'false');
    $('database').replaceChildren(...databases.map(name => new Option(name, name)));
    $('database').value = snapshot.database;
    $('database-title').textContent = snapshot.database;
    $('database-summary').textContent = [count(snapshot.schemas.length, 'schema'),
      count(snapshot.relations.length, 'relation'), count(snapshot.interfaces.length, 'observed interface')].join(' · ');
    $('empty-database').hidden = Boolean(snapshot.relations.length);
    $('empty-database').textContent = databases.length > 1
      ? 'This database has no user tables or views. Select another database from the picker above.'
      : 'This database has no user tables or views.';
    $('schema-filter').replaceChildren(new Option('All schemas', ''), ...snapshot.schemas.map(name => new Option(name, name)));
    $('relation-search').value = '';
    $('baseline').value = '';
    $('comparison').replaceChildren();
    $('query-results').replaceChildren();
    $('draft').hidden = true;
    $('sql').value = '';
    $('run').disabled = false;
    $('generate').disabled = !state.textToSql;
    showStatus('query-status', '');
    showStatus('connection-status', `Connected to ${snapshot.database}`);
    renderPanel();
  } catch (error) {
    if (state.snapshot) $('database').value = state.snapshot.database;
    showStatus('connection-status', error.message, true);
  } finally {
    state.loading = false;
    $('connect').disabled = false;
    $('database').disabled = false;
  }
}

function renderRelations() {
  const needle = $('relation-search').value.trim().toLowerCase();
  const visible = withinSchema(state.snapshot.relations).filter(relation =>
    qualified(relation.schema, relation.name).toLowerCase().includes(needle) ||
    relation.columns.some(column => column.name.toLowerCase().includes(needle)));
  const list = $('relation-list');
  list.replaceChildren();
  const relation = visible.find(item => relationKey(item) === state.selected) ?? visible[0];
  state.selected = relation ? relationKey(relation) : null;
  for (const item of visible) {
    const control = element('button', null, 'relation-option');
    control.type = 'button';
    control.dataset.relation = relationKey(item);
    control.setAttribute('aria-pressed', String(item === relation));
    control.append(element('strong', item.name), element('span', `${item.schema} · ${item.kind}`));
    list.append(control);
  }
  renderRelation(relation);
}

function renderRelation(relation) {
  const detail = $('relation-detail');
  detail.replaceChildren();
  if (!relation) {
    detail.append(element('p', 'No matching tables or views.', 'muted'));
    return;
  }
  detail.append(element('p', `${relation.schema} · ${relation.kind}`, 'object-kind'), element('h3', relation.name));
  if (relation.comment) detail.append(element('p', relation.comment, 'muted'));
  section(detail, `Columns (${relation.columns.length})`, table(['Name', 'Type', 'Nullable', 'Default or expression'],
    relation.columns.map(column => [element('code', column.name), element('code', column.type),
      column.nullable ? 'Yes' : 'No', element('code', column.default ?? (column.identity ? 'identity' : ''))])));
  if (relation.viewDefinition) section(detail, 'View definition', element('pre', relation.viewDefinition));
  if (relation.partitionKey || relation.partitionBound) {
    section(detail, 'Partitioning', element('pre', [relation.partitionKey, relation.partitionBound].filter(Boolean).join('\n')));
  }
  if (relation.parents.length) section(detail, 'Parent relations', element('p', relation.parents
    .map(parent => qualified(parent.schema, parent.name)).join(', ')));
  if (relation.constraints.length) section(detail, 'Constraints', table(['Name', 'Definition'],
    relation.constraints.map(item => [item.name, element('code', item.definition)])));
  if (relation.indexes.length) section(detail, 'Indexes', table(['Name', 'Method', 'Definition'],
    relation.indexes.map(item => [item.name, item.method, element('code', item.definition)])));
  if (relation.triggers.length) section(detail, 'Triggers', ...relation.triggers.map(item =>
    entry(item.name, '', element('pre', item.definition))));
  if (relation.rowSecurity || relation.policies.length) section(detail, 'Row security',
    element('p', relation.rowSecurity ? 'Enabled' : 'Disabled', 'muted'), ...relation.policies.map(item =>
      entry(item.name, `${item.command} · ${item.roles.join(', ')}`, element('pre', JSON.stringify(item, null, 2)))));
}

function renderRelationships() {
  const panel = $('relationships-panel');
  const rows = withinSchema(state.snapshot.relations).flatMap(relation => relation.constraints
    .filter(item => item.references).map(item => {
      const target = item.references;
      return [item.name, element('code', `${qualified(relation.schema, relation.name)} (${item.columns.join(', ')})`),
        element('code', `${qualified(target.schema, target.table)} (${target.columns.join(', ')})`),
        item.validated ? 'Validated' : 'Not validated'];
    }));
  panel.replaceChildren(element('h3', `Foreign keys (${rows.length})`), rows.length
    ? table(['Constraint', 'From', 'References', 'Validation'], rows) : element('p', 'No foreign keys in this selection.', 'muted'));
}

function renderObjects() {
  const panel = $('objects-panel');
  const groups = [['Types', state.snapshot.types], ['Sequences', state.snapshot.sequences],
    ['Routines', state.snapshot.routines], ['Extensions', state.snapshot.extensions]];
  panel.replaceChildren(element('h3', 'Types & objects'));
  for (const [label, objects] of groups) {
    const visible = withinSchema(objects);
    section(panel, `${label} (${visible.length})`, ...visible.map(object => {
      const title = qualified(object.schema, object.name);
      const subtitle = object.labels ? `enum · ${object.labels.join(', ')}` : object.kind ?? object.version ?? object.type;
      const contents = object.definition ?? JSON.stringify(object, null, 2);
      return entry(title, subtitle, element('pre', contents));
    }));
  }
  if (panel.children.length === 1) panel.append(element('p', 'No additional objects in this selection.', 'muted'));
}

function typeExpression(variants, indent = '') {
  if (!variants?.length) return 'unknown';
  return variants.map(variant => {
    if (variant.type === 'array') return `Array<${typeExpression(variant.items, indent)}>`;
    if (variant.type !== 'object') return variant.type;
    const fields = (variant.properties ?? []).map(field =>
      `${indent}  ${JSON.stringify(field.name)}${field.optional ? '?' : ''}: ${typeExpression(field.variants, `${indent}  `)};`);
    if (variant.truncated) fields.push(`${indent}  [key: string]: unknown;`);
    return fields.length ? `{\n${fields.join('\n')}\n${indent}}` : '{}';
  }).join(' | ');
}

function renderInterfaces() {
  const panel = $('interfaces-panel');
  const observed = withinSchema(state.snapshot.interfaces);
  const skipped = withinSchema(state.snapshot.interfaceCoverage);
  panel.replaceChildren(element('h3', `Observed JSON interfaces (${observed.length})`),
    element('p', 'Inferred from up to 25 rows per table or materialized view. Declared application interfaces require source code.', 'muted'));
  for (const item of observed) panel.append(entry(qualified(item.schema, `${item.table}.${item.column}`),
    count(item.samples, 'sample'), element('pre', typeExpression(item.variants))));
  if (!observed.length) panel.append(element('p', 'No JSON shapes were observed in this selection.', 'muted'));
  if (skipped.length) section(panel, 'Sampling coverage', table(['Relation or column', 'Status'], skipped.map(item =>
    [qualified(item.schema, item.column ? `${item.table}.${item.column}` : item.table), item.status])));
}

function renderReview() {
  const panel = $('review-findings');
  const schema = $('schema-filter').value;
  const findings = (state.snapshot.cleanupReview ?? []).filter(finding =>
    !schema || finding.objects.some(object => object.schema === schema));
  panel.replaceChildren();
  if (!findings.length) {
    panel.append(element('p', 'No cleanup candidates in this selection.', 'muted'));
    return;
  }
  for (const finding of findings) {
    const names = finding.objects.map(object => qualified(object.schema, object.name)).join(', ');
    panel.append(entry(finding.title, names,
      element('pre', finding.evidence.join('\n')),
      element('p', finding.action)));
  }
}

const renderers = {
  relations: renderRelations, relationships: renderRelationships,
  graph: () => graph.show(state.snapshot, $('schema-filter').value, state.selected),
  objects: renderObjects, interfaces: renderInterfaces, review: renderReview
};

function renderPanel() {
  for (const button of $('tabs').querySelectorAll('[data-tab]')) {
    const active = button.dataset.tab === state.tab;
    button.setAttribute('aria-pressed', String(active));
    $(`${button.dataset.tab}-panel`).hidden = !active;
  }
  renderers[state.tab]?.();
}

function schemaContext() {
  const quote = name => `"${name.replaceAll('"', '""')}"`;
  const name = (schema, relation) => `${quote(schema)}.${quote(relation)}`;
  const relations = withinSchema(state.snapshot.relations);
  return {
    relations: relations.map(relation => `${name(relation.schema, relation.name)} (${relation.columns.map(column =>
      `${quote(column.name)} ${column.type}`).join(', ')})`),
    foreignKeys: relations.flatMap(relation => relation.constraints.filter(item => item.references).map(item =>
      `${name(relation.schema, relation.name)} (${item.columns.map(quote).join(', ')}) → ` +
      `${name(item.references.schema, item.references.table)} (${item.references.columns.map(quote).join(', ')})`)),
    enums: withinSchema(state.snapshot.types).filter(type => type.labels).map(type =>
      [name(type.schema, type.name), type.labels])
  };
}

$('connection-form').addEventListener('submit', event => {
  event.preventDefault();
  loadSchema($('connection').value.trim());
});
$('secret-toggle').addEventListener('click', () => {
  const show = $('connection').type === 'password';
  $('connection').type = show ? 'text' : 'password';
  $('secret-toggle').textContent = show ? 'Hide' : 'Show';
  $('secret-toggle').setAttribute('aria-pressed', String(show));
});
$('database').addEventListener('change', () => {
  const url = new URL(state.connection);
  url.pathname = `/${encodeURIComponent($('database').value)}`;
  loadSchema(url.href);
});
$('tabs').addEventListener('click', event => {
  const button = event.target.closest('[data-tab]');
  if (!button) return;
  state.tab = button.dataset.tab;
  renderPanel();
});
$('schema-filter').addEventListener('change', renderPanel);
$('relation-search').addEventListener('input', renderRelations);
$('relation-list').addEventListener('click', event => {
  const button = event.target.closest('[data-relation]');
  if (!button) return;
  state.selected = button.dataset.relation;
  for (const option of $('relation-list').children) option.setAttribute('aria-pressed', String(option === button));
  renderRelation(state.snapshot.relations.find(relation => relationKey(relation) === state.selected));
});

$('download').addEventListener('click', () => {
  const suggestedRelationships = graph.review(state.snapshot);
  const snapshot = suggestedRelationships.length ? { ...state.snapshot, suggestedRelationships } : state.snapshot;
  const file = new Blob([JSON.stringify(snapshot, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(file);
  const link = element('a');
  link.href = url;
  link.download = `${state.snapshot.database.replace(/[^a-zA-Z0-9_-]/g, '_')}-schema.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

$('query-form').addEventListener('submit', async event => {
  event.preventDefault();
  const snapshot = state.snapshot;
  $('generate').disabled = true;
  $('draft').hidden = true;
  $('query-results').replaceChildren();
  showStatus('query-status', 'Generating SQL…');
  try {
    const draft = await post('generate', { question: $('question').value, metadata: schemaContext() });
    if (snapshot !== state.snapshot) return;
    $('sql').value = draft.sql;
    $('draft').hidden = !draft.sql;
    showStatus('query-status', draft.note);
  } catch (error) {
    if (snapshot === state.snapshot) showStatus('query-status', error.message, true);
  } finally {
    if (snapshot === state.snapshot) $('generate').disabled = false;
  }
});

$('run').addEventListener('click', async () => {
  const snapshot = state.snapshot;
  $('run').disabled = true;
  $('query-results').replaceChildren(element('p', 'Running query…', 'muted'));
  try {
    const result = await post('query', { connection: state.connection, sql: $('sql').value });
    if (snapshot !== state.snapshot) return;
    $('query-results').replaceChildren(element('p', result.limited ? 'Showing the first 100 rows' :
      count(result.rows.length, 'row'), 'muted'), table(result.columns, result.rows));
  } catch (error) {
    if (snapshot === state.snapshot) $('query-results').replaceChildren(element('p', error.message, 'error'));
  } finally {
    if (snapshot === state.snapshot) $('run').disabled = false;
  }
});

$('baseline').addEventListener('change', async () => {
  const [file] = $('baseline').files;
  $('comparison').replaceChildren();
  if (!file) return;
  const snapshot = state.snapshot;
  try {
    if (file.size > 25 * 1024 * 1024) throw new Error('Choose a JSON file smaller than 25 MB.');
    const earlier = JSON.parse(await file.text());
    if (snapshot !== state.snapshot || $('baseline').files[0] !== file) return;
    const changes = compareSnapshots(earlier, snapshot);
    $('comparison').append(element('p', `${earlier.database} → ${snapshot.database} · ${count(changes.length, 'change')}`, 'muted'));
    if (changes.length) $('comparison').append(table(['Change', 'Category', 'Object', 'Changed fields'],
      changes.map(item => [item.change, item.category, item.name, item.details])));
  } catch (error) {
    if (snapshot === state.snapshot) $('comparison').append(element('p', error.message, 'error'));
  }
});

fetch('/api/status').then(response => response.json()).then(({ textToSql }) => {
  state.textToSql = textToSql;
  $('generate').disabled = !textToSql;
  if (!textToSql) showStatus('model-status', 'Set AI_GATEWAY_API_KEY in .env and restart to enable drafting.');
}).catch(() => {
  $('generate').disabled = true;
  showStatus('model-status', 'Unable to check model configuration. Reload the explorer and try again.', true);
});
