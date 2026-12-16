from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from django.db.models import Q
from django.utils import timezone


class IndexJob(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        LEASED = "leased", "Indexing"
        READY = "ready", "Indexed"
        FAILED = "failed", "Indexing failed"

    item = models.ForeignKey("workspace.Item", on_delete=models.CASCADE, related_name="index_jobs")
    revision = models.UUIDField()
    document_format = models.CharField(max_length=4)
    state = models.CharField(max_length=7, choices=State, default=State.PENDING)
    lease_until = models.DateTimeField(null=True)
    lease_token = models.UUIDField(null=True)
    lease_worker = models.UUIDField(null=True)
    enqueued_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)
    failure_reason = models.CharField(max_length=120, blank=True)
    document = models.TextField(blank=True)
    vector = SearchVectorField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("item", "revision"), name="unique_current_index_revision")]
        indexes = [
            models.Index(fields=("state", "lease_until", "id"), name="index_job_queue_idx"),
            GinIndex(fields=("vector",), name="indexed_document_gin"),
            models.Index(
                fields=("state", "-finished_at", "-id"),
                condition=Q(state__in=("ready", "failed")),
                name="index_job_finished_idx",
            ),
        ]


class IndexPool(models.Model):
    # Capacity is operator policy. The remaining fields are the active supervisor's report.
    requested_workers = models.PositiveSmallIntegerField(null=True)
    min_workers = models.PositiveSmallIntegerField(default=1)
    max_workers = models.PositiveSmallIntegerField(default=4)
    target_workers = models.PositiveSmallIntegerField(default=1)
    owner = models.UUIDField(null=True)
    heartbeat_at = models.DateTimeField(null=True)
    workers = models.JSONField(default=list)


class IndexReplica(models.Model):
    id = models.UUIDField(primary_key=True)
    host = models.CharField(max_length=255)
    pid = models.PositiveIntegerField()
    heartbeat_at = models.DateTimeField(db_index=True)
