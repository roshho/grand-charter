import json
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

import psycopg
from psycopg import sql
from psycopg.rows import tuple_row

from ..common import InputError
from ..postgres import read_transaction
from .review import review_schema
from .shapes import infer_shape

CATALOG_SQL = Path(__file__).with_name("schema.sql").read_text()
SAMPLE_ROWS = 25
SAMPLE_BYTES = 16_384
SAMPLE_BUDGET = 8
SAMPLE_KINDS = {"table", "partitioned table", "materialized view"}
UNSPECIFIED = object()

JSON_COLUMNS = """
    SELECT n.nspname AS schema, c.relname AS name,
      jsonb_agg(jsonb_build_object('name', a.attname, 'typeSchema', 'pg_catalog',
        'typeName', t.typname) ORDER BY a.attnum) AS columns
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_type t ON t.oid = a.atttypid
    WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p', 'm')
      AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
      AND t.typnamespace = 'pg_catalog'::regnamespace AND t.typname IN ('json', 'jsonb')
      AND ($1::text IS NULL OR n.nspname = $1)
      AND ($2::text IS NULL OR c.relname = $2)
    GROUP BY n.nspname, c.relname
    ORDER BY n.nspname, c.relname
"""


def discover_interfaces(client, relations):
    deadline = monotonic() + SAMPLE_BUDGET
    interfaces, coverage = [], []
    client.execute("SET LOCAL statement_timeout = '750ms'")
    for relation in relations:
        columns = [column for column in relation["columns"]
                   if column["typeSchema"] == "pg_catalog" and column["typeName"] in ("json", "jsonb")]
        if not columns:
            continue
        origin = dict(schema=relation["schema"], table=relation["name"])
        if monotonic() >= deadline:
            coverage.append(dict(origin, status="time budget reached"))
            continue
        fields = [
            sql.SQL("CASE WHEN octet_length({name}::text) <= {limit} THEN {name}::text END")
            .format(name=sql.Identifier(column["name"]), limit=sql.Literal(SAMPLE_BYTES))
            for column in columns
        ]
        query = sql.SQL("SELECT {} FROM {} LIMIT $1").format(
            sql.SQL(", ").join(fields), sql.Identifier(origin["schema"], origin["table"]))
        try:
            with client.transaction(), client.cursor(row_factory=tuple_row) as cursor:
                rows = cursor.execute(query, [SAMPLE_ROWS]).fetchall()
        except psycopg.Error:
            coverage.append(dict(origin, status="sample unavailable"))
            continue
        for index, column in enumerate(columns):
            values = []
            for row in rows:
                if row[index] is not None:
                    try:
                        values.append(json.loads(row[index], parse_int=float))
                    except RecursionError:
                        # Skip values nested beyond the Python decoder's limit.
                        continue
            if values:
                interfaces.append(dict(origin, column=column["name"], source="observed JSON",
                                       samples=len(values), variants=infer_shape(values)))
            else:
                coverage.append(dict(origin, column=column["name"], status="no eligible values in sample"))
    return interfaces, coverage


def extract_schema(connection, *, include_interfaces=True):
    with read_transaction(connection, reuse=not include_interfaces) as client:
        result = client.execute(CATALOG_SQL).fetchone()
        snapshot = result["snapshot"]
        databases = client.execute("""
            SELECT datname FROM pg_database
            WHERE datallowconn AND NOT datistemplate AND has_database_privilege(oid, 'CONNECT')
            ORDER BY datname
        """).fetchall()
        relations = (relation for relation in snapshot["relations"] if relation["kind"] in SAMPLE_KINDS)
        interfaces, coverage = discover_interfaces(client, relations) if include_interfaces else ([], [])
        snapshot.update(interfaces=interfaces, interfaceCoverage=coverage,
                        cleanupReview=review_schema(snapshot, result["matching_indexes"]))
    return {"snapshot": snapshot, "databases": [row["datname"] for row in databases]}


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 63 and "\0" not in value


def sample_interfaces(connection, scope=UNSPECIFIED):
    if scope is UNSPECIFIED:
        scope = {}
    elif (not isinstance(scope, dict) or not _identifier(scope.get("schema"))
          or ("table" in scope and not _identifier(scope["table"]))):
        raise InputError("Choose a valid schema or table to sample.")
    with read_transaction(connection) as client:
        rows = client.execute(JSON_COLUMNS, [scope.get("schema"), scope.get("table")]).fetchall()
        interfaces, coverage = discover_interfaces(client, rows)
    return dict(interfaces=interfaces, interfaceCoverage=coverage,
                interfacesSampledAt=datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"))
