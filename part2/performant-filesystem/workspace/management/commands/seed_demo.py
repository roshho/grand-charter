from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from workspace.models import AccessRule, Item


class Command(BaseCommand):
    help = "Create the local evaluator accounts and workspace if missing."

    @transaction.atomic
    def handle(self, *args, **options):
        users = {}
        for username in ("admin", "writer", "reader"):
            member, created = get_user_model().objects.get_or_create(
                username=username, defaults={"is_superuser": username == "admin", "is_staff": username == "admin"},
            )
            if created:
                member.set_password("demo-password")
                member.save(update_fields=["password"])
            users[username] = member
        root, created = Item.objects.get_or_create(name="Workspace", parent=None, defaults={"kind": "folder"})
        if not created:
            return
        for name in ("Drafts", "Signed", "Private"):
            folder = Item.objects.create(name=name, parent=root, kind="folder")
            if name != "Private":
                for member, level in (("writer", "write"), ("reader", "read")):
                    AccessRule.objects.create(item=folder, member=users[member], access=level)
