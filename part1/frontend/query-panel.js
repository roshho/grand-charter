import { post } from './api.js';
import { byId as $, count, element, showStatus, table } from './dom.js';

function schemaContext(snapshot, schema) {
  const quote = name => `"${name.replaceAll('"', '""')}"`;
  const name = (schema, relation) => `${quote(schema)}.${quote(relation)}`;
  const inSchema = object => !schema || object.schema === schema;
  const relations = snapshot.relations.filter(inSchema);
  return {
    relations: relations.map(relation => `${name(relation.schema, relation.name)} (${relation.columns.map(column =>
      `${quote(column.name)} ${column.type}`).join(', ')})`),
    foreignKeys: relations.flatMap(relation => relation.constraints.filter(item => item.references).map(item =>
      `${name(relation.schema, relation.name)} (${item.columns.map(quote).join(', ')}) → ` +
      `${name(item.references.schema, item.references.table)} (${item.references.columns.map(quote).join(', ')})`)),
    enums: snapshot.types.filter(inSchema).filter(type => type.labels).map(type =>
      [name(type.schema, type.name), type.labels])
  };
}

export function setupQueryPanel(state) {
  let enabled = false;

  $('query-form').addEventListener('submit', async event => {
    event.preventDefault();
    const snapshot = state.snapshot;
    $('generate').disabled = true;
    $('draft').hidden = true;
    $('query-results').replaceChildren();
    showStatus('query-status', 'Generating SQL…');
    try {
      const draft = await post('generate', { question: $('question').value, metadata: schemaContext(snapshot, $('schema-filter').value) });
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

  fetch('/api/status').then(response => response.json()).then(({ textToSql }) => {
    enabled = textToSql;
    $('generate').disabled = !textToSql;
    if (!textToSql) showStatus('model-status', 'Set AI_GATEWAY_API_KEY in .env and restart to enable drafting.');
  }).catch(() => {
    $('generate').disabled = true;
    showStatus('model-status', 'Unable to check model configuration. Reload the explorer and try again.', true);
  });

  return function resetQueryPanel() {
    $('query-results').replaceChildren();
    $('draft').hidden = true;
    $('sql').value = '';
    $('run').disabled = false;
    $('generate').disabled = !enabled;
    showStatus('query-status', '');
  };
}
