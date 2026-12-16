import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { startExplorer, stopExplorer } from './explorer-server.js';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';

const connection = `postgres://explorer:explorer_fixture_password@127.0.0.1:${process.env.SCHEMA_EXPLORER_FIXTURE_PORT ?? 55432}/schema_explorer_test`;

test('review relationships in the browser', { timeout: 90_000 }, async t => {
  const explorer = startExplorer({ AI_GATEWAY_API_KEY: '' });
  const session = `charter-relationships-${process.pid}`;
  function browser(...args) {
    return execFileSync('agent-browser', ['--session', session, ...args], {
      encoding: 'utf8', timeout: 15_000
    }).trim();
  }

  t.after(async () => {
    try {
      browser('close');
    } finally {
      await stopExplorer(explorer.server);
    }
  });
  const origin = await explorer.origin;
  browser('open', origin);
  browser('fill', '#connection', connection);
  browser('click', '#connect');
  browser('wait', '#workspace');

  await t.test('browse first and sample JSON on demand', () => {
    browser('click', '[data-tab=interfaces]');
    assert.match(browser('get', 'text', '#interfaces-panel'), /Sample JSON interfaces/);
    browser('click', '#interfaces-panel button');
    browser('wait', '--fn', 'document.getElementById("interfaces-panel").textContent.includes("projects.metadata")');
    browser('click', '[data-tab=relations]');
    browser('select', '#schema-filter', 'catalog_fixture');
    browser('click', '#relation-list [data-relation=\'["catalog_fixture","projects"]\']');
    browser('click', '[data-tab=interfaces]');
    browser('find', 'role', 'button', 'click', '--name', 'Sample table projects');
    browser('wait', '--fn', 'document.getElementById("interfaces-panel").textContent.includes("Sampled projects.")');
    assert.match(browser('get', 'text', '#interfaces-panel'), /projects.metadata/);
    browser('select', '#schema-filter', '--by', 'label', 'All schemas');
  });

  await t.test('scan for table cleanup and inspect an empty candidate', () => {
    browser('click', '[data-tab=cleanup]');
    browser('select', '#schema-filter', 'isolated_fixture');
    browser('find', 'role', 'button', 'click', '--name', 'Scan tables');
    browser('wait', '#table-cleanup-panel .review-card');
    assert.match(browser('get', 'text', '#table-cleanup-panel'), /Empty table[\s\S]*isolated_fixture.notes/);
    assert.equal(browser('is', 'enabled', '#table-cleanup-panel .review-card .actions button:not(.link-button)'), 'false');
    browser('find', 'role', 'button', 'click', '--name', 'isolated_fixture.notes');
    assert.equal(browser('get', 'text', '#relation-detail h3'), 'notes');
    assert.match(browser('get', 'text', '#relation-detail .object-kind'), /isolated_fixture/);
    browser('select', '#schema-filter', '--by', 'label', 'All schemas');
  });

  await t.test('focus a table and find its neighbors', () => {
    assert.match(browser('snapshot', '-i'), /Relationship graph/);
    browser('click', '[data-tab=graph]');
    const focus = text => browser('select', '#graph-relation', '--by', 'label', text);
    focus('catalog_fixture.projects');
    assert.match(browser('get', 'text', '#graph-canvas'), /catalog_fixture[\s\S]*organizations/);
    assert.match(browser('get', 'text', '#graph-edges'), /projects[\s\S]*organizations/);
    focus('catalog_fixture.organizations');
    assert.match(browser('get', 'text', '#graph-canvas'), /catalog_fixture[\s\S]*projects/);
    focus('isolated_fixture.notes');
    assert.equal(browser('get', 'count', '#graph-canvas button'), '1');
    assert.match(browser('get', 'text', '#graph-status'), /No declared foreign keys/);

    browser('set', 'viewport', '390', '844');
    try {
      browser('select', '#section-picker', 'relationships');
      assert.equal(browser('is', 'visible', '#relationships-panel'), 'true');
      browser('select', '#section-picker', 'graph');
      browser('focus', '#graph-relation');
      focus('catalog_fixture.organizations');
      assert.equal(browser('eval', `(() => {
        const viewport = document.querySelector('.graph-viewport').getBoundingClientRect();
        const selected = document.querySelector('.graph-node[aria-pressed="true"]').getBoundingClientRect();
        return selected.left >= viewport.left && selected.right <= viewport.right &&
          document.documentElement.scrollWidth <= innerWidth;
      })()`), 'true');
    } finally {
      browser('set', 'viewport', '1440', '900');
    }
  });

  await t.test('browse and search a schema without hiding incoming cross-schema edges', () => {
    assert.match(browser('snapshot', '-i'), /Schema overview/);
    browser('click', '#graph-overview');
    browser('select', '#schema-filter', 'catalog_fixture');
    assert.match(browser('get', 'text', '#graph-canvas'), /partner_notes[\s\S]*Outside selected schema/);
    browser('select', '#schema-filter', 'isolated_fixture');
    assert.equal(browser('get', 'count', '#graph-canvas button'), '1');
    assert.match(browser('get', 'text', '#graph-canvas'), /notes/);

    browser('select', '#schema-filter', 'large_fixture');
    assert.equal(browser('get', 'count', '#graph-canvas button'), '500');
    assert.match(browser('get', 'text', '#graph-status'), /Narrow the search/);
    browser('fill', '#graph-search', 'large_fixture.relation_559');
    assert.equal(browser('get', 'count', '#graph-canvas button'), '1');
    browser('select', '#graph-relation', '--by', 'label', 'large_fixture.relation_559');
    assert.match(browser('get', 'text', '#graph-canvas'), /relation_559/);
    browser('click', '[data-tab=relations]');
    assert.ok(Number(browser('get', 'count', '#relation-list button')) <= 12);
    assert.match(browser('get', 'text', '#relation-detail'), /relation_559/);
    browser('click', '#relation-previous');
    assert.equal(browser('get', 'count', '#relation-list button'), '12');
    browser('click', '[data-tab=graph]');

    browser('select', '#schema-filter', '--by', 'label', 'All schemas');
    browser('fill', '#graph-search', 'organizations');
    const choices = browser('get', 'text', '#graph-relation');
    assert.match(choices, /catalog_fixture\.organizations/);
    assert.match(choices, /overview_fixture\.organizations/);
    browser('fill', '#graph-search', '');
  });

  await t.test('inspect composite, parallel, and self-referencing foreign keys', () => {
    browser('select', '#graph-relation', '--by', 'label', 'catalog_fixture.work_item_comments');
    assert.match(browser('snapshot', '-i'), /button "work_item_fk"/);
    browser('focus', '#graph-edges tbody button');
    browser('press', 'Enter');
    const composite = browser('get', 'text', '#graph-edge-details');
    assert.match(composite, /work_item_fk/);
    assert.match(composite, /organization_id\s+organization_id\s+item_number\s+item_number/);

    browser('select', '#graph-relation', '--by', 'label', 'catalog_fixture.teams');
    assert.equal(browser('get', 'count', '#graph-edges tbody button'), '3');
    assert.equal(browser('get', 'count', '#graph-canvas .graph-edge'), '3');
    browser('scrollintoview', '.graph-viewport');
    const point = JSON.parse(browser('eval', String.raw`(() => {
      const path = [...document.querySelectorAll('.graph-edge')]
        .find(item => JSON.parse(item.getAttribute('data-edge'))[2] === 'team_backup_organization_fk');
      const point = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(path.getScreenCTM());
      return [Math.round(point.x), Math.round(point.y)];
    })()`));
    browser('mouse', 'move', ...point.map(String));
    browser('mouse', 'down', 'left');
    browser('mouse', 'up', 'left');
    assert.match(browser('get', 'text', '#graph-edge-details'), /Not validated[\s\S]*backup_organization_id/);
    browser('find', 'role', 'button', 'click', '--name', 'team_parent_fk');
    assert.match(browser('get', 'text', '#graph-edge-details'), /catalog_fixture\.teams[\s\S]*catalog_fixture\.teams/);

    browser('select', '#graph-relation', '--by', 'label', 'catalog_fixture.cycle_a');
    assert.equal(browser('get', 'count', '#graph-canvas .graph-edge'), '2');
    assert.match(browser('get', 'text', '#graph-edges'), /cycle_a_fk[\s\S]*cycle_b_a_id_fkey|cycle_b_a_id_fkey[\s\S]*cycle_a_fk/);
  });

  await t.test('show evidence for a suggested join without declaring it', () => {
    browser('select', '#schema-filter', 'suggestion_fixture');
    browser('select', '#graph-relation', '--by', 'label', 'suggestion_fixture.notes');
    assert.match(browser('snapshot', '-i'), /Suggest joins/);
    browser('click', '#graph-suggest');
    browser('wait', '--text', '30 of 31 distinct keys matched');
    assert.match(browser('get', 'text', '#graph-edges'), /projects[\s\S]*Suggested/);
    browser('select', '#graph-relation', '--by', 'label', 'suggestion_fixture.empty_notes');
    browser('click', '#graph-suggest');
    browser('wait', '--text', 'No eligible values');
    assert.equal(browser('get', 'count', '#graph-canvas .graph-edge'), '0');
    browser('select', '#graph-relation', '--by', 'label', 'suggestion_fixture.few_notes');
    browser('click', '#graph-suggest');
    browser('wait', '--text', 'Small sample');
  });

  await t.test('review suggested joins locally and export the decision', t => {
    const directory = mkdtempSync(join(tmpdir(), 'charter-browser-'));
    const file = join(directory, 'schema.json');
    t.after(() => rmSync(directory, { recursive: true, force: true }));

    function downloadReview() {
      browser('download', '#download', file);
      const snapshot = JSON.parse(readFileSync(file, 'utf8'));
      assert.ok(snapshot.interfacesSampledAt);
      return {
        suggested: snapshot.suggestedRelationships ?? [],
        constraints: snapshot.relations.filter(item => item.schema === 'suggestion_fixture')
          .map(item => item.constraints)
      };
    }

    browser('select', '#graph-relation', '--by', 'label', 'suggestion_fixture.notes');
    assert.match(browser('snapshot', '-i'), /button "Approve"/);
    const before = downloadReview();
    browser('focus', '#graph-suggestions button[data-decision=approved]');
    browser('press', 'Enter');
    assert.match(browser('get', 'text', '#graph-edges'), /projects[\s\S]*Approved/);
    const approved = downloadReview();
    const reviewed = approved.suggested.find(item => item.source.name === 'notes');
    assert.deepEqual([reviewed.matchedKeys, reviewed.checkedKeys, reviewed.reviewStatus], [30, 31, 'approved']);
    assert.deepEqual(approved.constraints, before.constraints);

    const endpoint = `${origin}/api/join-suggestions`;
    browser('network', 'route', endpoint, '--abort');
    browser('click', '#graph-suggest');
    browser('wait', '--text', 'Recheck failed. Showing the previous evidence.');
    browser('network', 'unroute', endpoint);
    assert.equal(downloadReview().suggested.find(item => item.source.name === 'notes').reviewStatus, 'approved');

    browser('focus', '#graph-suggestions button[data-decision=dismissed]');
    browser('press', 'Enter');
    assert.equal(browser('get', 'count', '#graph-canvas .graph-edge'), '0');
    assert.equal(downloadReview().suggested.find(item => item.source.name === 'notes').reviewStatus, 'dismissed');

    browser('select', '#schema-filter', '--by', 'label', 'All schemas');
    browser('click', '#graph-suggest');
    browser('wait', '--fn', '!document.getElementById("graph-suggest").disabled');
    const candidateRow = browser('eval', `Array.from(document.querySelectorAll('#graph-suggestions tbody tr'))
      .findIndex(row => row.textContent.includes('alternatives_fixture.legacy_projects')) + 1`);
    const alternative = `#graph-suggestions tbody tr:nth-child(${candidateRow})`;
    assert.match(browser('get', 'text', alternative), /1 of 31 distinct keys matched[\s\S]*Suggested/);
    browser('focus', `${alternative} button[data-decision=approved]`);
    browser('press', 'Enter');
    browser('select', '#schema-filter', 'suggestion_fixture');
    browser('click', '#graph-suggest');
    browser('wait', '--fn', '!document.getElementById("graph-suggest").disabled');
    assert.match(browser('get', 'text', '#graph-edges'), /alternatives_fixture\.legacy_projects[\s\S]*Approved/);
    assert.equal(downloadReview().suggested.find(item => item.target.name === 'legacy_projects').reviewStatus, 'approved');

    browser('find', 'role', 'button', 'click', '--name', 'Change connection');
    assert.equal(browser('eval', 'document.activeElement.id'), '"connection"');
    browser('fill', '#connection', connection);
    browser('click', '#connect');
    browser('wait', '--fn', 'document.getElementById("connection-status").textContent === "Connected"');
    assert.equal(browser('is', 'visible', '#connection-card'), 'false');
    const reloaded = downloadReview();
    assert.equal(reloaded.suggested.find(item => item.target.name === 'legacy_projects').reviewStatus, 'approved');
    assert.equal(reloaded.suggested.find(item => item.target.name === 'projects').reviewStatus, 'dismissed');
    assert.deepEqual(reloaded.constraints, before.constraints);
  });
  await t.test('show patient cardinality and keep an explicitly saved snapshot after reload', () => {
    browser('select', '#schema-filter', 'patient_fixture');
    browser('select', '#graph-relation', '--by', 'label', 'patient_fixture.patients');
    browser('click', '#graph-profile');
    browser('wait', '--fn', 'document.querySelector("#graph-profile-results tbody") !== null');
    const profile = browser('get', 'text', '#graph-profile-results');
    assert.match(profile, /patient_demographics[\s\S]*At most one/);
    assert.match(profile, /patient_notes[\s\S]*Can be many/);
    assert.match(profile, /patient_providers[\s\S]*patient_fixture\.providers/);

    browser('click', '[data-tab=compare]');
    browser('click', '#save-snapshot');
    browser('wait', '--fn', '!document.getElementById("saved-snapshot").disabled');
    browser('reload');
    browser('fill', '#connection', connection);
    browser('click', '#connect');
    browser('wait', '#workspace');
    browser('click', '[data-tab=compare]');
    browser('wait', '--fn', '!document.getElementById("saved-snapshot").disabled');
    const [saved] = JSON.parse(browser('eval', '[document.getElementById("saved-snapshot").options[1].value]'));
    browser('select', '#saved-snapshot', saved);
    browser('wait', '--fn', 'document.querySelector("#comparison p") !== null');
    assert.match(browser('get', 'text', '#comparison'), /0 changes/);
    browser('click', '#delete-snapshot');
    browser('wait', '--fn', 'document.getElementById("history-status").textContent === "Saved snapshot deleted."');
  });

  await t.test('inspect referenced keys, review findings, and explain the selected table', () => {
    browser('select', '#schema-filter', 'catalog_fixture');
    browser('click', '[data-tab=relationships]');
    browser('fill', '#foreign-key-search', 'work_item_fk');
    const key = browser('get', 'text', '#foreign-key-results');
    assert.match(key, /organization_id → organization_id[\s\S]*item_number → item_number[\s\S]*primary key · work_items_pkey/);
    browser('click', '#foreign-key-results button:nth-of-type(2)');
    assert.match(browser('get', 'text', '#relation-detail h3'), /work_items/);
    browser('click', '#relation-detail > .relation-heading button');
    assert.equal(browser('eval', 'document.getElementById("ai-scope").value === "relation"'), 'true');
    assert.match(browser('get', 'text', '#ai-status'), /AI_GATEWAY_API_KEY/);
    browser('click', '[data-tab=review]');
    const card = browser('eval', `[...document.querySelectorAll('#review-findings article')]
      .findIndex(item => item.textContent.includes('Matching B-tree indexes')) + 1`);
    const indexCard = `#review-findings article:nth-child(${card})`;
    browser('click', `${indexCard} button:first-child`);
    assert.equal(browser('eval', 'document.activeElement.dataset.index === "projects_by_organization"'), 'true');
    browser('click', '[data-tab=review]');
    browser('select', `${indexCard} select`, 'planned');
    assert.match(browser('get', 'text', `${indexCard} .status`), /Decision saved/);
  });

  await t.test('approve a suggested join on the relation itself', () => {
    browser('click', '[data-tab=relations]');
    browser('select', '#schema-filter', 'suggestion_fixture');
    browser('fill', '#relation-search', 'suggestion_fixture.notes');
    browser('click', '.inline-joins > button');
    browser('wait', '--fn', 'document.querySelector(".inline-joins button[data-decision=approved]") !== null');
    const row = browser('eval', `[...document.querySelectorAll('.inline-joins tbody tr')]
      .findIndex(item => item.textContent.includes('suggestion_fixture.projects')) + 1`);
    const candidate = `.inline-joins tbody tr:nth-child(${row})`;
    browser('click', `${candidate} button[data-decision=approved]`);
    assert.match(browser('get', 'text', candidate), /Approved/);
    browser('click', '[data-tab=graph]');
    browser('click', '#graph-focus');
    assert.match(browser('get', 'text', '#graph-edges'), /suggestion_fixture\.projects[\s\S]*Approved/);
  });
  assert.equal(browser('errors'), '');
});
