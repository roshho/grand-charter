import json
from dataclasses import dataclass
from uuid import UUID

from django.core import signing
from django.core.exceptions import BadRequest
from django.db import connections
from django.db.models import F, Field, Func, Q, Value
from django.db.models.lookups import GreaterThan, GreaterThanOrEqual, LessThan
from django.utils.crypto import salted_hmac


@dataclass
class CursorPage:
    items: list
    previous: str | None
    next: str | None


def _seek(queryset, fields, values, backwards, inclusive=False):
    if connections[queryset.db].vendor == "postgresql":
        # A row comparison can become a range condition on a matching composite index.
        left = Func(*(F(field) for field in fields), function="", output_field=Field())
        right = Func(*(Value(value) for value in values), function="", output_field=Field())
        compare = LessThan if backwards else GreaterThanOrEqual if inclusive else GreaterThan
        return queryset.filter(compare(left, right))

    comparison = "lt" if backwards else "gt"
    prefix = Q()
    boundary = Q()
    for field, value in zip(fields, values):
        boundary |= prefix & Q(**{f"{field}__{comparison}": value})
        prefix &= Q(**{field: value})
    return queryset.filter(boundary | prefix if inclusive else boundary)


def cursor_page(queryset, fields, size, token, *, member, scope, authorize=None, anchor=None):
    scope_hash = salted_hmac("workspace.cursor.scope", json.dumps([str(member.pk), scope]), algorithm="sha256")
    salt = f"workspace.cursor.v1.{scope_hash.hexdigest()}"
    backwards = False
    earlier = False
    if token:
        try:
            direction, *values = signing.loads(token, salt=salt, max_age=86400)
        except signing.BadSignature as error:
            raise BadRequest("This page link is invalid or has expired.") from error
        backwards = direction == "before"
        values[-1] = UUID(values[-1])
        queryset = _seek(queryset, fields, values, backwards)
    elif anchor is not None:
        values = [getattr(anchor, field) for field in fields]
        earlier = _seek(queryset, fields, values, backwards=True).exists()
        queryset = _seek(queryset, fields, values, backwards=False, inclusive=True)

    if authorize:
        queryset = authorize(member, queryset)
    order = [f"-{field}" for field in fields] if backwards else fields
    items = list(queryset.order_by(*order)[:size + 1])
    more = len(items) > size
    items = items[:size]
    if backwards:
        items.reverse()

    def link(item, direction):
        values = [getattr(item, field) for field in fields]
        values[-1] = str(values[-1])
        return signing.dumps([direction, *values], salt=salt)

    return CursorPage(
        items,
        link(items[0], "before") if items and (more if backwards else token or earlier) else None,
        link(items[-1], "after") if items and (token if backwards else more) else None,
    )
