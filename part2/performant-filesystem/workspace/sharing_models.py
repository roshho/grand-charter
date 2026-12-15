from uuid import uuid4

from django.db import models


class GuestLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    item = models.ForeignKey("workspace.Item", on_delete=models.CASCADE, related_name="guest_links")
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)


class GuestExclusion(models.Model):
    link = models.ForeignKey(GuestLink, on_delete=models.CASCADE, related_name="exclusions")
    item = models.ForeignKey("workspace.Item", on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["link", "item"], name="one_guest_exclusion_per_item")
        ]
