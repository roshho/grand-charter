import mimetypes
from pathlib import PurePath
from uuid import uuid4

from django.core.exceptions import BadRequest, PermissionDenied
from django.db import connection, transaction
from django.db.models.expressions import RawSQL
from django.shortcuts import get_object_or_404

from . import access
from .guest_access import move_exposes
from .models import FileVersion, Item, MoveEvent


class NameConflict(Exception):
    pass


class StaleRevision(Exception):
    pass


class GuestExposure(Exception):
    pass


def root_folder():
    return Item.objects.get(name="Workspace", parent=None, kind="folder")


def lock_workspace():
    return Item.objects.select_for_update().get(name="Workspace", parent=None, kind="folder")


def lock_item_for_write(item_id, kind):
    if connection.features.has_select_for_no_key_update:
        # KEY SHARE coordinates with workspace-wide mutations and permits foreign-key checks.
        # NO KEY UPDATE serializes writes to this destination, including when it is the root.
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT id FROM workspace_item
                WHERE parent_id IS NULL AND kind = 'folder' AND name = 'Workspace'
                FOR KEY SHARE
            """)
            if cursor.fetchone() is None:
                raise Item.DoesNotExist("Workspace root is missing.")
        items = Item.objects.select_for_update(no_key=True)
    else:
        lock_workspace()
        items = Item.objects.all()
    return get_object_or_404(items, pk=item_id, kind=kind)


def folder_by_id(folder_id):
    return get_object_or_404(Item, pk=folder_id, kind="folder")


def valid_name(value):
    if (not isinstance(value, str) or not value.strip() or value in {".", ".."}
            or len(value) > 240 or any(char in "/\\"
            or ord(char) < 32 or ord(char) == 127 for char in value)):
        raise BadRequest("Choose a valid file or folder name.")
    return value


@transaction.atomic
def create_folder(member, parent_id, name):
    name = valid_name(name)
    parent = lock_item_for_write(parent_id, "folder")
    access.require_write(member, parent)
    if parent.children.filter(name=name).exists():
        raise NameConflict
    return Item.objects.create(parent=parent, kind="folder", name=name)


def available_name(folder, name, keep_both, kind, exclude=None, reserved=()):
    siblings = folder.children.exclude(pk=exclude) if exclude else folder.children.all()
    if name not in reserved and not siblings.filter(name=name).exists():
        return name
    if not keep_both:
        raise NameConflict
    suffix = PurePath(name).suffix if kind == "file" else ""
    stem = name[:-len(suffix)] if suffix else name
    if len(suffix) > 200:
        stem, suffix = name, ""
    number = 1
    while True:
        tail = f" ({number}){suffix}"
        candidate = stem[:240 - len(tail)] + tail
        if candidate not in reserved and not siblings.filter(name=candidate).exists():
            return candidate
        number += 1


def activate_version(member, item, *, blob, size, media_type):
    item.blob = blob
    item.revision = uuid4()
    item.size = size
    item.media_type = media_type
    item.save()
    FileVersion.objects.create(item=item, revision=item.revision, blob=blob, size=size,
                               media_type=media_type, editor=member, created_at=item.updated_at)
    from .search import enqueue

    enqueue(item)
    return item


def publish_blob(member, item, *, blob, size, media_type=None):
    media_type = media_type or item.media_type or mimetypes.guess_type(item.name)[0] or "application/octet-stream"
    return activate_version(member, item, blob=blob, size=size, media_type=media_type)


def publish(member, item, staged, *, media_type=None):
    return publish_blob(member, item, blob=staged.install(), size=staged.size, media_type=media_type)


@transaction.atomic
def publish_edit(member, file_id, expected_revision, staged, *, media_type=None):
    item = lock_item_for_write(file_id, "file")
    access.require_write(member, item)
    if str(item.revision) != str(expected_revision):
        raise StaleRevision
    return publish(member, item, staged, media_type=media_type)


@transaction.atomic
def restore_version(member, file_id, revision, expected_revision):
    item = lock_item_for_write(file_id, "file")
    access.require_write(member, item)
    if item.revision != expected_revision:
        raise StaleRevision
    version = get_object_or_404(item.versions, revision=revision)
    if item.revision == version.revision:
        return item
    return activate_version(member, item, blob=version.blob, size=version.size, media_type=version.media_type)


def subtree_ids(item, *, folders_only=False):
    prepared_id = Item._meta.pk.get_db_prep_value(item.pk, connection)
    kind_filter = "WHERE item.kind = 'folder'" if folders_only else ""
    return RawSQL(f"""
        WITH RECURSIVE tree(id) AS (
            SELECT id FROM workspace_item WHERE id = %s
            UNION ALL
            SELECT item.id FROM workspace_item item JOIN tree ON item.parent_id = tree.id
            {kind_filter}
        )
        SELECT id FROM tree
    """, (prepared_id,))


def descendants(item):
    return Item.objects.filter(pk__in=subtree_ids(item))


def changeable_item(member, item_id):
    item = get_object_or_404(Item.objects.select_related("parent"), pk=item_id)
    if not item.parent:
        raise PermissionDenied
    access.require_write(member, item, item.parent)
    return item


@transaction.atomic
def rename(member, item_id, name, choice):
    name = valid_name(name)
    lock_workspace()
    item = changeable_item(member, item_id)
    if choice == "skip":
        return None
    item.name = available_name(item.parent, name, choice == "keep", item.kind, exclude=item.pk)
    item.save(update_fields=["name", "updated_at"])
    return item


@transaction.atomic
def move(member, item_id, folder_id, choice, guest_exposure_accepted):
    lock_workspace()
    item = changeable_item(member, item_id)
    destination = folder_by_id(folder_id)
    access.require_write(member, destination)
    if choice == "skip":
        return None
    if item.parent_id == destination.pk:
        return item
    if item.kind == "folder" and any(ancestor.pk == item.pk for ancestor in destination.lineage()):
        raise BadRequest("A folder cannot move inside itself or one of its descendants.")
    name = available_name(destination, item.name, choice == "keep", item.kind)
    if not guest_exposure_accepted and move_exposes(item, destination):
        raise GuestExposure
    source_id = item.parent_id
    item.parent = destination
    item.name = name
    item.save(update_fields=["parent", "name", "updated_at"])
    MoveEvent.objects.create(actor_id=member.pk, actor=member.get_username(), item_id=item.pk,
                             source_id=source_id, destination_id=destination.pk)
    return item


@transaction.atomic
def delete(member, item_id):
    lock_workspace()
    item = changeable_item(member, item_id)
    affected = descendants(item)
    if affected.exclude(pk__in=access.writable_items(member, affected).values("pk")).exists():
        raise PermissionDenied
    parent_id = item.parent_id
    item.delete()
    return parent_id
