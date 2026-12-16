import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { post } from './api.js';
import { describeValidation, qualified, relationKey } from './foreign-keys.js';
import { saveJoinReviews } from './join-reviews.js';
import { Status, Table } from './ui.jsx';

const keyLabel = (relation, columns) => `${qualified(relation)} (${columns.join(', ')})`;
const nodeWidth = 200;
const nodeHeight = 56;
const columnWidth = 280;
const rowHeight = 84;
const padding = 28;
const MAX_GRAPH_NODES = 500;
const MAX_GRAPH_EDGES = 1000;

function edgePath(from, to, offset) {
  if (from === to) {
    const right = from.x + nodeWidth;
    const center = from.y + nodeHeight / 2 + offset / 2;
    const bend = right + 42 + Math.abs(offset) / 2;
    return `M ${right} ${center - 10} C ${bend} ${center - 32}, ${bend} ${center + 32}, ${right} ${center + 10}`;
  }
  const startY = from.y + nodeHeight / 2 + offset;
  const endY = to.y + nodeHeight / 2 + offset;
  if (from.x === to.x) {
    const right = from.x + nodeWidth;
    const bend = right + 48 + offset / 2;
    return `M ${right} ${startY} C ${bend} ${startY}, ${bend} ${endY}, ${right} ${endY}`;
  }
  const forward = to.x > from.x;
  const start = from.x + (forward ? nodeWidth : 0);
  const end = to.x + (forward ? 0 : nodeWidth);
  const middle = (start + end) / 2;
  return `M ${start} ${startY} C ${middle} ${startY}, ${middle} ${endY}, ${end} ${endY}`;
}

function declaredEdges(keys) {
  return keys.map(({ from, to, key, columns, keyName, keyType }) => ({
    id: JSON.stringify([from.schema, from.name, key.name]),
    from, to, key, keyName, keyType,
    name: key.name, columns: key.columns, references: columns,
    status: key.validated ? 'Declared · Validated' : 'Declared · Not validated'
  }));
}

const evidenceStatuses = {
  'no-values': 'No eligible values', denied: 'Read permission denied',
  timeout: 'Check timed out', skipped: 'Skipped due to the time budget', 'candidate-limit': 'Skipped at the candidate limit'
};
const suggestionKey = result => JSON.stringify([result.source, result.target]);
const reviewable = result => result?.status === 'checked' && result.matchedKeys > 0;
const reviewLabels = { suggested: 'Suggested', approved: 'Approved', dismissed: 'Dismissed', unreviewed: 'Unreviewed' };

function evidenceText(result) {
  if (result.status !== 'checked') return evidenceStatuses[result.status];
  const rate = (100 * result.matchedKeys / result.checkedKeys).toFixed(1);
  const sample = result.checkedKeys < 20 ? ' · Small sample' : '';
  return `${result.matchedKeys} of ${result.checkedKeys} distinct keys matched (${rate}%)${sample}`;
}

function suggestedEdges(candidates) {
  return candidates.filter(result => reviewable(result) && result.reviewStatus !== 'dismissed')
    .map(result => ({
      id: suggestionKey(result), from: result.source, to: result.target,
      name: `${result.source.column} → ${result.target.column}`, columns: [result.source.column],
      references: [result.target.column], status: reviewLabels[result.reviewStatus], evidence: result
    }));
}

function overviewColumns(nodes, edges) {
  const neighbors = new Map([...nodes.keys()].map(id => [id, []]));
  for (const { from, to } of edges) {
    const source = relationKey(from);
    const target = relationKey(to);
    neighbors.get(source).push(target);
    neighbors.get(target).push(source);
  }
  const remaining = new Set(nodes.keys());
  const ordered = [];
  for (const id of nodes.keys()) {
    if (!remaining.delete(id)) continue;
    const connected = [id];
    for (const current of connected) {
      for (const neighbor of neighbors.get(current)) {
        if (remaining.delete(neighbor)) connected.push(neighbor);
      }
      ordered.push(nodes.get(current));
    }
  }
  const columns = Array.from({ length: Math.min(4, ordered.length) }, () => []);
  for (const [index, relation] of ordered.entries()) columns[index % columns.length].push(relation);
  return columns;
}

function boundedGraph(seeds, allEdges) {
  const seedIds = new Set(seeds.map(relationKey));
  const nodes = new Map(seeds.slice(0, MAX_GRAPH_NODES).map(relation => [relationKey(relation), relation]));
  const edges = [];
  let truncated = seeds.length > nodes.size;
  for (const edge of allEdges) {
    const from = relationKey(edge.from);
    const to = relationKey(edge.to);
    if (!seedIds.has(from) && !seedIds.has(to)) continue;
    const additional = Number(!nodes.has(from)) + Number(from !== to && !nodes.has(to));
    if (edges.length === MAX_GRAPH_EDGES || nodes.size + additional > MAX_GRAPH_NODES) {
      truncated = true;
      continue;
    }
    if (!nodes.has(from)) nodes.set(from, edge.from);
    if (!nodes.has(to)) nodes.set(to, edge.to);
    edges.push(edge);
  }
  return { nodes, edges, truncated };
}

export function useJoinSuggestions(connection, snapshot, saved) {
  const [reviews, setReviews] = useState(saved);
  const [reports, setReports] = useState(() => new Map());
  const [pending, setPending] = useState(null);
  const [message, setMessage] = useState('');
  const reviewStatuses = new Map(reviews.map(result => [suggestionKey(result), result.reviewStatus]));
  const reviewStatus = result => reviewStatuses.get(suggestionKey(result)) ??
    (reviewable(result) ? 'suggested' : 'unreviewed');

  const results = new Map();
  for (const report of reports.values()) {
    for (const result of report.suggestions ?? []) results.set(suggestionKey(result), result);
  }
  for (const result of reviews) {
    const key = suggestionKey(result);
    if (!reviewable(results.get(key))) results.set(key, result);
  }

  async function suggest({ schema, name }, scope) {
    if (pending !== null) return;
    const id = JSON.stringify([relationKey({ schema, name }), scope]);
    setPending(id);
    try {
      const report = await post('join-suggestions', { connection, source: { schema, name }, schema: scope });
      setReports(previous => {
        const next = new Map(previous);
        next.delete(id);
        return next.set(id, report);
      });
    } catch (error) {
      setReports(previous => new Map(previous).set(id, { ...previous.get(id), error: error.message }));
    } finally {
      setPending(null);
    }
  }

  function review(result, decision) {
    const key = suggestionKey(result);
    const next = reviews.filter(item => suggestionKey(item) !== key);
    next.push({ ...result, reviewStatus: decision });
    setReviews(next);
    setMessage(saveJoinReviews(connection, snapshot, next) ? ''
      : 'Review saved for this capture. Browser storage is unavailable.');
  }

  return {
    reviews, reports, pending, message, suggest, review, reviewStatus,
    candidates: [...results.values()].map(result => ({ ...result, reviewStatus: reviewStatus(result) }))
  };
}

const canCheckJoins = relation => ['table', 'partitioned table'].includes(relation?.kind);

function SuggestButton({ id, relation, schema, joins, hidden }) {
  return <button id={id} type="button" hidden={hidden || !canCheckJoins(relation)}
    disabled={joins.pending !== null} onClick={() => joins.suggest(relation, schema)}>Suggest joins</button>;
}

export function JoinSuggestions({ relation, schema, joins }) {
  return <>
    <SuggestButton relation={relation} schema={schema} joins={joins}/>
    <JoinEvidence relation={relation} schema={schema} joins={joins} inline/>
  </>;
}

function JoinEvidence({ relation, schema, joins, inline, hidden }) {
  const focus = relation && relationKey(relation);
  const id = JSON.stringify([focus, schema]);
  const report = joins.reports.get(id);
  const checking = joins.pending === id;
  const saved = joins.reviews.filter(result => relationKey(result.source) === focus);
  const candidates = new Map(saved.map(result => [suggestionKey(result), result]));
  for (const result of report?.suggestions ?? []) candidates.set(suggestionKey(result), result);
  const prefix = inline ? 'relation' : 'graph';
  const available = !hidden && canCheckJoins(relation);
  return <>
    <Status id={inline ? undefined : 'graph-review-status'} message={joins.message} error/>
    <section id={inline ? undefined : 'graph-suggestions'} className="detail-section" aria-label="Join suggestions"
      aria-live="polite" hidden={!available || !(report || checking || saved.length)}>
      <h4>Join suggestions</h4>
      {checking ? <p className="muted">Checking join candidates…</p> : report?.error &&
        <p className="error">{report.suggestions ? `Recheck failed. Showing the previous evidence. ${report.error}` : report.error}</p>}
      {!candidates.size && report?.suggestions && <p className="muted">No eligible join candidates in this scope.</p>}
      {!!candidates.size && <Table headers={['Source column', 'Candidate key', 'Evidence', 'Review']}
        rows={[...candidates.values()].map((result, index) => {
          const description = `${prefix}-join-candidate-${index}`;
          const decision = joins.reviewStatus(result);
          const label = reviewLabels[decision];
          return [result.source.column, <span id={description}>{keyLabel(result.target, [result.target.column])}</span>,
            evidenceText(result), reviewable(result) ? <div className="graph-review-actions">
              <span>{label}</span>
              {[['Approve', 'approved'], ['Dismiss', 'dismissed']].map(([text, value]) =>
                <button key={value} type="button" className="graph-edge-button" data-suggestion={suggestionKey(result)}
                  data-decision={value} aria-describedby={description} aria-pressed={decision === value}
                  onClick={() => joins.review(result, value)}>{text}</button>)}
            </div> : label];
        })}/>}
      {report?.limited && <p className="muted">Showing up to ten checked candidates.</p>}
    </section>
  </>;
}

function focusedColumns(focused, edges) {
  const focus = relationKey(focused);
  const before = new Map();
  const after = new Map();
  for (const { from, to } of edges) {
    const source = relationKey(from);
    const target = relationKey(to);
    if (source !== focus) before.set(source, from);
    if (target !== focus) after.set(target, to);
  }
  for (const id of before.keys()) after.delete(id);
  return [[...before.values()], [focused], [...after.values()]].filter(column => column.length);
}

function GraphCanvas({ columns, edges, relations, scope, focusId, overview, selectedEdge, inspect, focus }) {
  const viewport = useRef(null);
  const nodeToFocus = useRef(null);
  const rows = Math.max(0, ...columns.map(column => column.length));
  const width = 2 * padding + (columns.length - 1) * columnWidth + nodeWidth + 40;
  const height = 2 * padding + rows * rowHeight;
  const positions = new Map();
  columns.forEach((column, columnIndex) => column.forEach((relation, rowIndex) => {
    positions.set(relationKey(relation), {
      relation, x: padding + columnIndex * columnWidth,
      y: padding + (rowIndex + (overview ? 0 : (rows - column.length) / 2)) * rowHeight
    });
  }));

  const selected = positions.get(focusId);
  useLayoutEffect(() => {
    if (nodeToFocus.current) {
      const id = nodeToFocus.current;
      nodeToFocus.current = null;
      [...viewport.current.querySelectorAll('button')].find(button => button.dataset.relation === id)?.focus();
    }
    if (!selected || overview) return;
    const center = () => {
      const node = viewport.current;
      node.scrollLeft = selected.x + (nodeWidth - node.clientWidth) / 2;
      node.scrollTop = selected.y + (nodeHeight - node.clientHeight) / 2;
    };
    center();
    const resize = new ResizeObserver(center);
    resize.observe(viewport.current);
    return () => resize.disconnect();
  }, [focusId, overview, selected?.x, selected?.y, width, height]);

  const parallel = Map.groupBy(edges, edge => JSON.stringify([relationKey(edge.from), relationKey(edge.to)].sort()));
  return <div className="graph-viewport" role="region" aria-label="Relationship diagram" tabIndex={0}
    hidden={!columns.length} ref={viewport}>
    <div id="graph-canvas" className="graph-canvas" style={{ width, height }}>
      <svg width={width} height={height} aria-hidden="true">
        <defs><marker id="graph-arrow" viewBox="0 0 10 10" refX={9} refY={5}
          markerWidth={7} markerHeight={7} orient="auto"><path d="M 0 0 L 10 5 L 0 10 Z"/></marker></defs>
        {[...parallel.values()].flatMap(group => {
          const spacing = Math.min(12, 36 / Math.max(1, group.length - 1));
          return group.map((edge, index) => {
            const from = positions.get(relationKey(edge.from));
            const to = positions.get(relationKey(edge.to));
            const d = edgePath(from, to, spacing * (index - (group.length - 1) / 2));
            const kind = edge.evidence ? ` graph-edge-${edge.evidence.reviewStatus}` : '';
            const chosen = edge.id === selectedEdge ? ' graph-edge-selected' : '';
            return <React.Fragment key={edge.id}>
              <path d={d} className={`graph-edge${kind}${chosen}`} markerEnd="url(#graph-arrow)" data-edge={edge.id}/>
              <path d={d} className="graph-edge-hit" strokeWidth={Math.min(10, spacing * .8)} onClick={() => inspect(edge.id)}/>
            </React.Fragment>;
          });
        })}
      </svg>
      {[...positions].map(([id, { relation, x, y }]) => {
        const known = relations.has(id);
        const outside = !known || (scope && relation.schema !== scope);
        const content = <><span>{relation.schema}</span><strong>{relation.name}</strong></>;
        const props = { style: { left: x, top: y }, title: qualified(relation) };
        return outside ? <div key={id} className="graph-node graph-reference" {...props}>
          {content}<span>{known ? 'Outside selected schema' : 'Outside snapshot'}</span></div>
          : <button key={id} className="graph-node" data-relation={id} aria-pressed={id === focusId} type="button"
            onClick={() => {
              if (id !== focusId || overview) nodeToFocus.current = id;
              focus(id);
            }} {...props}>{content}</button>;
      })}
    </div>
  </div>;
}

function EdgeDetails({ edge }) {
  return <section id="graph-edge-details" className="detail-section" aria-label="Relationship details" aria-live="polite" hidden={!edge}>
    {edge && <>
      <h4>{edge.name}</h4><p>{qualified(edge.from)} → {qualified(edge.to)} · {edge.status}</p>
      <Table headers={['Source column', 'Referenced column']}
        rows={edge.columns.map((column, index) => [column, edge.references[index]])}/>
      {edge.keyName && <p>{edge.keyType} · {edge.keyName}</p>}
      {edge.key && <p className="muted">{describeValidation(edge.key)}</p>}
      {edge.evidence && <p>{evidenceText(edge.evidence)}</p>}
    </>}
  </section>;
}

function RelationshipProfile({ profile }) {
  return <section id="graph-profile-results" className="detail-section" aria-label="Rows and cardinality"
    aria-live="polite" hidden={!profile}>
    {profile && <>
      <h4>Rows and relationship cardinality</h4>
      {profile.loading || profile.error
        ? <p className={profile.error ? 'error' : 'muted'}>{profile.error || 'Checking visible rows…'}</p>
        : <>
          <p className="muted">Row counts reflect what this database role can read. Unique keys determine whether each parent can have at most one matching row.</p>
          <Table headers={['Table', 'Visible rows']} rows={profile.counts.map(item => [
            qualified(item), item.status === 'checked' ? (item.capped ? `More than ${profile.rowLimit}` : item.rows) : item.status
          ])}/>
          {profile.relationships.length ? <Table headers={['Foreign key', 'References', 'Source rows per target', 'Also references']}
            rows={profile.relationships.map(edge => [
              keyLabel(edge.source, edge.columns), keyLabel(edge.target, edge.targetColumns) + (edge.validated ? '' : ' · unvalidated'),
              edge.uniqueSource ? 'At most one' : 'Can be many', edge.otherTargets.map(qualified).sort().join(', ')
            ])}/> : <p className="muted">No declared foreign keys. Suggest joins can check likely keys.</p>}
          {profile.limited && <p className="muted">Showing the first 16 declared foreign keys.</p>}
        </>}
    </>}
  </section>;
}

export function RelationshipGraph({ active, connection, snapshot, relations, keys, scope, selected, onFocus, joins, focusRequest }) {
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState({ request: null, overview: false });
  const [inspected, inspect] = useState(null);
  const [profiles, setProfiles] = useState(() => new Map());
  const select = useRef(null);
  const overview = mode.request === focusRequest && mode.overview;
  useEffect(() => { if (focusRequest) select.current.focus(); }, [focusRequest]);
  useEffect(() => { setQuery(''); }, [scope]);
  const visible = snapshot.relations.filter(relation => !scope || relation.schema === scope);
  const focused = visible.find(relation => relationKey(relation) === selected) ?? visible[0];
  const focusId = focused && relationKey(focused);
  const matches = visible.filter(relation => qualified(relation).toLowerCase().includes(query.trim().toLowerCase()));
  const options = matches.slice(0, MAX_GRAPH_NODES);
  if (matches.includes(focused) && !options.includes(focused)) options[MAX_GRAPH_NODES - 1] = focused;
  const hasOption = options.includes(focused);
  const profileAvailable = !overview && canCheckJoins(focused);
  const profile = profileAvailable && profiles.get(focusId);

  const seeds = overview ? matches : focused ? [focused] : [];
  if (overview && seeds.indexOf(focused) >= MAX_GRAPH_NODES) {
    seeds.splice(seeds.indexOf(focused), 1);
    seeds.unshift(focused);
  }
  const { nodes, edges, truncated } = active
    ? boundedGraph(seeds, [...declaredEdges(keys), ...suggestedEdges(joins.candidates)])
    : { nodes: new Map(), edges: [], truncated: false };
  const columns = !nodes.size ? [] : overview ? overviewColumns(nodes, edges) : focusedColumns(focused, edges);
  const declared = edges.filter(edge => !edge.evidence).length;
  const suggested = edges.filter(edge => edge.status === 'Suggested').length;
  const approved = edges.filter(edge => edge.status === 'Approved').length;
  const counts = [
    declared ? `${declared} declared foreign ${declared === 1 ? 'key' : 'keys'}`
      : `No declared foreign keys for this ${overview ? 'selection' : 'relation'}`,
    suggested && `${suggested} suggested`, approved && `${approved} approved`
  ].filter(Boolean).join(' · ') + '.';
  const limit = truncated ? ` Showing ${nodes.size} relations and ${edges.length} relationships. ` +
    (overview ? 'Narrow the search to see other relations.' : 'Focus another relation to explore its relationships.') : '';

  function focus(id) {
    if (!id) return;
    setMode({ request: focusRequest, overview: false });
    if (id !== focusId) inspect(null);
    onFocus(id);
  }

  async function requestProfile() {
    const { schema, name } = focused;
    setProfiles(previous => new Map(previous).set(focusId, { loading: true }));
    try {
      const result = await post('relationship-profile', { connection, focus: { schema, name } });
      setProfiles(previous => new Map(previous).set(focusId, result));
    } catch (error) {
      setProfiles(previous => new Map(previous).set(focusId, { error: error.message }));
    }
  }

  return <section id="graph-panel" className="panel panel-content" aria-labelledby="graph-title" hidden={!active}>
    <h3 id="graph-title">Relationship graph</h3>
    <div className="graph-controls">
      <div><label htmlFor="graph-search">Find a relation</label>
        <input id="graph-search" type="search" placeholder="Search schema or relation" value={query}
          onInput={event => setQuery(event.currentTarget.value)}/></div>
      <div><label htmlFor="graph-relation">Focus on a relation</label>
        <select id="graph-relation" ref={select} disabled={!options.length}
          value={hasOption ? focusId : ''} onChange={event => focus(event.target.value)}>
          {!hasOption && <option value="">{options.length ? 'Select a matching relation' : 'No matching relations'}</option>}
          {options.map(relation => <option key={relationKey(relation)} value={relationKey(relation)}>{qualified(relation)}</option>)}
          {matches.length > options.length && <option value="more" disabled>Search to find more relations</option>}
        </select></div>
      <div className="graph-modes" role="group" aria-label="Graph view">
        <button id="graph-focus" type="button" aria-pressed={!overview}
          onClick={() => setMode({ request: focusRequest, overview: false })}>Focused table</button>
        <button id="graph-overview" type="button" aria-pressed={overview}
          onClick={() => setMode({ request: focusRequest, overview: true })}>Schema overview</button>
      </div>
      <SuggestButton id="graph-suggest" relation={focused} schema={scope} joins={joins} hidden={overview}/>
      <button id="graph-profile" type="button" hidden={!profileAvailable} disabled={Boolean(profile?.loading)}
        onClick={requestProfile}>Check rows and cardinality</button>
    </div>
    <p id="graph-status" className="muted status" role="status">
      {focused ? nodes.size ? counts + limit : 'No matching relations.' : 'No relations in this selection.'}</p>
    {active && <GraphCanvas columns={columns} edges={edges} relations={relations} scope={scope} focusId={focusId}
      overview={overview} selectedEdge={inspected} inspect={inspect} focus={focus}/>}
    <EdgeDetails edge={edges.find(edge => edge.id === inspected)}/>
    <div id="graph-edges" className="detail-section">{!!edges.length &&
      <Table headers={['Constraint', 'From', 'References', 'Status']} rows={edges.map(edge => [
        <button type="button" className="graph-edge-button" data-edge={edge.id} aria-pressed={edge.id === inspected}
          onClick={() => inspect(edge.id)}>{edge.name}</button>,
        keyLabel(edge.from, edge.columns), keyLabel(edge.to, edge.references), edge.status
      ])}/>}</div>
    {active && <JoinEvidence relation={focused} schema={scope} joins={joins} hidden={overview}/>}
    <RelationshipProfile profile={profile}/>
  </section>;
}
