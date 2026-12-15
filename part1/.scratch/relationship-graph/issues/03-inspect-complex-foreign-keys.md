# 03 — Inspect complex foreign keys

**What to build:** A reviewer can inspect the exact meaning of a declared relationship, including a composite key, a self-reference, or one of several constraints connecting the same tables.

**Blocked by:** [01 — Explore a table’s foreign keys](01-explore-a-tables-foreign-keys.md)

**Status:** done

- [x] Selecting an edge shows the constraint name, qualified source and target, ordered column pairs, and PostgreSQL validation status.
- [x] A composite constraint appears as one edge, and the detail view preserves the pairing and order of every column.
- [x] Self-references, cycles, and parallel constraints are selectable. Constraints linking the same pair of tables retain distinct identities and details.
- [x] A keyboard-accessible relationship table exposes the same details as the graph. Direction and validation status have text labels.
- [x] Verify that the graph, table, and JSON export match the PostgreSQL fixture for a composite key, a self-reference, parallel constraints, and a declared constraint awaiting validation.

[Relationship graph spec](../spec.md)
