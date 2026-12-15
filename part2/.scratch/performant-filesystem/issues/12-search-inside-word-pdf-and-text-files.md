# 12 — Search inside Word, PDF, and text files

**What to build:** A member finds a document by words inside it and sees a snippet explaining the match, while uploaded files remain usable during indexing.

**Blocked by:** 11 Find files by name, type, and size

**Status:** ready-for-agent

- [ ] A durable background worker processes the current revision of DOC, DOCX, common text formats, and PDF files with selectable text.
- [ ] The search form combines filename and content matches with the same type and size filters. Return snippets only for readable content.
- [ ] A completed save stops old text from matching immediately. An obsolete indexing job cannot publish text for a later revision.
- [ ] Recover a claimed job after the worker restarts. A failed extraction leaves the file available by filename and surfaces its indexing status.
- [ ] Verify keyword matches in Word, text, and selectable PDF fixtures. A scan-only PDF remains available by filename, and restricted matches do not appear in results or counts.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
