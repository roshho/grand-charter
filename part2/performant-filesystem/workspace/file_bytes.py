import os
import re

from django.http import FileResponse, Http404, HttpResponse
from django.utils.cache import get_conditional_response
from django.utils.http import http_date

from .storage import open_blob


def open_item_blob(item):
    try:
        return open_blob(item.blob)
    except FileNotFoundError as error:
        raise Http404 from error


class FileSlice:
    def __init__(self, source, start, stop):
        self.source = source
        self.source.seek(start)
        self.remaining = stop - start

    def read(self, size):
        if not self.remaining:
            return b""
        data = self.source.read(min(size, self.remaining))
        if not data:
            raise OSError("Stored file ended before the requested range.")
        self.remaining -= len(data)
        return data

    def close(self):
        self.source.close()


def _byte_range(value, size):
    match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", value, re.IGNORECASE)
    if not match:
        return None
    first, last = match.groups()
    if not first:
        return (max(0, size - int(last)), size) if last else None
    start = int(first)
    if not last:
        return start, size
    end = int(last)
    return (start, min(end + 1, size)) if end >= start else None


def file_response(request, item, source, *, content_type, as_attachment=False):
    etag = f'"{item.revision}"'
    modified = int(item.updated_at.timestamp())
    try:
        response = get_conditional_response(request, etag=etag, last_modified=modified)
        if response is not None:
            source.close()
        else:
            content_range = None
            requested_range = request.headers.get("Range")
            if requested_range and request.method == "GET" and request.headers.get("If-Range", etag) == etag:
                size = os.fstat(source.fileno()).st_size
                content_range = _byte_range(requested_range, size)
            if content_range is None:
                response = FileResponse(source, filename=item.name, content_type=content_type,
                                        as_attachment=as_attachment)
            else:
                start, stop = content_range
                if start >= stop:
                    source.close()
                    response = HttpResponse(status=416, headers={"Content-Range": f"bytes */{size}"})
                else:
                    response = FileResponse(FileSlice(source, start, stop), status=206, filename=item.name,
                                            content_type=content_type, as_attachment=as_attachment)
                    response.block_size = 128 * 1024
                    response["Content-Length"] = str(stop - start)
                    response["Content-Range"] = f"bytes {start}-{stop - 1}/{size}"
    except BaseException:
        source.close()
        raise
    response["Accept-Ranges"] = "bytes"
    response["ETag"] = etag
    response["Last-Modified"] = http_date(modified)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
