import { post } from './api.js';
import { byId as $, count, element, showStatus, table } from './dom.js';
import { schemaContext } from './query-context.js';

export function setupQueryPanel(state) {
  let enabled = false;

  $('query-form').addEventListener('submit', async event => {
    event.preventDefault();
    const snapshot = state.snapshot;
    $('generate').disabled = true;
    $('draft').hidden = true;
    $('draft-joins').replaceChildren();
    $('query-results').replaceChildren();
    showStatus('query-status', 'Generating SQL…');
    try {
      const question = $('question').value;
      const metadata = schemaContext(snapshot, $('schema-filter').value, question, state.joinReviews);
      const draft = await post('generate', { question, metadata });
      if (snapshot !== state.snapshot) return;
      $('sql').value = draft.sql;
      $('draft').hidden = !draft.sql;
      showStatus('query-status', draft.note);
      const citations = (metadata.approvedJoins ?? []).filter(join => draft.approvedJoinIds?.includes(join.id));
      if (draft.sql && citations.length) {
        $('draft-joins').append(element('p', 'Approved joins cited by the draft', 'muted'), element('pre',
          citations.map(join => join.equality).join('\n')));
      }
    } catch (error) {
      if (snapshot === state.snapshot) showStatus('query-status', error.message, true);
    } finally {
      if (snapshot === state.snapshot) $('generate').disabled = false;
    }
  });

  $('sql').addEventListener('input', () => $('draft-joins').replaceChildren());

  $('run').addEventListener('click', async () => {
    const snapshot = state.snapshot;
    $('run').disabled = true;
    $('query-results').replaceChildren(element('p', 'Running query…', 'muted'));
    try {
      const result = await post('query', { connection: state.connection, sql: $('sql').value });
      if (snapshot !== state.snapshot) return;
      const label = result.limitReason === 'bytes' ? `${count(result.rows.length, 'row')} · Preview size limit reached` :
        result.limited ? 'Showing the first 100 rows' : count(result.rows.length, 'row');
      $('query-results').replaceChildren(element('p', label, 'muted'), table(result.columns, result.rows));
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
    $('draft-joins').replaceChildren();
    $('sql').value = '';
    $('run').disabled = false;
    $('generate').disabled = !enabled;
    showStatus('query-status', '');
  };
}
