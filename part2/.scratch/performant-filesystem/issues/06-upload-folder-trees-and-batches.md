# 06 — Upload folder trees and batches

**What to build:** A writer drops files and folders into a destination, sees the original directory structure, and retries individual failures while the rest of the batch continues.

**Blocked by:** 02 Upload and download one file

**Status:** ready-for-agent

- [ ] In Chrome, accept a mixed file and folder drop and folder selection. Preserve nested paths and empty directories.
- [ ] Resolve same-name folder conflicts before creating the affected tree. Skip omits the incoming tree, and Keep both creates a second named tree.
- [ ] Queue file transfers with three concurrent uploads per tab and show progress and outcome per file.
- [ ] A failed file is retryable from the beginning without removing completed siblings. Repeating a committed batch request preserves its existing folders and upload identities.
- [ ] Verify late name conflicts and permission changes between planning and publication. Surviving files remain visible and downloadable.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
