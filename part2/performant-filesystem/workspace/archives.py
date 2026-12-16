import hashlib
import json
from datetime import timedelta
from os import fsync
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import BadRequest
from django.db import connection, transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import access, downloads, object_storage, storage
from .models import ArchiveJob
from .storage_metrics import count, file_response_bytes


LEASE = timedelta(minutes=3)
RETENTION = timedelta(hours=1)
ACTIVE = (ArchiveJob.State.PENDING, ArchiveJob.State.BUILDING)


class LeaseLost(Exception):
    pass


@transaction.atomic
def queue_archive(member, ids):
    if not 1 <= len(ids) <= 500:
        raise BadRequest("Choose between 1 and 500 files or folders.")
    selection = sorted(map(str, ids))
    get_user_model().objects.select_for_update().get(pk=member.pk)
    active = ArchiveJob.objects.filter(member=member, state__in=ACTIVE)
    for job in active:
        if job.selection == selection:
            return job
    if active.count() >= 2:
        raise BadRequest("Two archives are already waiting or building.")
    return ArchiveJob.objects.create(member=member, selection=selection)


@transaction.atomic
def claim_archive():
    now = timezone.now()
    jobs = ArchiveJob.objects.filter(
        Q(state=ArchiveJob.State.PENDING) | Q(state=ArchiveJob.State.BUILDING, lease_until__lte=now),
    ).order_by("enqueued_at", "pk")
    if connection.features.has_select_for_update_skip_locked:
        jobs = jobs.select_for_update(skip_locked=True)
    job = jobs.first()
    if job:
        job.state = ArchiveJob.State.BUILDING
        job.lease_token = uuid4()
        job.lease_until = now + LEASE
        job.save(update_fields=["state", "lease_token", "lease_until"])
    return job


def archive_plan(job):
    if not job.member.is_active:
        raise Http404
    plan = downloads.make_plan(
        [UUID(value) for value in job.selection], lambda items: access.readable_items(job.member, items),
    )
    kind, name, entries = plan
    if kind != "zip":
        raise Http404
    return name, entries


def fingerprint(entries):
    items = [(path, str(item.pk), str(item.revision), item.blob) for path, item in entries]
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()


def remove_blob(blob):
    if object_storage.is_object_blob(blob):
        object_storage.invoke("delete_object", blob)
    else:
        (Path(settings.DATA_ROOT) / "blobs" / blob).unlink(missing_ok=True)


def build_archive():
    job = claim_archive()
    if job is None:
        return False
    owned = ArchiveJob.objects.filter(pk=job.pk, lease_token=job.lease_token)
    final = {"lease_token": None, "lease_until": None}
    blob = None
    path = None
    try:
        name, entries = archive_plan(job)
        if len(entries) > 20_000 or sum(item.size for _, item in entries) > settings.ARCHIVE_MAX_BYTES:
            raise BadRequest("The archive exceeds the file count or byte limit.")
        staging = Path(settings.DATA_ROOT) / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        renew_at = monotonic() + 20

        def renew():
            nonlocal renew_at
            if not owned.update(lease_until=timezone.now() + LEASE):
                raise LeaseLost
            renew_at = monotonic() + 20

        def heartbeat():
            if monotonic() >= renew_at:
                renew()

        with NamedTemporaryFile(prefix="archive-", dir=staging, delete=False) as output:
            path = Path(output.name)
            for chunk in downloads.archive_stream(entries):
                output.write(chunk)
                heartbeat()
            output.flush()
            fsync(output.fileno())
            size = output.tell()
        renew()
        blob = storage.StagedFile(path, size).install(progress=heartbeat if settings.S3_BUCKET else None)
        if not owned.update(state=ArchiveJob.State.READY, name=name, blob=blob, size=size,
                            fingerprint=fingerprint(entries), expires_at=timezone.now() + RETENTION, **final):
            remove_blob(blob)
    except LeaseLost:
        if blob:
            remove_blob(blob)
    except (BadRequest, Http404, OSError) as error:
        if blob:
            remove_blob(blob)
        message = str(error) if isinstance(error, BadRequest) else "The current selection could not be archived."
        owned.update(state=ArchiveJob.State.FAILED, error=message, expires_at=timezone.now() + RETENTION, **final)
    finally:
        if path:
            path.unlink(missing_ok=True)
    return True


def purge_expired_archives():
    for job in ArchiveJob.objects.filter(expires_at__lte=timezone.now()).order_by("expires_at")[:100]:
        if job.blob:
            remove_blob(job.blob)
        job.delete()


def job_data(job):
    return {
        "state": job.state, "error": job.error,
        "status_url": reverse("archive-status", args=[job.pk]),
        "file_url": reverse("archive-file", args=[job.pk]) if job.state == ArchiveJob.State.READY else None,
    }


@login_required
@require_POST
@never_cache
def create_archive(request):
    if not settings.BACKGROUND_ARCHIVES:
        raise Http404
    try:
        job = queue_archive(request.user, downloads.selection_ids(request))
    except BadRequest as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse(job_data(job), status=202)


def member_job(request, job_id):
    return get_object_or_404(ArchiveJob.objects.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()), member=request.user,
    ), pk=job_id)


@login_required
@require_GET
@never_cache
def archive_status(request, job_id):
    return JsonResponse(job_data(member_job(request, job_id)))


@login_required
@require_GET
@never_cache
def archive_file(request, job_id):
    job = member_job(request, job_id)
    if job.state != ArchiveJob.State.READY:
        raise Http404
    _, entries = archive_plan(job)
    if fingerprint(entries) != job.fingerprint:
        return JsonResponse({"error": "The files or permissions changed. Request a new archive."}, status=409)
    if object_storage.is_object_blob(job.blob):
        seconds = min(60, int((job.expires_at - timezone.now()).total_seconds()))
        if seconds < 1:
            raise Http404
        url = object_storage.presign(
            "get_object", job.blob, seconds, ResponseContentType="application/zip",
            ResponseContentDisposition=content_disposition_header(True, job.name),
        )
        count("direct_archive_redirects")
        return HttpResponseRedirect(url)
    try:
        response = FileResponse(storage.open_blob(job.blob), filename=job.name, as_attachment=True,
                                content_type="application/zip")
        return file_response_bytes(request, response)
    except FileNotFoundError as error:
        raise Http404 from error
