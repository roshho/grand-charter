import os
from contextlib import contextmanager
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import BadRequest
from django.http.request import UnreadablePostError

from . import object_storage


class StagingUnavailable(Exception):
    pass


def open_upload(path, expected_size):
    with (path.parent.parent / ".upload-admission").open("ab") as admission:
        flock(admission, LOCK_EX)
        reserved = 0
        for entry in path.parent.glob("*.upload"):
            try:
                with entry.open("rb") as staged:
                    try:
                        flock(staged, LOCK_EX | LOCK_NB)
                    except BlockingIOError:
                        reserved += int(entry.name.split(".")[1])
                    else:
                        # The operating system releases the lock when the upload process exits.
                        entry.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
        if reserved + expected_size > settings.STAGING_BUDGET_BYTES:
            raise StagingUnavailable("Upload staging is busy. Retry when other uploads finish.")
        output = path.open("xb")
        try:
            flock(output, LOCK_EX)
        except BaseException:
            output.close()
            raise
        return output


@dataclass
class StagedFile:
    path: Path
    size: int

    def install(self, *, progress=None):
        if settings.S3_BUCKET:
            blob = object_storage.new_blob()
            object_storage.store_file(self.path, blob, progress=progress)
            return blob
        directory = Path(settings.DATA_ROOT) / "blobs"
        directory.mkdir(parents=True, exist_ok=True)
        key = uuid4().hex
        target = directory / key
        os.replace(self.path, target)
        try:
            descriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return key


@contextmanager
def stage(stream, expected_size=None, *, upload=False):
    directory = Path(settings.DATA_ROOT) / "staging"
    directory.mkdir(parents=True, exist_ok=True)
    name = uuid4().hex
    path = directory / (f"{name}.{expected_size}.upload" if upload else name)
    size = 0
    try:
        with (open_upload(path, expected_size) if upload else path.open("xb")) as output:
            try:
                while chunk := stream.read(256 * 1024):
                    size += len(chunk)
                    if expected_size is not None and size > expected_size:
                        raise BadRequest("The uploaded file exceeded the declared size.")
                    output.write(chunk)
            except UnreadablePostError as error:
                raise BadRequest("The file transfer was interrupted.") from error
            if expected_size is not None and size != expected_size:
                raise BadRequest("The file transfer was incomplete.")
            output.flush()
            os.fsync(output.fileno())
            yield StagedFile(path, size)
    finally:
        path.unlink(missing_ok=True)


def open_blob(key):
    if object_storage.is_object_blob(key):
        return object_storage.ObjectRead(key)
    return (Path(settings.DATA_ROOT) / "blobs" / key).open("rb")


@contextmanager
def materialized_blob(key):
    if not object_storage.is_object_blob(key):
        with open_blob(key) as source:
            yield source.name
        return
    with open_blob(key) as source, NamedTemporaryFile() as temporary:
        copyfileobj(source, temporary, length=256 * 1024)
        temporary.flush()
        yield temporary.name
