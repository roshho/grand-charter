from ..common import InputError, json_bytes
from ..postgres import read_transaction

RESULT_ROWS = 100
RESULT_BYTES = 512 * 1024


def query_preview(columns, source_rows):
    preview = {"columns": columns, "rows": [], "limited": True, "limitReason": "bytes"}
    size = len(json_bytes(preview)) + 1
    if size > RESULT_BYTES:
        raise InputError("Select fewer columns to preview this query.")
    for source in source_rows[:RESULT_ROWS]:
        row = [value[:4096] + "…" if value is not None and len(value) > 4096 else value for value in source]
        size += len(json_bytes(row)) + bool(preview["rows"])
        if size > RESULT_BYTES:
            return preview
        preview["rows"].append(row)
    del preview["limitReason"]
    preview["limited"] = len(source_rows) > RESULT_ROWS
    return preview


def run_select(connection, source):
    if not isinstance(source, str) or not source.strip() or len(source) > 20_000:
        raise InputError("Enter a query of up to 20,000 characters.")
    query = source.strip().removesuffix(";")
    with read_transaction(connection) as client:
        # Force the extended protocol so PostgreSQL accepts exactly one DECLARE statement.
        client.execute(f"DECLARE explorer_result NO SCROLL CURSOR FOR {query}", prepare=True)
        with client.execute(f"FETCH FORWARD {RESULT_ROWS + 1} FROM explorer_result") as cursor:
            result = cursor.pgresult
            columns = [column.name for column in cursor.description]
            # Read libpq's text representation, including types without a Python codec.
            rows = [[_text(result.get_value(row, col)) for col in range(result.nfields)]
                    for row in range(result.ntuples)]
    return query_preview(columns, rows)


def _text(value):
    return value.decode("utf-8") if value is not None else None
