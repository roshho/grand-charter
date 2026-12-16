from math import ceil

from django.contrib.auth.decorators import login_required
from django.core.exceptions import BadRequest, PermissionDenied
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .indexing import HEARTBEAT_STALE_AFTER, REPLICA_STALE_AFTER, index_pool, queue_pressure, retry_failed_index
from .search_models import IndexJob, IndexPool, IndexReplica


def require_index_admin(request):
    if not request.user.is_superuser:
        raise PermissionDenied


def indexing_status():
    now = timezone.now()
    pool = index_pool()
    online = bool(pool.heartbeat_at and now - pool.heartbeat_at <= HEARTBEAT_STALE_AFTER)
    replicas = [
        {"id": str(replica.pk), "host": replica.host, "pid": replica.pid, "draining": False}
        for replica in IndexReplica.objects.filter(heartbeat_at__gte=now - REPLICA_STALE_AFTER).order_by("host", "pid")
    ]
    reported = (pool.workers if online else []) + replicas
    jobs = queue_pressure(now)
    busy_ids = {
        str(worker_id) for worker_id in IndexJob.objects.filter(
            lease_worker__in=[worker["id"] for worker in reported],
            state=IndexJob.State.LEASED, lease_until__gt=now,
        ).values_list("lease_worker", flat=True)
    }
    workers = [
        {**worker, "state": "Draining" if worker["draining"] else "Indexing" if worker["id"] in busy_ids else "Available"}
        for worker in reported
    ]
    recent = IndexJob.objects.filter(state=IndexJob.State.READY, finished_at__isnull=False).order_by(
        "-finished_at", "-id",
    ).values_list("enqueued_at", "finished_at")[:50]
    delays = sorted(max(0, (finished - queued).total_seconds()) for queued, finished in recent)
    failed = IndexJob.objects.filter(state=IndexJob.State.FAILED)
    failures = failed.order_by("-finished_at", "-id").values("id", "item__name", "document_format", "failure_reason")[:20]
    return {
        "online": online or bool(replicas), "workers": workers, "requested_workers": pool.requested_workers,
        "distributed": bool(replicas),
        "min_workers": pool.min_workers, "max_workers": pool.max_workers,
        "target_workers": pool.target_workers if online else None,
        "waiting": jobs["waiting"], "indexing": jobs["indexing"], "failed": failed.count(),
        "oldest_wait_seconds": max(0, round((now - jobs["oldest"]).total_seconds())) if jobs["oldest"] else None,
        "recent_p95_seconds": round(delays[ceil(len(delays) * .95) - 1], 2) if delays else None,
        "recent_count": len(delays), "failed_jobs": list(failures),
    }


@login_required
@require_GET
@never_cache
def dashboard(request):
    require_index_admin(request)
    status = indexing_status()
    template = "workspace/indexing_status.html" if request.GET.get("status") == "1" else "workspace/indexing.html"
    return render(request, template, {
        "status": status,
        "capacity_choices": range(status["min_workers"], status["max_workers"] + 1),
    })


@login_required
@require_GET
@never_cache
def status_api(request):
    require_index_admin(request)
    return JsonResponse(indexing_status())


@login_required
@require_POST
@never_cache
def set_capacity(request):
    require_index_admin(request)
    pool = index_pool()
    raw = request.POST.get("workers")
    if raw == "auto":
        requested = None
    else:
        try:
            requested = int(raw)
        except (TypeError, ValueError) as error:
            raise BadRequest("Choose automatic scaling or a worker count.") from error
        if not pool.min_workers <= requested <= pool.max_workers:
            raise BadRequest("Choose a worker count within the configured limits.")
    IndexPool.objects.filter(pk=pool.pk).update(requested_workers=requested)
    return redirect("indexing-dashboard")


@login_required
@require_POST
@never_cache
def retry(request, job_id):
    require_index_admin(request)
    retry_failed_index(job_id)
    return redirect("indexing-dashboard")
