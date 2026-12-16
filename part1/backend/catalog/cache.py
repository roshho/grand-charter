from collections import OrderedDict
from concurrent.futures import Future
from secrets import token_bytes
from threading import Lock
from time import monotonic

from ..common import connection_key, json_bytes


class CatalogCache:
    def __init__(self, load, *, ttl=45, max_entries=16, max_bytes=32 * 1024 * 1024, clock=monotonic):
        self.load = load
        self.ttl = ttl
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.clock = clock
        self.secret = token_bytes(32)
        self.entries = OrderedDict()
        self.pending = {}
        self.bytes = 0
        self.lock = Lock()

    def capture(self, connection, *, refresh=False):
        if not isinstance(connection, str):
            return self.load(connection)
        key = connection_key(self.secret, connection)
        with self.lock:
            pending = self.pending.get(key)
            if pending is None:
                entry = self.entries.pop(key, None)
                if entry:
                    value, size, expiry = entry
                    if not refresh and expiry > self.clock():
                        self.entries[key] = entry
                        return value
                    self.bytes -= size
                future = self.pending[key] = Future()
        if pending is not None:
            return pending.result()
        try:
            value = self.load(connection)
            size = len(json_bytes(value))
            with self.lock:
                if size <= self.max_bytes:
                    self.entries[key] = (value, size, self.clock() + self.ttl)
                    self.bytes += size
                    while len(self.entries) > self.max_entries or self.bytes > self.max_bytes:
                        self.bytes -= self.entries.popitem(last=False)[1][1]
            future.set_result(value)
            return value
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self.lock:
                del self.pending[key]
