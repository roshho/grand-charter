import { post } from './api.js';
import { byId as $, count, element, showStatus } from './dom.js';
import { action, qualified, relationKey } from './foreign-keys.js';

function contextFor(state, mode) {
  const { snapshot, catalog, selected } = state;
  const schema = $('schema-filter').value;
  const focused = mode === 'relation' ? catalog.relations.get(selected) : null;
  const neighbors = new Set((catalog.byRelation.get(selected) ?? []).flatMap(edge => [relationKey(edge.from), relationKey(edge.to)]));
  const candidates = snapshot.relations.filter(relation =>
    focused ? neighbors.has(relationKey(relation)) || relation === focused : !schema || relation.schema === schema);
  const ranked = candidates.toSorted((left, right) => (
    Number(right === focused) - Number(left === focused) ||
    (catalog.byRelation.get(relationKey(right))?.length ?? 0) - (catalog.byRelation.get(relationKey(left))?.length ?? 0)
  ));
  const encode = new TextEncoder();
  for (let size = Math.min(20, ranked.length); size > 0; size--) {
    const included = ranked.slice(0, size);
    const ids = new Set(included.map(relationKey));
    const keys = new Set(included.flatMap(relation => catalog.byRelation.get(relationKey(relation)) ?? []));
    const metadata = {
      scope: focused ? qualified(focused) : schema || snapshot.database,
      focus: focused ? 0 : null,
      omittedRelations: candidates.length - included.length,
      relations: included.map((relation, id) => ({
        id, schema: relation.schema, name: relation.name, type: relation.kind,
        columns: relation.columns.slice(0, 80).map(({ name, type, nullable }) => ({ name, type, nullable })),
        omittedColumns: Math.max(0, relation.columns.length - 80),
        primaryKey: relation.constraints.find(key => key.type === 'primary key')?.columns
      })),
      foreignKeys: [...keys].filter(edge => ids.has(relationKey(edge.from)) && ids.has(relationKey(edge.to)))
        .slice(0, 60).map(edge => ({
          from: qualified(edge.from), columns: edge.key.columns, to: qualified(edge.to),
          referencedColumns: edge.columns, referencedKey: edge.keyType
        }))
    };
    if (encode.encode(JSON.stringify(metadata)).length < 80_000) return { included, metadata };
  }
  throw new Error('No relations fit in this explanation. Try a different scope.');
}

export function setupAiGuide(state, openRelation) {
  const scope = $('ai-scope');
  const generate = $('ai-generate');
  const output = $('ai-output');
  const reports = new Map();
  const interpretations = new Map();
  let modelAvailable;
  let pending;
  let error;
  const key = () => JSON.stringify(scope.value === 'relation'
    ? [scope.value, state.selected] : [scope.value, $('schema-filter').value]);

  function show() {
    const mode = scope.value;
    const relation = state.catalog.relations.get(state.selected);
    const schema = $('schema-filter').value;
    scope.replaceChildren(new Option(schema ? `Schema overview · ${schema}` : 'Database overview', 'schema'));
    if (relation) scope.add(new Option(`Table and neighbors · ${qualified(relation)}`, 'relation'));
    if (mode === 'relation' && relation) scope.value = mode;
    const id = key();
    generate.disabled = Boolean(pending) || modelAvailable === false || !state.snapshot.relations.length;
    showStatus('ai-status', modelAvailable === false
      ? 'Set AI_GATEWAY_API_KEY on the server and restart to enable the AI guide.'
      : error?.id === id ? error.message : pending ? 'Generating an explanation…' : '', modelAvailable === false || error?.id === id);
    output.replaceChildren();
    const report = reports.get(id);
    if (!report) return;
    const { response, included, metadata } = report;
    const coverage = count(included.length, 'relation') +
      (metadata.omittedRelations ? ` shown of ${included.length + metadata.omittedRelations} in scope` : '');
    const summary = element('section', null, 'callout ai-summary');
    summary.append(element('h4', metadata.scope), element('p', response.overview), element('p', coverage, 'muted'));
    output.append(summary);
    if (response.relations.length) {
      const cards = element('div', null, 'key-list');
      for (const { id: index, purpose } of response.relations) {
        const table = included[index];
        const card = element('article', null, 'key-card');
        card.append(action(qualified(table), () => openRelation(table), 'link-button'), element('p', purpose));
        cards.append(card);
      }
      output.append(element('h4', 'What the tables appear to store'), cards);
    }
    for (const [label, lines] of [['How the tables connect', response.relationships], ['Questions to verify', response.questions]]) {
      if (!lines.length) continue;
      const list = element('ul');
      list.append(...lines.map(line => element('li', line)));
      output.append(element('h4', label), list);
    }
  }

  scope.addEventListener('change', show);
  $('ai-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (pending) return;
    const snapshot = state.snapshot;
    const id = key();
    try {
      const { included, metadata } = contextFor(state, scope.value);
      error = null;
      pending = id;
      show();
      const response = await post('explain', { metadata });
      if (snapshot !== state.snapshot) return;
      reports.set(id, { included, metadata, response });
      for (const item of response.relations) interpretations.set(relationKey(included[item.id]), item.purpose);
    } catch (failure) {
      if (snapshot === state.snapshot) error = { id, message: failure.message };
    } finally {
      if (snapshot === state.snapshot) {
        pending = null;
        show();
      }
    }
  });

  fetch('/api/status').then(response => response.json()).then(status => {
    modelAvailable = status.textToSql;
    if (state.tab === 'ai' && state.snapshot) show();
  }).catch(() => {});

  return {
    show,
    focusRelation() {
      show();
      scope.value = 'relation';
      show();
      scope.focus();
    },
    reset() {
      reports.clear();
      interpretations.clear();
      pending = null;
      error = null;
      scope.value = 'schema';
    },
    interpretation: relation => interpretations.get(relationKey(relation))
  };
}
