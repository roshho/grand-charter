import json
from errno import EDQUOT, ENOSPC
from functools import wraps
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.core.exceptions import BadRequest, PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, render

from . import access, catalog, storage, uploads
from .models import AccessRule, Item


def api(*methods):
    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method not in methods:
                return JsonResponse({"error": "Method not allowed."}, status=405)
            if not request.user.is_authenticated:
                return JsonResponse({"error": "Sign in to continue."}, status=403)
            try:
                return view(request, *args, **kwargs)
            except Http404:
                return JsonResponse({"error": "Item unavailable."}, status=404)
            except PermissionDenied:
                return JsonResponse({"error": "You don't have access to do that."}, status=403)
            except uploads.FileTooLarge as error:
                return JsonResponse({"error": str(error)}, status=413)
            except storage.StagingUnavailable as error:
                return JsonResponse({"error": str(error)}, status=503)
            except BadRequest as error:
                return JsonResponse({"error": str(error)}, status=400)
            except catalog.NameConflict:
                return JsonResponse({"error": "This name is unavailable."}, status=409)
        return wrapped
    return decorate


def json_body(request):
    try:
        body = json.loads(request.body)
    except (ValueError, UnicodeError) as error:
        raise BadRequest("Send a JSON object.") from error
    if not isinstance(body, dict):
        raise BadRequest("Send a JSON object.")
    return body


def item_id(value):
    try:
        return UUID(value)
    except (TypeError, ValueError, AttributeError) as error:
        raise BadRequest("Choose a valid workspace item.") from error


def item_data(item):
    return {key: getattr(item, key) for key in ("id", "name", "kind", "size", "media_type", "revision", "updated_at")}


def folder_view(user, folder):
    if folder.parent_id and access.member_access(user, folder) == "deny":
        raise Http404
    return access.readable_items(user, folder.children.all()).order_by("kind", "name", "id")


def folder_context(user, items):
    return {
        "items": items,
        "writable_ids": set(access.writable_items(user, Item.objects.filter(pk__in=items.values("pk"))).values_list("pk", flat=True)),
    }


@api("GET", "POST")
def folders(request, folder_id=None):
    if request.method == "POST":
        data = json_body(request)
        item = catalog.create_folder(request.user, item_id(data.get("parent")), data.get("name"))
        return JsonResponse(item_data(item), status=201)
    folder = catalog.folder_by_id(folder_id) if folder_id else catalog.root_folder()
    return JsonResponse({**item_data(folder), "items": [item_data(item) for item in folder_view(request.user, folder)]})


@login_required
def workspace(request):
    if request.GET.get("shared") == "1":
        return render(request, "workspace/folder.html", {
            "view_title": "Shared with me",
            **folder_context(request.user, access.shared_items(request.user).order_by("kind", "name", "id")),
        })
    folder_id = request.GET.get("folder")
    folder = catalog.folder_by_id(item_id(folder_id)) if folder_id else catalog.root_folder()
    context = folder_context(request.user, folder_view(request.user, folder))
    can_write = access.member_access(request.user, folder) == "write"
    breadcrumbs = access.visible_path(request.user, folder)
    if can_write and context["writable_ids"] and folder.parent_id:
        root = catalog.root_folder()
        shown_ids = {crumb["id"] for crumb in breadcrumbs} | {root.pk}
        candidates = Item.objects.filter(kind="folder").filter(Q(pk__in=shown_ids) | Q(parent=root)).exclude(pk=folder.pk)
        destinations = list(access.writable_items(request.user, candidates).order_by("name", "id"))
        context.update(
            root_drop_id=root.pk if any(destination.pk == root.pk for destination in destinations) else None,
            breadcrumb_drop_ids={destination.pk for destination in destinations if destination.pk in shown_ids},
            move_shortcuts=[destination for destination in destinations if destination.pk not in shown_ids],
        )
    return render(request, "workspace/folder.html", {
        "folder": folder, "view_title": folder.name, **context,
        "can_write": can_write, "breadcrumbs": breadcrumbs,
    })


@login_required
def detail(request, item_id):
    item = get_object_or_404(Item, pk=item_id)
    level = access.member_access(request.user, item)
    if level == "deny":
        raise Http404
    can_manage = bool(level == "write" and item.parent and access.member_access(request.user, item.parent) == "write")
    destinations = []
    if can_manage:
        candidates = Item.objects.filter(kind="folder").exclude(pk__in=catalog.descendants(item).values("pk"))
        for folder in access.writable_items(request.user, candidates).order_by("name", "id"):
            path = " / ".join(crumb["name"] for crumb in access.visible_path(request.user, folder)) or folder.name
            destinations.append({"id": folder.pk, "name": path})
    return render(request, "workspace/detail.html", {
        "item": item, "breadcrumbs": access.visible_path(request.user, item),
        "can_manage": can_manage, "destinations": destinations,
    })


@api("POST")
def upload_plan(request):
    data = json_body(request)
    try:
        plan = uploads.prepare(request.user, item_id(data.get("folder")), item_id(data.get("batch_key")),
                               data.get("entries"), data.get("choices", {}))
    except uploads.PlanConflict as conflict:
        return JsonResponse({"error": "Some names are unavailable.", "conflicts": conflict.paths}, status=409)
    return JsonResponse(plan, status=201)


@api("PUT")
def upload_file(request, upload_id):
    try:
        outcome = uploads.receive(request.user, upload_id, request, request.GET.get("choice"), item_data)
    except OSError as error:
        if error.errno not in (ENOSPC, EDQUOT):
            raise
        return JsonResponse({"error": "The upload disk is full. Free space and retry."}, status=507)
    return JsonResponse(outcome, status=201)


@login_required
def file_download(request, item_id):
    item = get_object_or_404(Item, pk=item_id, kind="file")
    if access.member_access(request.user, item) == "deny":
        raise Http404
    try:
        source = storage.open_blob(item.blob)
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(source, as_attachment=True, filename=item.name, content_type="application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def permissions(request, item_id):
    if not request.user.is_superuser:
        raise PermissionDenied
    item = get_object_or_404(Item, pk=item_id)
    explicit = dict(item.access_rules.values_list("member_id", "access"))
    members = get_user_model().objects.filter(is_superuser=False, is_active=True).order_by("username")
    return render(request, "workspace/permissions.html", {"item": item, "rows": [
        {"member": member, "rule": explicit.get(member.pk, "inherit"), "effective": access.member_access(member, item)}
        for member in members
    ]})


@api("POST")
@transaction.atomic
def set_permission(request, item_id):
    if not request.user.is_superuser:
        raise PermissionDenied
    data = json_body(request)
    level = data.get("access")
    if level not in ("inherit", "deny", "read", "write") or not isinstance(data.get("member"), str):
        raise BadRequest("Choose a member and access level.")
    catalog.lock_workspace()
    item = get_object_or_404(Item, pk=item_id)
    member = get_object_or_404(get_user_model(), username=data["member"], is_superuser=False, is_active=True)
    if level == "inherit":
        item.access_rules.filter(member=member).delete()
    else:
        AccessRule.objects.update_or_create(item=item, member=member, defaults={"access": level})
    return JsonResponse({"member": member.username, "rule": level, "effective": access.member_access(member, item)})


def choice_from(data):
    choice = data.get("choice")
    if choice not in (None, "keep", "skip"):
        raise BadRequest("Invalid conflict choice.")
    return choice


@api("POST")
def rename_item(request, item_id):
    data = json_body(request)
    item = catalog.rename(request.user, item_id, data.get("name"), choice_from(data))
    return JsonResponse(item_data(item) if item else {"skipped": True})


@api("POST")
def move_item(request, item_id):
    data = json_body(request)
    try:
        item = catalog.move(request.user, item_id, UUID(str(data.get("folder"))), choice_from(data),
                            data.get("guest_exposure_accepted") is True)
    except ValueError as error:
        raise BadRequest("Choose a valid destination folder.") from error
    except catalog.GuestExposure:
        return JsonResponse({
            "error": "This move makes content readable through a guest link. Continue?",
            "guest_exposure": True,
        }, status=409)
    return JsonResponse({**item_data(item), "folder": item.parent_id} if item else {"skipped": True})


@api("POST")
def delete_item(request, item_id):
    if json_body(request).get("confirm") is not True:
        raise BadRequest("Confirm permanent deletion.")
    return JsonResponse({"folder": catalog.delete(request.user, item_id)})
