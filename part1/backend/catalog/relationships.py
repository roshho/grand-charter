from pathlib import Path
from time import monotonic

import psycopg
from psycopg import sql

from ..common import InputError
from ..postgres import read_transaction

CANDIDATES = Path(__file__).with_name("join-candidates.sql").read_text()
CANDIDATE_LIMIT = 10
EDGE_LIMIT = 16
ROW_LIMIT = 250

FOREIGN_KEYS = """
  SELECT c.conname AS name, c.convalidated AS validated,
    jsonb_build_object('schema', sn.nspname, 'name', s.relname) AS source,
    jsonb_build_object('schema', tn.nspname, 'name', t.relname) AS target,
    EXISTS (
      SELECT 1 FROM pg_index i
      WHERE i.indrelid = c.conrelid AND i.indisunique AND i.indisvalid AND i.indisready
        AND i.indislive AND i.indpred IS NULL AND i.indexprs IS NULL
        AND NOT EXISTS (
          SELECT 1 FROM unnest(i.indkey) WITH ORDINALITY AS k(attnum, position)
          WHERE k.position <= i.indnkeyatts AND NOT (k.attnum = ANY(c.conkey))
        )
    ) AS "uniqueSource",
    ARRAY(SELECT a.attname::text FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, position)
      JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum ORDER BY k.position) AS columns,
    ARRAY(SELECT a.attname::text FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, position)
      JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum ORDER BY k.position) AS "targetColumns",
    (
      SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object('schema', pn.nspname, 'name', p.relname)), '[]')
      FROM pg_constraint sibling
      JOIN pg_class p ON p.oid = sibling.confrelid JOIN pg_namespace pn ON pn.oid = p.relnamespace
      WHERE sibling.conrelid = c.conrelid AND sibling.contype = 'f'
        AND sibling.confrelid NOT IN (c.confrelid, c.conrelid)
    ) AS "otherTargets"
  FROM pg_constraint c
  JOIN pg_class s ON s.oid = c.conrelid JOIN pg_namespace sn ON sn.oid = s.relnamespace
  JOIN pg_class t ON t.oid = c.confrelid JOIN pg_namespace tn ON tn.oid = t.relnamespace
  WHERE c.contype = 'f' AND (c.conrelid = $1 OR c.confrelid = $1)
    AND (c.conparentid = 0 OR c.conrelid = $1)
  ORDER BY sn.nspname, s.relname, c.conname
  LIMIT $2
"""

FIND_TABLE = """
    SELECT c.oid, n.nspname AS schema, c.relname AS name
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname::text = $1 AND c.relname::text = $2 AND c.relkind IN ('r', 'p')
      AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
"""


def valid_table(relation):
    return isinstance(relation, dict) and all(
        isinstance(relation.get(field), str) and relation[field] for field in ("schema", "name")
    )


def _table(relation):
    return sql.Identifier(relation["schema"], relation["name"])


def _set_timeout(client, milliseconds):
    client.execute("SELECT set_config('statement_timeout', $1, true)", [f"{milliseconds}ms"])


def _check_candidate(client, source, target, deadline):
    remaining = int((deadline - monotonic()) * 1000)
    counts = dict(checkedKeys=None, matchedKeys=None)
    if remaining <= 0:
        return dict(counts, status="skipped")
    try:
        with client.transaction():
            _set_timeout(client, min(remaining, 2000))
            query = sql.SQL("""
                WITH sampled AS MATERIALIZED (
                  SELECT {source_column} AS value FROM {source_table} LIMIT $1
                ), keys AS (SELECT DISTINCT value FROM sampled WHERE value IS NOT NULL)
                SELECT count(*)::int AS "checkedKeys", count(*) FILTER (WHERE EXISTS (
                  SELECT 1 FROM {target_table} AS target
                  WHERE target.{target_column} OPERATOR(pg_catalog.=) keys.value
                ))::int AS "matchedKeys" FROM keys
            """).format(source_column=sql.Identifier(source["column"]), source_table=_table(source),
                        target_column=sql.Identifier(target["column"]), target_table=_table(target))
            counts = client.execute(query, [ROW_LIMIT]).fetchone()
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.QueryCanceled) as error:
        return dict(counts, status="denied" if error.sqlstate == "42501" else "timeout")
    return dict(counts, status="checked" if counts["checkedKeys"] else "no-values")


def suggest_joins(connection, source, schema=""):
    if not valid_table(source) or not isinstance(schema, str) or (schema and schema != source["schema"]):
        raise InputError("Choose a source table in the selected schema.")
    with read_transaction(connection) as client:
        deadline = monotonic() + 10
        _set_timeout(client, 2000)
        table = client.execute(FIND_TABLE, [source["schema"], source["name"]]).fetchone()
        if not table:
            raise InputError("The selected table is no longer available. Analyze the schema again.")
        rows = client.execute(CANDIDATES, [table["oid"], schema, CANDIDATE_LIMIT + 1]).fetchall()
        suggestions = []
        for index, row in enumerate(rows):
            origin = dict(schema=source["schema"], name=source["name"], column=row["source_column"])
            target = dict(schema=row["target_schema"], name=row["target_table"], column=row["target_column"])
            evidence = (dict(status="candidate-limit", checkedKeys=None, matchedKeys=None)
                        if index >= CANDIDATE_LIMIT else _check_candidate(client, origin, target, deadline))
            suggestions.append(dict(source=origin, target=target, **evidence))
    return dict(suggestions=suggestions, limited=len(rows) > CANDIDATE_LIMIT)


def _count_visible(client, relation, deadline):
    remaining = int((deadline - monotonic()) * 1000)
    if remaining < 1:
        return dict(relation, status="skipped")
    try:
        with client.transaction():
            _set_timeout(client, min(500, remaining))
            query = sql.SQL("SELECT count(*)::int AS count FROM (SELECT 1 FROM {} LIMIT $1) AS visible")
            count = client.execute(query.format(_table(relation)), [ROW_LIMIT + 1]).fetchone()["count"]
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.QueryCanceled, psycopg.errors.UndefinedTable) as error:
        return dict(relation, status={"42501": "denied", "57014": "timeout", "42P01": "unavailable"}[error.sqlstate])
    return dict(relation, status="checked", rows=min(count, ROW_LIMIT), capped=count > ROW_LIMIT)


def profile_relationships(connection, focus):
    if not valid_table(focus):
        raise InputError("Choose a table to check its relationships.")
    with read_transaction(connection) as client:
        deadline = monotonic() + 5
        _set_timeout(client, 1500)
        relation = client.execute(FIND_TABLE, [focus["schema"], focus["name"]]).fetchone()
        if not relation:
            raise InputError("That table is unavailable. Analyze the schema again.")
        rows = client.execute(FOREIGN_KEYS, [relation["oid"], EDGE_LIMIT + 1]).fetchall()
        relationships = rows[:EDGE_LIMIT]
        selected = dict(schema=relation["schema"], name=relation["name"])
        neighbors = [edge[side] for edge in relationships for side in ("source", "target")]
        tables = {(table["schema"], table["name"]): table for table in [selected, *neighbors]}
        counts = [_count_visible(client, table, deadline) for table in tables.values()]
    return dict(relationships=relationships, counts=counts, limited=len(rows) > EDGE_LIMIT, rowLimit=ROW_LIMIT)
