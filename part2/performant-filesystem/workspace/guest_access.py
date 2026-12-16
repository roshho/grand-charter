import re
from hashlib import sha256

from django.http import Http404
from django.db import connection
from django.db.models.expressions import RawSQL
from django.shortcuts import get_object_or_404

from .models import Item
from .sharing_models import GuestLink


def ancestry(item):
    return [ancestor.pk for ancestor in item.lineage()]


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

    def descendants(self, folder):
        folder_id = Item._meta.pk.get_db_prep_value(folder.pk, connection)
        exclusions, params = self.link.exclusions.order_by().values("item_id").query.sql_with_params()
        return Item.objects.filter(pk__in=RawSQL(f"""
            WITH RECURSIVE tree(id) AS (
                SELECT id FROM workspace_item WHERE id = %s
                UNION ALL
                SELECT i.id FROM workspace_item i JOIN tree ON i.parent_id = tree.id
                WHERE i.id NOT IN ({exclusions})
            )
            SELECT id FROM tree WHERE id <> %s
        """, (folder_id, *params, folder_id)))
