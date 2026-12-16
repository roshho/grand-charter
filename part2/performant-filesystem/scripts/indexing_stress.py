"""Measure a mixed Word/PDF import against an isolated running workspace."""

import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4

from docx import Document

from workspace.tests.pdf_fixture import sample_pdf

from .stress import Workspace, upload_batch, wait_for_index


def mixed_documents(marker, pairs):
    word = Document()
    word.add_paragraph(f"Mixed indexing workload {marker}.")
    buffer = BytesIO()
    word.save(buffer)
    docx_bytes = buffer.getvalue()
    pdf = sample_pdf(f"Mixed indexing workload {marker}.".encode())
    return {
        f"Document {number:04}.{extension}": body
        for number in range(pairs)
        for extension, body in (("docx", docx_bytes), ("pdf", pdf))
    }


def observe_pool(app, stop, samples):
    while not stop.is_set():
        status = app.json("/api/indexing/")
        if not status["online"]:
            raise RuntimeError("The indexer supervisor went offline during the workload.")
        samples.append({
            "waiting": status["waiting"],
            "indexing": status["indexing"],
            "workers": len(status["workers"]),
        })
        stop.wait(0.25)


def wait_for_idle(app, resting_workers, timeout):
    deadline = time.monotonic() + timeout
    while True:
        status = app.json("/api/indexing/")
        if status["online"] and not (status["waiting"] or status["indexing"]) and (
            len(status["workers"]) == status["target_workers"] == resting_workers
        ):
            return status
        if time.monotonic() >= deadline:
            raise RuntimeError(f"The worker pool did not return to {resting_workers} workers.")
        time.sleep(0.5)


def run(args):
    app = Workspace(args.url, args.password)
    monitor = Workspace(args.url, args.password)
    baseline = app.json("/api/indexing/")
    if not baseline["online"] or baseline["waiting"] or baseline["indexing"]:
        raise RuntimeError("Start with an online indexer pool and an empty queue.")
    resting_workers = baseline["requested_workers"] or baseline["min_workers"]
    nonce = uuid4().hex
    marker = "indexingprobe" + nonce.translate(str.maketrans("0123456789", "abcdefghij"))
    files = mixed_documents(marker, args.pairs)
    folder = app.folder(app.json("/api/folders/")["id"], f"Mixed indexing run {nonce[:12]}")
    samples = []
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as watcher, ThreadPoolExecutor(max_workers=3) as uploaders:
        observation = watcher.submit(observe_pool, monitor, stop, samples)
        try:
            started = time.monotonic()
            upload_batch(app, uploaders, folder, files)
            upload_seconds = time.monotonic() - started
            wait_seconds = wait_for_index(app, marker, len(files), args.timeout)
            indexed_seconds = time.monotonic() - started
            idle = wait_for_idle(app, resting_workers, args.timeout)
            if idle["failed"] != baseline["failed"]:
                raise RuntimeError("The workload left failed index jobs.")
        finally:
            stop.set()
        observation.result()
    return {
        "docx": args.pairs, "pdf": args.pairs, "mode": baseline["requested_workers"] or "automatic",
        "upload_seconds": round(upload_seconds, 2),
        "post_upload_wait_seconds": round(wait_seconds, 2),
        "all_searchable_seconds": round(indexed_seconds, 2),
        "recent_time_to_searchable_p95_seconds": idle["recent_p95_seconds"],
        "samples": len(samples), "peak_waiting_jobs": max(sample["waiting"] for sample in samples),
        "peak_workers": max(sample["workers"] for sample in samples), "idle_workers": len(idle["workers"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--password", default="demo-password")
    parser.add_argument("--pairs", type=int, default=60, help="Number of Word and PDF pairs to upload.")
    parser.add_argument("--timeout", type=float, default=120, help="Seconds to wait for indexing and for scale-down.")
    args = parser.parse_args()
    if args.pairs < 1 or args.timeout <= 0:
        parser.error("Use at least one pair and a positive timeout.")
    try:
        print(json.dumps(run(args), indent=2))
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Indexing stress check failed: {error}\n")


if __name__ == "__main__":
    main()
