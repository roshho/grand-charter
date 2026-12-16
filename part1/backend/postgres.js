import { readFile } from 'node:fs/promises';
import { createHmac, randomBytes } from 'node:crypto';
import pg from 'pg';
import { InputError } from './input-error.js';
import { readLimit } from './read-limit.js';

const RDS_CA_URL = 'https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem';
let rdsCa;
const acquireRead = readLimit();
const connectionKey = randomBytes(32);
const idle = new Map();
const MAX_IDLE = 8;
const IDLE_MS = 10_000;
const LIFETIME_MS = 30_000;

function take(key) {
  const session = idle.get(key);
  if (session) {
    clearTimeout(session.timer);
    idle.delete(key);
  }
  return session;
}

function keep(key, session) {
  const close = entry => entry?.client.end().catch(() => {});
  close(take(key));
  if (idle.size === MAX_IDLE) close(take(idle.keys().next().value));
  session.timer = setTimeout(() => close(take(key)),
    Math.min(IDLE_MS, Math.max(0, session.expires - performance.now()))).unref();
  idle.set(key, session);
}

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

function parseConnection(connection) {
  try {
    const url = new URL(connection);
    if (!['postgres:', 'postgresql:'].includes(url.protocol) || !url.hostname || !url.username ||
        !url.pathname.slice(1) || url.hash) throw new Error();
    return {
      host: url.hostname.replace(/^\[|\]$/g, '').toLowerCase(),
      port: url.port || 5432,
      user: decodeURIComponent(url.username),
      password: decodeURIComponent(url.password),
      database: decodeURIComponent(url.pathname.slice(1))
    };
  } catch {
    throw new InputError('Enter a PostgreSQL URL with a host, username, and database name.');
  }
}

async function connect({ host, port, user, password, database }) {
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

export async function readTransaction(connection, operation, { reuse = false } = {}) {
  const source = parseConnection(connection);
  const key = reuse && process.env.EXPLORER_REUSE_CONNECTIONS === '1'
    ? createHmac('sha256', connectionKey).update(connection).digest('hex') : null;
  const release = await acquireRead(JSON.stringify([source.host, Number(source.port)]));
  try {
    let session = key && take(key);
    if (session && (session.failed || session.expires <= performance.now())) {
      await session.client.end().catch(() => {});
      session = null;
    }
    if (!session) {
      const client = await connect(source);
      session = { client, expires: performance.now() + LIFETIME_MS, failed: false };
      client.on('error', () => { session.failed = true; });
    }
    const { client } = session;
    let reusable = false;
    try {
      await client.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY');
      await client.query('SET LOCAL search_path = pg_catalog');
      const result = await operation(client);
      if (key) {
        await client.query('ROLLBACK');
        reusable = !session.failed && session.expires > performance.now();
      }
      return result;
    } finally {
      if (reusable) keep(key, session);
      else await client.end().catch(() => {});
    }
  } finally {
    release();
  }
}
