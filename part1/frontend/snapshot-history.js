export function datasourceKey(connection) {
  const url = new URL(connection);
  return JSON.stringify([url.hostname.toLowerCase(), url.port || '5432',
    decodeURIComponent(url.pathname.slice(1)), decodeURIComponent(url.username)]);
}

function openDatabase() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('schema-explorer', 1);
    request.onupgradeneeded = () => {
      const snapshots = request.result.createObjectStore('snapshots', { keyPath: ['source', 'capturedAt'] });
      snapshots.createIndex('source', 'source');
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function accessSnapshots(mode, operation) {
  const db = await openDatabase();
  try {
    return await new Promise((resolve, reject) => {
      const transaction = db.transaction('snapshots', mode);
      transaction.onabort = () => reject(transaction.error);
      const request = operation(transaction.objectStore('snapshots'));
      transaction.oncomplete = () => resolve(request.result);
    });
  } finally {
    db.close();
  }
}

export async function listSnapshots(source) {
  const keys = await accessSnapshots('readonly', store => store.index('source').getAllKeys(source));
  return keys.map(([, capturedAt]) => capturedAt).sort((a, b) => Date.parse(b) - Date.parse(a));
}

export function saveSnapshot(source, snapshot) {
  return accessSnapshots('readwrite', store => store.put({ source, capturedAt: snapshot.capturedAt, snapshot }));
}

export async function readSnapshot(source, capturedAt) {
  const record = await accessSnapshots('readonly', store => store.get([source, capturedAt]));
  if (!record) throw new Error('This saved snapshot is no longer available.');
  return record.snapshot;
}

export function deleteSnapshot(source, capturedAt) {
  return accessSnapshots('readwrite', store => store.delete([source, capturedAt]));
}
