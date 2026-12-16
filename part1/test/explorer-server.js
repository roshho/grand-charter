import { spawn } from 'node:child_process';

export function startExplorer(env = {}) {
  const server = spawn('.venv/bin/python', ['-m', 'backend.server'], {
    cwd: new URL('../', import.meta.url),
    env: { ...process.env, ...env, PORT: '0' },
    stdio: ['ignore', 'pipe', 'inherit']
  });
  const origin = new Promise((resolve, reject) => {
    let output = '';
    const timeout = setTimeout(() => fail(new Error('The explorer did not start within five seconds.')), 5000);
    function finish() {
      clearTimeout(timeout);
      server.stdout.off('data', read);
    }
    function fail(error) {
      finish();
      reject(error);
    }
    function read(chunk) {
      output += chunk;
      const match = output.match(/http:\/\/127\.0\.0\.1:\d+/);
      if (match) {
        finish();
        resolve(match[0]);
      }
    }
    server.on('error', fail);
    server.on('exit', code => fail(new Error(`The explorer exited with code ${code}.`)));
    server.stdout.on('data', read);
  });
  return { server, origin };
}

export function stopExplorer(server) {
  if (!server.pid || server.exitCode !== null || server.signalCode !== null) return Promise.resolve();
  return new Promise(resolve => {
    server.once('exit', resolve);
    server.kill();
  });
}
