import codecs
from io import BytesIO
from pathlib import Path
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from . import catalog
from .access import member_access
from .file_bytes import file_response, open_item_blob
from .models import Item
from .storage import stage


TEXT_PREVIEW_LIMIT = 64 * 1024
TEXT_EDIT_LIMIT = 2 * 1024 * 1024
WORD_EXTENSIONS = frozenset({".doc", ".docx"})
TEXT_SUFFIXES = frozenset({
    ".csv", ".ini", ".json", ".log", ".markdown", ".md", ".rst", ".toml", ".tsv",
    ".txt", ".xml", ".yaml", ".yml",
})


def _member_file(user, item_id, *, write=False):
    item = get_object_or_404(Item, pk=item_id, kind="file")
    role = member_access(user, item)
    if role == "deny":
        raise Http404
    if write and role != "write":
        raise PermissionDenied
    return item


def _preview_mime(item, prefix):
    if prefix.startswith(b"%PDF-"):
        return "application/pdf"
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if prefix.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if prefix.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
        return "image/webp"
    if Path(item.name).suffix.lower() in TEXT_SUFFIXES or item.media_type.startswith("text/"):
        try:
            text = codecs.getincrementaldecoder("utf-8")().decode(prefix, final=len(prefix) == item.size)
        except UnicodeDecodeError:
            return None
        if all(ord(character) >= 32 or character in "\r\n\t\f" for character in text):
            return "text/plain"
    return None


def _preview_kind(mime):
    if mime == "text/plain":
        return "text"
    if mime == "application/pdf":
        return "pdf"
    return "image" if mime and mime.startswith("image/") else None


def preview_kind(item):
    with open_item_blob(item, cache=True) as source:
        return _preview_kind(_preview_mime(item, source.read(4096)))


def preview_bytes(request, item):
    """Return preview bytes after the caller has authorized the item."""
    source = open_item_blob(item, cache=True)
    try:
        mime = _preview_mime(item, source.read(4096))
        if not mime:
            raise Http404
        source.seek(0)
    except BaseException:
        source.close()
        raise
    response = file_response(request, item, source, content_type=mime)
    response["X-Frame-Options"] = "SAMEORIGIN"
    return response


def render_preview(
    request, item, *, content_url, download_url, edit_url=None, return_url=None, download_plan_url=None,
    versions_url=None, guest_view=False,
):
    """Build the same preview for a named member or an authorized guest."""
    with open_item_blob(item, cache=True) as source:
        prefix = source.read(TEXT_PREVIEW_LIMIT)
    kind = _preview_kind(_preview_mime(item, prefix))
    truncated = item.size > len(prefix)
    text = codecs.getincrementaldecoder("utf-8")().decode(prefix, final=not truncated) if kind == "text" else ""
    embedded = request.GET.get("embedded") == "1"
    response = render(request, "workspace/preview.html", {
        "item": item,
        "kind": kind,
        "text": text,
        "truncated": truncated,
        "content_url": content_url,
        "download_url": download_url,
        "download_plan_url": download_plan_url,
        "edit_url": edit_url,
        "versions_url": versions_url,
        "return_url": return_url,
        "guest_view": guest_view,
        "embedded": embedded,
    })
    response["Cache-Control"] = "private, no-store"
    if embedded:
        response["X-Frame-Options"] = "SAMEORIGIN"
        response["Content-Security-Policy"] = "frame-ancestors 'self'"
    return response


@login_required
@require_safe
def preview(request, item_id):
    item = _member_file(request.user, item_id)
    return_url = "/"
    if item.parent and item.parent.parent_id:
        if member_access(request.user, item.parent) == "deny":
            return_url = "/?shared=1"
        else:
            return_url = f"/?folder={item.parent_id}"
    edit_url = None
    can_write = member_access(request.user, item) == "write"
    if can_write:
        if Path(item.name).suffix.lower() in WORD_EXTENSIONS:
            edit_url = reverse("edit_word", args=[item.id])
        elif item.size <= TEXT_EDIT_LIMIT and preview_kind(item) == "text":
            edit_url = reverse("edit_text", args=[item.id])
    return render_preview(
        request,
        item,
        content_url=reverse("preview_content", args=[item.id]),
        download_url=reverse("file-download", args=[item.id]),
        download_plan_url=reverse("download-plan"),
        edit_url=edit_url,
        versions_url=reverse("file-versions", args=[item.id]) if can_write else None,
        return_url=return_url,
    )


@login_required
@require_safe
def preview_content(request, item_id):
    return preview_bytes(request, _member_file(request.user, item_id))


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def edit_text(request, item_id):
    item = _member_file(request.user, item_id, write=True)
    preview_url = reverse("preview", args=[item.id])
    if item.size > TEXT_EDIT_LIMIT or preview_kind(item) != "text":
        raise Http404
    with open_item_blob(item) as source:
        try:
            original = source.read(TEXT_EDIT_LIMIT + 1).decode("utf-8")
        except UnicodeDecodeError as error:
            raise Http404 from error
    context = {"item": item, "text": original, "revision": item.revision, "preview_url": preview_url}
    if request.method == "GET":
        return render(request, "workspace/edit_text.html", context)

    text = request.POST.get("text")
    try:
        expected = UUID(request.POST.get("revision", ""))
    except ValueError:
        expected = None
    if expected is None or text is None:
        context["error"] = "Open the editor again to start a new edit."
        return render(request, "workspace/edit_text.html", context, status=400)
    context.update(text=text, revision=expected)
    content = text.encode("utf-8")
    if len(content) > TEXT_EDIT_LIMIT:
        context["error"] = "Text edits are limited to 2 MiB."
        return render(request, "workspace/edit_text.html", context, status=413)
    with stage(BytesIO(content)) as staged:
        try:
            catalog.publish_edit(request.user, item_id, expected, staged)
        except catalog.StaleRevision:
            context["error"] = "This file changed while you were editing. Your draft is still below."
            return render(request, "workspace/edit_text.html", context, status=409)
    return redirect(preview_url)
