import hashlib
import json

from django.conf import settings
from django.core.exceptions import BadRequest
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404

from . import access, catalog, object_storage, storage
from .models import Item, Upload, UploadBatch


class PlanConflict(Exception):
    def __init__(self, paths):
        self.paths = paths


class FileTooLarge(BadRequest):
    pass


def require_upload_size(path, size, *, direct=False):
    limit = settings.MAX_UPLOAD_BYTES if direct else min(settings.MAX_UPLOAD_BYTES, settings.STAGING_BUDGET_BYTES)
    if size > limit:
        raise FileTooLarge(f"{path} exceeds the {limit:,}-byte upload limit.")


def plan_data(batch, skipped_roots):
    uploads = list(batch.entries.order_by("path"))
    return {
        "uploads": [
            {"id": entry.pk, "path": entry.path, **({"multipart": True} if uses_multipart(entry) else {})}
            for entry in uploads if not entry.skipped
        ],
        "skipped": sorted(skipped_roots | {entry.path for entry in uploads if entry.skipped}),
    }


def uses_multipart(entry):
    return bool(entry.object_blob) or object_storage.direct_upload(entry.size)


def read_manifest(entries):
    if not isinstance(entries, list) or not entries:
        raise BadRequest("Select files to upload.")
    nodes = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise BadRequest("Invalid upload entry.")
        raw = entry.get("path")
        if not isinstance(raw, str) or len(raw) > 4096 or raw.count("/") >= 128:
            raise BadRequest("Invalid upload path.")
        try:
            raw.encode("utf-8")
        except UnicodeEncodeError as error:
            raise BadRequest("Invalid upload path.") from error
        path = tuple(catalog.valid_name(part) for part in raw.split("/"))
        size = entry.get("size")
        kind = entry.get("kind")
        if path in nodes:
            raise BadRequest("Choose files with distinct relative names.")
        if kind == "folder" and size is None:
            nodes[path] = None
        elif kind == "file" and type(size) is int and 0 <= size < 2**63:
            nodes[path] = size
        else:
            raise BadRequest("Invalid upload entry.")
    for path in list(nodes):
        parent = path[:-1]
        while parent:
            if parent in nodes:
                if nodes[parent] is not None:
                    raise BadRequest("A file cannot also contain other uploads.")
                break
            nodes[parent] = None
            parent = parent[:-1]
    return nodes


@transaction.atomic
def prepare(member, folder_id, batch_key, entries, choices):
    nodes = read_manifest(entries)
    roots = {path[0] for path in nodes}
    if not isinstance(choices, dict) or any(
        name not in roots or choice not in ("keep", "skip") for name, choice in choices.items()
    ):
        raise BadRequest("Invalid conflict choice.")

    manifest = {"/".join(path): size for path, size in nodes.items()}
    signature = hashlib.sha256(json.dumps([str(folder_id), manifest, choices], sort_keys=True).encode()).hexdigest()
    skipped = {name for name, choice in choices.items() if choice == "skip"}
    folder = catalog.lock_item_for_write(folder_id, "folder")
    access.require_write(member, folder)
    batch, created = UploadBatch.objects.get_or_create(member=member, key=batch_key, defaults={"signature": signature})
    if not created:
        if batch.signature != signature:
            raise BadRequest("This upload batch already has a different selection.")
        return plan_data(batch, skipped)

    collisions = set(folder.children.filter(name__in=roots).values_list("name", flat=True))
    unresolved = sorted(collisions - choices.keys())
    if unresolved:
        raise PlanConflict(unresolved)
    for path, size in manifest.items():
        if size is not None and path.split("/", 1)[0] not in skipped:
            require_upload_size(path, size, direct=object_storage.direct_upload(size))
    folders = {(): folder}
    files = []
    reserved = roots - skipped
    for path, size in sorted(nodes.items(), key=lambda pair: (len(pair[0]), pair[0])):
        if path[0] in skipped:
            continue
        parent = folders[path[:-1]]
        name = path[-1]
        if size is not None:
            files.append(Upload(batch=batch, parent=parent, path="/".join(path), name=name, size=size,
                                keep_both=len(path) == 1 and choices.get(name) == "keep"))
        else:
            if len(path) == 1 and name in collisions:
                name = catalog.available_name(folder, name, True, "folder", reserved=reserved - {name})
                reserved.add(name)
            folders[path] = Item(parent=parent, kind="folder", name=name)
    Item.objects.bulk_create([item for path, item in folders.items() if path])
    Upload.objects.bulk_create(files)
    return plan_data(batch, skipped)


def outcome(entry, user):
    if entry.skipped:
        return {"skipped": True}
    if entry.result:
        current = Item.objects.filter(pk=entry.result["id"]).first()
        if current and access.member_access(user, current) == "deny":
            raise Http404
        return entry.result
    return None


def upload_entry(member, upload_id, *, lock=False):
    entries = Upload.objects.select_related("parent")
    if lock:
        entries = entries.select_for_update(of=("self",))
    entry = get_object_or_404(entries, pk=upload_id, batch__member=member)
    access.require_write(member, entry.parent)
    return entry


def lock_publication(member, upload_id, parent_id=None):
    if parent_id is None:
        parent_id = get_object_or_404(
            Upload.objects.values_list("parent_id", flat=True), pk=upload_id, batch__member=member,
        )
    catalog.lock_item_for_write(parent_id, "folder")
    return upload_entry(member, upload_id, lock=True)


def publish_upload(member, entry, choice, serialize, publish):
    keep = entry.keep_both or choice == "keep"
    reserved = set()
    if keep:
        reserved = set(entry.batch.entries.filter(parent=entry.parent, skipped=False)
                       .exclude(pk=entry.pk).values_list("name", flat=True))
    name = catalog.available_name(entry.parent, entry.name, keep, "file", reserved=reserved)
    item = Item(parent=entry.parent, kind="file", name=name)
    publish(item)
    entry.result = serialize(item)
    entry.save(update_fields=["result"])
    return entry.result


def receive(member, upload_id, stream, choice, serialize):
    if choice not in (None, "keep", "skip"):
        raise BadRequest("Invalid conflict choice.")
    entry = upload_entry(member, upload_id)
    if previous := outcome(entry, member):
        return previous
    if entry.object_blob:
        raise BadRequest("Continue using the multipart upload for this file.")
    if choice == "skip":
        with transaction.atomic():
            entry = lock_publication(member, upload_id, entry.parent_id)
            if previous := outcome(entry, member):
                return previous
            if entry.object_blob:
                raise BadRequest("Continue using the multipart upload for this file.")
            entry.skipped = True
            entry.save(update_fields=["skipped"])
            return {"skipped": True}
    require_upload_size(entry.path, entry.size)
    with storage.stage(stream, expected_size=entry.size, upload=True) as staged:
        remote_blob = staged.install() if settings.S3_BUCKET else None
        with transaction.atomic():
            entry = lock_publication(member, upload_id, entry.parent_id)
            if previous := outcome(entry, member):
                return previous
            if entry.object_blob:
                raise BadRequest("Continue using the multipart upload for this file.")

            def publish(item):
                return catalog.publish_blob(member, item, blob=remote_blob or staged.install(), size=staged.size)

            return publish_upload(member, entry, choice, serialize, publish)
