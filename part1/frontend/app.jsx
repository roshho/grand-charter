import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { post } from './api.js';
import { findingKey, getRelationPage, Interfaces, Objects, Relations, Review } from './catalog-panels.jsx';
import { ComparePanel } from './compare-panel.jsx';
import { AiGuide } from './ai-guide.jsx';
import { ForeignKeyPanel } from './foreign-key-panel.jsx';
import { indexCatalog, relationKey } from './foreign-keys.js';
import { QueryPanel } from './query-panel.jsx';
import { RelationshipGraph, useJoinSuggestions } from './relationship-graph.jsx';
import { TableCleanup } from './table-cleanup.jsx';
import { datasourceKey } from './snapshot-history.js';
import { loadJoinReviews } from './join-reviews.js';
import { count, Status } from './ui.jsx';
import './style.css';

const tabs = [
  ['relations', 'Relations'], ['relationships', 'Foreign keys'], ['graph', 'Relationship graph'],
  ['objects', 'Types & objects'], ['interfaces', 'Interfaces'], ['review', 'Schema review'], ['cleanup', 'Table cleanup'],
  ['ai', 'AI guide'], ['query', 'Text to SQL'], ['compare', 'Compare']
];

const decisionStorageKey = connection => `schema-explorer:cleanup:${datasourceKey(connection)}`;

function readDecisions(connection) {
  try {
    const decisions = JSON.parse(localStorage.getItem(decisionStorageKey(connection)));
    return decisions && typeof decisions === 'object' && !Array.isArray(decisions) ? decisions : {};
  } catch {
    return {};
  }
}

function App() {
  const [url, setUrl] = useState('');
  const [showSecret, setShowSecret] = useState(false);
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(false);
  const [capture, setCapture] = useState(null);
  const current = useRef(null);
  const [tab, setTab] = useState('relations');
  const [model, setModel] = useState('loading');

  useEffect(() => {
    fetch('/api/status').then(response => {
      if (!response.ok) throw new Error('Configuration unavailable');
      return response.json();
    }).then(({ textToSql }) => setModel(textToSql ? 'ready' : 'unavailable')).catch(() => setModel('error'));
  }, []);

  async function analyze(connection, refresh = false) {
    if (loading) return;
    setLoading(true);
    setStatus({ message: 'Reading the PostgreSQL catalog…' });
    try {
      const result = await post('schema', { connection, includeInterfaces: false, refresh });
      const next = { ...result, connection, id: (current.current?.id ?? 0) + 1 };
      current.current = next;
      setCapture(next);
      setUrl('');
      setShowSecret(false);
      setStatus({ message: `Connected to ${result.snapshot.database}` });
    } catch (error) {
      setStatus({ message: error.message, error: true });
    } finally {
      setLoading(false);
    }
  }

  return <>
    <header className="masthead"><div className="masthead-inner">
      <span className="brand-mark" aria-hidden="true"></span><span className="brand">Grand Charter</span>
      <span className="platform">PostgreSQL</span>
    </div></header>
    <main>
      <section className="connection-card" aria-labelledby="connection-title">
        <div className="connection-copy">
          <h1 id="connection-title">Schema Explorer</h1>
          <p>Connect to PostgreSQL to browse tables, trace relationships, and review your schema.</p>
        </div>
        <form id="connection-form" method="post" autoComplete="off" onSubmit={event => {
          event.preventDefault();
          analyze(url.trim());
        }}>
          <label htmlFor="connection">Connection URL</label>
          <div className="connection-fields">
            <div className="secret-field">
              <input id="connection" type={showSecret ? 'text' : 'password'} spellCheck={false} required
                autoCapitalize="none" placeholder="postgres://user:password@host:5432/database"
                value={url} onChange={event => setUrl(event.target.value)}/>
              <button id="secret-toggle" type="button" className="text-button" aria-pressed={showSecret}
                onClick={() => setShowSecret(!showSecret)}>{showSecret ? 'Hide' : 'Show'}</button>
            </div>
            <button id="connect" className="primary" type="submit" disabled={loading}>Analyze schema</button>
          </div>
          <Status id="connection-status" message={status?.message} error={status?.error}/>
        </form>
      </section>
      {capture && <Workspace key={capture.id} capture={capture} model={model} tab={tab} setTab={setTab}
        loading={loading} analyze={analyze} setStatus={setStatus} isCurrent={() => current.current === capture}/>}
    </main>
  </>;
}

function useInterfaceSampling(connection, snapshot) {
  const [sample, setSample] = useState(null);
  const pending = useRef(null);
  const full = useRef(null);
  const [scoped, setScoped] = useState(() => new Map());
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);

  function sampleAll() {
    if (full.current) return Promise.resolve(full.current);
    pending.current ??= post('interfaces', { connection }).then(result => {
      const columns = new Map(snapshot.relations.map(relation => [relationKey(relation),
        new Set(relation.columns.filter(column => column.typeSchema === 'pg_catalog' &&
          ['json', 'jsonb'].includes(column.typeName)).map(column => column.name))]));
      const belongs = ({ schema, table, column }) => {
        const names = columns.get(relationKey({ schema, name: table }));
        return column ? names?.has(column) : names?.size > 0;
      };
      const sampled = {
        ...result, interfaces: result.interfaces.filter(belongs), interfaceCoverage: result.interfaceCoverage.filter(belongs)
      };
      full.current = sampled;
      setSample(sampled);
      return sampled;
    }).finally(() => { pending.current = null; });
    return pending.current;
  }

  async function sampleScope(key, scope) {
    setBusy(true);
    setStatus({ key, message: 'Sampling JSON…' });
    try {
      if (scope) {
        const result = await post('interfaces', { connection, scope });
        setScoped(previous => {
          const next = new Map(previous);
          next.delete(key);
          next.set(key, result);
          if (next.size > 8) next.delete(next.keys().next().value);
          return next;
        });
        setStatus({ key, message: `Sampled ${scope.table ?? scope.schema}.` });
      } else {
        await sampleAll();
        setScoped(previous => {
          const next = new Map(previous);
          next.delete(key);
          return next;
        });
        setStatus(null);
      }
    } catch (error) {
      setStatus({ key, message: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  return { sample, sampleAll, scoped, sampleScope, busy, status };
}

function Workspace({ capture: { snapshot, connection, databases }, model, tab, setTab, loading, analyze, setStatus, isCurrent }) {
  const [schema, setSchema] = useState('');
  const [selection, setSelection] = useState(null);
  const [pageNumber, setPageNumber] = useState(null);
  const [search, setSearch] = useState('');
  const [kind, setKind] = useState('');
  const [focusRequest, setFocusRequest] = useState(null);
  const [graphRequest, setGraphRequest] = useState(null);
  const [aiRequest, setAiRequest] = useState(null);
  const [interpretations, setInterpretations] = useState(() => new Map());
  const [decisions, setDecisions] = useState(() => readDecisions(connection));
  const [savedJoins] = useState(() => loadJoinReviews(connection, snapshot));
  const [downloading, setDownloading] = useState(false);
  const catalog = useMemo(() => indexCatalog(snapshot), [snapshot]);
  const joins = useJoinSuggestions(connection, snapshot, savedJoins);
  const sampling = useInterfaceSampling(connection, snapshot);
  const exportOptions = useRef(null);
  exportOptions.current = { candidates: joins.candidates, decisions };

  const page = getRelationPage(snapshot.relations, schema, search, kind, selection, pageNumber);
  const selected = tab === 'relations' ? (page.relation ? relationKey(page.relation) : null) : selection;
  const relation = catalog.relations.get(selected);
  const sampleKey = JSON.stringify([schema, selected]);
  const scopes = [];
  if (!sampling.sample) scopes.push(['Sample JSON interfaces', null]);
  if (schema) scopes.push([`Sample schema ${schema}`, { schema }]);
  if (relation && (!schema || relation.schema === schema)) {
    scopes.push([`Sample table ${relation.name}`, { schema: relation.schema, table: relation.name }]);
  }

  function navigate(next) {
    if (tab === 'relations') setSelection(selected);
    setFocusRequest(null);
    setTab(next);
  }

  function selectRelation(id) {
    setSelection(id);
    setPageNumber(null);
    setFocusRequest(null);
  }

  function scopeTo(object) {
    if (schema && schema !== object.schema) setSchema(object.schema);
  }

  function openRelation(object, index) {
    scopeTo(object);
    selectRelation(relationKey(object));
    setSearch('');
    setKind('');
    setFocusRequest({ index });
    setTab('relations');
  }

  function inspectObject(object) {
    if (object.table) {
      openRelation({ schema: object.schema, name: object.table }, object.name);
      return;
    }
    scopeTo(object);
    setFocusRequest({ id: relationKey(object) });
    setTab('objects');
  }

  function saveDecision(id, value) {
    const next = { ...decisions };
    if (value) next[id] = value;
    else delete next[id];
    setDecisions(next);
    try {
      localStorage.setItem(decisionStorageKey(connection), JSON.stringify(next));
      return true;
    } catch {
      return false;
    }
  }

  function withReviews(sample) {
    const { candidates, decisions: current } = exportOptions.current;
    const exported = { ...snapshot, ...sample };
    if (candidates.length) exported.suggestedRelationships = candidates;
    if (Object.keys(current).length) exported.cleanupReview = snapshot.cleanupReview?.map(finding => {
      const decision = current[findingKey(finding)];
      return decision ? { ...finding, decision } : finding;
    });
    return exported;
  }

  async function download() {
    setDownloading(true);
    try {
      let sample;
      try {
        sample = await sampling.sampleAll();
      } catch (error) {
        if (isCurrent()) setStatus({ message: `JSON sampling failed. Exporting the catalog. ${error.message}`, error: true });
      }
      if (!isCurrent()) return;
      const file = new Blob([JSON.stringify(withReviews(sample), null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(file);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${snapshot.database.replace(/[^a-zA-Z0-9_-]/g, '_')}-schema.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } finally {
      setDownloading(false);
    }
  }

  return <section id="workspace" aria-label="Database explorer">
    <div className="workspace-heading">
      <div>
        <h2 id="database-title">{snapshot.database}</h2>
        <p id="database-summary" className="muted">{[
          count(snapshot.schemas.length, 'schema'), count(snapshot.relations.length, 'relation'),
          sampling.sample && count(sampling.sample.interfaces.length, 'observed interface')
        ].filter(Boolean).join(' · ')}</p>
      </div>
      <div className="toolbar">
        <label htmlFor="database" className="sr-only">Database</label>
        <select id="database" title="Switch database" disabled={loading} value={snapshot.database}
          onChange={event => {
            const url = new URL(connection);
            url.pathname = `/${encodeURIComponent(event.target.value)}`;
            analyze(url.href);
          }}>{databases.map(name => <option key={name}>{name}</option>)}</select>
        <button type="button" id="refresh-schema" disabled={loading} onClick={() => analyze(connection, true)}>Refresh schema</button>
        <button type="button" id="download" className="primary" disabled={downloading} onClick={download}>Download JSON</button>
      </div>
    </div>
    <p id="empty-database" className="callout" hidden={Boolean(snapshot.relations.length)}>{databases.length > 1
      ? 'This database has no user tables or views. Select another database from the picker above.'
      : 'This database has no user tables or views.'}</p>
    <div className="tool-strip">
      <nav id="tabs" aria-label="Schema explorer sections">{tabs.map(([id, label]) =>
        <button key={id} type="button" data-tab={id} aria-pressed={tab === id} onClick={() => navigate(id)}>{label}</button>)}</nav>
      <label htmlFor="schema-filter" className="sr-only">Filter by schema</label>
      <select id="schema-filter" value={schema} onChange={event => {
        setSchema(event.target.value);
        setPageNumber(null);
        setFocusRequest(null);
      }}>
        <option value="">All schemas</option>{snapshot.schemas.map(name => <option key={name}>{name}</option>)}
      </select>
    </div>
    {tab === 'relations' && <Relations page={page} setPage={number => { setPageNumber(number); setFocusRequest(null); }}
      search={search} setSearch={value => { setSearch(value); setPageNumber(null); setFocusRequest(null); }}
      kind={kind} setKind={value => { setKind(value); setPageNumber(null); setFocusRequest(null); }}
      select={selectRelation} catalog={catalog} openRelation={openRelation}
      openGraph={item => { selectRelation(relationKey(item)); setGraphRequest({}); setTab('graph'); }}
      explain={item => { selectRelation(relationKey(item)); setAiRequest({}); setTab('ai'); }}
      interpretation={interpretations.get(selected)} joins={joins} schema={schema} focus={focusRequest}/>}
    <ForeignKeyPanel key={schema} active={tab === 'relationships'} catalog={catalog} schema={schema} openRelation={openRelation}/>
    <RelationshipGraph active={tab === 'graph'} connection={connection} snapshot={snapshot} relations={catalog.relations} keys={catalog.keys}
      scope={schema} selected={selected} onFocus={selectRelation} joins={joins} focusRequest={graphRequest}/>
    {tab === 'objects' && <Objects snapshot={snapshot} schema={schema} focus={focusRequest}/>}
    {tab === 'interfaces' && <Interfaces sample={sampling.scoped.get(sampleKey) ?? sampling.sample} schema={schema}
      scopes={scopes} onSample={scope => sampling.sampleScope(sampleKey, scope)} busy={sampling.busy}
      status={sampling.status?.key === sampleKey ? sampling.status : null}/>}
    <Review active={tab === 'review'} snapshot={snapshot} schema={schema} decisions={decisions}
      saveDecision={saveDecision} inspectObject={inspectObject}/>
    <TableCleanup key={`cleanup:${schema}`} active={tab === 'cleanup'} connection={connection} schema={schema}
      model={model} relations={catalog.relations} openRelation={openRelation}/>
    <AiGuide active={tab === 'ai'} model={model} snapshot={snapshot} catalog={catalog} selected={selected} schema={schema}
      request={aiRequest} openRelation={openRelation}
      remember={entries => setInterpretations(previous => new Map([...previous, ...entries]))}/>
    <QueryPanel active={tab === 'query'} model={model} connection={connection} snapshot={snapshot} schema={schema} reviews={joins.reviews}/>
    <ComparePanel active={tab === 'compare'} connection={connection} snapshot={snapshot}
      prepareExport={async () => withReviews(await sampling.sampleAll())} isCurrent={isCurrent}/>
  </section>;
}

createRoot(document.getElementById('root')).render(<App/>);
