# 13 — Verify the take-home under load

**What to build:** An evaluator can reproduce the full local Chrome demo and see how the workspace behaves during large transfers, concurrent work, and a restart.

**Blocked by:** 03 Edit DOC and DOCX in Collabora, 04 Manage named permissions and direct shares, 06 Upload folder trees and batches, 09 Share files and folders with anonymous guests, 10 Edit plain text in place, 12 Search inside Word, PDF, and text files

**Status:** ready-for-agent

- [ ] Document a repeatable Compose startup and Chrome demo with seeded roles and public or generated fixtures.
- [ ] Upload a 1,000-file folder, search a 10,000-item corpus, and transfer a 500 MiB file. Overlap uploads and downloads while browsing and searching.
- [ ] Record elapsed time, query responsiveness, and peak memory during overlapping operations, along with the machine and fixture sizes.
- [ ] Interrupt transfers and restart the worker with pending indexing. Verify upload idempotency, download retry, and recovery of durable files, permissions, and jobs.
- [ ] Run the integrated acceptance path for direct shares, guest exclusions and revocation, move warnings, and Word and plain-text edits that refresh search results.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
