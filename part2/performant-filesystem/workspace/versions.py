from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.core.exceptions import BadRequest
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from . import catalog, downloads
from .editing import _member_file


def render_history(request, item, *, conflict=False):
    versions = Paginator(item.versions.select_related("editor"), 50).get_page(request.GET.get("page"))
    return render(request, "workspace/versions.html", {
        "item": item, "versions": versions, "conflict": conflict,
    }, status=409 if conflict else 200)


@login_required
@require_safe
@never_cache
def history(request, item_id):
    return render_history(request, _member_file(request.user, item_id, write=True))


@login_required
@require_safe
def download(request, item_id, revision):
    item = _member_file(request.user, item_id, write=True)
    version = get_object_or_404(item.versions, revision=revision)
    return downloads.download_bytes(request, item, version)


@login_required
@require_POST
@never_cache
def restore(request, item_id, revision):
    _member_file(request.user, item_id, write=True)
    try:
        expected = UUID(request.POST.get("current_revision", ""))
    except ValueError as error:
        raise BadRequest("Refresh the file history before restoring.") from error
    try:
        catalog.restore_version(request.user, item_id, revision, expected)
    except catalog.StaleRevision:
        return render_history(request, _member_file(request.user, item_id, write=True), conflict=True)
    return redirect("file-versions", item_id=item_id)
