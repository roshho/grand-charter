import React, { useLayoutEffect, useRef, useState } from 'react';
import { count, Detail, Entry, Pagination, Table } from './ui.jsx';
import { ForeignKeyCards } from './foreign-key-panel.jsx';
import { qualified, relationKey } from './foreign-keys.js';
import { JoinSuggestions } from './relationship-graph.jsx';

const withinSchema = (objects, schema) => schema ? objects.filter(object => object.schema === schema) : objects;
const PAGE_SIZE = 12;
const relationType = relation => relation.kind.includes('view') ? 'views'
  : relation.kind.includes('table') ? 'tables' : 'other';

export function getRelationPage(relations, schema, search, kind, selected, requestedPage) {
  const needle = search.trim().toLowerCase();
  const visible = withinSchema(relations, schema).filter(relation =>
    (!kind || kind === relationType(relation)) &&
    (qualified(relation).toLowerCase().includes(needle) ||
    relation.columns.some(column => column.name.toLowerCase().includes(needle))));
  const index = visible.findIndex(item => relationKey(item) === selected);
  const last = Math.max(0, Math.ceil(visible.length / PAGE_SIZE) - 1);
  const page = Math.min(last, Math.max(0, requestedPage ?? Math.floor(index / PAGE_SIZE)));
  const start = page * PAGE_SIZE;
  const items = visible.slice(start, start + PAGE_SIZE);
  const relation = items.includes(visible[index]) ? visible[index] : items[0];
  return { items, relation, page, start, total: visible.length };
}

export function Relations({ page, setPage, search, setSearch, kind, setKind, select, ...detail }) {
  const { items, relation, start, total } = page;
  const list = useRef(null);
  useLayoutEffect(() => { list.current.scrollTop = 0; }, [page.page, search, kind]);
  return <section id="relations-panel" className="panel relation-layout" aria-label="Relations">
    <aside className="relation-sidebar">
      <label htmlFor="relation-search">Find a table or view</label>
      <input id="relation-search" type="search" placeholder="Search names or columns" value={search}
        onChange={event => setSearch(event.target.value)}/>
      <label htmlFor="relation-kind" className="sr-only">Relation type</label>
      <select id="relation-kind" value={kind} onChange={event => setKind(event.target.value)}>
        <option value="">Tables and views</option><option value="tables">Tables</option>
        <option value="views">Views</option><option value="other">Other relations</option>
      </select>
      <div id="relation-list" className="relation-list" ref={list}>
        {items.map(item => <button key={relationKey(item)} type="button" className="relation-option"
          data-relation={relationKey(item)} aria-pressed={item === relation}
          onClick={() => select(relationKey(item), window.matchMedia('(max-width: 700px)').matches)}>
          <strong>{item.name}</strong><span>{item.schema} · {item.kind}</span>
        </button>)}
      </div>
      <Pagination id="relation" label="Relation pages" page={page.page} setPage={setPage}
        start={start} end={start + items.length} total={total} hide={!total}/>
    </aside>
    <RelationDetail key={relation ? relationKey(relation) : ''} relation={relation} {...detail}/>
  </section>;
}

function RelationDetail({ relation, catalog, openRelation, openGraph, explain, interpretation, joins, schema, focus }) {
  const detail = useRef(null);
  useLayoutEffect(() => {
    if (!focus) return;
    const node = detail.current;
    if (focus.index) {
      const definitions = node.querySelector('#relation-definitions');
      if (!definitions) return;
      definitions.open = true;
      ([...definitions.querySelectorAll('[data-index]')].find(row => row.dataset.index === focus.index)
        ?? definitions.querySelector('summary'))?.focus();
    } else node.querySelector('h3')?.focus();
  }, [focus]);
  if (!relation) return <div id="relation-detail" className="panel-content"><p className="muted">No matching tables or views.</p></div>;

  const id = relationKey(relation);
  const keys = catalog.byRelation.get(id) ?? [];
  const primary = relation.constraints.find(key => key.type === 'primary key');
  const outgoing = keys.filter(edge => edge.from === relation);
  const foreignColumns = new Set(outgoing.flatMap(edge => edge.key.columns));
  const hasDefinitions = relation.viewDefinition || relation.partitionKey || relation.partitionBound ||
    relation.parents.length || relation.constraints.length || relation.indexes.length || relation.triggers.length ||
    relation.rowSecurity || relation.policies.length;
  return <div id="relation-detail" className="panel-content" ref={detail}>
    <a className="back-to-relations" href="#relation-search">↑ Back to relation search</a>
    <div className="relation-heading">
      <div><p className="object-kind">{relation.schema} · {relation.kind}</p><h3 tabIndex={-1}>{relation.name}</h3></div>
      <button type="button" onClick={() => explain(relation)}>Explain with AI</button>
    </div>
    {relation.comment && <p>{relation.comment}</p>}
    {interpretation && <p className="callout">{interpretation}</p>}
    <dl className="relation-summary">
      {[
        ['Columns', relation.columns.length], ['Primary key', primary?.columns.join(', ') || 'None declared'],
        ['Foreign keys', outgoing.length], ['Referenced by', keys.filter(edge => relationKey(edge.to) === id).length]
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
    <Detail title="Columns">
      <Table headers={['Name', 'Type', 'Key', 'Required', 'Default or expression']}
        rows={relation.columns.map(column => [
          <code>{column.name}</code>, <code>{column.type}</code>,
          [primary?.columns.includes(column.name) && 'PK', foreignColumns.has(column.name) && 'FK'].filter(Boolean).join(', '),
          column.nullable ? 'No' : 'Yes', <code>{column.default ?? (column.identity ? 'identity' : '')}</code>
        ])}/>
    </Detail>
    <section className="detail-section">
      <div className="relation-heading"><h4>Relationships</h4>
        <button type="button" className="link-button" onClick={() => openGraph(relation)}>View graph</button></div>
      {keys.length ? <ForeignKeyCards keys={keys} openRelation={openRelation} relations={catalog.relations}/>
        : <p className="muted">No declared foreign keys connect this relation.</p>}
      <div className="inline-joins"><JoinSuggestions relation={relation} schema={schema} joins={joins}/></div>
    </section>
    {Boolean(hasDefinitions) && <Entry title="Database definitions" id="relation-definitions">
      {relation.viewDefinition && <Detail title="View definition"><pre>{relation.viewDefinition}</pre></Detail>}
      {(relation.partitionKey || relation.partitionBound) && <Detail title="Partitioning">
        <pre>{[relation.partitionKey, relation.partitionBound].filter(Boolean).join('\n')}</pre></Detail>}
      {!!relation.parents.length && <Detail title="Parent relations"><p>{relation.parents.map(qualified).join(', ')}</p></Detail>}
      {!!relation.constraints.length && <Detail title="Constraints"><Table headers={['Name', 'Definition']}
        rows={relation.constraints.map(item => [item.name, <code>{item.definition}</code>])}/></Detail>}
      {!!relation.indexes.length && <Detail title="Indexes"><Table headers={['Name', 'Method', 'Definition']}
        rows={relation.indexes.map(item => [item.name, item.method, <code>{item.definition}</code>])}
        rowProps={index => ({ 'data-index': relation.indexes[index].name, tabIndex: -1 })}/></Detail>}
      {!!relation.triggers.length && <Detail title="Triggers">{relation.triggers.map(item =>
        <Entry key={item.name} title={item.name}><pre>{item.definition}</pre></Entry>)}</Detail>}
      {(relation.rowSecurity || !!relation.policies.length) && <Detail title="Row security">
        <p className="muted">{relation.rowSecurity ? 'Enabled' : 'Disabled'}</p>
        {relation.policies.map(item => <Entry key={item.name} title={item.name} subtitle={`${item.command} · ${item.roles.join(', ')}`}>
          <pre>{JSON.stringify(item, null, 2)}</pre></Entry>)}
      </Detail>}
    </Entry>}
  </div>;
}

export function Objects({ snapshot, schema, focus }) {
  const panel = useRef(null);
  useLayoutEffect(() => {
    if (!focus) return;
    const entry = [...panel.current.querySelectorAll('[data-object]')].find(item => item.dataset.object === focus.id);
    if (entry) {
      entry.open = true;
      entry.querySelector('summary').focus();
    }
  }, [focus]);
  const groups = [['Types', snapshot.types], ['Sequences', snapshot.sequences],
    ['Routines', snapshot.routines], ['Extensions', snapshot.extensions]]
    .map(([label, objects]) => [label, withinSchema(objects, schema)]).filter(([, items]) => items.length);
  return <section id="objects-panel" className="panel panel-content" ref={panel}>
    <h3>Types &amp; objects</h3>
    {groups.length ? groups.map(([label, objects]) => <Detail key={label} title={`${label} (${objects.length})`}>
      {objects.map((object, index) => <Entry key={index} title={qualified(object)}
        subtitle={object.labels ? `enum · ${object.labels.join(', ')}` : object.kind ?? object.version ?? object.type}
        data-object={relationKey(object)}><pre>{object.definition ?? JSON.stringify(object, null, 2)}</pre></Entry>)}
    </Detail>) : <p className="muted">No additional objects in this selection.</p>}
  </section>;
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

export function Interfaces({ sample, schema, scopes, onSample, status, busy }) {
  const observed = sample && withinSchema(sample.interfaces, schema);
  const skipped = sample && withinSchema(sample.interfaceCoverage, schema);
  const title = observed ? `Observed JSON interfaces (${observed.length})` : 'Observed JSON interfaces';
  return <section id="interfaces-panel" className="panel panel-content">
    <h3>{title}</h3>
    {observed && <>
      <p className="muted">Inferred from up to 25 rows per table or materialized view. Declared application interfaces require source code.</p>
      {observed.map(item => <Entry key={JSON.stringify([item.schema, item.table, item.column])}
        title={`${item.schema}.${item.table}.${item.column}`} subtitle={count(item.samples, 'sample')}>
        <pre>{typeExpression(item.variants)}</pre></Entry>)}
      {!observed.length && <p className="muted">No JSON shapes were observed in this selection.</p>}
      {!!skipped.length && <Detail title="Sampling coverage"><Table headers={['Relation or column', 'Status']}
        rows={skipped.map(item => [[item.schema, item.table, item.column].filter(Boolean).join('.'), item.status])}/></Detail>}
    </>}
    <div className="actions">{scopes.map(([label, scope]) =>
      <button key={label} type="button" disabled={busy} onClick={() => onSample(scope)}>{label}</button>)}</div>
    <p className={status?.error ? 'error' : 'muted'} role="status">{status?.message}</p>
  </section>;
}

const quote = name => `"${name.replaceAll('"', '""')}"`;
const indexName = object => `${quote(object.schema)}.${quote(object.name)}`;
export const findingKey = finding => JSON.stringify([finding.code, finding.objects, finding.evidence]);

function ReviewCard({ finding, decision, saveDecision, inspectObject }) {
  const [keep, setKeep] = useState(0);
  const [status, setStatus] = useState('');
  return <article className="review-card">
    <h4>{finding.title}</h4><p>{finding.action}</p>
    <div className="actions">{finding.objects.map(object => <button key={relationKey(object)} type="button"
      onClick={() => inspectObject(object)}>Inspect {qualified(object)}</button>)}</div>
    <Entry title="Evidence"><pre>{finding.evidence.join('\n')}</pre></Entry>
    <label>Decision<select value={decision ?? ''} onChange={event =>
      setStatus(saveDecision(findingKey(finding), event.target.value) ? 'Decision saved.' : 'Decision saved for this session.')}>
      <option value="">Needs review</option><option value="planned">Plan a fix</option><option value="dismissed">Dismiss</option>
    </select></label>
    <p className="status" role="status">{status}</p>
    {finding.code === 'invalid-index' && <Entry title="View repair SQL"><pre>
      {`REINDEX INDEX CONCURRENTLY ${indexName(finding.objects[0])};`}</pre></Entry>}
    {finding.code === 'matching-indexes' && <Entry title="View cleanup SQL" subtitle="Draft for migration review">
      <label>Index to keep<select value={keep} onChange={event => setKeep(Number(event.target.value))}>
        {finding.objects.map((object, index) => <option key={index} value={index}>{object.name}</option>)}
      </select></label>
      <pre>{finding.objects.filter((_, index) => index !== keep)
        .map(object => `DROP INDEX CONCURRENTLY ${indexName(object)};`).join('\n')}</pre>
    </Entry>}
  </article>;
}

export function Review({ active, snapshot, schema, decisions, saveDecision, inspectObject }) {
  const findings = (snapshot.cleanupReview ?? []).filter(finding =>
    !schema || finding.objects.some(object => object.schema === schema));
  return <section id="review-panel" className="panel panel-content" aria-labelledby="review-title" hidden={!active}>
    <h3 id="review-title">Schema review</h3>
    <p className="muted">Inspect the affected objects and record a decision for each finding.</p>
    <div id="review-findings" className="detail-section">{findings.length ? findings.map(finding => {
      const id = findingKey(finding);
      return <ReviewCard key={id} finding={finding} decision={decisions[id]} saveDecision={saveDecision} inspectObject={inspectObject}/>;
    }) : <p className="muted">No cleanup candidates in this selection.</p>}</div>
  </section>;
}
