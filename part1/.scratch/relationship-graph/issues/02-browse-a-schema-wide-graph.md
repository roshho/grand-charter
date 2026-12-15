# 02 — Browse a schema-wide graph

**What to build:** A reviewer can switch from a focused table to a schema-wide view, find a relation by its qualified name, and see where filtered relationships lead.

**Blocked by:** [01 — Explore a table’s foreign keys](01-explore-a-tables-foreign-keys.md)

**Status:** done

- [x] The overview includes every extracted relation in the selected schema, including standalone tables and disconnected groups.
- [x] The relation picker supports qualified names and distinguishes identically named relations in different schemas. Selecting a result opens its focused graph.
- [x] Foreign keys crossing the schema filter show their off-scope endpoints as labeled references. A relation with a declared edge to another schema is shown as connected.
- [x] A schema with no declared foreign keys still shows its relations and supports search and selection.
- [x] Verify the browser flow with repeated relation names, an incoming cross-schema reference, an isolated schema, and a catalog comparable in size to staging.

[Relationship graph spec](../spec.md)
