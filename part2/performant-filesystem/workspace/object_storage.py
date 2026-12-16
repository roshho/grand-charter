import io
import os
import re
from functools import lru_cache
from uuid import uuid4

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings

from .storage_metrics import count


class StorageUnavailable(OSError):
    pass


class MultipartExpired(OSError):
    pass


def is_object_blob(blob):
    return blob.startswith("s3-")


def new_blob():
    return "s3-" + uuid4().hex


def direct_upload(size):
    return bool(settings.S3_BUCKET) and size > 0 and size >= settings.S3_MULTIPART_MIN_BYTES


def key_for(blob):
    return settings.S3_PREFIX.strip("/") + "/" + blob.removeprefix("s3-")


@lru_cache(maxsize=4)
def client(endpoint):
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
    return boto3.client("s3", region_name=region, endpoint_url=endpoint, config=Config(
        signature_version="s3v4", connect_timeout=5, read_timeout=20,
        retries={"total_max_attempts": 2},
        s3={"addressing_style": "path" if endpoint else "auto"},
    ))


def invoke(method, blob, **kwargs):
    if not settings.S3_BUCKET:
        raise StorageUnavailable("Object storage is unavailable.")
    if method in ("head_object", "get_object"):
        count(f"object_{method}_requests")
    try:
        return getattr(client(settings.S3_ENDPOINT_URL), method)(
            Bucket=settings.S3_BUCKET, Key=key_for(blob), **kwargs,
        )
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        if code in ("404", "NotFound", "NoSuchKey"):
            raise FileNotFoundError(blob) from error
        if code == "NoSuchUpload":
            raise MultipartExpired("The upload session has expired.") from error
        raise StorageUnavailable("Object storage could not complete the request. Try again.") from error
    except BotoCoreError as error:
        raise StorageUnavailable("Object storage is unavailable. Try again.") from error


def store_file(path, blob, *, progress=None):
    options = {"Config": TransferConfig(use_threads=False), "Callback": lambda size: progress()} if progress else {}
    try:
        client(settings.S3_ENDPOINT_URL).upload_file(
            str(path), settings.S3_BUCKET, key_for(blob),
            ExtraArgs={"ContentType": "application/octet-stream"}, **options,
        )
    except (BotoCoreError, ClientError, boto3.exceptions.S3UploadFailedError) as error:
        raise StorageUnavailable("Object storage could not save the file. Try again.") from error


def begin_multipart(blob):
    return invoke("create_multipart_upload", blob, ContentType="application/octet-stream",
                  ChecksumAlgorithm="SHA256")["UploadId"]


def parts_for(blob, upload_id):
    parts = []
    marker = {}
    while True:
        page = invoke("list_parts", blob, UploadId=upload_id, **marker)
        parts.extend(page.get("Parts", ()))
        if not page.get("IsTruncated"):
            return parts
        marker = {"PartNumberMarker": page["NextPartNumberMarker"]}


def size_if_present(blob):
    try:
        return invoke("head_object", blob)["ContentLength"]
    except FileNotFoundError:
        return None


def presign(method, blob, seconds, **params):
    try:
        return client(settings.S3_PUBLIC_ENDPOINT_URL).generate_presigned_url(
            method, Params={"Bucket": settings.S3_BUCKET, "Key": key_for(blob), **params},
            ExpiresIn=seconds,
        )
    except BotoCoreError as error:
        raise StorageUnavailable("Object storage could not sign the request. Try again.") from error


def stored_blobs():
    prefix = settings.S3_PREFIX.strip("/") + "/"
    try:
        pages = client(settings.S3_ENDPOINT_URL).get_paginator("list_objects_v2").paginate(
            Bucket=settings.S3_BUCKET, Prefix=prefix,
        )
        for page in pages:
            for item in page.get("Contents", ()):
                name = item["Key"].removeprefix(prefix)
                if re.fullmatch(r"[a-f0-9]{32}", name):
                    yield "s3-" + name
    except (ClientError, BotoCoreError) as error:
        raise StorageUnavailable("Object storage could not list stored files.") from error


class ObjectRead(io.RawIOBase):
    def __init__(self, blob):
        self.blob = blob
        self.position = 0
        self.body = None
        self.size = invoke("head_object", blob)["ContentLength"]

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}
        position = base[whence] + offset
        if position < 0:
            raise ValueError("Negative file position.")
        if position != self.position:
            self.close_body()
            self.position = position
        return position

    def read(self, size=-1):
        if self.closed:
            raise ValueError("File is closed.")
        if not size or self.position >= self.size:
            return b""
        if self.body is None:
            self.body = invoke("get_object", self.blob, Range=f"bytes={self.position}-")["Body"]
        try:
            data = self.body.read(None if size < 0 else size)
        except BotoCoreError as error:
            raise StorageUnavailable("Object storage could not read the file. Try again.") from error
        self.position += len(data)
        return data

    def close_body(self):
        if self.body is not None:
            self.body.close()
            self.body = None

    def close(self):
        self.close_body()
        super().close()
