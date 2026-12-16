import React, { useState } from 'react';
import { post } from './api.js';
import { qualified, relationKey } from './foreign-keys.js';
import { count, Entry, Status } from './ui.jsx';

export function TableCleanup({ active, connection, schema, model, relations, openRelation }) {
  const [scan, setScan] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  async function scanTables(offset = 0) {
    setPending(true);
    setError('');
    try {
      const result = await post('table-cleanup', { connection, schema, offset });
      setScan({ ...result, offset, run: (scan?.run ?? 0) + 1 });
    } catch (failure) {
      setError(failure.message);
    } finally {
      setPending(false);
    }
  }

  const visited = scan ? scan.checked + scan.unavailable : 0;
  return <section id="table-cleanup-panel" className="panel panel-content" aria-labelledby="table-cleanup-title" hidden={!active}>
    <h3 id="table-cleanup-title">Table cleanup</h3>
    <p className="muted">Scan {schema || 'all schemas'} for empty tables without recorded relationships and tables with matching columns.</p>
    <div className="actions">
      <button type="button" className="primary" onClick={() => scanTables()} disabled={pending}>
        {scan ? 'Scan from start' : 'Scan tables'}
      </button>
      {scan?.nextOffset != null && <button type="button" disabled={pending}
        onClick={() => scanTables(scan.nextOffset)}>Check next batch</button>}
    </div>
    <Status message={pending ? 'Checking PostgreSQL…' : error} error={Boolean(error)}/>
    {scan && <>
      {model === 'unavailable' && <p className="muted">Set AI_GATEWAY_API_KEY to enable AI proposals.</p>}
      {model === 'error' && <p className="muted">Unable to check the AI configuration. Reload to try again.</p>}
      <div className="detail-section" key={scan.run}>
        <h4>Possible removals</h4>
        <p className="muted" role="status">{visited
          ? `Checked ${count(scan.checked, 'table')} (${scan.offset + 1}–${scan.offset + visited} of ${scan.total.toLocaleString()} eligible).`
          : 'No eligible tables in this batch.'}
          {scan.unavailable > 0 && ` Could not verify ${count(scan.unavailable, 'table')} because of permissions, a timeout, or a schema change.`}
        </p>
        {scan.empty.length ? <div className="key-list">{scan.empty.map(table =>
          <Candidate key={relationKey(table)} kind="removal" candidate={{ objects: [table] }}
            model={model} relations={relations} openRelation={openRelation}/>)}</div>
          : <p className="muted">No removal candidates in this batch.</p>}
      </div>
      <div className="detail-section" key={`merges-${scan.run}`}>
        <h4>Possible merges</h4>
        {scan.moreMerges && <p className="muted">Showing the first {scan.merges.length} groups. Select a schema to narrow the scan.</p>}
        {scan.merges.length ? <div className="key-list">{scan.merges.map(candidate =>
          <Candidate key={relationKey(candidate.objects[0])} kind="merge" candidate={candidate}
            model={model} relations={relations} openRelation={openRelation}/>)}</div>
          : <p className="muted">No groups with two or more matching columns in this selection.</p>}
      </div>
    </>}
  </section>;
}

function Candidate({ kind, candidate, model, relations, openRelation }) {
  const [proposal, setProposal] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  async function propose() {
    setPending(true);
    setError('');
    try {
      setProposal(await post('cleanup-proposal', { kind, candidate }));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setPending(false);
    }
  }

  const title = kind === 'removal' ? 'Empty table' : `${candidate.tableCount} tables with matching columns`;
  return <article className="review-card">
    <h5>{title}</h5>
    <div className="actions">
      {candidate.objects.map(table => {
        const key = relationKey(table);
        return relations.has(key) ? <button key={key} type="button" className="link-button"
          onClick={() => openRelation(table)}>{qualified(table)}</button>
          : <code key={key}>{qualified(table)}</code>;
      })}
    </div>
    {kind === 'removal' ? <p>The scan found zero rows, no declared foreign keys, and no recorded dependents.
      Check application queries, jobs, and migrations before planning removal.</p> : <>
      <p>These tables share {count(candidate.columnCount, 'column')} with matching names, types, and nullability.
        Confirm their purpose, keys, dependencies, and data before consolidating them.</p>
      {candidate.tableCount > candidate.objects.length && <p className="muted">
        Showing {candidate.objects.length} of {candidate.tableCount} tables in this group.</p>}
      <Entry title="Matching columns">
        <ul>{candidate.columns.map(column => <li key={column.name}>
          <code>{column.name}</code> · {column.type} · {column.nullable ? 'nullable' : 'required'}
        </li>)}</ul>
        {candidate.columnCount > candidate.columns.length && <p className="muted">
          Showing {candidate.columns.length} of {candidate.columnCount} columns.</p>}
      </Entry>
    </>}
    <div className="actions">
      <button type="button" disabled={model !== 'ready' || pending || Boolean(proposal)} onClick={propose}>Ask AI for a proposal</button>
    </div>
    <Status message={pending ? 'Drafting a proposal from the scan metadata…' : error} error={Boolean(error)}/>
    {proposal && <div className="detail-section" role="status">
      <strong>AI proposal</strong>
      <p>{proposal.summary}</p><ul>{proposal.checks.map((check, index) => <li key={index}>{check}</li>)}</ul>
    </div>}
  </article>;
}
