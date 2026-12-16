import React, { useEffect, useRef, useState } from 'react';
import { compareSnapshots } from './snapshot-diff.js';
import { datasourceKey, deleteSnapshot, listSnapshots, readSnapshot, saveSnapshot } from './snapshot-history.js';
import { count, Status, Table } from './ui.jsx';

export function ComparePanel({ active, connection, snapshot, prepareExport, isCurrent }) {
  const source = datasourceKey(connection);
  const [dates, setDates] = useState([]);
  const [chosen, setChosen] = useState('');
  const [status, setStatus] = useState(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [comparison, setComparison] = useState(null);
  const input = useRef(null);
  const request = useRef(0);

  async function refresh() {
    setChosen('');
    try {
      setDates(await listSnapshots(source));
    } catch {
      setDates([]);
      setStatus({ message: 'Saved snapshots are unavailable in this browser.', error: true });
    }
  }

  useEffect(() => { refresh(); }, [source]);

  async function compare(read) {
    const id = ++request.current;
    setComparison(null);
    if (!read) return;
    try {
      const earlier = await read();
      if (id === request.current) setComparison({ database: earlier.database, changes: compareSnapshots(earlier, snapshot) });
    } catch (error) {
      if (id === request.current) setComparison({ error: error.message });
    }
  }

  async function save() {
    setSaving(true);
    try {
      const captured = await prepareExport();
      if (!isCurrent()) return;
      await saveSnapshot(source, captured);
      setStatus({ message: 'Snapshot saved in this browser.' });
      await refresh();
    } catch {
      setStatus({ message: 'Could not save the snapshot in this browser.', error: true });
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    setDeleting(true);
    try {
      await deleteSnapshot(source, chosen);
      compare();
      setStatus({ message: 'Saved snapshot deleted.' });
      await refresh();
    } catch {
      setStatus({ message: 'Could not delete the saved snapshot.', error: true });
    } finally {
      setDeleting(false);
    }
  }

  return <section id="compare-panel" className="panel panel-content" aria-labelledby="compare-title" hidden={!active}>
    <h3 id="compare-title">Compare snapshots</h3>
    <p className="muted">Save a snapshot in this browser or upload an earlier export to compare against the current schema.</p>
    <div className="toolbar">
      <button id="save-snapshot" type="button" disabled={saving} onClick={save}>Save current snapshot</button>
      <label htmlFor="saved-snapshot">Saved snapshot</label>
      <select id="saved-snapshot" value={chosen} disabled={!dates.length || deleting} onChange={event => {
        const date = event.target.value;
        setChosen(date);
        input.current.value = '';
        compare(date && (() => readSnapshot(source, date)));
      }}>
        <option value="">Select a saved snapshot</option>
        {dates.map(date => <option key={date} value={date}>{new Date(date).toLocaleString()}</option>)}
      </select>
      <button id="delete-snapshot" type="button" disabled={!chosen || deleting} onClick={remove}>Delete saved snapshot</button>
    </div>
    <Status id="history-status" message={status?.message} error={status?.error}/>
    <label htmlFor="baseline">Earlier schema JSON</label>
    <input ref={input} id="baseline" type="file" accept="application/json,.json" onChange={event => {
      const [file] = event.target.files;
      setChosen('');
      compare(file && (async () => {
        if (file.size > 25 * 1024 * 1024) throw new Error('Choose a JSON file smaller than 25 MB.');
        return JSON.parse(await file.text());
      }));
    }}/>
    <div id="comparison" className="query-results" aria-live="polite">
      {comparison?.error ? <p className="error">{comparison.error}</p> : comparison && <>
        <p className="muted">{comparison.database} → {snapshot.database} · {count(comparison.changes.length, 'change')}</p>
        {!!comparison.changes.length && <Table headers={['Change', 'Category', 'Object', 'Changed fields', 'Known dependents']}
          rows={comparison.changes.map(item => [item.change, item.category, item.name, item.details, item.affected?.join(', ')])}/>}
      </>}
    </div>
  </section>;
}
