import { post } from './api.js';
import {
  findingKey, renderInterfaces, renderObjects, renderRelation, renderRelations, renderReview
} from './catalog-panels.js';
import { byId as $, count, element, showStatus, table } from './dom.js';
import { setupAiGuide } from './ai-guide.js';
import { foreignKeys, relationKey, renderForeignKeys } from './foreign-keys.js';
import { setupQueryPanel } from './query-panel.js';
import { createRelationshipGraph } from './relationship-graph.js';
import { compareSnapshots } from './snapshot-diff.js';
import { datasourceKey, deleteSnapshot, listSnapshots, readSnapshot, saveSnapshot } from './snapshot-history.js';
import { loadJoinReviews, saveJoinReviews } from './join-reviews.js';

const state = { connection: '', snapshot: null, tab: 'relations', selected: null, relationPage: null, loading: false, joinReviews: [] };
let foreignKeyPage = 0;
const ai = setupAiGuide(state, openRelation);
let interfaceRequest = null;
const scopedInterfaces = new Map();
let comparisonRequest = 0;
const resetQueryPanel = setupQueryPanel(state);
const graph = createRelationshipGraph($('graph-panel'), {
  onFocus: id => {
    state.selected = id;
    state.relationPage = null;
  },
  onSuggest: (source, schema) => post('join-suggestions', { connection: state.connection, source, schema }),
  onProfile: focus => post('relationship-profile', { connection: state.connection, focus }),
  onReview: reviews => {
    state.joinReviews = reviews;
    showStatus('graph-review-status', saveJoinReviews(state.connection, state.snapshot, reviews)
      ? '' : 'Review saved for this capture. Browser storage is unavailable.', true);
  }
});

function readDecisions(connection) {
  try {
    const decisions = JSON.parse(localStorage.getItem(`schema-explorer:cleanup:${datasourceKey(connection)}`));
    return decisions && typeof decisions === 'object' && !Array.isArray(decisions) ? decisions : {};
  } catch {
    return {};
  }
}

function saveDecision(id, value) {
  if (value) state.decisions[id] = value;
  else delete state.decisions[id];
  try {
    localStorage.setItem(`schema-explorer:cleanup:${datasourceKey(state.connection)}`, JSON.stringify(state.decisions));
    return true;
  } catch {
    return false;
  }
}

function indexCatalog(snapshot) {
  const relations = new Map(snapshot.relations.map(relation => [relationKey(relation), relation]));
  const keys = foreignKeys(snapshot.relations);
  const byRelation = new Map();
  for (const edge of keys) {
    for (const id of new Set([relationKey(edge.from), relationKey(edge.to)])) {
      if (!byRelation.has(id)) byRelation.set(id, []);
      byRelation.get(id).push(edge);
    }
  }
  return { relations, keys, byRelation };
}

async function loadSchema(connection, refresh = false) {
  if (state.loading) return;
  state.loading = true;
  $('connect').disabled = true;
  $('database').disabled = true;
  $('refresh-schema').disabled = true;
  showStatus('connection-status', 'Reading the PostgreSQL catalog…');
  try {
    const { snapshot, databases } = await post('schema', { connection, includeInterfaces: false, refresh });
    state.connection = connection;
    state.snapshot = snapshot;
    state.catalog = indexCatalog(snapshot);
    state.joinReviews = loadJoinReviews(connection, snapshot);
    state.decisions = readDecisions(connection);
    ai.reset();
    interfaceRequest = null;
    scopedInterfaces.clear();
    state.selected = null;
    state.relationPage = null;
    foreignKeyPage = 0;
    $('workspace').hidden = false;
    $('connection').value = '';
    $('connection').type = 'password';
    $('secret-toggle').textContent = 'Show';
    $('secret-toggle').setAttribute('aria-pressed', 'false');
    $('database').replaceChildren(...databases.map(name => new Option(name, name)));
    $('database').value = snapshot.database;
    $('database-title').textContent = snapshot.database;
    renderSummary(snapshot);
    $('empty-database').hidden = Boolean(snapshot.relations.length);
    $('empty-database').textContent = databases.length > 1
      ? 'This database has no user tables or views. Select another database from the picker above.'
      : 'This database has no user tables or views.';
    $('schema-filter').replaceChildren(new Option('All schemas', ''), ...snapshot.schemas.map(name => new Option(name, name)));
    $('relation-search').value = '';
    $('relation-kind').value = '';
    $('foreign-key-search').value = '';
    $('baseline').value = '';
    $('comparison').replaceChildren();
    showStatus('history-status', '');
    showStatus('graph-review-status', '');
    refreshSavedSnapshots();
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
    $('refresh-schema').disabled = false;
  }
}

function renderSummary(snapshot) {
  $('database-summary').textContent = [
    count(snapshot.schemas.length, 'schema'), count(snapshot.relations.length, 'relation'),
    snapshot.interfacesSampledAt && count(snapshot.interfaces.length, 'observed interface')
  ].filter(Boolean).join(' · ');
}

function sampleCurrentInterfaces() {
  const snapshot = state.snapshot;
  if (snapshot.interfacesSampledAt) return Promise.resolve();
  if (interfaceRequest) return interfaceRequest;
  interfaceRequest = post('interfaces', { connection: state.connection }).then(result => {
    if (snapshot !== state.snapshot) return;
    const tables = new Map(snapshot.relations.map(relation => [relationKey(relation),
      new Set(relation.columns.filter(column => column.typeSchema === 'pg_catalog' &&
        ['json', 'jsonb'].includes(column.typeName)).map(column => column.name))]));
    const belongs = ({ schema, table, column }) => {
      const columns = tables.get(relationKey({ schema, name: table }));
      return column ? columns?.has(column) : columns?.size > 0;
    };
    snapshot.interfaces = result.interfaces.filter(belongs);
    snapshot.interfaceCoverage = result.interfaceCoverage.filter(belongs);
    snapshot.interfacesSampledAt = result.interfacesSampledAt;
    renderSummary(snapshot);
    if (state.tab === 'interfaces') renderPanel();
  }).finally(() => {
    if (snapshot === state.snapshot) interfaceRequest = null;
  });
  return interfaceRequest;
}

function showInterfaces(snapshot, schema) {
  const selected = state.selected && snapshot.relations.find(relation => relationKey(relation) === state.selected);
  const scopes = [];
  if (!snapshot.interfacesSampledAt) scopes.push(['Sample JSON interfaces', null]);
  if (schema) scopes.push([`Sample schema ${schema}`, { schema }]);
  if (selected && (!schema || selected.schema === schema)) {
    scopes.push([`Sample table ${selected.name}`, { schema: selected.schema, table: selected.name }]);
  }
  const panel = $('interfaces-panel');
  const key = JSON.stringify([schema, selected ? relationKey(selected) : null]);
  const sample = scopedInterfaces.get(key);
  if (sample || snapshot.interfacesSampledAt) renderInterfaces(sample ?? snapshot, schema);
  else panel.replaceChildren(element('h3', 'Observed JSON interfaces'));
  const actions = element('div', null, 'actions');
  const status = element('p', null, 'error');
  status.setAttribute('role', 'status');
  for (const [label, scope] of scopes) {
    const button = element('button', label);
    button.type = 'button';
    actions.append(button);
    button.addEventListener('click', async () => {
      for (const control of actions.children) control.disabled = true;
      status.textContent = 'Sampling JSON…';
      try {
        if (!scope) {
          scopedInterfaces.delete(key);
          await sampleCurrentInterfaces();
          return;
        }
        const result = await post('interfaces', { connection: state.connection, scope });
        if (snapshot !== state.snapshot) return;
        scopedInterfaces.delete(key);
        scopedInterfaces.set(key, result);
        if (scopedInterfaces.size > 8) scopedInterfaces.delete(scopedInterfaces.keys().next().value);
        if (panel.contains(status)) {
          showInterfaces(snapshot, schema);
          panel.append(element('p', `Sampled ${scope.table ?? scope.schema}.`, 'muted'));
        }
      } catch (error) {
        status.textContent = error.message;
      } finally {
        for (const control of actions.children) control.disabled = false;
      }
    });
  }
  panel.append(actions, status);
}

function openRelation(relation, indexName) {
  const filter = $('schema-filter');
  if (filter.value && filter.value !== relation.schema) filter.value = relation.schema;
  $('relation-search').value = '';
  $('relation-kind').value = '';
  state.tab = 'relations';
  state.selected = relationKey(relation);
  state.relationPage = null;
  renderPanel();
  const more = $('relation-definitions');
  if (indexName && more) {
    more.open = true;
    const row = [...more.querySelectorAll('[data-index]')].find(item => item.dataset.index === indexName);
    if (row) {
      row.tabIndex = -1;
      row.focus();
    } else more.querySelector('summary').focus();
  } else $('relation-detail').querySelector('h3')?.focus();
}

function inspectObject(object) {
  if (object.table) {
    openRelation({ schema: object.schema, name: object.table }, object.name);
    return;
  }
  const filter = $('schema-filter');
  if (filter.value && filter.value !== object.schema) filter.value = object.schema;
  state.tab = 'objects';
  renderPanel();
  const definition = [...$('objects-panel').querySelectorAll('[data-object]')]
    .find(node => node.dataset.object === relationKey(object));
  if (definition) {
    definition.open = true;
    definition.querySelector('summary').focus();
  }
}

const relationContext = () => ({
  catalog: state.catalog,
  openRelation,
  openGraph() {
    state.tab = 'graph';
    renderPanel();
    $('graph-focus').click();
    $('graph-relation').focus();
  },
  interpretation: ai.interpretation,
  explain(relation) {
    state.selected = relationKey(relation);
    state.tab = 'ai';
    renderPanel();
    ai.focusRelation();
  },
  showJoins(relation, mount) {
    graph.show(state.snapshot, $('schema-filter').value, relationKey(relation), state.joinReviews, mount);
  }
});

const renderers = {
  relations(snapshot, schema) {
    const { selected, page } = renderRelations(snapshot, schema, state.selected, state.relationPage, relationContext());
    state.selected = selected;
    state.relationPage = page;
  },
  relationships: (_, schema) => renderForeignKeys(state.catalog, schema, foreignKeyPage, openRelation),
  graph: (snapshot, schema) => graph.show(snapshot, schema, state.selected, state.joinReviews),
  objects: renderObjects,
  interfaces: showInterfaces,
  review: (snapshot, schema) => renderReview(snapshot, schema, { decisions: state.decisions, saveDecision, inspectObject }),
  ai: ai.show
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
$('refresh-schema').addEventListener('click', () => loadSchema(state.connection, true));
$('tabs').addEventListener('click', event => {
  const button = event.target.closest('[data-tab]');
  if (!button) return;
  state.tab = button.dataset.tab;
  renderPanel();
});
function filterRelations() {
  state.relationPage = null;
  renderPanel();
}
$('schema-filter').addEventListener('change', () => {
  foreignKeyPage = 0;
  filterRelations();
});
$('relation-search').addEventListener('input', filterRelations);
$('relation-kind').addEventListener('change', filterRelations);
$('foreign-key-search').addEventListener('input', () => {
  foreignKeyPage = 0;
  renderPanel();
});
for (const [control, direction] of [['foreign-key-previous', -1], ['foreign-key-next', 1]]) {
  $(control).addEventListener('click', () => {
    foreignKeyPage += direction;
    renderPanel();
  });
}
for (const [control, direction] of [['relation-previous', -1], ['relation-next', 1]]) {
  $(control).addEventListener('click', () => {
    state.relationPage += direction;
    renderPanel();
  });
}
$('relation-list').addEventListener('click', event => {
  const button = event.target.closest('[data-relation]');
  if (!button) return;
  state.selected = button.dataset.relation;
  for (const option of $('relation-list').children) option.setAttribute('aria-pressed', String(option === button));
  renderRelation(state.catalog.relations.get(state.selected), relationContext());
});

function snapshotForExport() {
  const suggestedRelationships = graph.review(state.snapshot) ?? state.joinReviews;
  const snapshot = { ...state.snapshot };
  if (suggestedRelationships.length) snapshot.suggestedRelationships = suggestedRelationships;
  if (Object.keys(state.decisions).length) snapshot.cleanupReview = snapshot.cleanupReview?.map(finding => {
    const decision = state.decisions[findingKey(finding)];
    return decision ? { ...finding, decision } : finding;
  });
  return snapshot;
}

$('download').addEventListener('click', async () => {
  const current = state.snapshot;
  $('download').disabled = true;
  try {
    await sampleCurrentInterfaces();
  } catch (error) {
    if (current === state.snapshot) showStatus('connection-status', `JSON sampling failed. Exporting the catalog. ${error.message}`, true);
  } finally {
    $('download').disabled = false;
  }
  if (current !== state.snapshot) return;
  const file = new Blob([JSON.stringify(snapshotForExport(), null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(file);
  const link = element('a');
  link.href = url;
  link.download = `${state.snapshot.database.replace(/[^a-zA-Z0-9_-]/g, '_')}-schema.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

async function refreshSavedSnapshots() {
  const current = state.snapshot;
  const picker = $('saved-snapshot');
  picker.replaceChildren(new Option('Select a saved snapshot', ''));
  picker.disabled = true;
  $('delete-snapshot').disabled = true;
  try {
    const dates = await listSnapshots(datasourceKey(state.connection));
    if (current !== state.snapshot) return;
    for (const date of dates) picker.add(new Option(new Date(date).toLocaleString(), date));
    picker.disabled = !dates.length;
  } catch {
    if (current === state.snapshot) showStatus('history-status', 'Saved snapshots are unavailable in this browser.', true);
  }
}

async function renderComparison(readEarlier) {
  $('comparison').replaceChildren();
  const request = ++comparisonRequest;
  if (!readEarlier) return;
  const snapshot = state.snapshot;
  try {
    const earlier = await readEarlier();
    if (snapshot !== state.snapshot || request !== comparisonRequest) return;
    const changes = compareSnapshots(earlier, snapshot);
    $('comparison').append(element('p', `${earlier.database} → ${snapshot.database} · ${count(changes.length, 'change')}`, 'muted'));
    if (changes.length) $('comparison').append(table(['Change', 'Category', 'Object', 'Changed fields', 'Known dependents'],
      changes.map(item => [item.change, item.category, item.name, item.details, item.affected?.join(', ')])));
  } catch (error) {
    if (snapshot === state.snapshot && request === comparisonRequest) {
      $('comparison').append(element('p', error.message, 'error'));
    }
  }
}

$('baseline').addEventListener('change', () => {
  const [file] = $('baseline').files;
  $('saved-snapshot').value = '';
  $('delete-snapshot').disabled = true;
  renderComparison(file && (async () => {
    if (file.size > 25 * 1024 * 1024) throw new Error('Choose a JSON file smaller than 25 MB.');
    return JSON.parse(await file.text());
  }));
});

$('saved-snapshot').addEventListener('change', () => {
  const date = $('saved-snapshot').value;
  const source = datasourceKey(state.connection);
  $('baseline').value = '';
  $('delete-snapshot').disabled = !date;
  renderComparison(date && (() => readSnapshot(source, date)));
});

$('save-snapshot').addEventListener('click', async () => {
  const current = state.snapshot;
  $('save-snapshot').disabled = true;
  try {
    await sampleCurrentInterfaces();
    if (current !== state.snapshot) return;
    await saveSnapshot(datasourceKey(state.connection), snapshotForExport());
    if (current === state.snapshot) {
      showStatus('history-status', 'Snapshot saved in this browser.');
      await refreshSavedSnapshots();
    }
  } catch {
    if (current === state.snapshot) showStatus('history-status', 'Could not save the snapshot in this browser.', true);
  } finally {
    $('save-snapshot').disabled = false;
  }
});

$('delete-snapshot').addEventListener('click', async () => {
  const current = state.snapshot;
  const date = $('saved-snapshot').value;
  if (!date) return;
  $('delete-snapshot').disabled = true;
  try {
    await deleteSnapshot(datasourceKey(state.connection), date);
    if (current === state.snapshot) {
      renderComparison();
      showStatus('history-status', 'Saved snapshot deleted.');
      await refreshSavedSnapshots();
    }
  } catch {
    if (current === state.snapshot) {
      $('delete-snapshot').disabled = !$('saved-snapshot').value;
      showStatus('history-status', 'Could not delete the saved snapshot.', true);
    }
  }
});
