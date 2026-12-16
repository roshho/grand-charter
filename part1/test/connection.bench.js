import { createServer, createConnection } from 'node:net';
import { performance } from 'node:perf_hooks';
import { once } from 'node:events';
import { readTransaction } from '../backend/postgres.js';

const url = new URL(process.env.EXPLORER_BENCHMARK_URL ??
  `postgres://explorer:explorer_fixture_password@127.0.0.1:${process.env.SCHEMA_EXPLORER_FIXTURE_PORT ?? 55432}/schema_explorer_test`);
const delay = Number(process.env.EXPLORER_BENCHMARK_ONE_WAY_MS ?? 0);
const sockets = new Set();
let proxy;

function forward(source, destination) {
  source.on('data', data => {
    source.pause();
    setTimeout(() => {
      if (!destination.destroyed) destination.write(data, () => source.resume());
    }, delay);
  });
  source.on('close', () => destination.destroy());
  source.on('error', () => destination.destroy());
}

if (delay > 0) {
  if (url.hostname !== '127.0.0.1') throw new Error('Use a loopback fixture when injecting connection latency.');
  const databasePort = Number(url.port || 5432);
  proxy = createServer(browser => {
    const database = createConnection({ host: '127.0.0.1', port: databasePort });
    sockets.add(browser);
    browser.on('close', () => sockets.delete(browser));
    forward(browser, database);
    forward(database, browser);
  });
  proxy.listen(0, '127.0.0.1');
  await once(proxy, 'listening');
  url.port = proxy.address().port;
}

process.env.EXPLORER_REUSE_CONNECTIONS = '1';
const sample = reuse => readTransaction(url.href, client => client.query('SELECT pg_backend_pid() AS pid'), { reuse });
const times = { fresh: [], reuse: [] };
const pids = { fresh: new Set(), reuse: new Set() };
try {
  await sample(true);
  for (let attempt = 0; attempt < 15; attempt++) {
    for (const mode of ['fresh', 'reuse']) {
      const started = performance.now();
      const { rows: [{ pid }] } = await sample(mode === 'reuse');
      times[mode].push(performance.now() - started);
      pids[mode].add(pid);
    }
  }
  for (const mode of ['fresh', 'reuse']) {
    const ordered = times[mode].sort((left, right) => left - right);
    console.log(JSON.stringify({ mode, samples: ordered.length, oneWayDelayMs: delay,
      medianMs: Number(ordered[Math.floor(ordered.length / 2)].toFixed(2)), backendSessions: pids[mode].size }));
  }
} finally {
  proxy?.close();
  for (const socket of sockets) socket.destroy();
}
