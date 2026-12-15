const enumReference = ({ schema, name }) => ({ schema, name });

export function reviewSchema(snapshot, matchingIndexes) {
  const findings = [];
  const enums = snapshot.types.filter(type => type.kind === 'enum');
  for (const type of enums) {
    const objects = [enumReference(type)];
    if (type.enumDependents === 0 && !type.extension) {
      findings.push({
        code: 'enum-without-dependents', title: 'Enum has no recorded dependents', objects,
        evidence: ['PostgreSQL records no dependencies on the enum or its array type.'],
        action: 'Check application source, migrations, and queries for this type before planning its removal.'
      });
    }
    const byLabel = Map.groupBy(type.labels, label => label.trim().toLowerCase());
    const collisions = [...byLabel.values()].filter(labels => labels.length > 1);
    if (collisions.length) {
      findings.push({
        code: 'similar-enum-labels', title: 'Enum labels differ only by case or spacing', objects,
        evidence: collisions.map(labels => labels.map(label => JSON.stringify(label)).join(', ')),
        action: 'Confirm which spellings represent the same state, then map stored values and application inputs to the chosen label.'
      });
    }
  }

  const byLabelSet = Map.groupBy(enums.filter(type => type.labels.length), type => JSON.stringify(type.labels.toSorted()));
  for (const group of byLabelSet.values()) {
    if (group.length < 2) continue;
    findings.push({
      code: 'matching-enum-labels', title: 'Enum types share the same labels', objects: group.map(enumReference),
      evidence: group.map(type => [
        `${type.schema}.${type.name}`, JSON.stringify(type.labels),
        `${type.enumDependents} catalog dependents`, type.extension && `extension ${type.extension}`
      ].filter(Boolean).join(' · ')),
      action: 'Confirm the types represent the same business state and check their comparison order and dependencies before consolidating them.'
    });
  }

  for (const { schema, table, names } of matchingIndexes) {
    findings.push({
      code: 'matching-indexes', title: 'Matching B-tree indexes',
      objects: names.map(name => ({ schema, name, table })),
      evidence: [`${schema}.${table} has ${names.length} matching non-unique indexes.`],
      action: 'Review index usage and query plans before choosing which index to keep.'
    });
  }

  for (const relation of snapshot.relations) {
    for (const index of relation.indexes.filter(index => index.valid === false)) {
      findings.push({
        code: 'invalid-index', title: 'Invalid index',
        objects: [{ schema: relation.schema, name: index.name, table: relation.name }],
        evidence: [index.definition],
        action: 'Check for an active build or rebuild before planning repair.'
      });
    }
  }
  return findings;
}
