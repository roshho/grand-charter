import { InputError } from '../input-error.js';
import { readTransaction } from '../postgres.js';

const RESULT_ROWS = 100;

export function runSelect(connection, input) {
  if (typeof input !== 'string' || !input.trim() || input.length > 20_000) {
    throw new InputError('Enter a query of up to 20,000 characters.');
  }
  const sql = input.trim().replace(/;$/, '');
  return readTransaction(connection, async client => {
    // DECLARE accepts a SELECT query. The extended protocol rejects multiple statements.
    await client.query({ text: `DECLARE explorer_result NO SCROLL CURSOR FOR ${sql}`, queryMode: 'extended' });
    const result = await client.query({
      text: `FETCH FORWARD ${RESULT_ROWS + 1} FROM explorer_result`,
      rowMode: 'array', types: { getTypeParser: () => value => value }
    });
    return {
      columns: result.fields.map(field => field.name),
      rows: result.rows.slice(0, RESULT_ROWS).map(row => row.map(value =>
        value !== null && value.length > 4096 ? `${value.slice(0, 4096)}…` : value)),
      limited: result.rows.length > RESULT_ROWS
    };
  });
}
