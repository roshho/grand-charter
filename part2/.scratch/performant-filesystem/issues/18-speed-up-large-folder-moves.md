# 18 — Speed up large folder moves

**What to build:** A writer can safely move a large folder without traversing its source subtree to detect a cycle.

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [x] A move into itself or a descendant is rejected. A valid move updates the original folder's location.
- [x] Direct shares, destination inheritance, Write checks, collision choices, and guest-link warnings retain their behavior.

[Latest Part 2 spec](../spec.md)
