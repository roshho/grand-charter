import React, { useEffect, useRef, useState } from 'react';
import { post } from './api.js';
import { count, Status } from './ui.jsx';
import { qualified, relationKey } from './foreign-keys.js';

function contextFor(snapshot, catalog, selected, schema, mode) {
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

export function AiGuide({ active, model, snapshot, catalog, selected, schema, request, openRelation, remember }) {
  const picker = useRef(null);
  const [selection, setSelection] = useState({ request: null, mode: 'schema' });
  const [reports, setReports] = useState(() => new Map());
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const relation = catalog.relations.get(selected);
  const requestedMode = selection.request === request ? selection.mode : 'relation';
  const mode = relation ? requestedMode : 'schema';
  const id = JSON.stringify(mode === 'relation' ? [mode, selected] : [mode, schema]);
  const report = reports.get(id);
  useEffect(() => { if (request) picker.current.focus(); }, [request]);

  async function explain(event) {
    event.preventDefault();
    try {
      const { included, metadata } = contextFor(snapshot, catalog, selected, schema, mode);
      setError(null);
      setPending(id);
      const response = await post('explain', { metadata });
      setReports(previous => new Map(previous).set(id, { included, metadata, response }));
      remember(response.relations.map(item => [relationKey(included[item.id]), item.purpose]));
    } catch (failure) {
      setError({ id, message: failure.message });
    } finally {
      setPending(null);
    }
  }

  const modelError = model === 'unavailable' ? 'Set AI_GATEWAY_API_KEY on the server and restart to enable the AI guide.'
    : model === 'error' ? 'Unable to check model configuration. Reload the explorer and try again.' : '';
  return <section id="ai-panel" className="panel panel-content" aria-labelledby="ai-title" hidden={!active}>
    <h3 id="ai-title">AI schema guide</h3>
    <p className="muted">Get a plain-language explanation of what your schema appears to store and how its tables fit together. The AI gateway receives catalog metadata only.</p>
    <form id="ai-form" onSubmit={explain}>
      <label htmlFor="ai-scope">What would you like to understand?</label>
      <select id="ai-scope" ref={picker} value={mode} onChange={event => setSelection({ request, mode: event.target.value })}>
        <option value="schema">{schema ? `Schema overview · ${schema}` : 'Database overview'}</option>
        {relation && <option value="relation">Table and neighbors · {qualified(relation)}</option>}
      </select>
      <button className="primary" id="ai-generate" type="submit"
        disabled={Boolean(pending) || model !== 'ready' || !snapshot.relations.length}>Explain</button>
    </form>
    <Status id="ai-status" message={modelError || (error?.id === id ? error.message : pending ? 'Generating an explanation…' : '')}
      error={Boolean(modelError) || error?.id === id}/>
    <div id="ai-output">{report && <Explanation report={report} openRelation={openRelation}/>}</div>
  </section>;
}

function Explanation({ report: { included, metadata, response }, openRelation }) {
  const coverage = count(included.length, 'relation') +
    (metadata.omittedRelations ? ` shown of ${included.length + metadata.omittedRelations} in scope` : '');
  return <>
    <section className="callout ai-summary">
      <h4>{metadata.scope}</h4><p>{response.overview}</p><p className="muted">{coverage}</p>
    </section>
    {!!response.relations.length && <>
      <h4>What the tables appear to store</h4>
      <div className="key-list">{response.relations.map(({ id, purpose }, index) => <article className="key-card" key={index}>
        <button className="link-button" type="button" onClick={() => openRelation(included[id])}>{qualified(included[id])}</button>
        <p>{purpose}</p>
      </article>)}</div>
    </>}
    {[['How the tables connect', response.relationships], ['Questions to verify', response.questions]]
      .filter(([, lines]) => lines.length).map(([label, lines]) => <React.Fragment key={label}>
        <h4>{label}</h4><ul>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul>
      </React.Fragment>)}
  </>;
}
