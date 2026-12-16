const categories = ['schemas', 'relations', 'types', 'sequences', 'routines', 'extensions'];

function canonical(value) {
  return JSON.stringify(value, (key, nested) => {
    // This display metadata was added to format 1. The target constraint and index are compared on their own relations.
    if (key === 'referencedKey') return undefined;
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

function indexDependents(snapshots) {
  const dependents = new Map();
  function add(category, schema, name, dependentSchema, dependentName, kind, column) {
    const target = JSON.stringify([category, schema, name]);
    const relation = JSON.stringify(['relations', dependentSchema, dependentName]);
    if (target === relation) return;
    const label = column ? `${dependentSchema}.${dependentName}.${column} (${kind})` :
      `${dependentSchema}.${dependentName} (${kind})`;
    if (!dependents.has(target)) dependents.set(target, new Map());
    dependents.get(target).set(label, { relation, kind });
  }
  for (const snapshot of snapshots) {
    for (const item of snapshot.dependencies ?? []) {
      add(item.category, item.schema, item.name, item.dependentSchema, item.dependentName, item.kind, item.column);
    }
    for (const relation of snapshot.relations) {
      for (const { references } of relation.constraints ?? []) {
        if (references) add('relations', references.schema, references.table, relation.schema, relation.name, 'foreign key');
      }
    }
  }
  return dependents;
}

function affectedObjects(key, dependents) {
  const labels = new Set();
  const seen = new Set([key]);
  const pending = [key];
  for (const current of pending) {
    for (const [label, { relation, kind }] of dependents.get(current) ?? []) {
      if (current === key || kind === 'view') labels.add(label);
      if ((kind === 'view' || kind === 'column') && !seen.has(relation)) {
        seen.add(relation);
        pending.push(relation);
      }
    }
  }
  return [...labels].sort();
}

export function compareSnapshots(earlier, current) {
  const before = index(earlier);
  const after = index(current);
  const dependents = indexDependents([earlier, current]);
  const changes = [];
  function add(change, key, category, name, details) {
    const affected = change === 'Added' ? [] : affectedObjects(key, dependents);
    changes.push({ change, category, name, details, ...(affected.length ? { affected } : {}) });
  }
  for (const [key, { category, name, object }] of after) {
    if (!before.has(key)) add('Added', key, category, name, '');
    else {
      const previous = before.get(key).object;
      if (canonical(previous) !== canonical(object)) {
        const fields = [...new Set([...Object.keys(previous), ...Object.keys(object)])];
        const details = fields.filter(field => canonical(previous[field]) !== canonical(object[field])).join(', ');
        add('Changed', key, category, name, details);
      }
    }
  }
  for (const [key, { category, name }] of before) {
    if (!after.has(key)) add('Removed', key, category, name, '');
  }
  return changes;
}
