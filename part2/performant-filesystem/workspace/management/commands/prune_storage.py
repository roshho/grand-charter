from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from workspace import object_storage
from workspace.models import ArchiveJob, FileVersion, Item, Upload


class Command(BaseCommand):
    help = "Find orphaned file bytes. Stop the web app and workers before using --apply."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--objects", action="store_true", help="Also inspect the configured object bucket.")

    def handle(self, *args, **options):
        root = Path(settings.DATA_ROOT)
        live = set(Item.objects.filter(kind="file").values_list("blob", flat=True))
        live.update(FileVersion.objects.values_list("blob", flat=True).distinct().order_by())
        live.update(ArchiveJob.objects.exclude(blob="").values_list("blob", flat=True))
        candidates = [
            path for path in (root / "blobs").glob("*") if path.is_file() and path.name not in live
        ]
        candidates.extend(path for path in (root / "staging").glob("*") if path.is_file())
        remote = []
        if options["objects"]:
            if not settings.S3_BUCKET:
                raise CommandError("Configure an object bucket before using --objects.")
            live.update(Upload.objects.filter(result__isnull=True, skipped=False).values_list("object_blob", flat=True))
            remote = [blob for blob in object_storage.stored_blobs() if blob not in live]
        if options["apply"]:
            for path in candidates:
                path.unlink(missing_ok=True)
            for blob in remote:
                object_storage.invoke("delete_object", blob)
        count = len(candidates) + len(remote)
        action = "Removed" if options["apply"] else "Found"
        noun = "file" if count == 1 else "files"
        self.stdout.write(f"{action} {count} unreferenced {noun}.")
