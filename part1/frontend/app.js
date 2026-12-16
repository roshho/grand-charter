import { post } from './api.js';
import {
  renderInterfaces, renderObjects, renderRelation, renderRelations, renderRelationships, renderReview
} from './catalog-panels.js';
import { byId as $, count, element, showStatus, table } from './dom.js';
import { setupQueryPanel } from './query-panel.js';
import { createRelationshipGraph, relationKey } from './relationship-graph.js';
import { compareSnapshots } from './snapshot-diff.js';

const state = { connection: '', snapshot: null, tab: 'relations', selected: null, loading: false };
const resetQueryPanel = setupQueryPanel(state);
const graph = createRelationshipGraph($('graph-panel'), {
  onFocus: id => { state.selected = id; },
  onSuggest: (source, schema) => post('join-suggestions', { connection: state.connection, source, schema })
});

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
    resetQueryPanel();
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

const renderers = {
  relations(snapshot, schema) {
    state.selected = renderRelations(snapshot, schema, state.selected);
  },
  relationships: renderRelationships,
  graph: (snapshot, schema) => graph.show(snapshot, schema, state.selected),
  objects: renderObjects,
  interfaces: renderInterfaces,
  review: renderReview
};

function renderPanel() {
  for (const button of $('tabs').querySelectorAll('[data-tab]')) {
    const active = button.dataset.tab === state.tab;
    button.setAttribute('aria-pressed', String(active));
    $(`${button.dataset.tab}-panel`).hidden = !active;
  }
  renderers[state.tab]?.(state.snapshot, $('schema-filter').value);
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
$('relation-search').addEventListener('input', renderPanel);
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
