import os
import sys
from dataclasses import dataclass
from math import ceil
from signal import SIGINT, SIGTERM, signal
from subprocess import Popen, TimeoutExpired
from time import monotonic, sleep
from uuid import UUID, uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError, connection
from django.utils import timezone

from workspace.indexing import POOL_ID, index_pool, queue_pressure
from workspace.search_models import IndexPool


LOCK_ID = 0x4752414E4443
JOBS_PER_WORKER = 4
DRAIN_SECONDS = 35
POLL_SECONDS = 1


@dataclass
class Worker:
    id: UUID
    process: Popen
    draining_since: float | None = None

    def drain(self, now):
        if self.draining_since is None:
            self.draining_since = now
            self.process.terminate()

    def report(self):
        return {"id": str(self.id), "pid": self.process.pid, "draining": self.draining_since is not None}


def automatic_target(waiting, indexing, minimum, maximum):
    return max(minimum, min(maximum, indexing + ceil(waiting / JOBS_PER_WORKER)))


def start_worker():
    worker_id = uuid4()
    process = Popen(
        [sys.executable, "manage.py", "index_files", "--worker-id", str(worker_id),
         "--supervisor-pid", str(os.getpid())],
        cwd=settings.BASE_DIR,
    )
    return Worker(worker_id, process)


def reap_workers(workers, now):
    live = []
    for worker in workers:
        if worker.process.poll() is not None:
            continue
        if worker.draining_since is not None and now - worker.draining_since >= DRAIN_SECONDS:
            worker.process.kill()
        live.append(worker)
    return live


def stop_workers(workers):
    now = monotonic()
    for worker in workers:
        if worker.process.poll() is None:
            worker.drain(now)
    for worker in workers:
        try:
            worker.process.wait(timeout=max(0, DRAIN_SECONDS - (monotonic() - now)))
        except TimeoutExpired:
            worker.process.kill()
            worker.process.wait()


class Command(BaseCommand):
    help = "Run one adaptive pool of search indexers against a PostgreSQL queue."

    def add_arguments(self, parser):
        parser.add_argument("--min-workers", type=int, default=os.environ.get("INDEXER_MIN_WORKERS") or "1")
        parser.add_argument("--max-workers", type=int, default=os.environ.get("INDEXER_MAX_WORKERS") or "4")
        parser.add_argument("--idle-seconds", type=float, default=os.environ.get("INDEXER_IDLE_SECONDS") or "15")

    def handle(self, *args, **options):
        minimum, maximum, idle_seconds = (options[key] for key in ("min_workers", "max_workers", "idle_seconds"))
        if not 1 <= minimum <= maximum or not 0 <= idle_seconds < float("inf"):
            raise CommandError("Set a valid worker range and idle delay.")
        if connection.vendor != "postgresql":
            raise CommandError("The adaptive indexer pool requires PostgreSQL. Use index_files for SQLite.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_ID])
            if not cursor.fetchone()[0]:
                raise CommandError("An indexer pool is already active for this database.")

        owner = uuid4()
        stopping = False
        workers = []
        last_busy = monotonic()

        def stop(*_):
            nonlocal stopping
            stopping = True

        handlers = {signum: signal(signum, stop) for signum in (SIGTERM, SIGINT)}
        try:
            pool = index_pool()
            owned = IndexPool.objects.filter(pk=POOL_ID, owner=owner)
            IndexPool.objects.filter(pk=pool.pk).update(
                owner=owner, min_workers=minimum, max_workers=maximum, target_workers=minimum,
                heartbeat_at=timezone.now(), workers=[],
            )
            while not stopping:
                now = monotonic()
                workers = reap_workers(workers, now)
                demand = queue_pressure(timezone.now())
                active = [worker for worker in workers if worker.draining_since is None]
                requested = owned.values_list("requested_workers", flat=True).get()
                if demand["waiting"] or demand["indexing"]:
                    last_busy = now
                if requested is None:
                    target = automatic_target(demand["waiting"], demand["indexing"], minimum, maximum)
                    if now - last_busy < idle_seconds:
                        target = max(target, len(active))
                else:
                    target = max(minimum, min(maximum, requested))

                for worker in active[target:]:
                    worker.drain(now)
                for _ in range(min(target - len(active), maximum - len(workers))):
                    workers.append(start_worker())
                owned.update(target_workers=target, heartbeat_at=timezone.now(),
                             workers=[worker.report() for worker in workers])
                if not stopping:
                    sleep(POLL_SECONDS)
        finally:
            stop_workers(workers)
            try:
                IndexPool.objects.filter(pk=POOL_ID, owner=owner).update(owner=None, heartbeat_at=None, workers=[])
            except OperationalError:
                pass
            finally:
                connection.close()
                for signum, handler in handlers.items():
                    signal(signum, handler)
