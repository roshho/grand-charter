# 17 — Recover uploads after disk exhaustion or interruption

**What to build:** A writer can retry a failed upload once the disk and staging capacity recover.

**Blocked by:** 16 Enforce a shared staging budget

**Status:** ready-for-agent

- [x] Disk-full errors leave the file unpublished and return a clear retryable result. Other completed items remain available.
- [x] An interrupted worker's reservation and temporary file can be reclaimed without interrupting active transfers.
- [x] A successful retry publishes exactly one complete file.

[Latest Part 2 spec](../spec.md)
