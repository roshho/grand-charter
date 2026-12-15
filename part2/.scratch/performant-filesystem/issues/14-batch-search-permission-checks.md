# 14 — Batch search permission checks

**What to build:** A reader gets the same permitted search results and breadcrumb paths with bounded per-page database work.

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [x] The same case-insensitive filename and keyword matches, type and size filters, and page totals work for administrators and readers.
- [x] A direct share under a private folder remains searchable. Paths stop at the first unreadable ancestor and denied files contribute no names or snippets.
- [x] Access changes take effect on the next search. Record comparable query counts and latency on a 50-result page.

[Latest Part 2 spec](../spec.md)
