from collections import OrderedDict
from io import BytesIO
from threading import Lock

from django.conf import settings

from .storage import open_blob
from .storage_metrics import count


class HotFileCache:
    def __init__(self, max_bytes, max_file_bytes):
        self.max_bytes = max_bytes
        self.max_file_bytes = min(max_file_bytes, max_bytes)
        self.total_bytes = 0
        self.entries = OrderedDict()
        self.recent = OrderedDict()
        self.lock = Lock()

    def open(self, blob, size):
        if not 0 < size <= self.max_file_bytes:
            count("hot_cache_bypasses")
            return open_blob(blob)
        key = (settings.DATA_ROOT, blob)
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                count("hot_cache_hits")
                return BytesIO(self.entries[key])
            seen = key in self.recent
            self.recent[key] = None
            self.recent.move_to_end(key)
            if len(self.recent) > 512:
                self.recent.popitem(last=False)
        count("hot_cache_misses")
        if not seen:
            return open_blob(blob)

        with open_blob(blob) as source:
            content = source.read(size + 1)
        if len(content) != size:
            return open_blob(blob)
        with self.lock:
            self.recent.pop(key, None)
            old = self.entries.pop(key, None)
            if old is not None:
                self.total_bytes -= len(old)
            self.entries[key] = content
            self.total_bytes += size
            while self.total_bytes > self.max_bytes or len(self.entries) > 128:
                _, evicted = self.entries.popitem(last=False)
                self.total_bytes -= len(evicted)
        return BytesIO(content)


hot_files = HotFileCache(settings.FILE_CACHE_BYTES, settings.FILE_CACHE_MAX_FILE_BYTES)
