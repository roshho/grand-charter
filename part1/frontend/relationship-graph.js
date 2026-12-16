import { element, table } from './dom.js';
import { showRelationshipProfile } from './relationship-profile.js';
import { describeValidation, foreignKeys, relationKey } from './foreign-keys.js';

export { relationKey };
const qualified = relation => `${relation.schema}.${relation.name}`;
const keyLabel = (relation, columns) => `${qualified(relation)} (${columns.join(', ')})`;
const nodeWidth = 200;
const nodeHeight = 56;
const columnWidth = 280;
const rowHeight = 84;
const padding = 28;
const MAX_GRAPH_NODES = 500;
const MAX_GRAPH_EDGES = 1000;

function svg(tag, attributes) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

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

function declaredEdges(relations) {
  return foreignKeys(relations).map(({ from, to, key, columns, keyName, keyType }) => ({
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

export function createRelationshipGraph(panel, { onFocus, onSuggest, onProfile, onReview }) {
  const select = panel.querySelector('#graph-relation');
  const search = panel.querySelector('#graph-search');
  const focusButton = panel.querySelector('#graph-focus');
  const overviewButton = panel.querySelector('#graph-overview');
  const canvas = panel.querySelector('#graph-canvas');
  const viewport = canvas.parentElement;
  const status = panel.querySelector('#graph-status');
  const edgeList = panel.querySelector('#graph-edges');
  const details = panel.querySelector('#graph-edge-details');
  const suggestButton = panel.querySelector('#graph-suggest');
  const suggestions = panel.querySelector('#graph-suggestions');
  const profileButton = panel.querySelector('#graph-profile');
  const profilePanel = panel.querySelector('#graph-profile-results');
  let snapshot, scope, focusId;
  let relations = new Map();
  let declared = [];
  let displayed = [];
  let selectedEdge = null;
  let overview = false;
  let pending = null;
  let inline = null;
  const reports = new Map();
  const reviews = new Map();
  const profiles = new Map();
  const reportKey = () => JSON.stringify([focusId, scope]);
  const reviewStatus = result => reviews.get(suggestionKey(result))?.reviewStatus ??
    (reviewable(result) ? 'suggested' : 'unreviewed');

  function reviewedCandidates() {
    const candidates = new Map();
    for (const report of reports.values()) {
      for (const result of report.suggestions ?? []) candidates.set(suggestionKey(result), result);
    }
    for (const [key, result] of reviews) {
      if (!reviewable(candidates.get(key))) candidates.set(key, result);
    }
    return [...candidates.values()].map(result => ({ ...result, reviewStatus: reviewStatus(result) }));
  }

  function visibleRelations() {
    return snapshot.relations.filter(relation => !scope || relation.schema === scope);
  }

  function matchingRelations() {
    const query = search.value.trim().toLowerCase();
    return visibleRelations().filter(relation => qualified(relation).toLowerCase().includes(query));
  }

  function populatePicker() {
    const matches = matchingRelations();
    const options = matches.slice(0, MAX_GRAPH_NODES);
    const focused = matches.find(relation => relationKey(relation) === focusId);
    if (focused && !options.includes(focused)) options[MAX_GRAPH_NODES - 1] = focused;
    select.replaceChildren(...options.map(relation => new Option(qualified(relation), relationKey(relation))));
    if (!options.some(relation => relationKey(relation) === focusId)) {
      select.prepend(new Option(options.length ? 'Select a matching relation' : 'No matching relations', ''));
      select.value = '';
    } else select.value = focusId;
    if (matches.length > options.length) {
      select.append(Object.assign(new Option('Search to find more relations', ''), { disabled: true }));
    }
    select.disabled = !options.length;
  }

  function draw(columns, edges) {
    const rows = Math.max(...columns.map(column => column.length));
    const width = 2 * padding + (columns.length - 1) * columnWidth + nodeWidth + 40;
    const height = 2 * padding + rows * rowHeight;
    const positions = new Map();
    for (const [columnIndex, column] of columns.entries()) {
      for (const [rowIndex, relation] of column.entries()) {
        positions.set(relationKey(relation), {
          relation, x: padding + columnIndex * columnWidth,
          y: padding + (rowIndex + (overview ? 0 : (rows - column.length) / 2)) * rowHeight
        });
      }
    }
    const drawing = svg('svg', { width, height, 'aria-hidden': 'true' });
    const marker = svg('marker', {
      id: 'graph-arrow', viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto'
    });
    marker.append(svg('path', { d: 'M 0 0 L 10 5 L 0 10 Z' }));
    const definitions = svg('defs', {});
    definitions.append(marker);
    drawing.append(definitions);
    const parallel = Map.groupBy(edges, edge => JSON.stringify([relationKey(edge.from), relationKey(edge.to)].sort()));
    for (const group of parallel.values()) {
      const spacing = Math.min(12, 36 / Math.max(1, group.length - 1));
      for (const [index, edge] of group.entries()) {
        const from = positions.get(relationKey(edge.from));
        const to = positions.get(relationKey(edge.to));
        const d = edgePath(from, to, spacing * (index - (group.length - 1) / 2));
        const arrow = svg('path', {
          d, class: edge.evidence ? `graph-edge graph-edge-${edge.evidence.reviewStatus}` : 'graph-edge',
          'marker-end': 'url(#graph-arrow)', 'data-edge': edge.id
        });
        const hit = svg('path', { d, class: 'graph-edge-hit', 'stroke-width': Math.min(10, spacing * .8) });
        hit.addEventListener('click', () => inspect(edge.id));
        drawing.append(arrow, hit);
      }
    }
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    canvas.replaceChildren(drawing);
    for (const [id, { relation, x, y }] of positions) {
      const outside = !relations.has(id) || (scope && relation.schema !== scope);
      const node = element(outside ? 'div' : 'button', null, 'graph-node');
      node.style.left = `${x}px`;
      node.style.top = `${y}px`;
      node.title = qualified(relation);
      node.append(element('span', relation.schema), element('strong', relation.name));
      if (outside) {
        node.classList.add('graph-reference');
        node.append(element('span', relations.has(id) ? 'Outside selected schema' : 'Outside snapshot'));
      } else {
        node.type = 'button';
        node.setAttribute('aria-pressed', String(id === focusId));
        node.dataset.relation = id;
        node.addEventListener('click', () => {
          focus(id);
          [...canvas.querySelectorAll('button')].find(button => button.dataset.relation === id)?.focus();
        });
      }
      canvas.append(node);
    }
    const selected = positions.get(focusId);
    if (selected && !overview) {
      viewport.scrollLeft = selected.x + (nodeWidth - viewport.clientWidth) / 2;
      viewport.scrollTop = selected.y + (nodeHeight - viewport.clientHeight) / 2;
    }
  }

  function inspect(id) {
    selectedEdge = displayed.find(edge => edge.id === id) ?? null;
    for (const button of edgeList.querySelectorAll('button[data-edge]')) {
      button.setAttribute('aria-pressed', String(button.dataset.edge === selectedEdge?.id));
    }
    for (const path of canvas.querySelectorAll('.graph-edge')) {
      path.classList.toggle('graph-edge-selected', path.getAttribute('data-edge') === selectedEdge?.id);
    }
    details.hidden = !selectedEdge;
    details.replaceChildren();
    if (!selectedEdge) return;
    const { from, to, name, columns, references, status, evidence, key, keyName, keyType } = selectedEdge;
    details.append(
      element('h4', name), element('p', `${qualified(from)} → ${qualified(to)} · ${status}`),
      table(['Source column', 'Referenced column'], columns.map((column, index) => [column, references[index]]))
    );
    if (keyName) details.append(element('p', `${keyType} · ${keyName}`));
    if (key) details.append(element('p', describeValidation(key), 'muted'));
    if (evidence) details.append(element('p', evidenceText(evidence)));
  }

  function renderEdges(edges) {
    displayed = edges;
    edgeList.replaceChildren();
    if (edges.length) edgeList.append(table(['Constraint', 'From', 'References', 'Status'], edges.map(edge => {
      const { from, to, name, columns, references, status } = edge;
      const button = element('button', name, 'graph-edge-button');
      button.type = 'button';
      button.dataset.edge = edge.id;
      button.addEventListener('click', () => inspect(edge.id));
      return [button, keyLabel(from, columns), keyLabel(to, references), status];
    })));
    inspect(selectedEdge?.id);
  }

  function renderSuggestions() {
    const focused = relations.get(focusId);
    const button = inline?.button ?? suggestButton;
    const results = inline?.results ?? suggestions;
    const hidden = (!inline && overview) || !['table', 'partitioned table'].includes(focused?.kind);
    button.hidden = hidden;
    button.disabled = pending !== null;
    const key = reportKey();
    const report = reports.get(key);
    const checking = pending === key;
    const saved = [...reviews.values()].filter(result => relationKey(result.source) === focusId);
    const candidates = new Map(saved.map(result => [suggestionKey(result), result]));
    for (const result of report?.suggestions ?? []) candidates.set(suggestionKey(result), result);
    results.hidden = hidden || (!report && !checking && !saved.length);
    results.replaceChildren();
    if (results.hidden) return;
    results.append(element('h4', 'Join suggestions'));
    if (checking) results.append(element('p', 'Checking join candidates…', 'muted'));
    else if (report?.error) {
      const message = report.suggestions ? `Recheck failed. Showing the previous evidence. ${report.error}` : report.error;
      results.append(element('p', message, 'error'));
    }
    if (!candidates.size && report?.suggestions) results.append(element('p', 'No eligible join candidates in this scope.', 'muted'));
    if (candidates.size) results.append(table(['Source column', 'Candidate key', 'Evidence', 'Review'], [...candidates.values()].map((result, index) => {
      const target = element('span', keyLabel(result.target, [result.target.column]));
      target.id = `${inline ? 'relation' : 'graph'}-join-candidate-${index}`;
      return [result.source.column, target, evidenceText(result), reviewControls(result, target.id)];
    })));
    if (report?.limited) results.append(element('p', 'Showing up to ten checked candidates.', 'muted'));
  }

  function reviewControls(result, descriptionId) {
    if (!reviewable(result)) return reviewLabels[reviewStatus(result)];
    const controls = element('div', null, 'graph-review-actions');
    const key = suggestionKey(result);
    controls.append(element('span', reviewLabels[reviewStatus(result)]));
    for (const [label, decision] of [['Approve', 'approved'], ['Dismiss', 'dismissed']]) {
      const button = element('button', label, 'graph-edge-button');
      button.type = 'button';
      button.dataset.suggestion = key;
      button.dataset.decision = decision;
      button.setAttribute('aria-describedby', descriptionId);
      button.setAttribute('aria-pressed', String(reviewStatus(result) === decision));
      button.addEventListener('click', () => {
        reviews.set(key, { ...result, reviewStatus: decision });
        onReview([...reviews.values()]);
        render();
        [...(inline?.results ?? suggestions).querySelectorAll('button')].find(candidate =>
          candidate.dataset.suggestion === key && candidate.dataset.decision === decision)?.focus();
      });
      controls.append(button);
    }
    return controls;
  }

  async function requestSuggestions() {
    const source = relations.get(focusId);
    if (!source || pending !== null) return;
    const current = snapshot;
    const key = reportKey();
    pending = key;
    renderSuggestions();
    try {
      const result = await onSuggest({ schema: source.schema, name: source.name }, scope);
      if (snapshot !== current) return;
      reports.delete(key);
      reports.set(key, result);
    } catch (error) {
      if (snapshot === current) reports.set(key, { ...reports.get(key), error: error.message });
    } finally {
      if (snapshot === current) {
        pending = null;
        render();
      }
    }
  }

  function render() {
    if (inline) {
      renderSuggestions();
      return;
    }
    focusButton.setAttribute('aria-pressed', String(!overview));
    overviewButton.setAttribute('aria-pressed', String(overview));
    const focused = relations.get(focusId);
    profileButton.hidden = overview || !['table', 'partitioned table'].includes(focused?.kind);
    profileButton.disabled = Boolean(profiles.get(focusId)?.loading);
    showRelationshipProfile(profilePanel, profileButton.hidden ? null : profiles.get(focusId));
    if (!focused) {
      status.textContent = 'No relations in this selection.';
      viewport.hidden = true;
      renderEdges([]);
      renderSuggestions();
      return;
    }
    const matches = overview ? matchingRelations() : [focused];
    if (overview && matches.includes(focused) && matches.indexOf(focused) >= MAX_GRAPH_NODES) {
      matches.splice(matches.indexOf(focused), 1);
      matches.unshift(focused);
    }
    const allEdges = [...declared, ...suggestedEdges(reviewedCandidates())];
    const { nodes, edges, truncated } = boundedGraph(matches, allEdges);
    viewport.hidden = nodes.size === 0;
    if (!nodes.size) {
      canvas.replaceChildren();
      status.textContent = 'No matching relations.';
      renderEdges([]);
      renderSuggestions();
      return;
    }
    if (overview) {
      draw(overviewColumns(nodes, edges), edges);
    } else {
      const before = new Map();
      const after = new Map();
      for (const { from, to } of edges) {
        const source = relationKey(from);
        const target = relationKey(to);
        if (source !== focusId) before.set(source, from);
        if (target !== focusId) after.set(target, to);
      }
      for (const id of before.keys()) after.delete(id);
      draw([[...before.values()], [focused], [...after.values()]].filter(column => column.length), edges);
    }
    const declaredCount = edges.filter(edge => !edge.evidence).length;
    const suggestedCount = edges.filter(edge => edge.status === 'Suggested').length;
    const approvedCount = edges.filter(edge => edge.status === 'Approved').length;
    const declaredLabel = declaredCount ? `${declaredCount} declared ${declaredCount === 1 ? 'foreign key' : 'foreign keys'}` :
      `No declared foreign keys for this ${overview ? 'selection' : 'relation'}`;
    status.textContent = [declaredLabel, suggestedCount && `${suggestedCount} suggested`,
      approvedCount && `${approvedCount} approved`].filter(Boolean).join(' · ') + '.';
    if (truncated) {
      status.textContent += ` Showing ${nodes.size} relations and ${edges.length} relationships. ` +
        (overview ? 'Narrow the search to see other relations.' : 'Focus another relation to explore its relationships.');
    }
    renderEdges(edges);
    renderSuggestions();
  }

  function focus(id) {
    if (!id) return;
    focusId = id;
    overview = false;
    populatePicker();
    onFocus(id);
    render();
  }

  select.addEventListener('change', () => focus(select.value));
  search.addEventListener('input', () => {
    populatePicker();
    if (overview) render();
  });
  focusButton.addEventListener('click', () => { overview = false; render(); });
  overviewButton.addEventListener('click', () => { overview = true; render(); });
  suggestButton.addEventListener('click', requestSuggestions);
  profileButton.addEventListener('click', async () => {
    const focus = relations.get(focusId);
    const id = focusId;
    const current = snapshot;
    profiles.set(id, { loading: true });
    render();
    try {
      const profile = await onProfile({ schema: focus.schema, name: focus.name });
      if (current === snapshot) profiles.set(id, profile);
    } catch (error) {
      if (current === snapshot) profiles.set(id, { error: error.message });
    } finally {
      if (current === snapshot) render();
    }
  });

  return {
    show(nextSnapshot, nextScope, selected, savedReviews = [], mount = null) {
      if (nextSnapshot !== snapshot) {
        snapshot = nextSnapshot;
        overview = false;
        selectedEdge = null;
        pending = null;
        reports.clear();
        reviews.clear();
        for (const review of savedReviews) reviews.set(suggestionKey(review), review);
        profiles.clear();
        search.value = '';
        relations = new Map(snapshot.relations.map(relation => [relationKey(relation), relation]));
        declared = declaredEdges(snapshot.relations);
      }
      if (scope !== nextScope) search.value = '';
      scope = nextScope;
      inline = null;
      if (mount) {
        const button = element('button', 'Suggest joins');
        button.type = 'button';
        button.addEventListener('click', requestSuggestions);
        const results = element('div', null, 'detail-section');
        results.setAttribute('aria-live', 'polite');
        inline = { button, results };
        mount.append(button, results);
      }
      const options = visibleRelations();
      focusId = options.some(relation => relationKey(relation) === selected) ? selected :
        options.length ? relationKey(options[0]) : null;
      if (!inline) populatePicker();
      render();
    },
    review(currentSnapshot) {
      if (currentSnapshot !== snapshot) return null;
      return reviewedCandidates();
    }
  };
}
