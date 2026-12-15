# 01 — Explore a table’s foreign keys

**What to build:** After analyzing a PostgreSQL database, a reviewer can open a graph focused on a table and see the relations that reference it and the relations it references.

**Blocked by:** None — can start immediately.

**Status:** done

- [x] The graph opens from the current schema snapshot and focuses on the selected relation.
- [x] Incoming and outgoing declared foreign keys connect the focused relation to its immediate neighbors. Arrows point from the referencing relation to the referenced relation.
- [x] A table without declared foreign keys remains selectable and appears as a node with no edges.
- [x] The existing **Foreign keys** view and schema JSON export still expose the declared foreign keys.
- [x] Verify in the PostgreSQL fixture and browser that a referencing table, a table with only incoming foreign keys, and a standalone table each render the expected nodes and edges.

[Relationship graph spec](../spec.md)
