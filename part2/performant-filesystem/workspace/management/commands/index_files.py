from os import getppid
from signal import SIGINT, SIGTERM, signal
from time import sleep
from uuid import UUID

from django.core.management.base import BaseCommand
from django.db import OperationalError, connection

from workspace.search import index_one


class Command(BaseCommand):
    help = "Index the content of files waiting in the durable queue."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process at most one job and exit.")
        parser.add_argument("--worker-id", type=UUID, help="Identify a worker managed by the indexer pool.")
        parser.add_argument("--supervisor-pid", type=int, help="Exit if the managing process disappears.")

    def handle(self, *args, **options):
        worker_id = options["worker_id"]
        supervisor_pid = options["supervisor_pid"]
        run_job = (lambda: index_one(worker_id)) if worker_id else index_one
        if options["once"]:
            run_job()
            return

        stopping = False

        def drain(*_):
            nonlocal stopping
            stopping = True

        handlers = {signum: signal(signum, drain) for signum in (SIGTERM, SIGINT)}
        try:
            while not stopping and (supervisor_pid is None or getppid() == supervisor_pid):
                try:
                    if run_job():
                        continue
                except OperationalError:
                    self.stderr.write("Database unavailable while indexing. Retrying.")
                connection.close()
                if not stopping:
                    sleep(1)
        finally:
            connection.close()
            for signum, handler in handlers.items():
                signal(signum, handler)
