from pathlib import Path
from time import monotonic

import psycopg
from psycopg import sql

from ..common import InputError
from ..postgres import read_transaction

TABLES = Path(__file__).with_name("table-cleanup.sql").read_text()
BATCH_SIZE = 25
MERGE_LIMIT = 8
SCAN_SECONDS = 5


def scan_table_cleanup(connection, schema="", offset=0):
    if not isinstance(schema, str) or len(schema) > 63 or "\0" in schema:
        raise InputError("Choose a valid schema to scan.")
    if type(offset) is not int or not 0 <= offset <= 2_147_483_647:
        raise InputError("Choose a valid batch of tables to scan.")

    empty, unavailable = [], 0
    processed = 0
    with read_transaction(connection) as client:
        result = client.execute(TABLES, [schema, BATCH_SIZE, offset, MERGE_LIMIT + 1]).fetchone()
        batch, matching = result["batch"], result["matching"]
        # PostgreSQL raises an error if a policy would hide rows from this role.
        client.execute("SET LOCAL row_security = off")
        deadline = monotonic() + SCAN_SECONDS
        for table in batch:
            remaining = int((deadline - monotonic()) * 1000)
            if remaining <= 0:
                break
            processed += 1
            name = sql.Identifier(table["schema"], table["name"])
            probe = sql.SQL("SELECT 1 FROM ONLY {} LIMIT 1").format(name)
            try:
                with client.transaction():
                    client.execute("SELECT set_config('statement_timeout', $1, true)", [f"{min(500, remaining)}ms"])
                    has_rows = client.execute(probe).fetchone() is not None
                    # A name can be reused by concurrent DDL after the catalog query.
                    current = client.execute("SELECT to_regclass($1)::oid AS oid", [name.as_string(client)]).fetchone()
                    if current["oid"] != table["oid"]:
                        unavailable += 1
                    elif not has_rows:
                        empty.append(dict(schema=table["schema"], name=table["name"]))
            except (psycopg.errors.QueryCanceled, psycopg.errors.InsufficientPrivilege,
                    psycopg.errors.UndefinedTable, psycopg.errors.InvalidSchemaName):
                unavailable += 1

    total = batch[0]["total"] if batch else 0
    next_offset = offset + processed
    merges = [dict(objects=[dict(schema=group["schema"], name=name) for name in group["names"]],
                   tableCount=group["tableCount"], columns=group["columns"], columnCount=group["columnCount"])
              for group in matching[:MERGE_LIMIT]]
    return dict(empty=empty, merges=merges, moreMerges=len(matching) > MERGE_LIMIT,
                checked=processed - unavailable, unavailable=unavailable, total=total,
                nextOffset=next_offset if next_offset < total else None)
