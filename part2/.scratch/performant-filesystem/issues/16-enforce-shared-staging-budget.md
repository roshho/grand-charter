# 16 — Enforce a shared staging budget

**What to build:** Concurrent browser uploads share one configurable staging budget and can retry when capacity becomes available.

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [x] Competing requests cannot reserve more than the budget. A busy transfer receives a distinct retryable error.
- [x] Completed, skipped, and cleanly interrupted work releases its capacity. Duplicate requests preserve the original upload receipt.

[Latest Part 2 spec](../spec.md)
