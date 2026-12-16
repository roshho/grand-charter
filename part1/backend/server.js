import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extractSchema, sampleInterfaces } from './catalog/extract.js';
import { catalogCache } from './catalog/cache.js';
import { suggestJoins } from './catalog/join-suggestions.js';
import { profileRelationships } from './catalog/relationship-profile.js';
import { CapacityError, InputError } from './input-error.js';
import { runSelect } from './query/execute.js';
import { generateSql } from './query/translate.js';
import { explainSchema } from './catalog/explain.js';

const assets = new Map(await Promise.all([
  ['/', 'index.html', 'text/html'],
  ['/ai-guide.js', 'ai-guide.js', 'text/javascript'],
  ['/api.js', 'api.js', 'text/javascript'],
  ['/app.js', 'app.js', 'text/javascript'],
  ['/catalog-panels.js', 'catalog-panels.js', 'text/javascript'],
  ['/dom.js', 'dom.js', 'text/javascript'],
  ['/foreign-keys.js', 'foreign-keys.js', 'text/javascript'],
  ['/join-reviews.js', 'join-reviews.js', 'text/javascript'],
  ['/query-context.js', 'query-context.js', 'text/javascript'],
  ['/query-panel.js', 'query-panel.js', 'text/javascript'],
  ['/relationship-graph.js', 'relationship-graph.js', 'text/javascript'],
  ['/relationship-profile.js', 'relationship-profile.js', 'text/javascript'],
  ['/snapshot-history.js', 'snapshot-history.js', 'text/javascript'],
  ['/snapshot-diff.js', 'snapshot-diff.js', 'text/javascript'],
  ['/style.css', 'style.css', 'text/css']
].map(async ([route, file, type]) => [route, {
  body: await readFile(new URL(`../frontend/${file}`, import.meta.url)),
  type: `${type}; charset=utf-8`
}])));
const MAX_BODY = 640 * 1024;

function json(response, status, payload) {
  response.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  response.end(JSON.stringify(payload));
}

async function readBody(request) {
  if (Number(request.headers['content-length']) > MAX_BODY) throw new InputError('Request is too large.');
  let size = 0;
  const chunks = [];
  for await (const chunk of request.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > MAX_BODY) {
      request.resume();
      throw new InputError('Request is too large.');
    }
    chunks.push(chunk);
  }
  try {
    const body = JSON.parse(Buffer.concat(chunks).toString());
    if (body && typeof body === 'object' && !Array.isArray(body)) return body;
  } catch {
    // Return the same error for malformed JSON and non-object values.
  }
  throw new InputError('Send a valid JSON object.');
}

function errorMessage(error, route) {
  if (error instanceof InputError) return error.message;
  if (error.code === '28P01' || error.code === '28000') return 'PostgreSQL rejected the credentials.';
  if (error.code === '3D000') return 'That database name was not found on the server.';
  if (error.code === '57014') return 'The database operation timed out.';
  if (route === '/api/query' && /^\d[A-Z\d]{4}$/.test(error.code ?? '')) return error.message;
  if (route === '/api/generate') return 'The model request failed. Check network access and try again.';
  if (route === '/api/explain') return 'The AI guide could not generate an explanation. Check the gateway configuration and try again.';
  return 'The database request failed. Check the URL, network access, and TLS certificate.';
}

const captureCatalog = catalogCache(connection => extractSchema(connection, { includeInterfaces: false }));
const handlers = new Map([
  ['/api/schema', body => body.includeInterfaces === false
    ? captureCatalog(body.connection, { refresh: body.refresh === true }) : extractSchema(body.connection)],
  ['/api/interfaces', body => sampleInterfaces(body.connection, body.scope)],
  ['/api/join-suggestions', body => suggestJoins(body.connection, body.source, body.schema)],
  ['/api/relationship-profile', body => profileRelationships(body.connection, body.focus)],
  ['/api/generate', body => generateSql(body.question, body.metadata)],
  ['/api/explain', body => explainSchema(body.metadata)],
  ['/api/query', body => runSelect(body.connection, body.sql)]
]);

const server = createServer(async (request, response) => {
  const port = server.address().port;
  const host = request.headers.host;
  response.setHeader('Cache-Control', 'no-store');
  response.setHeader('X-Content-Type-Options', 'nosniff');
  response.setHeader('Referrer-Policy', 'no-referrer');
  response.setHeader('Content-Security-Policy', `default-src 'self'; form-action 'self'; frame-ancestors 'none'`);
  if (host !== `127.0.0.1:${port}` && host !== `localhost:${port}`) {
    return json(response, 403, { error: 'Use the local explorer address.' });
  }

  const asset = assets.get(request.url);
  if (request.method === 'GET' && asset) {
    response.writeHead(200, { 'Content-Type': asset.type });
    return response.end(asset.body);
  }
  if (request.method === 'GET' && request.url === '/api/status') {
    return json(response, 200, { textToSql: Boolean(process.env.AI_GATEWAY_API_KEY) });
  }
  const handler = handlers.get(request.url);
  if (request.method !== 'POST' || !handler) return json(response, 404, { error: 'Page not found.' });
  if (request.headers.origin !== `http://${host}` ||
      request.headers['content-type']?.split(';')[0] !== 'application/json') {
    return json(response, 403, { error: 'Use a same-origin JSON request.' });
  }
  try {
    json(response, 200, await handler(await readBody(request)));
  } catch (error) {
    if (error instanceof CapacityError) {
      response.setHeader('Retry-After', '2');
      return json(response, 503, { error: error.message });
    }
    json(response, 400, { error: errorMessage(error, request.url) });
  }
});

server.listen(Number(process.env.PORT || 4173), '127.0.0.1', () => {
  console.log(`Schema Explorer · http://127.0.0.1:${server.address().port}`);
});
