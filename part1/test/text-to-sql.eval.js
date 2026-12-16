import assert from 'node:assert/strict';
import { startExplorer, stopExplorer } from './explorer-server.js';
import { schemaContext } from '../frontend/query-context.js';

const connection = `postgres://explorer:explorer_fixture_password@127.0.0.1:${process.env.SCHEMA_EXPLORER_FIXTURE_PORT ?? 55432}/schema_explorer_test`;
const live = process.argv.includes('--live');

if (live && !process.env.AI_GATEWAY_API_KEY) {
  throw new Error('Set AI_GATEWAY_API_KEY before running the live evaluation.');
}

const cases = [
  {
    question: 'How many projects are there in catalog_fixture.projects?',
    tables: ['"catalog_fixture"."projects"'],
    reference: 'SELECT count(*) FROM catalog_fixture.projects',
    rows: [['2']]
  },
  {
    question: 'How many active projects are there in catalog_fixture.projects?',
    tables: ['"catalog_fixture"."projects"'],
    enum: '"catalog_fixture"."project_status"',
    reference: "SELECT count(*) FROM catalog_fixture.projects WHERE status = 'active'",
    rows: [['1']]
  },
  {
    question: 'List each project status and its project count.',
    schema: 'catalog_fixture',
    tables: ['"catalog_fixture"."projects"'],
    reference: 'SELECT status, count(*) FROM catalog_fixture.projects GROUP BY status',
    rows: [['active', '1'], ['draft', '1']]
  },
  {
    question: 'What is the name of the organization of each active project?',
    schema: 'catalog_fixture',
    tables: ['"catalog_fixture"."projects"', '"catalog_fixture"."organizations"'],
    reference: `SELECT o.name FROM catalog_fixture.projects p
                JOIN catalog_fixture.organizations o ON p.organization_id = o.id WHERE p.status = 'active'`,
    rows: [['Example Org']]
  },
  {
    question: 'How many projects have requested among their review states?',
    schema: 'catalog_fixture',
    enum: '"catalog_fixture"."review_state"',
    reference: "SELECT count(*) FROM catalog_fixture.projects WHERE 'requested' = ANY(review_states)",
    rows: [['1']]
  },
  {
    question: 'How many work items have at least one work item comment?',
    tables: ['"catalog_fixture"."work_items"', '"catalog_fixture"."work_item_comments"'],
    key: '("organization_id", "item_number")',
    reference: `SELECT count(*) FROM catalog_fixture.work_items w WHERE EXISTS (
                  SELECT 1 FROM catalog_fixture.work_item_comments c
                  WHERE c.organization_id = w.organization_id AND c.item_number = w.item_number
                )`,
    rows: [['1']]
  },
  {
    question: 'How many rows are in the large_fixture.relation_460 table?',
    tables: ['"large_fixture"."relation_460"'],
    reference: 'SELECT count(*) FROM large_fixture.relation_460',
    rows: [['0']]
  },
  {
    question: 'How many projects are there?',
    tables: ['"catalog_fixture"."projects"', '"suggestion_fixture"."projects"'],
    clarification: true
  },
  {
    question: 'Which organization should each team be joined to?',
    schema: 'catalog_fixture',
    tables: ['"catalog_fixture"."teams"', '"catalog_fixture"."organizations"'],
    clarification: true
  },
  {
    question: 'Which projects have the closed status?',
    schema: 'catalog_fixture',
    enum: '"catalog_fixture"."project_status"',
    clarification: true
  },
  {
    question: 'What is the average invoice amount?',
    schema: 'suggestion_fixture',
    tables: ['"suggestion_fixture"."invoices"'],
    clarification: true
  }
];

const explorer = startExplorer();
try {
  const origin = await explorer.origin;
  async function post(route, body) {
    const response = await fetch(`${origin}/api/${route}`, {
      method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    return result;
  }

  const { snapshot } = await post('schema', { connection, includeInterfaces: false });
  const orderedRows = rows => rows.map(row => JSON.stringify(row)).sort();
  let failures = 0;
  for (const test of cases) {
    try {
      const metadata = schemaContext(snapshot, test.schema, test.question);
      for (const table of test.tables ?? []) {
        assert.ok(metadata.relations.some(relation => relation.startsWith(`${table} (`)), `Missing ${table}`);
      }
      if (test.enum) assert.ok(metadata.enums.some(([name]) => name === test.enum), `Missing ${test.enum}`);
      if (test.key) assert.ok(metadata.foreignKeys.some(key => key.includes(test.key)), 'Missing composite key');

      if (test.rows) {
        const reference = await post('query', { connection, sql: test.reference });
        assert.deepEqual(orderedRows(reference.rows), orderedRows(test.rows));
      }
      if (live) {
        const draft = await post('generate', { question: test.question, metadata });
        if (test.clarification) {
          assert.equal(draft.sql.trim(), '', 'Expected a clarification or missing-data response');
          assert.ok(draft.note.trim(), 'Expected an explanation');
        } else {
          const result = await post('query', { connection, sql: draft.sql });
          assert.equal(result.limited, false, 'Results exceed the preview limit');
          assert.deepEqual(orderedRows(result.rows), orderedRows(test.rows));
        }
      }
      console.log(`PASS ${test.question}`);
    } catch (error) {
      failures++;
      console.error(`FAIL ${test.question} — ${error.message}`);
    }
  }
  console.log(`${cases.length - failures}/${cases.length} ${live ? 'live model' : 'offline fixture and context'} cases passed.`);
  process.exitCode = failures ? 1 : 0;
} finally {
  await stopExplorer(explorer.server);
}
