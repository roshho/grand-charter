# 02 — Upload and download one file

**What to build:** A writer selects one local file, adds it to a writable folder, and downloads the same bytes from the app.

**Blocked by:** 01 Start and browse the workspace

**Status:** ready-for-agent

- [ ] Upload one file through the browser and show its outcome. A successful file appears under its destination with its name, type, and size.
- [ ] Offer Skip or Keep both on a name collision. Keep both inserts an available numbered suffix and preserves the extension.
- [ ] The upload checks Write before transfer and before publication. Partial bytes stay out of the folder and can be retried from the beginning.
- [ ] A retry after a committed upload whose response was lost returns the original outcome. Verify that only one file and one applicable indexing job exist.
- [ ] Publish file bytes on the durable volume and commit the file metadata, upload outcome, and any pending indexing job together.
- [ ] A member with Read can download the original bytes, including after restart. Verify that permission loss prevents a new download.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
