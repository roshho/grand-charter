from uuid import uuid4

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Item(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    parent = models.ForeignKey("self", null=True, on_delete=models.CASCADE, related_name="children")
    kind = models.CharField(max_length=6, choices=[("folder", "Folder"), ("file", "File")])
    name = models.CharField(max_length=240)
    blob = models.CharField(max_length=64, blank=True)
    revision = models.UUIDField(null=True)
    size = models.PositiveBigIntegerField(default=0)
    media_type = models.CharField(max_length=120, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def lineage(self):
        """Yield this item and its parents, ending at the workspace root."""
        item = self
        while item is not None:
            yield item
            item = item.parent

    class Meta:
        indexes = [models.Index(fields=["parent", "kind", "name", "id"], name="item_folder_page_idx")]
        constraints = [
            models.UniqueConstraint(fields=["parent", "name"], name="unique_sibling_name"),
            models.UniqueConstraint(fields=["name"], condition=Q(parent__isnull=True), name="unique_workspace_name"),
            models.CheckConstraint(
                condition=Q(kind="folder", revision__isnull=True, blob="", size=0)
                | (Q(kind="file", revision__isnull=False) & ~Q(blob="")),
                name="content_matches_item_kind",
            ),
        ]


class FileVersion(models.Model):
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="versions")
    revision = models.UUIDField()
    blob = models.CharField(max_length=64)
    size = models.PositiveBigIntegerField()
    media_type = models.CharField(max_length=120)
    editor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["item", "revision"], name="unique_file_version")]
        indexes = [models.Index(fields=["item", "-created_at", "-id"], name="file_version_history_idx")]


class AccessRule(models.Model):
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="access_rules")
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    access = models.CharField(max_length=5, choices=[("read", "Read"), ("write", "Write"), ("deny", "No access")])

    class Meta:
        constraints = [models.UniqueConstraint(fields=["item", "member"], name="unique_item_member_rule")]


class MoveEvent(models.Model):
    actor_id = models.PositiveBigIntegerField()
    actor = models.CharField(max_length=150)
    item_id = models.UUIDField()
    source_id = models.UUIDField()
    destination_id = models.UUIDField()
    moved_at = models.DateTimeField(auto_now_add=True)


class UploadBatch(models.Model):
    key = models.UUIDField()
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    signature = models.CharField(max_length=64)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["member", "key"], name="unique_member_upload_batch")]


class Upload(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    batch = models.ForeignKey(UploadBatch, on_delete=models.CASCADE, related_name="entries")
    parent = models.ForeignKey(Item, on_delete=models.CASCADE)
    path = models.TextField()
    name = models.CharField(max_length=240)
    size = models.PositiveBigIntegerField()
    keep_both = models.BooleanField(default=False)
    skipped = models.BooleanField(default=False)
    result = models.JSONField(null=True, encoder=DjangoJSONEncoder)
    object_blob = models.CharField(max_length=64, blank=True)
    multipart_id = models.TextField(blank=True)


class ArchiveJob(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", "Waiting"
        BUILDING = "building", "Building"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    selection = models.JSONField()
    state = models.CharField(max_length=8, choices=State, default=State.PENDING)
    enqueued_at = models.DateTimeField(default=timezone.now, db_index=True)
    lease_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    expires_at = models.DateTimeField(null=True, db_index=True)
    name = models.CharField(max_length=244, blank=True)
    blob = models.CharField(max_length=64, blank=True)
    fingerprint = models.CharField(max_length=64, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    error = models.CharField(max_length=120, blank=True)


from .search_models import IndexJob
from .sharing_models import GuestExclusion, GuestLink
