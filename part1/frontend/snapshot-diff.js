const categories = ['schemas', 'relations', 'types', 'sequences', 'routines', 'extensions'];

function canonical(value) {
  return JSON.stringify(value, (_key, nested) => {
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      return Object.fromEntries(Object.entries(nested).sort(([a], [b]) => a.localeCompare(b)));
    }
    return nested;
  });
}

function index(snapshot) {
  if (snapshot?.formatVersion !== 1 || typeof snapshot.database !== 'string') {
    throw new Error('Choose a schema JSON file exported by this explorer.');
  }
  const entries = new Map();
  for (const category of categories) {
    if (!Array.isArray(snapshot[category])) throw new Error(`The snapshot is missing ${category}.`);
    for (const object of snapshot[category]) {
      const identity = category === 'schemas' && typeof object === 'string'
        ? [object] : [object?.schema, object?.name];
      if (identity.some(part => typeof part !== 'string')) throw new Error(`Invalid entry in ${category}.`);
      if (category === 'routines') identity.push(object.arguments ?? '');
      const name = identity.slice(0, category === 'schemas' ? 1 : 2).join('.') +
        (category === 'routines' ? `(${identity[2]})` : '');
      const key = JSON.stringify([category, ...identity]);
      if (entries.has(key)) throw new Error(`Duplicate object in ${category}.`);
      entries.set(key, { category, name, object });
    }
  }
  return entries;
}

export function compareSnapshots(earlier, current) {
  const before = index(earlier);
  const after = index(current);
  const changes = [];
  for (const [key, { category, name, object }] of after) {
    if (!before.has(key)) changes.push({ change: 'Added', category, name, details: '' });
    else {
      const previous = before.get(key).object;
      if (canonical(previous) !== canonical(object)) {
        const fields = [...new Set([...Object.keys(previous), ...Object.keys(object)])];
        const details = fields.filter(field => canonical(previous[field]) !== canonical(object[field])).join(', ');
        changes.push({ change: 'Changed', category, name, details });
      }
    }
  }
  for (const [key, { category, name }] of before) {
    if (!after.has(key)) changes.push({ change: 'Removed', category, name, details: '' });
  }
  return changes;
}
