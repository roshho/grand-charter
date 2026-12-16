import secrets
from uuid import UUID

from django.core.exceptions import BadRequest, PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_safe

from . import catalog, downloads
from .editing import preview_bytes, render_preview
from .guest_access import GuestScope, ancestry, link_digest
from .models import Item
from .pagination import cursor_page
from .sharing_models import GuestExclusion, GuestLink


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
        "item_url": f"{reverse('workspace')}?folder={item.pk}" if item.kind == "folder"
        else reverse("item-detail", args=[item.pk]),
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
            guest_view=True,
        ))
    trail = []
    for ancestor in item.lineage():
        trail.append(ancestor)
        if ancestor.pk == scope.link.item_id:
            break
    query = request.GET.get("q", "").strip()[:256]
    token_cursor = request.GET.get("cursor")
    try:
        focus = UUID(request.GET["focus"]) if request.GET.get("focus") else None
    except ValueError as error:
        raise BadRequest("Choose a valid shared file.") from error
    items = scope.descendants(item).filter(name__icontains=query).select_related("parent") if query else (
        scope.children(Item.objects.filter(parent=item))
    )
    anchor = items.filter(pk=focus).first() if focus and not query and not token_cursor else None
    page = cursor_page(items, ("kind", "name", "id"), 50, token_cursor,
                       member=scope.link, scope=["guest", str(item.pk), query], anchor=anchor)
    return private_response(render(request, "workspace/guest_folder.html", {
        "item": item,
        "token": token,
        "trail": list(reversed(trail)),
        "items": page.items,
        "page": page,
        "query": query,
        "focus": focus,
        "has_children": bool(page.items) if not query and not token_cursor else
        scope.children(Item.objects.filter(parent=item)).exists(),
        "download_plan_url": plan_url,
        "guest_view": True,
    }))


@require_safe
def guest_file_preview(request, token, item_id):
    item = GuestScope(token).item(item_id)
    if item.kind != "file":
        raise Http404
    return private_response(preview_bytes(request, item))


@require_safe
def guest_file_download(request, token, item_id):
    item = GuestScope(token).item(item_id)
    if item.kind != "file":
        raise Http404
    return private_response(downloads.download_bytes(request, item))


def guest_plan(request, token):
    scope = GuestScope(token)
    return downloads.make_plan(downloads.selection_ids(request), scope.readable, scope.children)


@require_http_methods(["GET", "POST"])
def guest_download_plan(request, token):
    return private_response(downloads.plan_response(
        guest_plan(request, token),
        lambda item: guest_file_url(token, item),
        reverse("guest-download-zip", args=[token]),
    ))


@require_http_methods(["GET", "POST"])
def guest_download_zip(request, token):
    return private_response(downloads.zip_response(guest_plan(request, token)))
