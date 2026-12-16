import assert from 'node:assert/strict';
import test from 'node:test';
import { compareSnapshots } from '../frontend/snapshot-diff.js';
import { datasourceKey } from '../frontend/snapshot-history.js';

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
