# 03 — Edit DOC and DOCX in Collabora

**What to build:** A writer opens a Word document in the local browser editor, saves changes, and downloads the updated file in the original Word format.

**Blocked by:** 02 Upload and download one file

**Status:** ready-for-agent

- [ ] Docker Compose starts Collabora and the browser can launch the editor for both DOC and DOCX.
- [ ] Complete two successive edits and saves for a DOCX and a binary DOC fixture. Reopen the downloaded Word files to check the changes and representative formatting.
- [ ] A legacy DOC remains a binary DOC under the same file ID and name. Each successful save publishes a current revision and queues it for indexing.
- [ ] A short-lived editor credential is scoped to the member, item, and editing session. Check access at launch, document retrieval, and save.
- [ ] Verify that a stale editor callback or a save after Write is revoked cannot replace the current revision.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
