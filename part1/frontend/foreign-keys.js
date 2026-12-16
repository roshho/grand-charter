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

export function describeValidation(key) {
  return key.validated
    ? 'PostgreSQL verified existing rows against this key.'
    : 'Existing rows have not been verified. PostgreSQL checks new writes.';
}

export function indexCatalog(snapshot) {
  const relations = new Map(snapshot.relations.map(relation => [relationKey(relation), relation]));
  const keys = foreignKeys(snapshot.relations);
  const byRelation = new Map();
  for (const edge of keys) {
    for (const id of new Set([relationKey(edge.from), relationKey(edge.to)])) {
      if (!byRelation.has(id)) byRelation.set(id, []);
      byRelation.get(id).push(edge);
    }
  }
  return { relations, keys, byRelation };
}
