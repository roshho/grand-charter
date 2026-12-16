import { element, table } from './dom.js';

const qualified = item => `${item.schema}.${item.name}`;

export function showRelationshipProfile(panel, profile) {
  panel.replaceChildren();
  panel.hidden = !profile;
  if (!profile) return;
  panel.append(element('h4', 'Rows and relationship cardinality'));
  if (profile.loading || profile.error) {
    panel.append(element('p', profile.error || 'Checking visible rows…', profile.error ? 'error' : 'muted'));
    return;
  }
  panel.append(element('p', 'Row counts reflect what this database role can read. Unique keys determine whether each parent can have at most one matching row.', 'muted'));
  panel.append(table(['Table', 'Visible rows'], profile.counts.map(item => [
    qualified(item), item.status === 'checked' ? (item.capped ? `More than ${profile.rowLimit}` : item.rows) : item.status
  ])));
  if (profile.relationships.length) {
    panel.append(table(['Foreign key', 'References', 'Source rows per target', 'Also references'], profile.relationships.map(edge => [
      `${qualified(edge.source)} (${edge.columns.join(', ')})`,
      `${qualified(edge.target)} (${edge.targetColumns.join(', ')})${edge.validated ? '' : ' · unvalidated'}`,
      edge.uniqueSource ? 'At most one' : 'Can be many',
      edge.otherTargets.map(qualified).sort().join(', ')
    ])));
  } else panel.append(element('p', 'No declared foreign keys. Suggest joins can check likely keys.', 'muted'));
  if (profile.limited) panel.append(element('p', 'Showing the first 16 declared foreign keys.', 'muted'));
}
