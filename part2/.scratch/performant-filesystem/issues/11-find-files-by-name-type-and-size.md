# 11 — Find files by name, type, and size

**What to build:** A member finds a just-uploaded file by name and narrows the result list by file type and byte size.

**Blocked by:** 02 Upload and download one file

**Status:** ready-for-agent

- [ ] Search for a filename case-insensitively across readable workspace files. A file can match by name as soon as its upload completes.
- [ ] Combine the filename query with type and size filters, and verify that using both filters narrows the results.
- [ ] Apply named access before returning pages and counts. Omit hidden ancestors for directly shared matches.
- [ ] Exercise the search form in Chrome and compare its results with authorized item details over HTTP.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
