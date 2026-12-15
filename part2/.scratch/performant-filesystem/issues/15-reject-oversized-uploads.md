# 15 — Reject oversized uploads before transfer

**What to build:** A writer gets a clear error for a file above the configurable per-file upload limit.

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [x] Below-limit and exact-limit files upload. Above-limit files are identified before bytes are sent.
- [x] The limit is enforced again on an existing upload plan. Completed retries retain their original receipt.
- [x] The documented limit admits the take-home workload.

[Latest Part 2 spec](../spec.md)
