import json
from collections import deque
from pathlib import PurePosixPath
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from django.contrib.auth.decorators import login_required
from django.core.exceptions import BadRequest
from django.http import FileResponse, Http404, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.http import content_disposition_header
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_http_methods

from . import access
from .models import Item
from .storage import open_blob


ARCHIVE_BYTES = 100 * 1024 * 1024


def selection_ids(request):
    try:
        if request.method == "GET":
            values = request.GET.getlist("id")
        elif request.content_type == "application/json":
            values = json.load(request)
        else:
            values = json.loads(request.POST.get("selection", "[]"))
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError
        return list(dict.fromkeys(UUID(value) for value in values))
    except (ValueError, TypeError, UnicodeError) as error:
        raise BadRequest("Select files or folders by item ID.") from error


def available_name(name, used, *, file):
    suffix = PurePosixPath(name).suffix if file else ""
    stem = name.removesuffix(suffix) if suffix else name
    candidate = name
    number = 1
    while candidate in used:
        candidate = f"{stem} ({number}){suffix}"
        number += 1
    used.add(candidate)
    return candidate


def archive_segment(name):
    if name in ("", ".", "..") or any(
        ord(character) < 32 or character in "/\\:" for character in name
    ):
        return "item"
    return name


def folder_files(folder, path, readable, visited_folders):
    level = {folder.pk: path}
    while level:
        visited_folders.update(level)
        next_level = {}
        children = readable(
            Item.objects.filter(parent_id__in=level).order_by("name", "pk")
        )
        names = {pk: set() for pk in level}
        for child in children:
            name = available_name(
                archive_segment(child.name), names[child.parent_id], file=child.kind == "file"
            )
            child_path = f"{level[child.parent_id]}/{name}"
            if child.kind == "folder":
                next_level[child.pk] = child_path
            else:
                yield child_path, child
        level = next_level


def make_plan(ids, readable, readable_children=None):
    """Plan a download using the caller's access checks for roots and children."""
    readable_children = readable_children or readable
    selection = list(readable(Item.objects.filter(pk__in=ids).order_by("name", "pk")))
    roots = sorted(selection, key=lambda item: (item.kind != "folder", sum(1 for _ in item.lineage())))
    used_roots = set()
    visited_folders = set()
    entries = {}
    effective_roots = []
    for item in roots:
        if item.pk in visited_folders or item.pk in entries:
            continue
        name = available_name(
            archive_segment(item.name), used_roots, file=item.kind == "file"
        )
        if item.kind == "folder":
            before = len(entries)
            for path, file in folder_files(item, name, readable_children, visited_folders):
                entries.setdefault(file.pk, (path, file))
            if len(entries) > before:
                effective_roots.append(item)
        else:
            entries[item.pk] = (name, item)
            effective_roots.append(item)
    if not entries:
        raise Http404
    if any(item.kind == "folder" for item in effective_roots) or len(entries) >= 6 or (
        len(entries) > 1 and sum(item.size for _, item in entries.values()) > ARCHIVE_BYTES
    ):
        name = (
            f"{archive_segment(effective_roots[0].name)}.zip"
            if len(effective_roots) == 1 and effective_roots[0].kind == "folder"
            else "workspace-files.zip"
        )
        return "zip", name, list(entries.values())
    kind = "single" if len(entries) == 1 else "individual"
    return kind, next(iter(entries.values()))[1].name, list(entries.values())


def plan_response(plan, file_url, zip_url):
    kind, name, entries = plan
    if kind == "zip":
        return JsonResponse({"kind": kind, "name": name, "url": zip_url})
    return JsonResponse({
        "kind": kind,
        "name": name,
        "files": [
            {"id": str(item.pk), "name": item.name, "size": item.size, "url": file_url(item)}
            for _, item in entries
        ],
    })


class ZipOutput:
    def __init__(self):
        self.chunks = deque()

    def write(self, data):
        if data:
            self.chunks.append(bytes(data))
        return len(data)

    def flush(self):
        pass

    def read_chunks(self):
        while self.chunks:
            yield self.chunks.popleft()


def archive_stream(entries):
    output = ZipOutput()
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        for path, item in entries:
            with open_blob(item.blob) as source, archive.open(path, "w", force_zip64=True) as entry:
                yield from output.read_chunks()
                total = 0
                while chunk := source.read(128 * 1024):
                    total += len(chunk)
                    entry.write(chunk)
                    yield from output.read_chunks()
                if total != item.size:
                    raise OSError("The stored file changed size during download.")
            yield from output.read_chunks()
    yield from output.read_chunks()


def zip_response(plan):
    kind, name, entries = plan
    if kind != "zip":
        return JsonResponse({"kind": kind, "error": "Refresh your download selection."}, status=409)
    return StreamingHttpResponse(
        archive_stream(entries),
        content_type="application/zip",
        headers={
            "Content-Disposition": content_disposition_header(True, name),
            "Cache-Control": "private, no-store",
        },
    )


def member_plan(request):
    if not request.user.is_authenticated:
        raise Http404
    return make_plan(selection_ids(request), lambda queryset: access.readable_items(request.user, queryset))


@require_http_methods(["GET", "POST"])
@cache_control(private=True, no_store=True)
def download_plan(request):
    return plan_response(
        member_plan(request),
        lambda item: reverse("file-download", args=[item.pk]),
        reverse("download-zip"),
    )


@require_http_methods(["GET", "POST"])
def download_zip(request):
    return zip_response(member_plan(request))


@login_required
def file_download(request, item_id):
    item = get_object_or_404(Item, pk=item_id, kind="file")
    if access.member_access(request.user, item) == "deny":
        raise Http404
    try:
        source = open_blob(item.blob)
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(source, as_attachment=True, filename=item.name, content_type="application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
