from time import sleep

from django.core.management.base import BaseCommand
from django.db import OperationalError, connection

from workspace.search import index_one


class Command(BaseCommand):
    help = "Index the content of files waiting in the durable queue."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process at most one job and exit.")

    def handle(self, *args, **options):
        if options["once"]:
            index_one()
            return
        while True:
            try:
                if index_one():
                    continue
            except OperationalError:
                self.stderr.write("Database unavailable while indexing. Retrying.")
            connection.close()
            sleep(1)
