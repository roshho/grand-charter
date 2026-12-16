import os
import re
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from threading import Lock, Timer
from time import monotonic
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from .common import InputError, connection_key
from .read_limit import ReadLimit

RDS_CA_URL = "https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem"
READS = ReadLimit()
IDLE_SECONDS = 10
LIFETIME_SECONDS = 30
MAX_IDLE = 8
_idle = OrderedDict()
_idle_lock = Lock()
_secret = token_bytes(32)
_rds_lock = Lock()
_rds_directory = None


def parse_connection(connection):
    try:
        if not isinstance(connection, str) or "#" in connection:
            raise ValueError
        url = urlsplit(connection)
        if url.scheme not in ("postgres", "postgresql") or not url.hostname or not url.username or not url.path[1:]:
            raise ValueError
        credentials = (url.username, url.password or "", url.path[1:])
        if any(re.search(r"%(?![0-9a-fA-F]{2})", value) for value in credentials):
            raise ValueError
        user, password, dbname = (unquote(value, errors="strict") for value in credentials)
        # libpq interprets commas as a list of servers and paths as Unix sockets.
        if any(char in url.hostname for char in ",/%\\\0") or any("\0" in value for value in (user, password, dbname)):
            raise ValueError
        return dict(host=url.hostname.lower(), port=url.port if url.port is not None else 5432,
                    user=user, password=password, dbname=dbname)
    except ValueError:
        raise InputError("Enter a PostgreSQL URL with a host, username, and database name.") from None


def rds_root_certificate():
    global _rds_directory
    with _rds_lock:
        if _rds_directory is None:
            with urlopen(RDS_CA_URL, timeout=5) as response:
                bundle = response.read()
            directory = TemporaryDirectory(prefix="schema-explorer-")
            Path(directory.name, "rds.pem").write_bytes(bundle)
            _rds_directory = directory
        return str(Path(_rds_directory.name, "rds.pem"))


def connect(source):
    host = source["host"]
    tls = {"sslmode": "disable"}
    if host not in ("localhost", "127.0.0.1", "::1"):
        root = os.environ.get("PGSSLROOTCERT")
        if not root:
            root = rds_root_certificate() if host.endswith(".rds.amazonaws.com") else "system"
        tls = {"sslmode": "verify-full", "sslrootcert": root}
    options = {**source, **tls, "gssencmode": "disable", "hostaddr": "", "passfile": os.devnull,
               "application_name": "schema-explorer", "connect_timeout": 5,
               "client_encoding": "UTF8", "keepalives": 1,
               "options": "-c statement_timeout=10000 -c idle_in_transaction_session_timeout=15000"}
    # A single conninfo string preserves escaped credentials and treats the database name literally.
    return psycopg.connect(make_conninfo(**options), autocommit=True,
                           row_factory=dict_row, cursor_factory=psycopg.RawCursor)


def _take(key):
    with _idle_lock:
        entry = _idle.pop(key, None)
        if entry:
            client, expiry, timer = entry
            timer.cancel()
            if not client.closed and expiry > monotonic():
                return client, expiry
            client.close()
    return None


def _keep(key, client, expiry):
    def expire():
        with _idle_lock:
            entry = _idle.get(key)
            if entry and entry[2] is timer:
                _idle.pop(key)[0].close()

    timer = Timer(min(IDLE_SECONDS, max(0, expiry - monotonic())), expire)
    timer.daemon = True
    with _idle_lock:
        previous = _idle.pop(key, None)
        if len(_idle) == MAX_IDLE:
            previous = _idle.popitem(last=False)[1]
        if previous:
            previous[2].cancel()
            previous[0].close()
        _idle[key] = (client, expiry, timer)
        timer.start()


@contextmanager
def read_transaction(connection, *, reuse=False):
    source = parse_connection(connection)
    key = connection_key(_secret, connection) if reuse and os.environ.get("EXPLORER_REUSE_CONNECTIONS") == "1" else None
    with READS.acquire((source["host"], source["port"])):
        client, expiry = (_take(key) if key else None) or (connect(source), monotonic() + LIFETIME_SECONDS)
        reusable = False
        try:
            with client.transaction(force_rollback=True):
                client.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                client.execute("SET LOCAL search_path = pg_catalog")
                yield client
            reusable = key and not client.closed and expiry > monotonic()
        finally:
            if reusable:
                _keep(key, client, expiry)
            else:
                client.close()
