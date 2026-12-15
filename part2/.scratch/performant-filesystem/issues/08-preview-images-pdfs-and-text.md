# 08 — Preview images, PDFs, and text

**What to build:** A reader opens a supported file from the folder view and inspects it in Chrome before downloading.

**Blocked by:** 02 Upload and download one file

**Status:** ready-for-agent

- [ ] Preview supported images, PDFs, and plain text in the browser. A file can also be downloaded from its item page.
- [ ] Determine which detected formats can be served inline. Render plain text as text and keep other uploads available as attachments.
- [ ] Apply the same Read check to the preview page and its bytes. Verify direct preview requests fail after access is withdrawn.
- [ ] In Chrome, open a fixture of each preview type and verify the original download remains available.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
