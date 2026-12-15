import json
import re
import secrets
from collections import deque
from hashlib import sha256
from pathlib import PurePosixPath
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from django.core.exceptions import BadRequest, PermissionDenied
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.cache import cache_control
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_safe

from . import catalog
from .access import readable_items
from .models import Item
from .sharing_models import GuestExclusion, GuestLink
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


def ancestor_items(item):
    while item is not None:
        yield item
        item = item.parent


def ancestry(item):
    return [ancestor.pk for ancestor in ancestor_items(item)]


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
    readable_children = readable_children or readable
    selection = list(readable(Item.objects.filter(pk__in=ids).order_by("name", "pk")))
    roots = sorted(selection, key=lambda item: (item.kind != "folder", len(ancestry(item))))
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
    return make_plan(selection_ids(request), lambda queryset: readable_items(request.user, queryset))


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


def link_digest(token):
    return sha256(token.encode("ascii")).hexdigest()


def active_link(token):
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
        raise Http404
    return get_object_or_404(
        GuestLink.objects.select_related("item"),
        token_digest=link_digest(token),
        revoked_at__isnull=True,
    )


def covered_path(target_id, path, excluded):
    if target_id not in path:
        return False
    return not excluded.intersection(path[:path.index(target_id) + 1])


def move_exposes(item, destination):
    new_path = [item.pk, *ancestry(destination)]
    old_path = ancestry(item)
    links = GuestLink.objects.filter(
        item_id__in=new_path[1:], revoked_at__isnull=True
    ).prefetch_related("exclusions")
    for link in links:
        excluded = {exclusion.item_id for exclusion in link.exclusions.all()}
        if covered_path(link.item_id, new_path, excluded) and not covered_path(
            link.item_id, old_path, excluded
        ):
            return True
    return False


class GuestScope:
    def __init__(self, token):
        self.link = active_link(token)
        self.excluded = set(self.link.exclusions.values_list("item_id", flat=True))

    def item(self, item_id=None):
        item = self.link.item if item_id is None else get_object_or_404(Item, pk=item_id)
        if not covered_path(self.link.item_id, ancestry(item), self.excluded):
            raise Http404
        return item

    def readable(self, queryset):
        return (
            item for item in queryset
            if covered_path(self.link.item_id, ancestry(item), self.excluded)
        )

    def children(self, queryset):
        return queryset.exclude(pk__in=self.excluded)

    def plan(self, request):
        return make_plan(selection_ids(request), self.readable, self.children)


def private_response(response, *, referrer_policy="no-referrer"):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = referrer_policy
    return response


def folder_options(folder):
    level = {folder.pk: ""}
    while level:
        next_level = {}
        for item in Item.objects.filter(parent_id__in=level).order_by("name", "pk"):
            path = level[item.parent_id] + item.name
            yield item, path
            if item.kind == "folder":
                next_level[item.pk] = path + "/"
        level = next_level


@require_http_methods(["GET", "POST"])
def guest_admin(request, item_id):
    if not request.user.is_superuser:
        raise PermissionDenied
    new_url = ""
    if request.method == "POST":
        with transaction.atomic():
            catalog.lock_workspace()
            item = get_object_or_404(Item, pk=item_id)
            action = request.POST.get("action")
            if action == "create":
                token = secrets.token_urlsafe(32)
                GuestLink.objects.create(item=item, token_digest=link_digest(token))
                new_url = request.build_absolute_uri(reverse("guest-home", args=[token]))
            else:
                try:
                    link_id = UUID(request.POST.get("link", ""))
                except ValueError as error:
                    raise BadRequest("Select an active link.") from error
                link = get_object_or_404(
                    GuestLink, pk=link_id, item=item, revoked_at__isnull=True
                )
                if action == "revoke":
                    link.revoked_at = timezone.now()
                    link.save(update_fields=["revoked_at"])
                elif action in ("exclude", "include"):
                    try:
                        exclusion_id = UUID(request.POST.get("exclusion", ""))
                    except ValueError as error:
                        raise BadRequest("Select a folder item.") from error
                    child = get_object_or_404(Item, pk=exclusion_id)
                    if action == "include":
                        link.exclusions.filter(item=child).delete()
                    elif item.kind != "folder" or item.pk == child.pk or item.pk not in ancestry(child):
                        raise BadRequest("Select an item inside the shared folder.")
                    else:
                        GuestExclusion.objects.get_or_create(link=link, item=child)
                else:
                    raise BadRequest("Select a sharing action.")
                return redirect("guest-admin", item_id=item_id)
    else:
        item = get_object_or_404(Item, pk=item_id)
    return private_response(render(request, "workspace/guest_admin.html", {
        "item": item,
        "new_url": new_url,
        "links": item.guest_links.filter(revoked_at__isnull=True)
        .order_by("-created_at").prefetch_related("exclusions__item"),
        "options": list(folder_options(item)) if item.kind == "folder" else [],
    }), referrer_policy="same-origin")


def guest_file_url(token, item):
    return reverse("guest-file-download", args=[token, item.pk])


@require_safe
@ensure_csrf_cookie
def guest_page(request, token, item_id=None):
    scope = GuestScope(token)
    item = scope.item(item_id)
    plan_url = reverse("guest-download-plan", args=[token])
    if item.kind == "file":
        from .editing import render_preview

        return private_response(render_preview(
            request,
            item,
            content_url=reverse("guest-file-preview", args=[token, item.pk]),
            download_url=guest_file_url(token, item),
            return_url=(
                reverse("guest-item", args=[token, item.parent_id])
                if item.pk != scope.link.item_id
                else None
            ),
            download_plan_url=plan_url,
        ))
    trail = []
    for ancestor in ancestor_items(item):
        trail.append(ancestor)
        if ancestor.pk == scope.link.item_id:
            break
    return private_response(render(request, "workspace/guest_folder.html", {
        "item": item,
        "token": token,
        "trail": list(reversed(trail)),
        "items": scope.children(Item.objects.filter(parent=item).order_by("kind", "name")),
        "download_plan_url": plan_url,
        "guest_view": True,
    }))


@require_safe
def guest_file_preview(request, token, item_id):
    from .editing import preview_bytes

    item = GuestScope(token).item(item_id)
    if item.kind != "file":
        raise Http404
    return private_response(preview_bytes(item))


@require_safe
def guest_file_download(request, token, item_id):
    item = GuestScope(token).item(item_id)
    if item.kind != "file":
        raise Http404
    return private_response(FileResponse(
        open_blob(item.blob),
        as_attachment=True,
        filename=item.name,
        content_type="application/octet-stream",
    ))


@require_http_methods(["GET", "POST"])
def guest_download_plan(request, token):
    return private_response(plan_response(
        GuestScope(token).plan(request),
        lambda item: guest_file_url(token, item),
        reverse("guest-download-zip", args=[token]),
    ))


@require_http_methods(["GET", "POST"])
def guest_download_zip(request, token):
    return private_response(zip_response(GuestScope(token).plan(request)))
