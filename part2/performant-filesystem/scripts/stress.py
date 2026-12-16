"""Run the Part 2 workload over the public HTTP interface."""

import argparse
import http.client
import json
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.cookies import SimpleCookie
from urllib.parse import urlencode, urlsplit
from uuid import uuid4


MIB = 1024 * 1024


class Workspace:
    def __init__(self, url, password, username="admin"):
        server = urlsplit(url)
        if server.scheme not in {"http", "https"} or not server.hostname or (
            server.path not in {"", "/"} or server.query or server.fragment or server.username
        ):
            raise ValueError("Use the app's HTTP or HTTPS origin.")
        self.server = server
        self.origin = f"{server.scheme}://{server.netloc}"
        self.cookies = SimpleCookie()
        with self.request("GET", "/login/") as response:
            response.read()
        with self.request(
            "POST",
            "/login/",
            urlencode({
                "username": username,
                "password": password,
                "csrfmiddlewaretoken": self.cookies["csrftoken"].value,
            }),
            {"Content-Type": "application/x-www-form-urlencoded"},
            status=302,
        ) as response:
            response.read()

    @contextmanager
    def request(self, method, path, body=None, headers=None, status=200):
        connect = http.client.HTTPSConnection if self.server.scheme == "https" else http.client.HTTPConnection
        connection = connect(self.server.hostname, self.server.port, timeout=120)
        headers = {
            **(headers or {}), "Origin": self.origin, "Referer": self.origin + "/",
            "Connection": "close",
        }
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{key}={value.value}" for key, value in self.cookies.items())
        if "csrftoken" in self.cookies:
            headers["X-CSRFToken"] = self.cookies["csrftoken"].value
        try:
            connection.request(method, path, body, headers)
            with connection.getresponse() as response:
                for name, value in response.getheaders():
                    if name.lower() == "set-cookie":
                        self.cookies.load(value)
                if response.status != status:
                    raise RuntimeError(f"{method} {path} returned HTTP {response.status}, expected {status}.")
                yield response
        except (OSError, http.client.HTTPException) as error:
            raise RuntimeError(f"{method} {path} failed: {error}") from error
        finally:
            connection.close()

    def json(self, path, body=None, status=200):
        if body is None:
            request = self.request("GET", path, status=status)
        else:
            request = self.request("POST", path, json.dumps(body), {"Content-Type": "application/json"}, status=status)
        with request as response:
            return json.load(response)

    def folder(self, parent, name):
        return self.json("/api/folders/", {"parent": parent, "name": name}, status=201)["id"]

    def plan(self, folder, entries):
        return self.json("/api/uploads/", {
            "folder": folder,
            "batch_key": str(uuid4()),
            "entries": entries,
        }, status=201)["uploads"]

    def upload(self, upload_id, payload, size):
        with self.request(
            "PUT", f"/api/uploads/{upload_id}/", payload,
            {"Content-Length": str(size), "Content-Type": "application/octet-stream"},
            status=201,
        ) as response:
            return json.load(response)

    def download(self, item_id, expected_size):
        total = 0
        with self.request("GET", f"/items/{item_id}/download/") as response:
            while chunk := response.read(MIB):
                total += len(chunk)
        if total != expected_size:
            raise RuntimeError(f"Received {total} bytes, expected {expected_size}.")
        return total

    def keyword_count(self, marker):
        return self.json("/api/search/?" + urlencode({"q": marker}))["total"]

    def grant(self, item, member, access):
        self.json(f"/api/items/{item}/permissions/", {"member": member, "access": access})


def file_entry(path, size):
    return {"kind": "file", "path": path, "size": size}


def upload_batch(app, pool, folder, files, directories=()):
    entries = [{"kind": "folder", "path": path} for path in directories]
    entries.extend(file_entry(path, len(payload)) for path, payload in files.items())
    uploads = app.plan(folder, entries)
    if {entry["path"] for entry in uploads} != files.keys():
        raise RuntimeError("The accepted plan does not match the generated files.")

    def send(entry):
        payload = files[entry["path"]]
        return app.upload(entry["id"], payload, len(payload))

    for result in pool.map(send, uploads):
        if not result["id"]:
            raise RuntimeError("An upload completed without a file ID.")


def streamed_payload(size):
    block = b"x" * MIB
    for offset in range(0, size, MIB):
        yield block[:min(MIB, size - offset)]


def upload_large(app, folder, name, size):
    [upload] = app.plan(folder, [file_entry(name, size)])
    return app.upload(upload["id"], streamed_payload(size), size)


def overlapping_transfers(app, folder, corpus, marker, corpus_count, size, *, writer=None, reader=None):
    anchor_size = min(size // 2, 32 * MIB)
    anchor = upload_large(app, folder, "overlap-download.bin", anchor_size)
    active = 3 if writer else 2
    gate = threading.Barrier(active + 1)
    viewer = reader or app
    browse_times = []
    search_times = []

    def upload(member, name):
        gate.wait()
        return upload_large(member, folder, name, size)

    def download():
        gate.wait()
        return viewer.download(anchor["id"], anchor_size)

    with ThreadPoolExecutor(max_workers=active) as pool:
        sending = [pool.submit(upload, writer or app, "large-transfer.bin")]
        if writer:
            sending.append(pool.submit(upload, app, "admin-transfer.bin"))
        receiving = pool.submit(download)
        started = time.perf_counter()
        gate.wait()
        while True:
            begin = time.perf_counter()
            response = viewer.json(f"/api/folders/{corpus}/")
            browse_times.append(time.perf_counter() - begin)
            if len(response["items"]) != corpus_count:
                raise RuntimeError("Browsing returned an incomplete corpus.")
            begin = time.perf_counter()
            count = viewer.keyword_count(marker)
            search_times.append(time.perf_counter() - begin)
            if count != corpus_count:
                raise RuntimeError("Search returned an incomplete corpus during transfer.")
            if all(transfer.done() for transfer in sending) and receiving.done():
                break
        uploads = [transfer.result() for transfer in sending]
        overlap_bytes = receiving.result()
        elapsed = time.perf_counter() - started
    large_download_bytes = sum(viewer.download(item["id"], size) for item in uploads)
    return {
        "elapsed_seconds": round(elapsed, 3),
        "large_upload_bytes": sum(item["size"] for item in uploads),
        "overlap_download_bytes": overlap_bytes,
        "large_download_bytes": large_download_bytes,
        "browse_ms": timings(browse_times),
        "search_ms": timings(search_times),
    }


def timings(samples):
    return {
        "samples": len(samples),
        "median": round(statistics.median(samples) * 1000, 2),
        "max": round(max(samples) * 1000, 2),
    }


def compare_pages(viewer, corpus, marker, corpus_count):
    results = {}
    for label, legacy, cursor, field, size in (
        ("folder", f"/api/folders/{corpus}/", f"/api/folders/{corpus}/?cursor=", "items", 100),
        ("search", "/api/search/?" + urlencode({"q": marker}),
         "/api/search/?" + urlencode({"q": marker, "cursor": ""}), "results", 50),
    ):
        samples = {"legacy": [], "cursor": []}
        for _ in range(12):
            for mode, endpoint in (("legacy", legacy), ("cursor", cursor)):
                started = time.perf_counter()
                with viewer.request("GET", endpoint) as response:
                    body = response.read()
                data = json.loads(body)
                samples[mode].append((time.perf_counter() - started, len(body), len(data[field])))
                if mode == "legacy":
                    expected = data[field][:size]
                elif (data[field] != expected or len(expected) != min(size, corpus_count)
                      or bool(data["next_cursor"]) != (corpus_count > size)):
                    raise RuntimeError(f"{label.capitalize()} cursor returned an unexpected page.")
        results[label] = {
            mode: {
                **timings([duration for duration, _, _ in measurements]),
                "response_bytes": round(statistics.median(length for _, length, _ in measurements)),
                "returned_rows": measurements[-1][2],
            }
            for mode, measurements in samples.items()
        }
    return results


def compare_search_modes(viewer, corpus, corpus_count):
    results = {}
    for label, words, expected in (
        ("selective_prefix", "Corpus 00000", 1), ("broad_prefix", "Corpus", min(corpus_count, 50)),
    ):
        samples = {"combined": [], "filename": []}
        for _ in range(12):
            for mode, field in (("", "combined"), ("name", "filename")):
                started = time.perf_counter()
                query = urlencode({"q": words, "mode": mode, "folder": corpus, "cursor": ""})
                response = viewer.json(f"/api/search/?{query}")
                samples[field].append(time.perf_counter() - started)
                if len(response["results"]) != expected:
                    raise RuntimeError(f"{field.capitalize()} search returned an unexpected page.")
        results[label] = {mode: timings(durations) for mode, durations in samples.items()}
    return results


def wait_for_index(app, marker, count, timeout):
    started = time.perf_counter()
    while app.keyword_count(marker) != count:
        if time.perf_counter() - started >= timeout:
            raise RuntimeError(f"Search did not index all {count} generated documents within {timeout} seconds.")
        time.sleep(0.5)
    return round(time.perf_counter() - started, 3)


def run(args):
    app = Workspace(args.url, args.password)
    folder_count, corpus_count, size = (12, 25, 2 * MIB) if args.small else (1000, 10000, 500 * MIB)
    nonce = uuid4().hex
    marker = "stressprobe" + nonce.translate(str.maketrans("0123456789", "abcdefghij"))
    run_name = f"Stress run {nonce[:12]}"
    run_folder = app.folder(app.json("/api/folders/")["id"], run_name)
    corpus = app.folder(run_folder, "Search corpus")
    writer = reader = None
    if args.multi_user:
        app.grant(run_folder, "writer", "write")
        app.grant(run_folder, "reader", "read")
        writer = Workspace(args.url, args.password, "writer")
        reader = Workspace(args.url, args.password, "reader")

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        print(f"Uploading a nested folder with {folder_count} files.", file=sys.stderr)
        payloads = {
            f"Dropped folder/Batch {number // 100:02}/Note {number:04}.txt": b"Nested workspace fixture.\n"
            for number in range(folder_count)
        }
        directories = {"Dropped folder", "Dropped folder/Empty folder"}
        directories.update(path.rsplit("/", 1)[0] for path in payloads)
        upload_batch(app, pool, run_folder, payloads, sorted(directories))
        directory_upload_seconds = round(time.perf_counter() - started, 3)
        dropped = next(item for item in app.json(f"/api/folders/{run_folder}/")["items"]
                       if item["name"] == "Dropped folder")
        if not any(item["name"] == "Empty folder" for item in app.json(f"/api/folders/{dropped['id']}/")["items"]):
            raise RuntimeError("The nested upload lost its empty folder.")

        print(f"Uploading {corpus_count} searchable text documents.", file=sys.stderr)
        corpus_started = time.perf_counter()
        text = f"Generated search fixture for {marker}.\n".encode()
        for offset in range(0, corpus_count, 250):
            upload_batch(app, pool, corpus, {
                f"Corpus {number:05}.txt": text
                for number in range(offset, min(offset + 250, corpus_count))
            })
        corpus_upload_seconds = round(time.perf_counter() - corpus_started, 3)

    index_seconds = wait_for_index(app, marker, corpus_count, args.index_timeout)
    print(f"Transferring {size // MIB} MiB while browsing and searching.", file=sys.stderr)
    transfers = overlapping_transfers(app, run_folder, corpus, marker, corpus_count, size,
                                      writer=writer, reader=reader)
    pages = compare_pages(reader or app, corpus, marker, corpus_count) if args.compare_pages else None
    search_modes = compare_search_modes(reader or app, corpus, corpus_count) if args.compare_pages else None
    return {
        "run_folder": run_name,
        "run_folder_id": run_folder,
        "folder_files": folder_count,
        "searchable_documents": corpus_count,
        "folder_upload_seconds": directory_upload_seconds,
        "corpus_upload_seconds": corpus_upload_seconds,
        "index_wait_seconds": index_seconds,
        "transfers": transfers,
        **({"page_comparison": pages} if pages is not None else {}),
        **({"search_mode_comparison": search_modes} if search_modes is not None else {}),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000", help="Local app origin.")
    parser.add_argument("--password", default="demo-password", help="Seeded admin password.")
    parser.add_argument("--small", action="store_true", help="Use 12 folder files, 25 documents, and a 2 MiB transfer.")
    parser.add_argument("--multi-user", action="store_true", help="Overlap admin and writer uploads with reader activity.")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=3, help="Parallel upload workers.")
    parser.add_argument("--index-timeout", type=int, default=180, help="Seconds to wait for the worker.")
    parser.add_argument("--compare-pages", action="store_true", help="Measure legacy and cursor HTTP pages after transfer.")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args), indent=2))
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Stress check failed: {error}\n")


if __name__ == "__main__":
    main()
