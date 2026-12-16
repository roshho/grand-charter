from datetime import UTC
from pathlib import Path
from time import time
from urllib import request as http
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import BadRequest
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from . import catalog
from .editing import WORD_EXTENSIONS, _member_file
from .file_bytes import open_item_blob
from .storage import stage


TOKEN_SALT = "workspace.collabora"
TOKEN_MAX_AGE = 60 * 60
OFFICE_MIMES = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _last_modified(item):
    return item.updated_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f0Z")


def _matches_word_format(source, extension):
    if extension == ".doc":
        return source.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    try:
        with ZipFile(source) as document:
            return {"[Content_Types].xml", "word/document.xml"}.issubset(document.namelist())
    except BadZipFile:
        return False


def _word_extension(item):
    extension = Path(item.name).suffix.lower()
    if extension not in WORD_EXTENSIONS:
        raise Http404
    return extension


def _editor_action(item, extension):
    discovery_url = settings.COLLABORA_INTERNAL_URL.rstrip("/") + "/hosting/discovery"
    with http.urlopen(discovery_url, timeout=4) as discovery:
        xml = ElementTree.fromstring(discovery.read(1024 * 1024))
    for action in xml.iter("action"):
        if action.get("name") == "edit" and action.get("ext") == extension[1:]:
            action_path = urlsplit(action.get("urlsrc", "")).path
            if action_path.startswith("/browser/"):
                wopi_source = settings.WOPI_BASE_URL.rstrip("/") + reverse("wopi_file", args=[item.id])
                return settings.COLLABORA_PUBLIC_URL.rstrip("/") + action_path + "?" + urlencode({
                    "WOPISrc": wopi_source,
                })
    raise ValueError("Collabora did not advertise the requested editor")


@login_required
@never_cache
@require_GET
def edit_word(request, item_id):
    item = _member_file(request.user, item_id, write=True)
    extension = _word_extension(item)
    with open_item_blob(item) as source:
        if not _matches_word_format(source, extension):
            raise Http404
    context = {"item": item, "preview_url": reverse("preview", args=[item.id])}
    try:
        context["editor_url"] = _editor_action(item, extension)
    except (OSError, URLError, ValueError, ElementTree.ParseError):
        return render(request, "workspace/word.html", context, status=503)
    context["access_token"] = signing.dumps({
        "item": str(item.id),
        "member": request.user.pk,
        "session": uuid4().hex,
        "origin": f"{request.scheme}://{request.get_host()}",
    }, salt=TOKEN_SALT)
    context["access_token_ttl"] = int((time() + TOKEN_MAX_AGE) * 1000)
    return render(request, "workspace/word.html", context)


def _editor_identity(request, item_id):
    claim = signing.loads(request.GET.get("access_token", ""), salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    if claim["item"] != str(item_id):
        raise signing.BadSignature
    user = get_object_or_404(get_user_model(), pk=claim["member"], is_active=True)
    item = _member_file(user, item_id, write=True)
    return user, item, claim.get("origin")


@never_cache
@require_GET
def wopi_file(request, item_id):
    try:
        user, item, origin = _editor_identity(request, item_id)
    except signing.BadSignature:
        return HttpResponse(status=401)
    _word_extension(item)
    return JsonResponse({
        "BaseFileName": item.name,
        "OwnerId": str(user.id),
        "Size": item.size,
        "UserId": str(user.id),
        "UserFriendlyName": user.get_username(),
        "Version": str(item.revision),
        "LastModifiedTime": _last_modified(item),
        "UserCanWrite": True,
        "UserCanNotWriteRelative": True,
        "SupportsLocks": False,
        "PostMessageOrigin": origin or "",
    })


@csrf_exempt
@never_cache
@require_http_methods(["GET", "POST"])
def wopi_contents(request, item_id):
    try:
        user, item, _ = _editor_identity(request, item_id)
    except signing.BadSignature:
        return HttpResponse(status=401)
    extension = _word_extension(item)
    if request.method == "GET":
        return FileResponse(open_item_blob(item), content_type=OFFICE_MIMES[extension])
    if request.headers.get("X-WOPI-Override") != "PUT":
        return HttpResponse(status=501)

    timestamp = request.headers.get("X-COOL-WOPI-Timestamp", "")
    try:
        is_current = parse_datetime(timestamp) == item.updated_at
    except ValueError:
        is_current = False
    if not is_current:
        return JsonResponse({"COOLStatusCode": 1010}, status=409)

    size = request.META.get("CONTENT_LENGTH")
    try:
        expected_size = int(size) if size else None
    except ValueError as error:
        raise BadRequest("Invalid Word save length.") from error
    with stage(request, expected_size=expected_size) as staged:
        with staged.path.open("rb") as source:
            if not _matches_word_format(source, extension):
                return JsonResponse({"error": "The saved document changed format."}, status=415)
        try:
            saved = catalog.publish_edit(user, item.id, item.revision, staged, media_type=OFFICE_MIMES[extension])
        except catalog.StaleRevision:
            return JsonResponse({"COOLStatusCode": 1010}, status=409)
    return JsonResponse(
        {"LastModifiedTime": _last_modified(saved)},
        headers={"X-WOPI-ItemVersion": str(saved.revision)},
    )
