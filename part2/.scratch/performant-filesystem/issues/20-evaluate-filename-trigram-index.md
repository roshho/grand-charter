# 20 — Evaluate a filename trigram index

**What to build:** An evaluator can see whether indexing filename fragments improves the combined filename and content search.

**Blocked by:** 14 Batch search permission checks

**Status:** ready-for-agent

- [x] Compare the same filename queries and plans before and after adding a candidate trigram index.
- [x] Exercise selective, short, and broad terms and verify identical permitted results, filters, and snippets.
- [x] Keep the index if the combined search measurably improves. Record the decision either way.

[Latest Part 2 spec](../spec.md)
