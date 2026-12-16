import json
from hmac import digest


class InputError(ValueError):
    pass


class CapacityError(Exception):
    def __init__(self):
        super().__init__("The explorer is busy reading PostgreSQL. Retry in a moment.")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="backslashreplace")


def connection_key(secret, connection):
    return digest(secret, connection.encode("utf-8"), "sha256")
