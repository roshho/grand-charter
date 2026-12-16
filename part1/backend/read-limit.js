import { CapacityError } from './input-error.js';

export function readLimit({ total = 8, perServer = 4, maxWaiting = 32, waitMs = 2000 } = {}) {
  const active = new Map();
  const waiting = [];
  let running = 0;
  const canStart = server => running < total && (active.get(server) ?? 0) < perServer;

  function start(server) {
    running++;
    active.set(server, (active.get(server) ?? 0) + 1);
    return () => {
      running--;
      const remaining = active.get(server) - 1;
      if (remaining) active.set(server, remaining);
      else active.delete(server);
      const next = waiting.findIndex(request => canStart(request.server));
      if (next === -1) return;
      const [request] = waiting.splice(next, 1);
      clearTimeout(request.timer);
      request.resolve(start(request.server));
    };
  }

  return async function acquire(server) {
    if (canStart(server)) return start(server);
    if (waiting.length >= maxWaiting) throw new CapacityError();
    return new Promise((resolve, reject) => {
      const request = { server, resolve, timer: setTimeout(() => {
        waiting.splice(waiting.indexOf(request), 1);
        reject(new CapacityError());
      }, waitMs) };
      waiting.push(request);
    });
  };
}
