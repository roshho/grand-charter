from datetime import timedelta

from django.db import connection
from django.db.models import Count, F, Min, Q
from django.utils import timezone

from .search_models import IndexJob, IndexPool


POOL_ID = 1
HEARTBEAT_STALE_AFTER = timedelta(seconds=10)
REPLICA_STALE_AFTER = timedelta(seconds=90)
REPLICA_LOCK_NAMESPACE = 0x4752414E


def reserve_replica_slot(limit):
    with connection.cursor() as cursor:
        for slot in range(limit):
            cursor.execute("SELECT pg_try_advisory_lock(%s, %s)", [REPLICA_LOCK_NAMESPACE, slot])
            if cursor.fetchone()[0]:
                return True
    return False


def index_pool():
    pool, _ = IndexPool.objects.get_or_create(pk=POOL_ID)
    return pool


def queue_pressure(now):
    waiting = Q(state=IndexJob.State.PENDING) | Q(state=IndexJob.State.LEASED, lease_until__lte=now)
    working = Q(state=IndexJob.State.LEASED, lease_until__gt=now)
    return IndexJob.objects.filter(waiting | working).aggregate(
        waiting=Count("id", filter=waiting), indexing=Count("id", filter=working),
        oldest=Min("enqueued_at", filter=waiting),
    )


def retry_failed_index(job_id):
    return IndexJob.objects.filter(pk=job_id, state=IndexJob.State.FAILED, item__revision=F("revision")).update(
        state=IndexJob.State.PENDING, enqueued_at=timezone.now(), finished_at=None,
        failure_reason="", lease_token=None, lease_until=None, lease_worker=None,
    )
