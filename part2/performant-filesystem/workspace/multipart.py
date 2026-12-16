from base64 import b64decode
from binascii import Error

from django.core.exceptions import BadRequest
from django.db import transaction

from . import catalog, object_storage as objects, uploads


MIN_PART_BYTES = 16 * 1024**2


def part_bytes(size):
    return max(MIN_PART_BYTES, (size + 9999) // 10000)


def expected_parts(size):
    chunk = part_bytes(size)
    return {
        number: min(chunk, size - (number - 1) * chunk)
        for number in range(1, (size + chunk - 1) // chunk + 1)
    }


def check_size(entry, size):
    if size != entry.size:
        raise BadRequest("The completed object size differs from the upload plan.")


@transaction.atomic
def begin(member, upload_id):
    entry = uploads.upload_entry(member, upload_id, lock=True)
    if previous := uploads.outcome(entry, member):
        return {"result": previous}
    if not uploads.uses_multipart(entry):
        raise BadRequest("This upload uses the workspace transfer endpoint.")
    uploads.require_upload_size(entry.path, entry.size, direct=True)
    parts = []
    if entry.object_blob:
        try:
            parts = objects.parts_for(entry.object_blob, entry.multipart_id)
        except objects.MultipartExpired:
            size = objects.size_if_present(entry.object_blob)
            if size is not None:
                check_size(entry, size)
                return {"ready": True}
            entry.object_blob = ""
    if not entry.object_blob:
        entry.object_blob = objects.new_blob()
        entry.multipart_id = objects.begin_multipart(entry.object_blob)
        entry.save(update_fields=["object_blob", "multipart_id"])
    expected = expected_parts(entry.size)
    return {
        "partBytes": part_bytes(entry.size),
        "completed": {part["PartNumber"]: {"etag": part["ETag"], "checksum": part.get("ChecksumSHA256")}
                      for part in parts if part["Size"] == expected.get(part["PartNumber"])},
    }


def sign_part(member, upload_id, number, checksum):
    entry = uploads.upload_entry(member, upload_id)
    if uploads.outcome(entry, member) or not entry.object_blob:
        raise BadRequest("Start the multipart upload before sending a part.")
    parts = expected_parts(entry.size)
    if type(number) is not int or number not in parts:
        raise BadRequest("Choose a valid part number.")
    try:
        if not isinstance(checksum, str) or len(checksum) != 44 or len(b64decode(checksum, validate=True)) != 32:
            raise ValueError
    except (Error, ValueError) as error:
        raise BadRequest("Send a valid SHA-256 checksum for the part.") from error
    url = objects.presign("upload_part", entry.object_blob, 300, UploadId=entry.multipart_id,
                          PartNumber=number, ContentLength=parts[number],
                          ChecksumSHA256=checksum)
    return {"url": url}


@transaction.atomic
def complete_object(member, upload_id):
    entry = uploads.upload_entry(member, upload_id, lock=True)
    if previous := uploads.outcome(entry, member):
        return previous, None
    if not entry.object_blob:
        raise BadRequest("Start the multipart upload before completing it.")
    try:
        parts = objects.parts_for(entry.object_blob, entry.multipart_id)
    except objects.MultipartExpired:
        size = objects.size_if_present(entry.object_blob)
        if size is None:
            raise BadRequest("The upload session expired. Restart the transfer to continue.")
        check_size(entry, size)
        return None, entry.object_blob

    if {part["PartNumber"]: part["Size"] for part in parts} != expected_parts(entry.size):
        raise BadRequest("Some upload parts are missing or have the wrong size.")
    completed = [
        {key: part[key] for key in ("PartNumber", "ETag", "ChecksumSHA256") if key in part}
        for part in sorted(parts, key=lambda part: part["PartNumber"])
    ]
    objects.invoke("complete_multipart_upload", entry.object_blob, UploadId=entry.multipart_id,
                   MultipartUpload={"Parts": completed})
    check_size(entry, objects.size_if_present(entry.object_blob))
    return None, entry.object_blob


def discard(blob, upload_id):
    if blob:
        try:
            objects.invoke("abort_multipart_upload", blob, UploadId=upload_id)
        except (FileNotFoundError, objects.MultipartExpired):
            pass
        objects.invoke("delete_object", blob)


def finish(member, upload_id, choice, serialize):
    if choice not in (None, "keep", "skip"):
        raise BadRequest("Invalid conflict choice.")
    blob = None
    if choice != "skip":
        previous, blob = complete_object(member, upload_id)
        if previous:
            return previous
    with transaction.atomic():
        entry = uploads.lock_publication(member, upload_id)
        if previous := uploads.outcome(entry, member):
            return previous
        if choice == "skip":
            entry.skipped = True
            entry.save(update_fields=["skipped"])
            transaction.on_commit(lambda: discard(entry.object_blob, entry.multipart_id), robust=True)
            return {"skipped": True}
        if entry.object_blob != blob:
            raise BadRequest("The upload session changed. Retry the transfer.")
        return uploads.publish_upload(member, entry, choice, serialize, lambda item:
                                      catalog.publish_blob(member, item, blob=blob, size=entry.size))
