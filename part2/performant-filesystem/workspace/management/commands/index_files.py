from os import getpid, getppid, environ
from signal import SIGINT, SIGTERM, signal
from socket import gethostname
from time import monotonic, sleep
from uuid import UUID, uuid4

from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError, connection
from django.utils import timezone

from workspace.indexing import REPLICA_STALE_AFTER, reserve_replica_slot
from workspace.search import index_one
from workspace.search_models import IndexReplica


class Command(BaseCommand):
    help = "Index the content of files waiting in the durable queue."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process at most one job and exit.")
        parser.add_argument("--worker-id", type=UUID, help="Identify a worker managed by the indexer pool.")
        parser.add_argument("--supervisor-pid", type=int, help="Exit if the managing process disappears.")
        parser.add_argument("--replica", action="store_true", help="Run one independently scaled PostgreSQL worker.")

    def handle(self, *args, **options):
        worker_id = options["worker_id"]
        supervisor_pid = options["supervisor_pid"]
        replica = options["replica"]
        if replica:
            if connection.vendor != "postgresql" or supervisor_pid or options["once"]:
                raise CommandError("Replica mode requires PostgreSQL and runs independently.")
            limit = int(environ.get("INDEXER_MAX_WORKERS", "4"))
            if not 1 <= limit <= 32:
                raise CommandError("Set INDEXER_MAX_WORKERS between 1 and 32.")
            worker_id = worker_id or uuid4()
        run_job = (lambda: index_one(worker_id)) if worker_id else index_one
        if options["once"]:
            run_job()
            return

        stopping = False
        admitted = False
        last_heartbeat = float("-inf")

        def drain(*_):
            nonlocal stopping
            stopping = True

        handlers = {signum: signal(signum, drain) for signum in (SIGTERM, SIGINT)}
        try:
            while not stopping and (supervisor_pid is None or getppid() == supervisor_pid):
                try:
                    if replica and not admitted:
                        admitted = reserve_replica_slot(limit)
                        if not admitted:
                            connection.close()
                            sleep(2)
                            continue
                        IndexReplica.objects.filter(heartbeat_at__lt=timezone.now() - REPLICA_STALE_AFTER).delete()
                        last_heartbeat = float("-inf")
                    if replica and monotonic() - last_heartbeat >= 5:
                        IndexReplica.objects.update_or_create(pk=worker_id, defaults={
                            "host": gethostname(), "pid": getpid(), "heartbeat_at": timezone.now(),
                        })
                        last_heartbeat = monotonic()
                    if run_job():
                        continue
                except OperationalError:
                    self.stderr.write("Database unavailable while indexing. Retrying.")
                    if replica:
                        admitted = False
                        connection.close()
                if not replica:
                    connection.close()
                if not stopping:
                    sleep(1)
        finally:
            if replica and admitted:
                try:
                    IndexReplica.objects.filter(pk=worker_id).delete()
                except OperationalError:
                    pass
            connection.close()
            for signum, handler in handlers.items():
                signal(signum, handler)
