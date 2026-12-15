import json

from django.core.management.base import BaseCommand
from django.core.serializers.json import DjangoJSONEncoder

from workspace.models import MoveEvent


class Command(BaseCommand):
    help = "Print the move audit trail as JSON lines, newest first."

    def handle(self, *args, **options):
        for event in MoveEvent.objects.order_by("-pk").values().iterator():
            self.stdout.write(json.dumps(event, cls=DjangoJSONEncoder))
