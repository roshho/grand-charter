import assert from 'node:assert/strict';
import test from 'node:test';
import pg from 'pg';
import { startExplorer, stopExplorer } from './explorer-server.js';
import { compareSnapshots } from '../frontend/snapshot-diff.js';
import { schemaContext } from '../frontend/query-context.js';

const connection = `postgres://explorer:explorer_fixture_password@127.0.0.1:${process.env.SCHEMA_EXPLORER_FIXTURE_PORT ?? 55432}/schema_explorer_test`;

test('the explorer serves the frontend and reads a real PostgreSQL fixture', { timeout: 30_000 }, async t => {
  const explorer = startExplorer({ AI_GATEWAY_API_KEY: '' });
  t.after(() => stopExplorer(explorer.server));
  const origin = await explorer.origin;

  async function post(route, body, requestOrigin = origin) {
    return fetch(`${origin}/api/${route}`, {
      method: 'POST', signal: AbortSignal.timeout(route === 'join-suggestions' ? 15_000 : 7000),
      headers: { Origin: requestOrigin, 'Content-Type': 'application/json' },
      body: JSON.stringify({ connection, ...body })
    });
  }

  const page = await fetch(origin);
  assert.equal(page.status, 200);
  const html = await page.text();
  assert.match(html, /<div id="root"><\/div>/);
  const [script] = html.match(/\/assets\/[^"]+\.js/);
  const [style] = html.match(/\/assets\/[^"]+\.css/);
  assert.equal((await fetch(origin + script)).status, 200);
  assert.equal((await fetch(origin + style)).status, 200);
  assert.deepEqual(await (await fetch(`${origin}/api/status`)).json(), { textToSql: false });
  const generate = await post('generate', { question: 'Count accounts.', metadata: { relations: ['public.accounts'] } });
  assert.equal(generate.status, 400);
  assert.match((await generate.json()).error, /Set AI_GATEWAY_API_KEY/);
  const explain = await post('explain', { metadata: { relations: [{ id: 0, name: 'projects' }] } });
  assert.equal(explain.status, 400);
  assert.match((await explain.json()).error, /Set AI_GATEWAY_API_KEY/);
  const proposal = await post('cleanup-proposal', {
    kind: 'removal', candidate: { objects: [{ schema: 'isolated_fixture', name: 'notes' }] }
  });
  assert.equal(proposal.status, 400);
  assert.match((await proposal.json()).error, /Set AI_GATEWAY_API_KEY/);
  const schema = await post('schema');
  const { snapshot, databases, error } = await schema.json();
  assert.equal(schema.status, 200, error);
  assert.ok(databases.includes('schema_explorer_test'));
  const projects = snapshot.relations.find(relation => relation.schema === 'catalog_fixture' && relation.name === 'projects');
  assert.ok(projects);
  assert.ok(projects.columns.some(column => column.name === 'metadata' && column.type === 'jsonb' && !column.nullable));
  const foreignKey = projects.constraints.find(constraint => constraint.type === 'foreign key');
  assert.deepEqual(foreignKey.columns, ['organization_id']);
  assert.deepEqual(foreignKey.references, { schema: 'catalog_fixture', table: 'organizations', columns: ['id'] });
  assert.deepEqual(foreignKey.referencedKey, { name: 'organizations_pkey', type: 'primary key' });

  const standalone = snapshot.relations.find(relation => relation.schema === 'isolated_fixture' && relation.name === 'notes');
  assert.equal(standalone?.kind, 'table');
  assert.deepEqual(standalone.columns.map(column => column.name), ['id', 'note']);
  // PostgreSQL 18 also records NOT NULL constraints in pg_constraint.
  const constraints = standalone.constraints.map(constraint => constraint.type);
  assert.deepEqual(constraints.filter(type => type !== 'not null'), ['primary key']);
  const foreignKeys = snapshot.relations.flatMap(relation => relation.constraints.filter(constraint => constraint.references));
  assert.equal(foreignKeys.some(constraint => constraint.references.schema === 'isolated_fixture'), false);

  const comments = snapshot.relations.find(relation =>
    relation.schema === 'catalog_fixture' && relation.name === 'work_item_comments');
  const compositeKey = comments?.constraints.find(constraint => constraint.name === 'work_item_fk');
  assert.equal(compositeKey?.type, 'foreign key');
  assert.deepEqual(compositeKey.columns, ['organization_id', 'item_number']);
  assert.deepEqual(compositeKey.references, {
    schema: 'catalog_fixture', table: 'work_items', columns: ['organization_id', 'item_number']
  });
  assert.deepEqual(compositeKey.referencedKey, { name: 'work_items_pkey', type: 'primary key' });
  const teamKeys = snapshot.relations.find(relation => relation.schema === 'catalog_fixture' && relation.name === 'teams')
    .constraints.filter(constraint => constraint.type === 'foreign key');
  assert.deepEqual(teamKeys.map(({ name, validated, references }) => [name, validated, references.table]), [
    ['team_backup_organization_fk', false, 'organizations'],
    ['team_parent_fk', true, 'teams'],
    ['team_primary_organization_fk', true, 'organizations']
  ]);
  const index = projects.indexes.find(index => index.name === 'active_projects_by_organization');
  assert.match(index.predicate, /active/);
  assert.deepEqual(snapshot.types.find(type => type.name === 'project_status').labels, ['draft', 'active', 'complete']);
  assert.ok(snapshot.relations.some(relation => relation.name === 'active_projects' && relation.kind === 'view'));

  const review = snapshot.cleanupReview;
  const unreferenced = review.filter(finding => finding.code === 'enum-without-dependents')
    .flatMap(finding => finding.objects.map(object => object.name));
  assert.deepEqual(unreferenced, ['legacy_status', 'queue_status']);
  assert.ok(snapshot.types.find(type => type.name === 'review_state').enumDependents > 0);
  assert.deepEqual(review.find(finding => finding.code === 'matching-enum-labels').objects.map(object => object.name),
    ['legacy_status', 'project_status']);
  assert.deepEqual(review.find(finding => finding.code === 'similar-enum-labels').evidence, ['"queued", "QUEUED "']);
  assert.deepEqual(review.filter(finding => finding.code === 'matching-indexes').map(finding =>
    finding.objects.map(object => object.name)), [['projects_by_organization', 'projects_by_organization_copy']]);

  const shape = snapshot.interfaces.find(item => item.table === 'projects' && item.column === 'metadata');
  assert.equal(shape.samples, 2);
  assert.deepEqual(shape.variants[0].properties.find(field => field.name === 'rank'), {
    name: 'rank', optional: false, variants: [{ type: 'null' }, { type: 'number' }]
  });
  assert.equal(shape.variants[0].properties.find(field => field.name === 'flags').optional, true);
  assert.ok(!JSON.stringify(snapshot).includes('fixture-sample-value'));

  const catalogOnly = await (await post('schema', { includeInterfaces: false })).json();
  assert.deepEqual(catalogOnly.snapshot.relations, snapshot.relations);
  assert.deepEqual(catalogOnly.snapshot.interfaces, []);
  const writer = new pg.Client({ connectionString: connection });
  await writer.connect();
  try {
    await writer.query('CREATE TABLE public.catalog_refresh_probe (id bigint)');
    const cached = await (await post('schema', { includeInterfaces: false })).json();
    assert.equal(cached.snapshot.capturedAt, catalogOnly.snapshot.capturedAt);
    assert.ok(!cached.snapshot.relations.some(relation => relation.name === 'catalog_refresh_probe'));
    const fresh = await (await post('schema', { includeInterfaces: false, refresh: true })).json();
    assert.ok(fresh.snapshot.relations.some(relation => relation.name === 'catalog_refresh_probe'));
  } finally {
    await writer.query('DROP TABLE IF EXISTS public.catalog_refresh_probe');
    await writer.end();
  }
  const sampled = await (await post('interfaces')).json();
  assert.deepEqual(sampled.interfaces, snapshot.interfaces);
  assert.ok(sampled.interfacesSampledAt);
  const scoped = await (await post('interfaces', { scope: { schema: 'catalog_fixture', table: 'projects' } })).json();
  assert.deepEqual(scoped.interfaces, sampled.interfaces.filter(item => item.schema === 'catalog_fixture' && item.table === 'projects'));
  assert.ok(scoped.interfaces.every(item => item.table === 'projects'));
  const scopedSchema = await (await post('interfaces', { scope: { schema: 'catalog_fixture' } })).json();
  assert.deepEqual(scopedSchema.interfaces, sampled.interfaces.filter(item => item.schema === 'catalog_fixture'));
  assert.equal((await post('interfaces', { scope: { table: 'projects' } })).status, 400);

  const query = await post('query', {
    sql: "SELECT current_setting('transaction_read_only') AS read_only, n FROM generate_series(1, 101) AS n"
  });
  assert.equal(query.status, 200);
  const result = await query.json();
  assert.deepEqual(result.columns, ['read_only', 'n']);
  assert.deepEqual(result.rows[0], ['on', '1']);
  assert.equal(result.rows.length, 100);
  assert.equal(result.limited, true);
  assert.equal((await post('query', { sql: 'SELECT 1; SELECT 2' })).status, 400);
  assert.equal((await post('query', { sql: 'SELECT id FROM catalog_fixture.projects FOR UPDATE' })).status, 400);
  assert.equal((await post('query', { sql: 'SELECT 1' }, 'http://example.invalid')).status, 403);

  await t.test('overloaded reads return a retryable response and capacity recovers', async () => {
    const burst = await Promise.all(Array.from({ length: 5 }, () => post('query', { sql: 'SELECT pg_sleep(3)' })));
    assert.equal(burst.filter(response => response.status === 200).length, 4);
    const busy = burst.find(response => response.status === 503);
    assert.equal(busy?.headers.get('retry-after'), '2');
    assert.match((await busy.json()).error, /busy/);
    assert.equal((await post('query', { sql: 'SELECT 1' })).status, 200);
  });

  await t.test('profile patient detail tables, repeatable rows, and the provider bridge', async () => {
    const focus = { schema: 'patient_fixture', name: 'patients' };
    const response = await post('relationship-profile', { focus });
    const profile = await response.json();
    assert.equal(response.status, 200, profile.error);
    const edges = new Map(profile.relationships.map(edge => [edge.source.name, edge]));
    const counts = new Map(profile.counts.map(table => [table.name, table.rows]));
    assert.equal(counts.get('patients'), 1);
    assert.equal(counts.get('patient_demographics'), 1);
    assert.equal(counts.get('patient_preferences'), 1);
    assert.equal(counts.get('patient_notes'), 1);
    assert.equal(counts.get('encounters'), 2);
    assert.equal(edges.get('patient_demographics').uniqueSource, true);
    assert.equal(edges.get('patient_preferences').uniqueSource, true);
    assert.equal(edges.get('patient_notes').uniqueSource, false);
    assert.deepEqual(edges.get('patient_notes').columns, ['patient_id']);
    assert.deepEqual(edges.get('patient_notes').targetColumns, ['id']);
    assert.equal(edges.get('encounters').uniqueSource, false);
    assert.deepEqual(edges.get('patient_providers').otherTargets, [{ schema: 'patient_fixture', name: 'providers' }]);
    assert.ok(!JSON.stringify(profile).includes('synthetic-note-example'));
    const summary = await (await post('query', {
      sql: 'SELECT id, preferred_language, contact_method, encounter_count FROM patient_fixture.patient_summary'
    })).json();
    assert.deepEqual(summary.rows, [['1', 'en', 'mail', '2']]);

    const reader = new URL(connection);
    reader.username = 'charter_graph_reader';
    reader.password = 'graph_fixture_reader';
    const denied = await (await post('relationship-profile', { focus, connection: reader.href })).json();
    assert.equal(denied.counts.find(item => item.name === 'patients').rows, 1);
    assert.equal(denied.counts.find(item => item.name === 'patient_notes').status, 'denied');
  });

  await t.test('diff an enum change through table columns and nested views', () => {
    const newer = structuredClone(snapshot);
    newer.types.find(type => type.schema === 'patient_fixture' && type.name === 'intake_status').labels.push('review');
    const changes = compareSnapshots(snapshot, newer);
    assert.deepEqual(changes[0].affected, [
      'patient_fixture.patient_summary (view)', 'patient_fixture.patient_summary.status (column)',
      'patient_fixture.patients.status (column)', 'patient_fixture.ready_patients (view)'
    ]);
  });

  await t.test('verify empty tables live and report matching definitions as merge candidates', async () => {
    const schema = 'cleanup_fixture';
    const writer = new pg.Client({ connectionString: connection });
    await writer.connect();
    try {
      await writer.query(`
        CREATE SCHEMA cleanup_fixture;
        CREATE TABLE cleanup_fixture."Empty Notes" (id integer PRIMARY KEY, note text NOT NULL);
        CREATE TABLE cleanup_fixture.current_notes (note text NOT NULL, id integer PRIMARY KEY);
        INSERT INTO cleanup_fixture.current_notes VALUES ('cleanup-test-row-value', 1);
        CREATE TABLE cleanup_fixture.different_notes (id integer PRIMARY KEY, note text);
        CREATE TABLE cleanup_fixture.linked (id integer PRIMARY KEY);
        CREATE TABLE public.cleanup_test_fk (id integer REFERENCES cleanup_fixture.linked);
        CREATE TABLE cleanup_fixture.source (id integer REFERENCES cleanup_fixture.linked);
        CREATE TABLE cleanup_fixture.projected (id integer);
        CREATE VIEW public.cleanup_test_view AS SELECT id FROM cleanup_fixture.projected;
        CREATE TABLE cleanup_fixture.partitioned (id integer) PARTITION BY RANGE (id);
        CREATE TABLE cleanup_fixture.partition_1 PARTITION OF cleanup_fixture.partitioned FOR VALUES FROM (0) TO (100);
        CREATE TABLE cleanup_fixture.denied (id integer);
        CREATE TABLE cleanup_fixture.filtered (id integer);
        INSERT INTO cleanup_fixture.filtered VALUES (1);
        ALTER TABLE cleanup_fixture.filtered ENABLE ROW LEVEL SECURITY;
        GRANT USAGE ON SCHEMA cleanup_fixture TO charter_graph_reader;
        GRANT SELECT ON cleanup_fixture.filtered, cleanup_fixture."Empty Notes" TO charter_graph_reader;
      `);
      const response = await post('table-cleanup', { schema });
      const result = await response.json();
      assert.equal(response.status, 200, result.error);
      assert.deepEqual(result.empty.map(table => table.name), ['Empty Notes', 'denied', 'different_notes']);
      assert.equal(result.unavailable, 0);
      assert.equal(result.nextOffset, null);
      assert.deepEqual(result.merges.map(group => group.objects.map(table => table.name)), [['Empty Notes', 'current_notes']]);
      assert.ok(!JSON.stringify(result).includes('cleanup-test-row-value'));

      const restricted = new URL(connection);
      restricted.username = 'charter_graph_reader';
      restricted.password = 'graph_fixture_reader';
      const partial = await (await post('table-cleanup', { schema, connection: restricted.href })).json();
      assert.deepEqual(partial.empty.map(table => table.name), ['Empty Notes']);
      assert.equal(partial.unavailable, 4);

      await writer.query('INSERT INTO cleanup_fixture."Empty Notes" VALUES (1, \'now populated\')');
      const rescanned = await (await post('table-cleanup', { schema })).json();
      assert.ok(!rescanned.empty.some(table => table.name === 'Empty Notes'));

      const first = await (await post('table-cleanup', { schema: 'large_fixture' })).json();
      assert.equal(first.checked, 25);
      assert.equal(first.nextOffset, 25);
      const second = await (await post('table-cleanup', { schema: 'large_fixture', offset: first.nextOffset })).json();
      const names = new Set(first.empty.map(table => table.name));
      assert.equal(second.empty.length, 25);
      assert.ok(second.empty.every(table => !names.has(table.name)));
    } finally {
      await writer.query('DROP TABLE IF EXISTS public.cleanup_test_fk; DROP VIEW IF EXISTS public.cleanup_test_view; DROP SCHEMA IF EXISTS cleanup_fixture CASCADE');
      await writer.end();
    }
  });

  await t.test('suggest only plausible unique-key joins and return aggregate evidence', async () => {
    const source = { schema: 'suggestion_fixture', name: 'notes' };
    const scope = { source, schema: 'suggestion_fixture' };
    const response = await post('join-suggestions', scope);
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.deepEqual(result.suggestions, [{
      source: { ...source, column: 'project_id' },
      target: { schema: 'suggestion_fixture', name: 'projects', column: 'id' },
      status: 'checked', checkedKeys: 31, matchedKeys: 30
    }]);
    const approval = { ...result.suggestions[0], reviewStatus: 'approved' };
    const context = schemaContext(snapshot, '', 'Count suggestion_fixture.notes.', [approval]);
    assert.deepEqual(context.approvedJoins, [{
      id: 'join-1',
      equality: '"suggestion_fixture"."notes"."project_id" = "suggestion_fixture"."projects"."id"'
    }]);
    assert.ok(!schemaContext(snapshot, 'isolated_fixture', 'Count notes.', [approval]).approvedJoins);

    const crossingScope = await post('join-suggestions', { ...scope, schema: 'catalog_fixture' });
    assert.equal(crossingScope.status, 400);

    const empty = await post('join-suggestions', { ...scope, source: { ...source, name: 'empty_notes' } });
    assert.equal((await empty.json()).suggestions[0].status, 'no-values');

    const alternative = await post('join-suggestions', {
      source: { schema: 'alternatives_fixture', name: 'notes' }, schema: 'alternatives_fixture'
    });
    assert.deepEqual((await alternative.json()).suggestions.map(result => result.target.name), ['legacy_projects']);

    const restricted = new URL(connection);
    restricted.username = 'charter_graph_reader';
    restricted.password = 'graph_fixture_reader';
    const denied = await post('join-suggestions', { ...scope, connection: restricted.href });
    assert.equal((await denied.json()).suggestions[0].status, 'denied');

    const lock = new pg.Client({ connectionString: connection });
    await lock.connect();
    try {
      await lock.query('BEGIN; LOCK TABLE suggestion_fixture.projects IN ACCESS EXCLUSIVE MODE');
      const timeout = await post('join-suggestions', scope);
      assert.equal((await timeout.json()).suggestions[0].status, 'timeout');
    } finally {
      await lock.end();
    }
  });

  await t.test('cap the sampled rows and report candidates skipped at both limits', async () => {
    const scope = { source: { schema: 'budget_fixture', name: 'entries' }, schema: 'budget_fixture' };
    const response = await post('join-suggestions', scope);
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.equal(result.limited, true);
    assert.equal(result.suggestions.filter(candidate => candidate.checkedKeys === 250).length, 10);
    assert.equal(result.suggestions.find(candidate => candidate.status === 'candidate-limit').target.name, 'candidate_11');

    const lock = new pg.Client({ connectionString: connection });
    await lock.connect();
    try {
      await lock.query(`BEGIN; LOCK TABLE budget_fixture.candidate_01, budget_fixture.candidate_02,
        budget_fixture.candidate_03, budget_fixture.candidate_04, budget_fixture.candidate_05 IN ACCESS EXCLUSIVE MODE`);
      const timed = await post('join-suggestions', scope);
      assert.equal(timed.status, 200);
      const { suggestions } = await timed.json();
      assert.equal(suggestions[0].status, 'timeout');
      assert.equal(suggestions.find(candidate => candidate.target.name === 'candidate_10').status, 'skipped');
    } finally {
      await lock.end();
    }
  });
});
