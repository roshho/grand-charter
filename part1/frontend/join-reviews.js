import { datasourceKey } from './snapshot-history.js';

const storageKey = connection => `schema-explorer:joins:${datasourceKey(connection)}`;
const tableKey = ({ schema, name }) => JSON.stringify([schema, name]);

function signature(tables, { source, target }) {
  if (!source || !target) return;
  const from = tables.get(tableKey(source))?.columns.find(column => column.name === source.column);
  const table = tables.get(tableKey(target));
  const to = table?.columns.find(column => column.name === target.column);
  const keys = table?.indexes.filter(index => index.valid && index.unique).map(index => index.definition).sort();
  if (from && to && keys?.length) return JSON.stringify([from.type, to.type, keys]);
}

export function loadJoinReviews(connection, snapshot) {
  try {
    const entries = JSON.parse(localStorage.getItem(storageKey(connection))) ?? [];
    const tables = new Map(snapshot.relations.map(relation => [tableKey(relation), relation]));
    return entries.filter(entry => entry.signature && entry.signature === signature(tables, entry.review))
      .map(entry => entry.review);
  } catch {
    return [];
  }
}

export function saveJoinReviews(connection, snapshot, reviews) {
  try {
    const tables = new Map(snapshot.relations.map(relation => [tableKey(relation), relation]));
    localStorage.setItem(storageKey(connection), JSON.stringify(reviews
      .map(review => ({ review, signature: signature(tables, review) }))));
    return true;
  } catch {
    return false;
  }
}
