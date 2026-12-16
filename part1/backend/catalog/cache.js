import { createHmac, randomBytes } from 'node:crypto';

export function catalogCache(load, {
  ttl = 45_000, maxEntries = 16, maxBytes = 32 * 1024 * 1024, now = () => performance.now()
} = {}) {
  const secret = randomBytes(32);
  const entries = new Map();
  const pending = new Map();
  let bytes = 0;

  function remove(key) {
    bytes -= entries.get(key)?.size ?? 0;
    entries.delete(key);
  }

  return async function capture(connection, { refresh = false } = {}) {
    if (typeof connection !== 'string') return load(connection);
    const key = createHmac('sha256', secret).update(connection).digest('hex');
    if (pending.has(key)) return pending.get(key);
    const entry = entries.get(key);
    remove(key);
    if (!refresh && entry?.expires > now()) {
      entries.set(key, entry);
      bytes += entry.size;
      return entry.value;
    }
    const request = Promise.resolve().then(() => load(connection)).then(value => {
      const size = Buffer.byteLength(JSON.stringify(value));
      if (size <= maxBytes) {
        entries.set(key, { value, size, expires: now() + ttl });
        bytes += size;
        while (entries.size > maxEntries || bytes > maxBytes) remove(entries.keys().next().value);
      }
      return value;
    }).finally(() => pending.delete(key));
    pending.set(key, request);
    return request;
  };
}
