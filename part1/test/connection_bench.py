import json
import os
import socket
from contextlib import contextmanager
from socketserver import BaseRequestHandler, ThreadingTCPServer
from statistics import median
from threading import Thread
from time import perf_counter, sleep
from urllib.parse import urlsplit

from backend.postgres import read_transaction


@contextmanager
def delayed_connection(url, delay):
    if not delay:
        yield url
        return

    source = urlsplit(url)
    if source.hostname != "127.0.0.1":
        raise ValueError("Use a loopback fixture when injecting connection latency.")

    def forward(client, target):
        try:
            while data := client.recv(65_536):
                sleep(delay / 1000)
                target.sendall(data)
        except OSError:
            pass
        finally:
            try:
                target.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    class Relay(BaseRequestHandler):
        def handle(self):
            with socket.create_connection(("127.0.0.1", source.port or 5432)) as database:
                outbound = Thread(target=forward, args=(self.request, database), daemon=True)
                outbound.start()
                forward(database, self.request)

    with ThreadingTCPServer(("127.0.0.1", 0), Relay) as proxy:
        proxy.daemon_threads = True
        worker = Thread(target=proxy.serve_forever, daemon=True)
        worker.start()
        auth = source.netloc.rpartition("@")[0]
        prefix = f"{auth}@" if auth else ""
        try:
            yield source._replace(netloc=f"{prefix}127.0.0.1:{proxy.server_address[1]}").geturl()
        finally:
            proxy.shutdown()
            worker.join()


def sample(connection, reuse):
    with read_transaction(connection, reuse=reuse) as client:
        return client.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]


def main():
    port = os.environ.get("SCHEMA_EXPLORER_FIXTURE_PORT", "55432")
    url = os.environ.get("EXPLORER_BENCHMARK_URL",
                         f"postgres://explorer:explorer_fixture_password@127.0.0.1:{port}/schema_explorer_test")
    delay = float(os.environ.get("EXPLORER_BENCHMARK_ONE_WAY_MS", "0"))
    os.environ["EXPLORER_REUSE_CONNECTIONS"] = "1"
    times = {mode: [] for mode in ("fresh", "reuse")}
    pids = {mode: set() for mode in times}
    with delayed_connection(url, delay) as connection:
        sample(connection, True)
        for _ in range(15):
            for mode in times:
                started = perf_counter()
                pids[mode].add(sample(connection, mode == "reuse"))
                times[mode].append((perf_counter() - started) * 1000)
    for mode, samples in times.items():
        print(json.dumps(dict(mode=mode, samples=len(samples), oneWayDelayMs=delay,
                              medianMs=round(median(samples), 2), backendSessions=len(pids[mode]))))


if __name__ == "__main__":
    main()
