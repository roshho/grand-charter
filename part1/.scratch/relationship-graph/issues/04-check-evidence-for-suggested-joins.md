# 04 — Check evidence for suggested joins

**What to build:** A reviewer can request join suggestions for one selected table and see the PostgreSQL evidence for plausible single-column joins. This is a Release 2 ticket.

**Blocked by:** [01 — Explore a table’s foreign keys](01-explore-a-tables-foreign-keys.md)

**Status:** done

- [x] The reviewer starts a check explicitly for a selected table. Candidate endpoints stay within the selected database and permitted schema scope. Each candidate has a plausible name match, compatible types, and a primary key or unconditional unique key at the target.
- [x] Each request checks at most 10 candidates and samples at most 250 source rows per check. Checks have a two-second statement timeout and a ten-second budget after connecting. Candidates left unchecked are identified.
- [x] Each result shows the distinct non-null keys checked, the number matched, and the match rate. Fewer than 20 distinct keys is labeled as a small sample. No eligible values, a denied read, and a timeout have explicit statuses.
- [x] Checks use the supplied database role in a read-only transaction. Sample values stay in PostgreSQL. The graph labels proposed edges as **Suggested**, and declared foreign keys retain their own status.
- [x] Verify the API and browser with an undeclared relationship, overlapping unrelated IDs, null-only data, a partial unique index, a denied read, and a timeout. Evidence alone never creates an approved edge.

[Relationship graph spec](../spec.md)
