import React, { useState } from 'react';
import { post } from './api.js';
import { count, Status, Table } from './ui.jsx';
import { schemaContext } from './query-context.js';

export function QueryPanel({ active, model, connection, snapshot, schema, reviews }) {
  const [question, setQuestion] = useState('');
  const [sql, setSql] = useState('');
  const [hasDraft, setHasDraft] = useState(false);
  const [citations, setCitations] = useState([]);
  const [status, setStatus] = useState(null);
  const [results, setResults] = useState(null);
  const [generating, setGenerating] = useState(false);
  const [running, setRunning] = useState(false);
  const modelMessage = model === 'unavailable' ? 'Set AI_GATEWAY_API_KEY in .env and restart to enable drafting.'
    : model === 'error' ? 'Unable to check model configuration. Reload the explorer and try again.' : '';

  async function generate(event) {
    event.preventDefault();
    setGenerating(true);
    setHasDraft(false);
    setCitations([]);
    setResults(null);
    setStatus({ message: 'Generating SQL…' });
    try {
      const metadata = schemaContext(snapshot, schema, question, reviews);
      const draft = await post('generate', { question, metadata });
      setSql(draft.sql);
      setHasDraft(Boolean(draft.sql));
      setStatus({ message: draft.note });
      setCitations((metadata.approvedJoins ?? []).filter(join => draft.approvedJoinIds?.includes(join.id)));
    } catch (error) {
      setStatus({ message: error.message, error: true });
    } finally {
      setGenerating(false);
    }
  }

  async function run() {
    setRunning(true);
    setResults(null);
    try {
      setResults(await post('query', { connection, sql }));
    } catch (error) {
      setResults({ error: error.message });
    } finally {
      setRunning(false);
    }
  }

  return <section id="query-panel" className="panel panel-content" aria-labelledby="query-title" hidden={!active}>
    <h3 id="query-title">Text to SQL</h3>
    <p className="muted">The model uses your question, table and column names, types, enums, and foreign keys to draft SQL.</p>
    <Status id="model-status" className="callout" message={modelMessage} error={model === 'error'}/>
    <form id="query-form" method="post" onSubmit={generate}>
      <label htmlFor="question">Question</label>
      <textarea id="question" rows={3} maxLength={2000} placeholder="Which statuses are used most often?" required
        value={question} onChange={event => setQuestion(event.target.value)}/>
      <button className="primary" id="generate" type="submit" disabled={generating || running || model !== 'ready'}>Generate SQL</button>
    </form>
    <Status id="query-status" message={status?.message} error={status?.error}/>
    <div id="draft" className="draft" hidden={!hasDraft}>
      <label htmlFor="sql">SQL draft</label>
      <textarea id="sql" rows={8} spellCheck={false} maxLength={20000} value={sql}
        onChange={event => { setSql(event.target.value); setCitations([]); }}/>
      <div id="draft-joins">{!!citations.length && <>
        <p className="muted">Approved joins cited by the draft</p><pre>{citations.map(join => join.equality).join('\n')}</pre>
      </>}</div>
      <div className="toolbar query-actions">
        <button type="button" id="run" className="primary" disabled={running} onClick={run}>Run read-only query</button>
        <span className="muted">Up to 100 rows</span>
      </div>
    </div>
    <div id="query-results" className="query-results">{running ? <p className="muted">Running query…</p> :
      results?.error ? <p className="error">{results.error}</p> : results && <QueryResults results={results}/>}</div>
  </section>;
}

function QueryResults({ results }) {
  const label = results.limitReason === 'bytes' ? `${count(results.rows.length, 'row')} · Preview size limit reached` :
    results.limited ? 'Showing the first 100 rows' : count(results.rows.length, 'row');
  return <><p className="muted">{label}</p><Table headers={results.columns} rows={results.rows}/></>;
}
