import { readFile } from 'node:fs/promises';
import pg from 'pg';
import { InputError } from '../input-error.js';
import { readTransaction } from '../postgres.js';

const candidateSql = await readFile(new URL('./join-candidates.sql', import.meta.url), 'utf8');
const candidateLimit = 10;
const sampleRows = 250;
const statementBudget = 2000;
const requestBudget = 10_000;

const qualified = relation => [relation.schema, relation.name].map(pg.escapeIdentifier).join('.');

async function checkCandidate(client, candidate, deadline) {
  await client.query('SAVEPOINT join_candidate');
  try {
    const remaining = Math.floor(deadline - performance.now());
    if (remaining <= 0) return { status: 'skipped', checkedKeys: null, matchedKeys: null };
    await client.query("SELECT set_config('statement_timeout', $1, true)",
      [`${Math.min(remaining, statementBudget)}ms`]);
    const { source, target } = candidate;
    const { rows: [counts] } = await client.query(`
      WITH sampled AS MATERIALIZED (
        SELECT ${pg.escapeIdentifier(source.column)} AS value FROM ${qualified(source)} LIMIT $1
      ), keys AS (SELECT DISTINCT value FROM sampled WHERE value IS NOT NULL)
      SELECT count(*)::int AS "checkedKeys", count(*) FILTER (WHERE EXISTS (
        SELECT 1 FROM ${qualified(target)} AS target
        WHERE target.${pg.escapeIdentifier(target.column)} OPERATOR(pg_catalog.=) keys.value
      ))::int AS "matchedKeys" FROM keys
    `, [sampleRows]);
    return { ...counts, status: counts.checkedKeys ? 'checked' : 'no-values' };
  } catch (error) {
    await client.query('ROLLBACK TO SAVEPOINT join_candidate');
    const status = { '42501': 'denied', '57014': 'timeout' }[error.code];
    if (!status) throw error;
    return { status, checkedKeys: null, matchedKeys: null };
  } finally {
    await client.query('RELEASE SAVEPOINT join_candidate');
  }
}

export function suggestJoins(connection, source, schema = '') {
  if (typeof source?.schema !== 'string' || !source.schema ||
      typeof source.name !== 'string' || !source.name || typeof schema !== 'string' ||
      (schema && schema !== source.schema)) {
    throw new InputError('Choose a source table in the selected schema.');
  }
  return readTransaction(connection, async client => {
    const deadline = performance.now() + requestBudget;
    await client.query(`SET LOCAL statement_timeout = '${statementBudget}ms'`);
    const { rows: [table] } = await client.query(`
      SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname::text = $1 AND c.relname::text = $2 AND c.relkind IN ('r', 'p')
        AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    `, [source.schema, source.name]);
    if (!table) throw new InputError('The selected table is no longer available. Analyze the schema again.');

    const { rows } = await client.query(candidateSql, [table.oid, schema, candidateLimit + 1]);
    const suggestions = [];
    for (const [index, row] of rows.entries()) {
      const candidate = {
        source: { schema: source.schema, name: source.name, column: row.source_column },
        target: { schema: row.target_schema, name: row.target_table, column: row.target_column }
      };
      const skip = index >= candidateLimit ? 'candidate-limit' : performance.now() >= deadline ? 'skipped' : null;
      const evidence = skip ? { status: skip, checkedKeys: null, matchedKeys: null } :
        await checkCandidate(client, candidate, deadline);
      suggestions.push({ ...candidate, ...evidence });
    }
    return { suggestions, limited: rows.length > candidateLimit };
  });
}
