import { readFile } from 'node:fs/promises';
import pg from 'pg';
import { InputError } from './input-error.js';

const RDS_CA_URL = 'https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem';
let rdsCa;

async function getRdsCa() {
  rdsCa ??= fetch(RDS_CA_URL, { signal: AbortSignal.timeout(5000) })
    .then(response => {
      if (!response.ok) throw new Error('The AWS RDS certificate bundle was unavailable.');
      return response.text();
    })
    .catch(error => {
      rdsCa = undefined;
      throw error;
    });
  return rdsCa;
}

async function connect(connection) {
  let host, port, user, password, database;
  try {
    const url = new URL(connection);
    if (!['postgres:', 'postgresql:'].includes(url.protocol) || !url.hostname || !url.username ||
        !url.pathname.slice(1) || url.hash) throw new Error();
    host = url.hostname.replace(/^\[|\]$/g, '').toLowerCase();
    port = url.port || 5432;
    user = decodeURIComponent(url.username);
    password = decodeURIComponent(url.password);
    database = decodeURIComponent(url.pathname.slice(1));
  } catch {
    throw new InputError('Enter a PostgreSQL URL with a host, username, and database name.');
  }
  const local = ['localhost', '127.0.0.1', '::1'].includes(host);
  let ssl = false;
  if (!local) {
    ssl = { rejectUnauthorized: true };
    if (process.env.PGSSLROOTCERT) ssl.ca = await readFile(process.env.PGSSLROOTCERT, 'utf8');
    else if (host.endsWith('.rds.amazonaws.com')) ssl.ca = await getRdsCa();
  }
  const client = new pg.Client({
    host, port, user, password: password || (() => ''), database, ssl,
    application_name: 'schema-explorer', connectionTimeoutMillis: 5000,
    statement_timeout: 10_000, idle_in_transaction_session_timeout: 15_000,
    keepAlive: true
  });
  // A broken idle connection is reported by the next request instead of crashing the server.
  client.on('error', () => {});
  try {
    await client.connect();
    return client;
  } catch (error) {
    await client.end().catch(() => {});
    throw error;
  }
}

export async function readTransaction(connection, operation) {
  const client = await connect(connection);
  try {
    await client.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY');
    await client.query('SET LOCAL search_path = pg_catalog');
    return await operation(client);
  } finally {
    await client.end();
  }
}
