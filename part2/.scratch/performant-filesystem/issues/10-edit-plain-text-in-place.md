# 10 — Edit plain text in place

**What to build:** A writer opens a text preview, edits the file in Chrome, and saves the changes to the same item.

**Blocked by:** 08 Preview images, PDFs, and text

**Status:** ready-for-agent

- [ ] A writer can edit common UTF-8 text files, including TXT, Markdown, CSV, and JSON.
- [ ] A save preserves item identity and name, publishes a new immutable revision, and queues that revision for indexing.
- [ ] The current revision is shown on reopen and returned by the original-format download.
- [ ] If another save changed the revision, show a conflict and keep the writer's unsaved text. Verify that revoked Write cannot publish a save.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
