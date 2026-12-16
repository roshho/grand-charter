from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from workspace.models import FileVersion, Item


class Command(BaseCommand):
    help = "Find orphaned file bytes. Stop the web and indexing processes before using --apply."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        root = Path(settings.DATA_ROOT)
        live = set(Item.objects.filter(kind="file").values_list("blob", flat=True))
        live.update(FileVersion.objects.values_list("blob", flat=True).distinct().order_by())
        candidates = [
            path for path in (root / "blobs").glob("*") if path.is_file() and path.name not in live
        ]
        candidates.extend(path for path in (root / "staging").glob("*") if path.is_file())
        if options["apply"]:
            for path in candidates:
                path.unlink(missing_ok=True)
        count = len(candidates)
        action = "Removed" if options["apply"] else "Found"
        noun = "file" if count == 1 else "files"
        self.stdout.write(f"{action} {count} unreferenced {noun}.")
