# 09 — Share files and folders with anonymous guests

**What to build:** An administrator copies a read-only link for a document or folder. A recipient can open it in incognito Chrome, preview or download permitted items, and see only the shared scope.

**Blocked by:** 05 Rename, move, and delete items, 07 Track downloads and generate ZIPs, 08 Preview images, PDFs, and text

**Status:** ready-for-agent

- [ ] Only administrators can issue and revoke guest links. A file link opens the selected item without exposing its parent.
- [ ] A folder link starts at the selected folder and includes current and future descendants. An excluded folder prunes its subtree, and an excluded file is unavailable.
- [ ] Guest browsing, previews, original downloads, and guest ZIP manifests apply the same active link and exclusion checks.
- [ ] Guest scope follows a directly shared item when it moves. Reject write actions and requests outside the link scope.
- [ ] Warn a writer before moving content into a newly applicable guest link. Check current permissions and guest scope when the writer confirms.
- [ ] Verify creation, read-only access, exclusions, moves, and revocation in incognito Chrome.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
