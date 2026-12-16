import json
import logging
from collections import Counter
from os import getpid
from socket import gethostname
from threading import Lock
from time import monotonic, time

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET


logger = logging.getLogger("workspace.storage_metrics")
_counts = Counter()
_lock = Lock()
_host = gethostname()
_started = time()
_last_log = monotonic()


def _snapshot():
    return {"host": _host, "pid": getpid(), "started_at": _started, "counts": dict(_counts)}


def count(metric, value=1):
    global _last_log
    snapshot = None
    with _lock:
        _counts[metric] += value
        interval = settings.STORAGE_METRICS_LOG_SECONDS
        if interval > 0 and monotonic() - _last_log >= interval:
            _last_log = monotonic()
            snapshot = _snapshot()
    if snapshot:
        logger.info(json.dumps(snapshot))


def file_response_bytes(request, response):
    if request.method == "GET" and response.status_code in (200, 206):
        count("web_file_response_bytes", int(response.get("Content-Length", "0")))
    return response


@login_required
@require_GET
@never_cache
def metrics_api(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    with _lock:
        return JsonResponse(_snapshot())
