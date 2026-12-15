from django.core.exceptions import PermissionDenied
from django.db import connection
from django.db.models.expressions import RawSQL

from .models import AccessRule, Item


def _access_query(user, candidates):
    sql, params = candidates.order_by().values("pk").query.sql_with_params()
    return f"""
        WITH RECURSIVE ancestry(candidate, item_id, parent_id, access) AS (
            SELECT i.id, i.id, i.parent_id, r.access
            FROM workspace_item i
            LEFT JOIN workspace_accessrule r ON r.item_id = i.id AND r.member_id = %s
            WHERE i.id IN ({sql})
            UNION ALL
            SELECT a.candidate, i.id, i.parent_id, r.access
            FROM ancestry a
            JOIN workspace_item i ON i.id = a.parent_id
            LEFT JOIN workspace_accessrule r ON r.item_id = i.id AND r.member_id = %s
            WHERE a.access IS NULL
        )
    """, (user.pk, *params, user.pk)


def member_access(user, item):
    if not user.is_authenticated:
        return "deny"
    if user.is_superuser:
        return "write"
    sql, params = _access_query(user, Item.objects.filter(pk=item.pk))
    with connection.cursor() as cursor:
        cursor.execute(sql + "SELECT access FROM ancestry WHERE access IS NOT NULL", params)
        row = cursor.fetchone()
    return row[0] if row else "deny"


def _items_with_access(user, queryset, levels):
    if not user.is_authenticated:
        return queryset.none()
    if user.is_superuser:
        return queryset
    sql, params = _access_query(user, queryset)
    placeholders = ", ".join(["%s"] * len(levels))
    return queryset.filter(pk__in=RawSQL(
        sql + f"SELECT candidate FROM ancestry WHERE access IN ({placeholders})", (*params, *levels),
    ))


def readable_items(user, queryset):
    return _items_with_access(user, queryset, ("read", "write"))


def writable_items(user, queryset):
    return _items_with_access(user, queryset, ("write",))


def require_write(user, *items):
    if any(member_access(user, item) != "write" for item in items):
        raise PermissionDenied


def shared_items(user):
    explicit = AccessRule.objects.filter(member=user, access__in=["read", "write"]).values("item_id")
    readable_parents = readable_items(user, Item.objects.filter(kind="folder")).values("pk")
    return Item.objects.filter(pk__in=explicit, parent__parent__isnull=False).exclude(parent_id__in=readable_parents)


def visible_path(user, item):
    path = []
    while item and item.parent_id and member_access(user, item) != "deny":
        path.append({"id": item.id, "name": item.name})
        item = item.parent
    return path[::-1]


def visible_paths(user, items):
    if not items:
        return {}
    seeds = Item.objects.filter(pk__in=[item.pk for item in items]).values("pk")
    sql, params = seeds.query.sql_with_params()
    lineage = Item.objects.filter(pk__in=RawSQL(f"""
        WITH RECURSIVE lineage(id, parent_id) AS (
            SELECT id, parent_id FROM workspace_item WHERE id IN ({sql})
            UNION
            SELECT i.id, i.parent_id FROM workspace_item i JOIN lineage a ON i.id = a.parent_id
        )
        SELECT id FROM lineage
    """, params))
    readable = {item.pk: item for item in readable_items(user, lineage).only("id", "parent_id", "name")}
    paths = {}
    for item in items:
        if item.pk not in readable:
            continue
        path = []
        parent = readable.get(readable[item.pk].parent_id)
        while parent and parent.parent_id:
            path.append({"id": parent.pk, "name": parent.name})
            parent = readable.get(parent.parent_id)
        paths[item.pk] = path[::-1]
    return paths
