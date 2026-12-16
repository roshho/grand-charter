import { InputError } from '../input-error.js';
import { readTransaction } from '../postgres.js';

const RESULT_ROWS = 100;
export const RESULT_BYTES = 512 * 1024;

export function queryPreview(columns, sourceRows) {
  const preview = { columns, rows: [], limited: true, limitReason: 'bytes' };
  let bytes = Buffer.byteLength(JSON.stringify(preview));
  // Reserve one byte for "false", which is longer than "true".
  if (bytes + 1 > RESULT_BYTES) throw new InputError('Select fewer columns to preview this query.');
  for (const source of sourceRows.slice(0, RESULT_ROWS)) {
    const row = source.map(value => value !== null && value.length > 4096 ? `${value.slice(0, 4096)}…` : value);
    bytes += Buffer.byteLength(JSON.stringify(row)) + Number(preview.rows.length > 0);
    if (bytes + 1 > RESULT_BYTES) return preview;
    preview.rows.push(row);
  }
  delete preview.limitReason;
  preview.limited = sourceRows.length > RESULT_ROWS;
  return preview;
}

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
    return queryPreview(result.fields.map(field => field.name), result.rows);
  });
}
