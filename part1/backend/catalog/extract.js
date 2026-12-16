import { readFile } from 'node:fs/promises';
import pg from 'pg';
import { readTransaction } from '../postgres.js';
import { InputError } from '../input-error.js';
import { reviewSchema } from './review.js';
import { inferShape } from './shapes.js';

const CATALOG_SQL = await readFile(new URL('./schema.sql', import.meta.url), 'utf8');
const SAMPLE_ROWS = 25;
const SAMPLE_BYTES = 16_384;
const SAMPLE_BUDGET_MS = 8_000;
const SAMPLE_KINDS = new Set(['table', 'partitioned table', 'materialized view']);

async function discoverInterfaces(client, relations) {
  const startedAt = Date.now();
  const interfaces = [];
  const coverage = [];
  await client.query("SET LOCAL statement_timeout = '750ms'");
  for (const relation of relations) {
    const columns = relation.columns.filter(column =>
      column.typeSchema === 'pg_catalog' && ['json', 'jsonb'].includes(column.typeName));
    if (!columns.length) continue;
    const origin = { schema: relation.schema, table: relation.name };
    if (Date.now() - startedAt >= SAMPLE_BUDGET_MS) {
      coverage.push({ ...origin, status: 'time budget reached' });
      continue;
    }
    const fields = columns.map(column => {
      const name = pg.escapeIdentifier(column.name);
      return `CASE WHEN octet_length(${name}::text) <= ${SAMPLE_BYTES} THEN ${name}::text END`;
    });
    const qualified = [relation.schema, relation.name].map(pg.escapeIdentifier).join('.');
    let rows;
    try {
      const sample = await client.query({
        text: `SAVEPOINT sample_json;
          SELECT ${fields.join(', ')} FROM ${qualified} LIMIT ${SAMPLE_ROWS};
          RELEASE SAVEPOINT sample_json`,
        rowMode: 'array'
      });
      rows = sample[1].rows;
    } catch {
      await client.query('ROLLBACK TO SAVEPOINT sample_json; RELEASE SAVEPOINT sample_json');
      coverage.push({ ...origin, status: 'sample unavailable' });
      continue;
    }
    for (const [index, column] of columns.entries()) {
      const values = rows.flatMap(row => row[index] === null ? [] : [JSON.parse(row[index])]);
      if (values.length) interfaces.push({
        ...origin, column: column.name, source: 'observed JSON',
        samples: values.length, variants: inferShape(values)
      });
      else coverage.push({ ...origin, column: column.name, status: 'no eligible values in sample' });
    }
  }
  return { interfaces, coverage };
}

export function extractSchema(connection, { includeInterfaces = true } = {}) {
  return readTransaction(connection, async client => {
    const { rows: [{ snapshot, matching_indexes: matchingIndexes }] } = await client.query(CATALOG_SQL);
    const { rows } = await client.query(`
      SELECT datname FROM pg_database
      WHERE datallowconn AND NOT datistemplate AND has_database_privilege(oid, 'CONNECT')
      ORDER BY datname
    `);
    const { interfaces, coverage } = includeInterfaces
      ? await discoverInterfaces(client, snapshot.relations.filter(relation => SAMPLE_KINDS.has(relation.kind)))
      : { interfaces: [], coverage: [] };
    snapshot.interfaces = interfaces;
    snapshot.interfaceCoverage = coverage;
    snapshot.cleanupReview = reviewSchema(snapshot, matchingIndexes);
    return { snapshot, databases: rows.map(row => row.datname) };
  }, { reuse: !includeInterfaces });
}

export function sampleInterfaces(connection, scope) {
  const identifier = name => typeof name === 'string' && name.length > 0 && name.length <= 63 && !name.includes('\0');
  if (scope !== undefined && (!scope || !identifier(scope.schema) ||
      (scope.table !== undefined && !identifier(scope.table)))) {
    throw new InputError('Choose a valid schema or table to sample.');
  }
  return readTransaction(connection, async client => {
    const { rows } = await client.query(`
      SELECT n.nspname AS schema, c.relname AS name,
        jsonb_agg(jsonb_build_object('name', a.attname, 'typeSchema', 'pg_catalog',
          'typeName', t.typname) ORDER BY a.attnum) AS columns
      FROM pg_attribute a
      JOIN pg_class c ON c.oid = a.attrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
      JOIN pg_type t ON t.oid = a.atttypid
      WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p', 'm')
        AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
        AND t.typnamespace = 'pg_catalog'::regnamespace AND t.typname IN ('json', 'jsonb')
        AND ($1::text IS NULL OR n.nspname = $1)
        AND ($2::text IS NULL OR c.relname = $2)
      GROUP BY n.nspname, c.relname
      ORDER BY n.nspname, c.relname
    `, [scope?.schema ?? null, scope?.table ?? null]);
    const { interfaces, coverage } = await discoverInterfaces(client, rows);
    return { interfaces, interfaceCoverage: coverage, interfacesSampledAt: new Date().toISOString() };
  });
}
