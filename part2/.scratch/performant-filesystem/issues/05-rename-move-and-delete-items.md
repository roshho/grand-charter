# 05 — Rename, move, and delete items

**What to build:** A writer reorganizes files and folders, resolves name conflicts, and confirms permanent deletion. After a move, the new folder determines inherited access.

**Blocked by:** 02 Upload and download one file

**Status:** ready-for-agent

- [ ] Rename an item and move both files and folders from the browser. Keep the item ID and downloaded contents unchanged.
- [ ] A move requires Write on the item and both parent folders. Prevent cycles and offer Skip or Keep both when the destination name is taken.
- [ ] Move an item between folders with different inherited access. A member with access only through the old folder loses it, and direct grants and denials stay with the item.
- [ ] Deleting a file or folder requires confirmation and Write on the affected items and parent. A denied descendant prevents the whole deletion without revealing its name.
- [ ] Provide an offline cleanup command for abandoned, superseded, and deleted bytes. Check that the cleanup preserves bytes referenced by the catalog.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
