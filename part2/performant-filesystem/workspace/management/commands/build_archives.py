from signal import SIGINT, SIGTERM, signal
from time import monotonic, sleep

from django.core.management.base import BaseCommand
from django.db import OperationalError, connection

from workspace.archives import build_archive, purge_expired_archives


class Command(BaseCommand):
    help = "Build queued download archives and remove expired exports."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if options["once"]:
            purge_expired_archives()
            build_archive()
            return
        stopping = False
        cleanup_at = 0

        def drain(*_):
            nonlocal stopping
            stopping = True

        handlers = {signum: signal(signum, drain) for signum in (SIGTERM, SIGINT)}
        try:
            while not stopping:
                if monotonic() >= cleanup_at:
                    cleanup_at = monotonic() + 60
                    try:
                        purge_expired_archives()
                    except (OperationalError, OSError):
                        self.stderr.write("Expired archive cleanup failed. Retrying later.")
                try:
                    if build_archive():
                        continue
                except (OperationalError, OSError):
                    self.stderr.write("Archive storage or database is unavailable. Retrying.")
                connection.close()
                if not stopping:
                    sleep(2)
        finally:
            connection.close()
            for signum, handler in handlers.items():
                signal(signum, handler)
