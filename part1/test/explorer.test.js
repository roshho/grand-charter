import assert from 'node:assert/strict';
import test from 'node:test';
import { reviewSchema } from '../backend/catalog/review.js';
import { explainSchema } from '../backend/catalog/explain.js';
import { inferShape } from '../backend/catalog/shapes.js';
import { compareSnapshots } from '../frontend/snapshot-diff.js';
import { datasourceKey } from '../frontend/snapshot-history.js';
import { generateSql } from '../backend/query/translate.js';
import { catalogCache } from '../backend/catalog/cache.js';
import { queryPreview, RESULT_BYTES } from '../backend/query/execute.js';
import { CapacityError } from '../backend/input-error.js';
import { readLimit } from '../backend/read-limit.js';

test('catalog reads share pending work and expire without mixing credentials', async () => {
  let calls = 0;
  let clock = 0;
  let fail = false;
  const capture = catalogCache(async () => {
    calls++;
    if (fail) throw new Error('unavailable');
    return { capture: calls };
  }, { ttl: 10, maxEntries: 2, now: () => clock });
  const results = await Promise.all(Array.from({ length: 20 }, () => capture('user:old-password')));
  assert.deepEqual(results, Array(20).fill({ capture: 1 }));
  assert.equal(calls, 1);
  assert.deepEqual(await capture('user:new-password'), { capture: 2 });
  clock = 10;
  assert.deepEqual(await capture('user:old-password'), { capture: 3 });
  assert.deepEqual(await capture('user:old-password', { refresh: true }), { capture: 4 });
  await capture('other-user');
  assert.deepEqual(await capture('user:new-password'), { capture: 6 });
  fail = true;
  await assert.rejects(capture('user:new-password', { refresh: true }), /unavailable/);
  fail = false;
  assert.deepEqual(await capture('user:new-password'), { capture: 8 });
});

test('catalog cache evicts retained bytes and skips oversized captures', async () => {
  let calls = 0;
  const capture = catalogCache(async key => ({ key, call: ++calls }), { maxBytes: 30 });
  await capture('first');
  await capture('second');
  assert.equal((await capture('first')).call, 3);
  const large = '😀'.repeat(25);
  assert.equal((await capture(large)).call, 4);
  assert.equal((await capture(large)).call, 5);
});

test('read admission bounds the queue and lets an available server proceed', async () => {
  const acquire = readLimit({ total: 2, perServer: 1, maxWaiting: 2, waitMs: 20 });
  const releaseA = await acquire('a');
  const nextA = acquire('a');
  const releaseB = await acquire('b');
  const nextB = acquire('b');
  const expires = assert.rejects(nextB, CapacityError);
  await assert.rejects(acquire('c'), CapacityError);
  releaseA();
  const releaseNextA = await nextA;
  await expires;
  releaseB();
  releaseNextA();
  (await acquire('c'))();
});

test('query preview caps the serialized UTF-8 payload at complete rows', () => {
  const wide = '😀'.repeat(3000);
  const result = queryPreview(['name', 'value'], Array.from({ length: 100 }, (_, index) => [String(index), wide]));
  assert.equal(result.limitReason, 'bytes');
  assert.equal(result.limited, true);
  assert.ok(result.rows.length > 0 && result.rows.length < 100);
  assert.ok(result.rows.every(([name, value], index) => name === String(index) && value.endsWith('…')));
  assert.ok(Buffer.byteLength(JSON.stringify(result)) <= RESULT_BYTES);
  assert.ok(Buffer.byteLength(JSON.stringify(result)) > RESULT_BYTES - 9000);
});

test('schema review flags invalid indexes and skips extension-owned enum removal candidates', () => {
  const snapshot = {
    types: [{ schema: 'public', name: 'extension_enum', kind: 'enum', labels: ['a'],
      enumDependents: 0, extension: 'test_extension' }],
    relations: [{ schema: 'public', name: 'projects', indexes: [
      { name: 'incomplete_index', definition: 'CREATE INDEX incomplete_index ON public.projects (id)', valid: false },
      { name: 'valid_index', valid: true }
    ] }]
  };
  const findings = reviewSchema(snapshot, []);
  assert.deepEqual(findings.map(finding => [finding.code, finding.objects[0].name]), [
    ['invalid-index', 'incomplete_index']
  ]);
});

test('JSON inference finds optional properties and unions without including sample values', () => {
  const input = [JSON.parse('{"__proto__":true,"status":"private value","flags":[1,null]}'),
    { status: 2, flags: ['hidden value'] }];
  const actual = inferShape(input);
  assert.deepEqual(actual, [{
    type: 'object',
    properties: [
      { name: '__proto__', optional: true, variants: [{ type: 'boolean' }] },
      { name: 'flags', optional: false, variants: [{
        type: 'array', items: [{ type: 'null' }, { type: 'number' }, { type: 'string' }]
      }] },
      { name: 'status', optional: false, variants: [{ type: 'number' }, { type: 'string' }] }
    ]
  }]);
  assert.ok(!JSON.stringify(actual).includes('private value'));
});

test('snapshot comparison detects changes by qualified object name and ignores JSON key order', () => {
  const base = { formatVersion: 1, database: 'test', schemas: ['public'], types: [],
    sequences: [], routines: [], extensions: [] };
  const original = { ...base, capturedAt: '2025-01-01', relations: [
    { name: 'accounts', schema: 'public', columns: ['id'] },
    { name: 'projects', schema: 'public', columns: ['id'] },
    { name: 'archived', schema: 'public', columns: ['id'] }
  ] };
  const current = { ...base, capturedAt: '2026-01-01', relations: [
    { columns: ['id'], schema: 'public', name: 'accounts' },
    { columns: ['id', 'title'], name: 'projects', schema: 'public' },
    { name: 'accounts', schema: 'private', columns: ['id'] }
  ] };
  assert.deepEqual(compareSnapshots(original, current), [
    { change: 'Changed', category: 'relations', name: 'public.projects', details: 'columns' },
    { change: 'Added', category: 'relations', name: 'private.accounts', details: '' },
    { change: 'Removed', category: 'relations', name: 'public.archived', details: '' }
  ]);
});

test('snapshot history groups captures by server, database, and role without storing passwords', () => {
  const first = datasourceKey('postgres://reader:original@DB.example/clinic');
  assert.equal(first, datasourceKey('postgresql://reader:rotated@db.example:5432/clinic'));
  assert.notEqual(first, datasourceKey('postgres://writer:original@db.example/clinic'));
  assert.notEqual(first, datasourceKey('postgres://reader:original@db.example/other'));
  assert.ok(!first.includes('original'));
});

test('text-to-SQL sends schema context and parses a structured AI Gateway response', async t => {
  const originalKey = process.env.AI_GATEWAY_API_KEY;
  const originalModel = process.env.AI_GATEWAY_MODEL;
  process.env.AI_GATEWAY_API_KEY = 'test-key';
  delete process.env.AI_GATEWAY_MODEL;
  t.after(() => {
    if (originalKey === undefined) delete process.env.AI_GATEWAY_API_KEY;
    else process.env.AI_GATEWAY_API_KEY = originalKey;
    if (originalModel === undefined) delete process.env.AI_GATEWAY_MODEL;
    else process.env.AI_GATEWAY_MODEL = originalModel;
  });
  const expected = { sql: 'SELECT count(*) FROM public.accounts', note: 'Counts accounts.' };
  const metadata = { relations: ['public.accounts (id integer)'] };
  let context = metadata;
  let modelDraft = expected;
  const gatewayFetch = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, 'https://ai-gateway.vercel.sh/v4/ai/language-model');
    const headers = new Headers(options.headers);
    assert.equal(headers.get('authorization'), 'Bearer test-key');
    assert.equal(headers.get('ai-language-model-id'), process.env.AI_GATEWAY_MODEL || 'openai/gpt-4.1-mini');
    const body = JSON.parse(options.body);
    assert.equal(body.providerOptions.openai.store, false);
    assert.equal(body.responseFormat.type, 'json');
    assert.deepEqual(body.responseFormat.schema.required,
      context.approvedJoins ? ['sql', 'note', 'approvedJoinIds'] : ['sql', 'note']);
    const user = body.prompt.find(message => message.role === 'user');
    assert.deepEqual(JSON.parse(user.content[0].text), {
      question: 'Count accounts.', schema: context
    });
    return Response.json({
      content: [{ type: 'text', text: JSON.stringify(modelDraft) }],
      finishReason: { unified: 'stop', raw: 'stop' },
      usage: { inputTokens: { total: 12 }, outputTokens: { total: 8 } }
    });
  });
  assert.deepEqual(await generateSql('Count accounts.', metadata), expected);
  context = { ...metadata, approvedJoins: [{ id: 'join-1', equality: 'public.notes.account_id = public.accounts.id' }] };
  modelDraft = { ...expected, approvedJoinIds: ['join-1'] };
  assert.deepEqual(await generateSql('Count accounts.', context), modelDraft);
  modelDraft = { ...expected, approvedJoinIds: ['join-9'] };
  await assert.rejects(generateSql('Count accounts.', context), /valid SQL draft/);
  context = metadata;
  process.env.AI_GATEWAY_MODEL = 'openai/gpt-4.1';
  modelDraft = { sql: null, note: 'Invalid draft.' };
  await assert.rejects(generateSql('Count accounts.', metadata), /valid SQL draft/);
  gatewayFetch.mock.mockImplementationOnce(async () => Response.json({
    error: { type: 'authentication_error', message: 'Invalid API key' }
  }, { status: 401 }));
  await assert.rejects(generateSql('Count accounts.', metadata), /AI Gateway rejected authentication.*AI_GATEWAY_API_KEY/);
  gatewayFetch.mock.mockImplementationOnce(async () => Response.json({
    error: { type: 'rate_limit_exceeded', message: 'Rate limit exceeded' }
  }, { status: 429 }));
  await assert.rejects(generateSql('Count accounts.', metadata), /AI Gateway returned HTTP 429/);
});

test('AI guide requests structured explanations and keeps only known relation IDs', async t => {
  const oldKey = process.env.AI_GATEWAY_API_KEY;
  process.env.AI_GATEWAY_API_KEY = 'test-key';
  t.after(() => {
    if (oldKey === undefined) delete process.env.AI_GATEWAY_API_KEY;
    else process.env.AI_GATEWAY_API_KEY = oldKey;
  });
  const metadata = { scope: 'public.accounts', relations: [{ id: 0, schema: 'public', name: 'accounts' }] };
  const expected = { overview: 'Account records', relations: [{ id: 0, purpose: 'Stores accounts.' }],
    relationships: [], questions: ['What defines an active account?'] };
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    const body = JSON.parse(options.body);
    assert.equal(body.providerOptions.openai.store, false);
    assert.deepEqual(JSON.parse(body.prompt.find(message => message.role === 'user').content[0].text), metadata);
    const response = { ...expected, relations: [...expected.relations, { id: 1, purpose: 'Unknown table.' }] };
    return Response.json({
      content: [{ type: 'text', text: JSON.stringify(response) }],
      finishReason: { unified: 'stop', raw: 'stop' },
      usage: { inputTokens: { total: 12 }, outputTokens: { total: 8 } }
    });
  });
  assert.deepEqual(await explainSchema(metadata), expected);
});
