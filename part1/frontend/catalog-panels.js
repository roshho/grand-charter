import { byId as $, count, element, table } from './dom.js';
import { relationKey } from './relationship-graph.js';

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

const RELATIONS_PER_PAGE = 100;

export function renderRelations(snapshot, schema, selected, requestedPage) {
  const needle = $('relation-search').value.trim().toLowerCase();
  const visible = withinSchema(snapshot.relations, schema).filter(relation =>
    qualified(relation.schema, relation.name).toLowerCase().includes(needle) ||
    relation.columns.some(column => column.name.toLowerCase().includes(needle)));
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
  $('relation-pagination').hidden = last === 0;
  $('relation-page').textContent = `${start + 1}–${start + entries.length} of ${visible.length}`;
  $('relation-previous').disabled = page === 0;
  $('relation-next').disabled = page === last;
  list.scrollTop = 0;
  renderRelation(relation);
  return { selected: relation ? relationKey(relation) : null, page };
}

export function renderRelation(relation) {
  const detail = $('relation-detail');
  detail.replaceChildren();
  if (!relation) {
    detail.append(element('p', 'No matching tables or views.', 'muted'));
    return;
  }
  detail.append(element('p', `${relation.schema} · ${relation.kind}`, 'object-kind'), element('h3', relation.name));
  if (relation.comment) detail.append(element('p', relation.comment, 'muted'));
  section(detail, `Columns (${relation.columns.length})`, table(['Name', 'Type', 'Nullable', 'Default or expression'],
    relation.columns.map(column => [element('code', column.name), element('code', column.type),
      column.nullable ? 'Yes' : 'No', element('code', column.default ?? (column.identity ? 'identity' : ''))])));
  if (relation.viewDefinition) section(detail, 'View definition', element('pre', relation.viewDefinition));
  if (relation.partitionKey || relation.partitionBound) {
    section(detail, 'Partitioning', element('pre', [relation.partitionKey, relation.partitionBound].filter(Boolean).join('\n')));
  }
  if (relation.parents.length) section(detail, 'Parent relations', element('p', relation.parents
    .map(parent => qualified(parent.schema, parent.name)).join(', ')));
  if (relation.constraints.length) section(detail, 'Constraints', table(['Name', 'Definition'],
    relation.constraints.map(item => [item.name, element('code', item.definition)])));
  if (relation.indexes.length) section(detail, 'Indexes', table(['Name', 'Method', 'Definition'],
    relation.indexes.map(item => [item.name, item.method, element('code', item.definition)])));
  if (relation.triggers.length) section(detail, 'Triggers', ...relation.triggers.map(item =>
    entry(item.name, '', element('pre', item.definition))));
  if (relation.rowSecurity || relation.policies.length) section(detail, 'Row security',
    element('p', relation.rowSecurity ? 'Enabled' : 'Disabled', 'muted'), ...relation.policies.map(item =>
      entry(item.name, `${item.command} · ${item.roles.join(', ')}`, element('pre', JSON.stringify(item, null, 2)))));
}

export function renderRelationships(snapshot, schema) {
  const panel = $('relationships-panel');
  const rows = withinSchema(snapshot.relations, schema).flatMap(relation => relation.constraints
    .filter(item => item.references).map(item => {
      const target = item.references;
      return [item.name, element('code', `${qualified(relation.schema, relation.name)} (${item.columns.join(', ')})`),
        element('code', `${qualified(target.schema, target.table)} (${target.columns.join(', ')})`),
        item.validated ? 'Validated' : 'Not validated'];
    }));
  panel.replaceChildren(element('h3', `Foreign keys (${rows.length})`), rows.length
    ? table(['Constraint', 'From', 'References', 'Validation'], rows) : element('p', 'No foreign keys in this selection.', 'muted'));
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
      return entry(title, subtitle, element('pre', contents));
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

export function renderReview(snapshot, schema) {
  const panel = $('review-findings');
  const findings = (snapshot.cleanupReview ?? []).filter(finding =>
    !schema || finding.objects.some(object => object.schema === schema));
  panel.replaceChildren();
  if (!findings.length) {
    panel.append(element('p', 'No cleanup candidates in this selection.', 'muted'));
    return;
  }
  for (const finding of findings) {
    const names = finding.objects.map(object => qualified(object.schema, object.name)).join(', ');
    panel.append(entry(finding.title, names,
      element('pre', finding.evidence.join('\n')),
      element('p', finding.action)));
  }
}
