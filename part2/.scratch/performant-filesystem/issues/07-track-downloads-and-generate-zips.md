# 07 — Track downloads and generate ZIPs

**What to build:** A reader downloads files to disk and sees whether the transfer finished. A folder or large selection becomes a ZIP containing the readable files.

**Blocked by:** 02 Upload and download one file

**Status:** ready-for-agent

- [ ] Stream a file in its original format. Download two to five files individually when their combined size is at most 100 MiB, using available local filenames.
- [ ] Use a ZIP for a selected folder containing readable files, a selection of six or more files, or a multi-file selection above 100 MiB. Exercise both sides of each threshold.
- [ ] Preserve readable relative paths in archives. Omit unreadable branches, deduplicate overlapping selections, and assign unique names for colliding roots.
- [ ] Reauthorize at transfer start. Refresh the plan before sending bytes if permission or metadata changes would change the output kind.
- [ ] In Chrome, mark Complete after the local writer closes successfully. Show Failed with Retry on interruption, Cancelled on picker dismissal, and Sent to browser for the native download fallback.
- [ ] Verify an interrupted stream cannot be reported as a completed file or archive. Stream with bounded memory.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
