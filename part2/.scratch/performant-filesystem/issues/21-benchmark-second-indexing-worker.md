# 21 — Benchmark a second indexing worker

**What to build:** An evaluator can compare when uploaded documents become searchable with one and two indexing processes.

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [x] Run the same corpus with each worker count and record queue completion time, resources, and foreground responsiveness.
- [x] Verify search finds current revisions and respects access while both workers are active. Document the recommended default.

[Latest Part 2 spec](../spec.md)
