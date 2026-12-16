import { byId as $, count, element, table } from './dom.js';
import { action, foreignKeyCards, relationKey } from './foreign-keys.js';

const qualified = (schema, name) => `${schema}.${name}`;

function section(parent, label, ...children) {
  if (!children.length) return;
  const group = element('section', null, 'detail-section');
  group.append(element('h4', label), ...children);
  parent.append(group);
}

function entry(title, subtitle, ...contents) {
  const node = element('details', null, 'object-entry');
  const heading = element('summary');
  heading.append(element('strong', title), element('span', subtitle, 'muted'));
  node.append(heading, ...contents);
  return node;
}

function withinSchema(objects, schema) {
  return schema ? objects.filter(object => object.schema === schema) : objects;
}

const RELATIONS_PER_PAGE = 12;
const relationType = relation => relation.kind.includes('view') ? 'views'
  : relation.kind.includes('table') ? 'tables' : 'other';

export function renderRelations(snapshot, schema, selected, requestedPage, context) {
  const needle = $('relation-search').value.trim().toLowerCase();
  const kind = $('relation-kind').value;
  const visible = withinSchema(snapshot.relations, schema).filter(relation =>
    (!kind || kind === relationType(relation)) &&
    (qualified(relation.schema, relation.name).toLowerCase().includes(needle) ||
    relation.columns.some(column => column.name.toLowerCase().includes(needle))));
  const list = $('relation-list');
  list.replaceChildren();
  const index = visible.findIndex(item => relationKey(item) === selected);
  const last = Math.max(0, Math.ceil(visible.length / RELATIONS_PER_PAGE) - 1);
  const page = Math.min(last, Math.max(0, requestedPage ?? Math.floor(index / RELATIONS_PER_PAGE)));
  const start = page * RELATIONS_PER_PAGE;
  const entries = visible.slice(start, start + RELATIONS_PER_PAGE);
  const relation = index >= start && index < start + entries.length ? visible[index] : entries[0];
  for (const item of entries) {
    const control = element('button', null, 'relation-option');
    control.type = 'button';
    control.dataset.relation = relationKey(item);
    control.setAttribute('aria-pressed', String(item === relation));
    control.append(element('strong', item.name), element('span', `${item.schema} · ${item.kind}`));
    list.append(control);
  }
  $('relation-pagination').hidden = !visible.length;
  $('relation-page').textContent = `${start + 1}–${start + entries.length} of ${visible.length}`;
  $('relation-previous').disabled = page === 0;
  $('relation-next').disabled = page === last;
  list.scrollTop = 0;
  renderRelation(relation, context);
  return { selected: relation ? relationKey(relation) : null, page };
}

export function renderRelation(relation, context) {
  const detail = $('relation-detail');
  detail.replaceChildren();
  if (!relation) {
    detail.append(element('p', 'No matching tables or views.', 'muted'));
    return;
  }
  const id = relationKey(relation);
  const heading = element('div', null, 'relation-heading');
  const title = element('div');
  const name = element('h3', relation.name);
  name.tabIndex = -1;
  title.append(element('p', `${relation.schema} · ${relation.kind}`, 'object-kind'), name);
  heading.append(title, action('Explain with AI', () => context.explain(relation)));
  detail.append(heading);
  if (relation.comment) detail.append(element('p', relation.comment));
  const explanation = context.interpretation(relation);
  if (explanation) detail.append(element('p', explanation, 'callout'));
  const keys = context.catalog.byRelation.get(id) ?? [];
  const primary = relation.constraints.find(key => key.type === 'primary key');
  const foreignColumns = new Set(keys.filter(edge => edge.from === relation).flatMap(edge => edge.key.columns));
  const summary = element('dl', null, 'relation-summary');
  for (const [label, value] of [
    ['Columns', relation.columns.length], ['Primary key', primary?.columns.join(', ') || 'None declared'],
    ['Foreign keys', keys.filter(edge => edge.from === relation).length],
    ['Referenced by', keys.filter(edge => relationKey(edge.to) === id).length]
  ]) {
    const item = element('div');
    item.append(element('dt', label), element('dd', value));
    summary.append(item);
  }
  detail.append(summary);
  const relationships = element('section', null, 'detail-section');
  const joinPanel = element('div', null, 'inline-joins');
  const relationshipHeading = element('div', null, 'relation-heading');
  relationshipHeading.append(element('h4', 'Relationships'), action('View graph', context.openGraph, 'link-button'));
  relationships.append(relationshipHeading,
    keys.length ? foreignKeyCards(keys, context.openRelation, context.catalog.relations)
      : element('p', 'No declared foreign keys connect this relation.', 'muted'), joinPanel);
  detail.append(relationships);
  context.showJoins(relation, joinPanel);
  section(detail, 'Columns', table(['Name', 'Type', 'Key', 'Required', 'Default or expression'],
    relation.columns.map(column => [element('code', column.name), element('code', column.type),
      [primary?.columns.includes(column.name) && 'PK', foreignColumns.has(column.name) && 'FK'].filter(Boolean).join(', '),
      column.nullable ? 'No' : 'Yes', element('code', column.default ?? (column.identity ? 'identity' : ''))])));

  const technical = element('div');
  if (relation.viewDefinition) section(technical, 'View definition', element('pre', relation.viewDefinition));
  if (relation.partitionKey || relation.partitionBound) {
    section(technical, 'Partitioning', element('pre', [relation.partitionKey, relation.partitionBound].filter(Boolean).join('\n')));
  }
  if (relation.parents.length) section(technical, 'Parent relations', element('p', relation.parents
    .map(parent => qualified(parent.schema, parent.name)).join(', ')));
  if (relation.constraints.length) section(technical, 'Constraints', table(['Name', 'Definition'],
    relation.constraints.map(item => [item.name, element('code', item.definition)])));
  if (relation.indexes.length) {
    const indexes = table(['Name', 'Method', 'Definition'],
      relation.indexes.map(item => [item.name, item.method, element('code', item.definition)]));
    indexes.querySelectorAll('tbody tr').forEach((row, index) => {
      row.dataset.index = relation.indexes[index].name;
    });
    section(technical, 'Indexes', indexes);
  }
  if (relation.triggers.length) section(technical, 'Triggers', ...relation.triggers.map(item =>
    entry(item.name, '', element('pre', item.definition))));
  if (relation.rowSecurity || relation.policies.length) section(technical, 'Row security',
    element('p', relation.rowSecurity ? 'Enabled' : 'Disabled', 'muted'), ...relation.policies.map(item =>
      entry(item.name, `${item.command} · ${item.roles.join(', ')}`, element('pre', JSON.stringify(item, null, 2)))));
  if (technical.children.length) {
    const more = entry('Database definitions', '', technical);
    more.id = 'relation-definitions';
    detail.append(more);
  }
}

export function renderObjects(snapshot, schema) {
  const panel = $('objects-panel');
  const groups = [['Types', snapshot.types], ['Sequences', snapshot.sequences],
    ['Routines', snapshot.routines], ['Extensions', snapshot.extensions]];
  panel.replaceChildren(element('h3', 'Types & objects'));
  for (const [label, objects] of groups) {
    const visible = withinSchema(objects, schema);
    section(panel, `${label} (${visible.length})`, ...visible.map(object => {
      const title = qualified(object.schema, object.name);
      const subtitle = object.labels ? `enum · ${object.labels.join(', ')}` : object.kind ?? object.version ?? object.type;
      const contents = object.definition ?? JSON.stringify(object, null, 2);
      const node = entry(title, subtitle, element('pre', contents));
      node.dataset.object = relationKey(object);
      return node;
    }));
  }
  if (panel.children.length === 1) panel.append(element('p', 'No additional objects in this selection.', 'muted'));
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

export function renderInterfaces(snapshot, schema) {
  const panel = $('interfaces-panel');
  const observed = withinSchema(snapshot.interfaces, schema);
  const skipped = withinSchema(snapshot.interfaceCoverage, schema);
  panel.replaceChildren(element('h3', `Observed JSON interfaces (${observed.length})`),
    element('p', 'Inferred from up to 25 rows per table or materialized view. Declared application interfaces require source code.', 'muted'));
  for (const item of observed) panel.append(entry(qualified(item.schema, `${item.table}.${item.column}`),
    count(item.samples, 'sample'), element('pre', typeExpression(item.variants))));
  if (!observed.length) panel.append(element('p', 'No JSON shapes were observed in this selection.', 'muted'));
  if (skipped.length) section(panel, 'Sampling coverage', table(['Relation or column', 'Status'], skipped.map(item =>
    [qualified(item.schema, item.column ? `${item.table}.${item.column}` : item.table), item.status])));
}

const quote = name => `"${name.replaceAll('"', '""')}"`;
const indexName = object => `${quote(object.schema)}.${quote(object.name)}`;
export const findingKey = finding => JSON.stringify([finding.code, finding.objects, finding.evidence]);

function indexDraft(finding) {
  if (finding.code === 'invalid-index') {
    return entry('View repair SQL', '', element('pre', `REINDEX INDEX CONCURRENTLY ${indexName(finding.objects[0])};`));
  }
  if (finding.code !== 'matching-indexes') return null;
  const keep = element('select');
  keep.append(...finding.objects.map((object, index) => new Option(object.name, index)));
  const label = element('label', 'Index to keep');
  label.append(keep);
  const sql = element('pre');
  const showDraft = () => {
    sql.textContent = finding.objects.filter((_, index) => index !== Number(keep.value))
      .map(object => `DROP INDEX CONCURRENTLY ${indexName(object)};`).join('\n');
  };
  keep.addEventListener('change', showDraft);
  showDraft();
  return entry('View cleanup SQL', 'Draft for migration review', label, sql);
}

export function renderReview(snapshot, schema, { decisions, saveDecision, inspectObject }) {
  const panel = $('review-findings');
  const findings = (snapshot.cleanupReview ?? []).filter(finding =>
    !schema || finding.objects.some(object => object.schema === schema));
  panel.replaceChildren();
  if (!findings.length) {
    panel.append(element('p', 'No cleanup candidates in this selection.', 'muted'));
    return;
  }
  for (const finding of findings) {
    const id = findingKey(finding);
    const decision = element('select');
    decision.append(new Option('Needs review', ''), new Option('Plan a fix', 'planned'), new Option('Dismiss', 'dismissed'));
    decision.value = decisions[id] ?? '';
    const decisionLabel = element('label', 'Decision');
    decisionLabel.append(decision);
    const status = element('p', null, 'status');
    status.setAttribute('role', 'status');
    decision.addEventListener('change', () => {
      status.textContent = saveDecision(id, decision.value) ? 'Decision saved.' : 'Decision saved for this session.';
    });
    const objects = element('div', null, 'actions');
    for (const object of finding.objects) {
      objects.append(action(`Inspect ${qualified(object.schema, object.name)}`, () => inspectObject(object)));
    }
    const draft = indexDraft(finding);
    const card = element('article', null, 'review-card');
    card.append(element('h4', finding.title), element('p', finding.action), objects,
      entry('Evidence', '', element('pre', finding.evidence.join('\n'))), decisionLabel, status);
    if (draft) card.append(draft);
    panel.append(card);
  }
}
