import pg from 'pg';
import { InputError } from '../input-error.js';
import { readTransaction } from '../postgres.js';

const EDGE_LIMIT = 16;
const ROW_LIMIT = 250;
const BUDGET_MS = 5000;
const key = ({ schema, name }) => JSON.stringify([schema, name]);

const foreignKeys = `
  SELECT c.conname AS name, c.convalidated AS validated,
    jsonb_build_object('schema', sn.nspname, 'name', s.relname) AS source,
    jsonb_build_object('schema', tn.nspname, 'name', t.relname) AS target,
    EXISTS (
      SELECT 1 FROM pg_index i
      WHERE i.indrelid = c.conrelid AND i.indisunique AND i.indisvalid AND i.indisready
        AND i.indislive AND i.indpred IS NULL AND i.indexprs IS NULL
        AND NOT EXISTS (
          SELECT 1 FROM unnest(i.indkey) WITH ORDINALITY AS k(attnum, position)
          WHERE k.position <= i.indnkeyatts AND NOT (k.attnum = ANY(c.conkey))
        )
    ) AS "uniqueSource",
    ARRAY(SELECT a.attname::text FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, position)
      JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum ORDER BY k.position) AS columns,
    ARRAY(SELECT a.attname::text FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, position)
      JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum ORDER BY k.position) AS "targetColumns",
    (
      SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object('schema', pn.nspname, 'name', p.relname)), '[]')
      FROM pg_constraint sibling
      JOIN pg_class p ON p.oid = sibling.confrelid JOIN pg_namespace pn ON pn.oid = p.relnamespace
      WHERE sibling.conrelid = c.conrelid AND sibling.contype = 'f'
        AND sibling.confrelid NOT IN (c.confrelid, c.conrelid)
    ) AS "otherTargets"
  FROM pg_constraint c
  JOIN pg_class s ON s.oid = c.conrelid JOIN pg_namespace sn ON sn.oid = s.relnamespace
  JOIN pg_class t ON t.oid = c.confrelid JOIN pg_namespace tn ON tn.oid = t.relnamespace
  WHERE c.contype = 'f' AND (c.conrelid = $1 OR c.confrelid = $1)
    AND (c.conparentid = 0 OR c.conrelid = $1)
  ORDER BY sn.nspname, s.relname, c.conname
  LIMIT $2
`;

async function countVisibleRows(client, relation, deadline) {
  const remaining = Math.floor(deadline - performance.now());
  if (remaining < 1) return { ...relation, status: 'skipped' };
  const table = [relation.schema, relation.name].map(pg.escapeIdentifier).join('.');
  await client.query('SAVEPOINT count_rows');
  try {
    await client.query("SELECT set_config('statement_timeout', $1, true)", [`${Math.min(500, remaining)}ms`]);
    const { rows: [result] } = await client.query(
      `SELECT count(*)::int AS count FROM (SELECT 1 FROM ${table} LIMIT $1) AS visible`, [ROW_LIMIT + 1]);
    return { ...relation, status: 'checked', rows: Math.min(result.count, ROW_LIMIT), capped: result.count > ROW_LIMIT };
  } catch (error) {
    await client.query('ROLLBACK TO SAVEPOINT count_rows');
    const status = { '42501': 'denied', '57014': 'timeout', '42P01': 'unavailable' }[error.code];
    if (!status) throw error;
    return { ...relation, status };
  } finally {
    await client.query('RELEASE SAVEPOINT count_rows');
  }
}

export function profileRelationships(connection, focus) {
  if (typeof focus?.schema !== 'string' || !focus.schema || typeof focus.name !== 'string' || !focus.name) {
    throw new InputError('Choose a table to check its relationships.');
  }
  return readTransaction(connection, async client => {
    const deadline = performance.now() + BUDGET_MS;
    await client.query("SET LOCAL statement_timeout = '1500ms'");
    const { rows: [relation] } = await client.query(`
      SELECT c.oid, n.nspname AS schema, c.relname AS name
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname::text = $1 AND c.relname::text = $2 AND c.relkind IN ('r', 'p')
        AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    `, [focus.schema, focus.name]);
    if (!relation) throw new InputError('That table is unavailable. Analyze the schema again.');
    const { rows } = await client.query(foreignKeys, [relation.oid, EDGE_LIMIT + 1]);
    const relationships = rows.slice(0, EDGE_LIMIT);
    const selected = { schema: relation.schema, name: relation.name };
    const tables = new Map([selected, ...relationships.flatMap(edge => [edge.source, edge.target])]
      .map(table => [key(table), table]));
    const counts = [];
    for (const table of tables.values()) counts.push(await countVisibleRows(client, table, deadline));
    return { relationships, counts, limited: rows.length > EDGE_LIMIT, rowLimit: ROW_LIMIT };
  });
}
