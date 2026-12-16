import { byId as $, element, table } from './dom.js';

export const relationKey = ({ schema, name }) => JSON.stringify([schema, name]);
export const qualified = ({ schema, name }) => `${schema}.${name}`;

const sameColumns = (left, right) => left.length === right.length && left.every(column => right.includes(column));

export function foreignKeys(relations) {
  const byName = new Map(relations.map(relation => [relationKey(relation), relation]));
  return relations.flatMap(from => from.constraints.filter(key => key.references).map(key => {
    const { schema, table: name, columns } = key.references;
    const to = { schema, name };
    const target = byName.get(relationKey(to));
    const matchingKeys = target?.constraints.filter(candidate =>
      ['primary key', 'unique'].includes(candidate.type) && sameColumns(columns, candidate.columns));
    const match = matchingKeys?.length === 1 ? matchingKeys[0] : null;
    return { from, to, key, columns, keyName: key.referencedKey?.name ?? match?.name,
      keyType: key.referencedKey?.type ?? (match?.type === 'unique' ? 'unique constraint' : match?.type) };
  }));
}

export function action(label, callback, className) {
  const button = element('button', label, className);
  button.type = 'button';
  button.addEventListener('click', callback);
  return button;
}

export function describeValidation(key) {
  return key.validated
    ? 'PostgreSQL verified existing rows against this key.'
    : 'Existing rows have not been verified. PostgreSQL checks new writes.';
}

export function foreignKeyCards(keys, openRelation, relations, showConstraint = true) {
  const cards = element('div', null, 'key-list');
  for (const { from, to, key, columns, keyName, keyType } of keys) {
    const card = element('article', null, 'key-card');
    const heading = element('div', null, 'key-heading');
    const relationButton = relation => relations.has(relationKey(relation))
      ? action(qualified(relation), () => openRelation(relation), 'link-button')
      : element('strong', qualified(relation));
    heading.append(relationButton(from), element('span', 'references', 'muted'), relationButton(to));
    const description = element('p', null, 'key-mapping');
    description.append(...key.columns.map((column, index) => element('code', `${column} → ${columns[index]}`)));
    card.append(heading, description,
      element('p', keyName ? `${keyType ?? 'unique key'} · ${keyName}` : 'Referenced unique key', 'key-target'));
    if (showConstraint) {
      const details = element('details', null, 'key-details');
      details.append(element('summary', key.name), element('p', describeValidation(key)),
        table(['Foreign key column', 'Referenced column'], key.columns.map((column, index) => [column, columns[index]])),
        element('pre', key.definition));
      card.append(details);
    }
    cards.append(card);
  }
  return cards;
}

export function renderForeignKeys(catalog, schema, page, openRelation) {
  const needle = $('foreign-key-search').value.trim().toLowerCase();
  const results = catalog.keys.filter(({ from, to, key, columns, keyName }) =>
    (!schema || from.schema === schema || to.schema === schema) &&
    [qualified(from), qualified(to), key.name, keyName, ...key.columns, ...columns]
      .some(value => value?.toLowerCase().includes(needle)));
  const size = 12;
  const start = page * size;
  $('foreign-key-results').replaceChildren(results.length
    ? foreignKeyCards(results.slice(start, start + size), openRelation, catalog.relations)
    : element('p', 'No matching foreign keys.', 'callout'));
  $('foreign-key-pagination').hidden = results.length <= size;
  $('foreign-key-page').textContent = `${start + 1}–${Math.min(start + size, results.length)} of ${results.length}`;
  $('foreign-key-previous').disabled = page === 0;
  $('foreign-key-next').disabled = start + size >= results.length;
}
