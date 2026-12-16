import React, { useState } from 'react';
import { describeValidation, qualified, relationKey } from './foreign-keys.js';
import { Pagination, Table } from './ui.jsx';

export function ForeignKeyCards({ keys, openRelation, relations }) {
  const link = relation => relations.has(relationKey(relation))
    ? <button type="button" className="link-button" onClick={() => openRelation(relation)}>{qualified(relation)}</button>
    : <strong>{qualified(relation)}</strong>;
  return <div className="key-list">
    {keys.map(({ from, to, key, columns, keyName, keyType }) =>
      <article className="key-card" key={JSON.stringify([relationKey(from), key.name])}>
        <div className="key-heading">{link(from)}<span className="muted">references</span>{link(to)}</div>
        <p className="key-mapping">
          {key.columns.map((column, index) => <code key={column}>{column} → {columns[index]}</code>)}
        </p>
        <p className="key-target">{keyName ? `${keyType ?? 'unique key'} · ${keyName}` : 'Referenced unique key'}</p>
        <details className="key-details">
          <summary>{key.name}</summary><p>{describeValidation(key)}</p>
          <Table headers={['Foreign key column', 'Referenced column']}
            rows={key.columns.map((column, index) => [column, columns[index]])}/>
          <pre>{key.definition}</pre>
        </details>
      </article>)}
  </div>;
}

export function ForeignKeyPanel({ active, catalog, schema, openRelation }) {
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const needle = search.trim().toLowerCase();
  const results = catalog.keys.filter(({ from, to, key, columns, keyName }) =>
    (!schema || from.schema === schema || to.schema === schema) &&
    [qualified(from), qualified(to), key.name, keyName, ...key.columns, ...columns]
      .some(value => value?.toLowerCase().includes(needle)));
  const size = 12;
  const start = page * size;
  return <section id="relationships-panel" className="panel panel-content" aria-labelledby="foreign-key-title" hidden={!active}>
    <h3 id="foreign-key-title">Foreign keys</h3>
    <p className="muted">Trace which columns reference a primary key, unique constraint, or unique index.</p>
    <label htmlFor="foreign-key-search">Find a foreign key</label>
    <input id="foreign-key-search" type="search" placeholder="Search tables, columns, or constraint names" value={search}
      onChange={event => { setSearch(event.target.value); setPage(0); }}/>
    <div id="foreign-key-results">{results.length
      ? <ForeignKeyCards keys={results.slice(start, start + size)} openRelation={openRelation} relations={catalog.relations}/>
      : <p className="callout">No matching foreign keys.</p>}</div>
    <Pagination id="foreign-key" label="Foreign key pages" page={page} setPage={setPage} start={start}
      end={Math.min(start + size, results.length)} total={results.length} hide={results.length <= size}/>
  </section>;
}
