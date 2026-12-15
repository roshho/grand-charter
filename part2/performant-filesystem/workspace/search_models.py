from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models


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
    document = models.TextField(blank=True)
    vector = SearchVectorField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("item", "revision"), name="unique_current_index_revision")]
        indexes = [
            models.Index(fields=("state", "lease_until", "id"), name="index_job_queue_idx"),
            GinIndex(fields=("vector",), name="indexed_document_gin"),
        ]
