import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchVector
from django.core.paginator import Paginator
from django.db import DatabaseError, OperationalError, connection, transaction
from django.db.models import F, OuterRef, Q, Subquery, TextField, Value
from django.db.models.functions import Greatest, Lower, StrIndex, Substr
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone

from . import access, storage
from .extract_text import MAX_TEXT_BYTES
from .models import Item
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
    with storage.open_blob(item.blob) as source:
        if document_format == "text":
            data = source.read(MAX_TEXT_BYTES + 1)
            if len(data) > MAX_TEXT_BYTES:
                raise ValueError("Extracted content is too large")
            return data.decode("utf-8-sig").replace("\x00", " ")
        result = subprocess.run(
            [sys.executable, "-m", "workspace.extract_text", document_format, source.name],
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


def results_for(member, form, requested_page):
    query = Item.objects.filter(kind="file")
    values = form.cleaned_data
    current = IndexJob.objects.filter(item=OuterRef("pk"), revision=OuterRef("revision"))
    query = query.annotate(index_status=Subquery(current.values("state")[:1]))
    if words := values["q"]:
        matches = _body_matches(
            IndexJob.objects.filter(state=IndexJob.State.READY, revision=F("item__revision")), words,
        )
        excerpt = matches.filter(item=OuterRef("pk"), revision=OuterRef("revision"))
        query = query.filter(Q(name__icontains=words) | Q(pk__in=matches.values("item_id")))
        query = query.annotate(snippet=Subquery(excerpt.values("excerpt")[:1]))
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

    authorized = access.readable_items(member, query).order_by("name", "id")
    page = Paginator(authorized, 50).get_page(requested_page)
    items = list(page)
    paths = access.visible_paths(member, items)
    return page, [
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


@login_required
def search_page(request):
    form = SearchForm(request.GET)
    context = {"form": form}
    if form.is_valid():
        context["page"], context["results"] = results_for(request.user, form, request.GET.get("page"))
    return render(request, "workspace/search.html", context)


@login_required
def search_api(request):
    form = SearchForm(request.GET)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    page, results = results_for(request.user, form, request.GET.get("page"))
    return JsonResponse({"results": results, "page": page.number, "total": page.paginator.count})
