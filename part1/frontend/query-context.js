const MAX_RELATIONS = 16;
const MAX_MATCHES = 8;
const MAX_CONTEXT_BYTES = 64 * 1024;
const COMMON_COLUMNS = new Set(['id', 'name', 'created', 'updated', 'at']);

const quote = value => `"${value.replaceAll('"', '""')}"`;
const qualified = (schema, name) => `${quote(schema)}.${quote(name)}`;

function terms(text) {
  return (text.replace(/([a-z\d])([A-Z])/g, '$1 $2').toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [])
    .map(word => {
      if (word.length > 4 && word.endsWith('ies')) return word.slice(0, -3) + 'y';
      if (word.length > 4 && /(?:ch|sh|ss|x|z|us|is)es$/.test(word)) return word.slice(0, -2);
      return word.length > 3 && /[^siu]s$/.test(word) ? word.slice(0, -1) : word;
    });
}

function findRelations(candidates, question, reviews) {
  if (candidates.length <= MAX_RELATIONS) return candidates;

  const words = terms(question);
  const phrase = ` ${words.join(' ')} `;
  const mentions = new Set(words);
  const ranked = candidates.map(relation => {
    const table = terms(relation.name);
    const fullName = terms(`${relation.schema} ${relation.name}`).join(' ');
    const exact = table.length && phrase.includes(` ${table.join(' ')} `);
    const tableMatches = table.filter(word => mentions.has(word)).length;
    const columnMatches = new Set(relation.columns.flatMap(column => terms(column.name))
      .filter(word => mentions.has(word) && !COMMON_COLUMNS.has(word)));
    const score = (exact ? 20 : 0) + (exact && phrase.includes(` ${fullName} `) ? 40 : 0) +
      tableMatches * 4 + Math.min(columnMatches.size, 4);
    return { relation, score };
  }).filter(match => match.score > 0).sort((a, b) => b.score - a.score);
  if (!ranked.length) throw new Error('Mention a table or column name, or select a narrower schema.');

  const matches = ranked.slice(0, MAX_MATCHES).map(match => match.relation);
  const keys = new Set(matches.map(table => qualified(table.schema, table.name)));
  const targets = new Map(matches.map(table => [
    qualified(table.schema, table.name),
    new Set(table.constraints.filter(key => key.references).map(key => qualified(key.references.schema, key.references.table)))
  ]));
  for (const { source, target } of reviews) {
    const from = qualified(source.schema, source.name);
    const to = qualified(target.schema, target.name);
    targets.get(from)?.add(to);
    targets.get(to)?.add(from);
  }
  const neighbors = candidates.filter(relation => !keys.has(qualified(relation.schema, relation.name))).map(relation => {
    const name = qualified(relation.schema, relation.name);
    const outgoing = new Set(relation.constraints.filter(key => key.references)
      .map(key => qualified(key.references.schema, key.references.table)));
    const connections = [...keys].filter(key => outgoing.has(key) || targets.get(key).has(name)).length;
    return { relation, connections };
  }).filter(neighbor => neighbor.connections > 0).sort((a, b) => b.connections - a.connections);
  return [...matches, ...neighbors.map(neighbor => neighbor.relation)].slice(0, MAX_RELATIONS);
}

function columnTypeKey(column) {
  // format_type qualifies user-defined types because extraction sets search_path to pg_catalog.
  const prefix = [quote(column.typeSchema), column.typeSchema].find(schema => column.type.startsWith(`${schema}.`));
  if (prefix && column.type.endsWith('[]')) {
    const name = column.type.slice(prefix.length + 1, -2);
    return qualified(column.typeSchema, name.startsWith('"') ? name.slice(1, -1).replaceAll('""', '"') : name);
  }
  return qualified(column.typeSchema, column.typeName);
}

function describeContext(snapshot, selected, total, reviews) {
  const names = new Set(selected.map(relation => qualified(relation.schema, relation.name)));
  const types = new Set(selected.flatMap(relation => relation.columns.map(columnTypeKey)));
  const metadata = {
    relations: selected.map(relation => `${qualified(relation.schema, relation.name)} (${relation.columns.map(column =>
      `${quote(column.name)} ${column.type}`).join(', ')})`),
    foreignKeys: selected.flatMap(relation => relation.constraints
      .filter(key => key.references && names.has(qualified(key.references.schema, key.references.table)))
      .map(key => `${qualified(relation.schema, relation.name)} (${key.columns.map(quote).join(', ')}) → ` +
        `${qualified(key.references.schema, key.references.table)} (${key.references.columns.map(quote).join(', ')})`)),
    enums: snapshot.types.filter(type => type.labels && types.has(qualified(type.schema, type.name)))
      .map(type => [qualified(type.schema, type.name), type.labels])
  };
  const approved = reviews.filter(({ source, target }) =>
    names.has(qualified(source.schema, source.name)) && names.has(qualified(target.schema, target.name)));
  if (approved.length) metadata.approvedJoins = approved.slice(0, 40).map(({ source, target }, index) => ({
    id: `join-${index + 1}`,
    equality: `${qualified(source.schema, source.name)}.${quote(source.column)} = ` +
      `${qualified(target.schema, target.name)}.${quote(target.column)}`
  }));
  if (selected.length < total) metadata.omittedRelations = total - selected.length;
  return metadata;
}

export function schemaContext(snapshot, schema, question, joinReviews = []) {
  const candidates = snapshot.relations.filter(relation => !schema || relation.schema === schema);
  const approved = joinReviews.filter(review => review.reviewStatus === 'approved');
  const relevant = findRelations(candidates, question, approved);
  const encoder = new TextEncoder();
  for (let count = relevant.length; count > 0; count--) {
    const metadata = describeContext(snapshot, relevant.slice(0, count), candidates.length, approved);
    if (encoder.encode(JSON.stringify(metadata)).length <= MAX_CONTEXT_BYTES) return metadata;
  }
  if (!candidates.length) throw new Error('Select a schema with tables or views before generating SQL.');
  throw new Error('The matching table definition is too large for a SQL draft.');
}
