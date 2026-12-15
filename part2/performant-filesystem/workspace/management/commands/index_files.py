from time import sleep

from django.core.management.base import BaseCommand
from django.db import close_old_connections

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
            close_old_connections()
            if not index_one():
                sleep(1)
