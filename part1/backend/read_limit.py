from collections import Counter
from contextlib import contextmanager
from threading import Condition

from .common import CapacityError


class ReadLimit:
    def __init__(self, total=8, per_server=4, max_waiting=32, wait_seconds=2):
        self.total = total
        self.per_server = per_server
        self.max_waiting = max_waiting
        self.wait_seconds = wait_seconds
        self.active = Counter()
        self.running = 0
        self.waiting = []
        self.condition = Condition()

    def _can_start(self, server):
        return self.running < self.total and self.active[server] < self.per_server

    @contextmanager
    def acquire(self, server):
        with self.condition:
            if not self._can_start(server) or any(self._can_start(item[0]) for item in self.waiting):
                if len(self.waiting) >= self.max_waiting:
                    raise CapacityError()
                request = (server, object())
                self.waiting.append(request)

                def ready():
                    return next((item for item in self.waiting if self._can_start(item[0])), None) == request

                try:
                    if not self.condition.wait_for(ready, self.wait_seconds):
                        raise CapacityError()
                finally:
                    self.waiting.remove(request)
                    self.condition.notify_all()
            self.running += 1
            self.active[server] += 1
        try:
            yield
        finally:
            with self.condition:
                self.running -= 1
                self.active[server] -= 1
                if not self.active[server]:
                    del self.active[server]
                self.condition.notify_all()
