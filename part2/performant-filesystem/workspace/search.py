import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchVector
from django.core.exceptions import BadRequest
from django.core.paginator import Paginator
from django.db import DatabaseError, OperationalError, connection, transaction
from django.db.models import Case, F, OuterRef, Q, Subquery, TextField, Value, When
from django.db.models.functions import Greatest, Lower, StrIndex, Substr
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone

from . import access, catalog, storage
from .extract_text import MAX_TEXT_BYTES
from .models import Item
from .pagination import cursor_page
from .search_models import IndexJob


TEXT_EXTENSIONS = frozenset({
    ".csv", ".ini", ".json", ".jsonl", ".log", ".markdown", ".md", ".rst", ".toml",
    ".tsv", ".txt", ".xml", ".yaml", ".yml",
})


def enqueue(item):
    IndexJob.objects.filter(item=item).exclude(revision=item.revision).delete()
    extension = Path(item.name).suffix.lower()
    if extension in (".doc", ".docx", ".pdf"):
        document_format = extension[1:]
    elif item.media_type.startswith("text/") or extension in TEXT_EXTENSIONS:
        document_format = "text"
    else:
        return
    IndexJob.objects.get_or_create(item=item, revision=item.revision, defaults={"document_format": document_format})


@transaction.atomic
def _claim_job(worker_id):
    now = timezone.now()
    eligible = IndexJob.objects.filter(
        Q(state=IndexJob.State.PENDING) | Q(state=IndexJob.State.LEASED, lease_until__lte=now),
    )
    if connection.features.has_select_for_update_skip_locked:
        eligible = eligible.select_for_update(skip_locked=True)
    job = eligible.order_by("pk").first()
    if job is None:
        return None
    job.state = IndexJob.State.LEASED
    job.lease_until = now + timedelta(seconds=30)
    job.lease_token = uuid4()
    job.lease_worker = worker_id
    job.save(update_fields=["state", "lease_until", "lease_token", "lease_worker"])
    return job


def _extract_document(item, document_format):
    if document_format == "text":
        with storage.open_blob(item.blob) as source:
            data = source.read(MAX_TEXT_BYTES + 1)
        if len(data) > MAX_TEXT_BYTES:
            raise ValueError("Extracted content is too large")
        return data.decode("utf-8-sig").replace("\x00", " ")
    with storage.materialized_blob(item.blob) as path:
        result = subprocess.run(
            [sys.executable, "-m", "workspace.extract_text", document_format, path],
            cwd=Path(__file__).resolve().parent.parent,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=20,
        )
    return result.stdout.decode("utf-8")


def index_one(worker_id=None):
    job = _claim_job(worker_id)
    if job is None:
        return False
    current = Item.objects.filter(pk=job.item_id, revision=job.revision).first()
    if current is None:
        return True
    owned = IndexJob.objects.filter(pk=job.pk, lease_token=job.lease_token, revision=F("item__revision"))
    released = {"lease_token": None, "lease_until": None, "lease_worker": None}
    try:
        document = _extract_document(current, job.document_format)
        vector = SearchVector(Value(document), config="simple") if connection.vendor == "postgresql" else None
        with transaction.atomic():
            owned.update(state=IndexJob.State.READY, document=document, vector=vector,
                         finished_at=timezone.now(), failure_reason="", **released)
        return True
    except OperationalError:
        # The job can be reclaimed when its lease expires after a database disconnect.
        raise
    except subprocess.TimeoutExpired:
        reason = "Text extraction timed out."
    except (subprocess.SubprocessError, ValueError):
        reason = "The document text could not be extracted."
    except OSError:
        reason = "The file could not be read."
    except DatabaseError:
        reason = "The document text could not be saved to the search index."
    owned.update(state=IndexJob.State.FAILED, finished_at=timezone.now(), failure_reason=reason, **released)
    return True


class SearchForm(forms.Form):
    q = forms.CharField(label="Keywords", required=False, max_length=256)
    mode = forms.ChoiceField(label="Match", required=False, choices=[
        ("", "Filename and contents"), ("name", "Start of filename"), ("name_contains", "Anywhere in filename"),
    ])
    folder = forms.UUIDField(required=False, widget=forms.HiddenInput)
    type = forms.CharField(label="File type", required=False, max_length=120)
    min_size = forms.IntegerField(label="Minimum size (bytes)", required=False, min_value=0, max_value=2**63 - 1)
    max_size = forms.IntegerField(label="Maximum size (bytes)", required=False, min_value=0, max_value=2**63 - 1)

    def clean(self):
        data = super().clean()
        minimum, maximum = data.get("min_size"), data.get("max_size")
        if minimum is not None and maximum is not None and minimum > maximum:
            self.add_error("max_size", "Enter a maximum at least as large as the minimum.")
        return data


def _body_matches(jobs, words):
    if connection.vendor == "postgresql":
        query = SearchQuery(words, config="simple")
        excerpt = SearchHeadline("document", query, config="simple", start_sel="", stop_sel="", min_words=6, max_words=24)
        return jobs.filter(vector=query).annotate(excerpt=Substr(excerpt, 1, 240))

    # shortcut: SQLite uses a literal word match, use PostgreSQL for full-text search behavior.
    tokens = re.findall(r"\w+", words)
    if not tokens:
        return jobs.none().annotate(excerpt=Value(""))
    for token in tokens:
        jobs = jobs.filter(document__iregex=rf"\b{re.escape(token)}\b")
    start = Greatest(StrIndex(Lower("document"), Value(tokens[0].lower())) - 48, Value(1))
    return jobs.annotate(excerpt=Substr("document", start, 240))


def search_folder(member, form):
    if folder_id := form.cleaned_data["folder"]:
        folder = get_object_or_404(Item, pk=folder_id, kind="folder")
        if folder.parent_id and access.member_access(member, folder) == "deny":
            raise Http404
        return folder
    return None


def results_for(member, form, requested_page=None, *, cursor=None, folder=None, include_folders=False):
    values = form.cleaned_data
    include_folders = include_folders and values["q"] and not (
        values["type"] or values["min_size"] is not None or values["max_size"] is not None
    )
    query = Item.objects.filter(parent__isnull=False) if include_folders else Item.objects.filter(kind="file")
    ordering = ["name", "id"]
    current = IndexJob.objects.filter(item=OuterRef("pk"), revision=OuterRef("revision"))
    query = query.annotate(index_status=Subquery(current.values("state")[:1]))
    if folder:
        query = query.filter(parent_id__in=catalog.subtree_ids(folder, folders_only=True))
    words = values["q"]
    if words and values["mode"]:
        if values["mode"] == "name":
            query = query.alias(folded_name=Lower("name")).filter(folded_name__startswith=Lower(Value(words)))
        else:
            query = query.filter(name__icontains=words)
        query = query.annotate(snippet=Value(None, output_field=TextField()))
    elif words:
        matches = _body_matches(
            IndexJob.objects.filter(state=IndexJob.State.READY, revision=F("item__revision")), words,
        )
        excerpt = matches.filter(item=OuterRef("pk"), revision=OuterRef("revision"))
        query = query.filter(Q(name__icontains=words) | Q(pk__in=matches.values("item_id")))
        query = query.annotate(snippet=Subquery(excerpt.values("excerpt")[:1]), filename_priority=Case(
            When(name__iexact=words, then=Value(0)),
            When(name__icontains=words, then=Value(1)),
            default=Value(2),
        ))
        ordering.insert(0, "filename_priority")
    else:
        query = query.annotate(snippet=Value(None, output_field=TextField()))
    if file_type := values["type"]:
        if "/" in file_type:
            query = query.filter(media_type__iexact=file_type)
        else:
            query = query.filter(name__iendswith="." + file_type.lstrip("."))
    if values["min_size"] is not None:
        query = query.filter(size__gte=values["min_size"])
    if values["max_size"] is not None:
        query = query.filter(size__lte=values["max_size"])

    if cursor is None:
        authorized = access.readable_search_files(member, query).order_by(*ordering)
        page = Paginator(authorized, 50).get_page(requested_page)
        items = list(page)
    else:
        scope = {**values, "folder": str(folder.pk) if folder else None}
        cursor_scope = ["search", scope, "workspace"] if include_folders else ["search", scope]
        page = cursor_page(query, ordering, 50, cursor, member=member, scope=cursor_scope,
                           authorize=access.readable_search_files)
        items = page.items
    paths = access.visible_paths(member, items)
    results = [
        {
            "id": item.pk,
            "name": item.name,
            "path": paths[item.pk],
            "media_type": item.media_type,
            "size": item.size,
            "snippet": item.snippet,
            "index_status": item.index_status,
        }
        for item in items if item.pk in paths
    ]
    return page, results


def workspace_results(member, form, cursor, folder, requested_page=None):
    page, results = results_for(member, form, requested_page, cursor=cursor, folder=folder, include_folders=True)
    items = {item.pk: item for item in (page.items if cursor is not None else page)}
    home = reverse("workspace")
    root_id = catalog.root_folder().pk
    for result in results:
        item = items[result["id"]]
        path = result["path"]
        if item.kind == "folder":
            location = f"{home}?folder={item.pk}"
        else:
            if path:
                parent = f"folder={path[-1]['id']}&"
            else:
                # A directly shared file may have an unreadable parent.
                parent = "" if item.parent_id == root_id else "shared=1&"
            location = f"{home}?{parent}focus={item.pk}#selected-file"
        result.update(kind=item.kind, location=location, updated_at=item.updated_at)
    return page, results


@login_required
def search_page(request):
    from .views import workspace

    return workspace(request, legacy_search=True)


@login_required
def search_api(request):
    form = SearchForm(request.GET)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    folder = search_folder(request.user, form)
    if "cursor" in request.GET:
        try:
            page, results = results_for(request.user, form, cursor=request.GET["cursor"], folder=folder)
        except BadRequest as error:
            return JsonResponse({"error": str(error)}, status=400)
        return JsonResponse({"results": results, "previous_cursor": page.previous, "next_cursor": page.next})
    page, results = results_for(request.user, form, request.GET.get("page"), folder=folder)
    return JsonResponse({"results": results, "page": page.number, "total": page.paginator.count})
