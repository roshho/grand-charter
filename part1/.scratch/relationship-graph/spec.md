# Relationship graph and join suggestions

Status: ready-for-agent

Release 1 is ready for implementation. Release 2 is a follow-up proposal for when reviewers need to investigate joins outside the declared graph.

## Problem Statement

The explorer lists declared foreign keys and includes standalone tables in the schema export. Understanding how tables connect across the database takes several lookups. When a table has no visible links, the reviewer also needs to tell whether it has no declared foreign keys or whether a filter has hidden one of its neighbors.

Some applications join tables that have no PostgreSQL foreign key between them. A matching ID in one row is weak evidence of a meaningful join. Those connections need a separate, reviewable workflow.

## Solution

Ship an interactive graph of declared PostgreSQL foreign keys first. Use the existing schema snapshot, show the selected table with its immediate neighbors, and allow a schema-wide view. Keep standalone tables visible in the table picker and graph overview. Selecting a connection shows its ordered column pairs and catalog details. The existing **Foreign keys** table provides a text view of the same information.

Add on-demand join suggestions as a second release if reviewers need to investigate missing foreign keys. PostgreSQL checks candidate joins against bounded samples and returns match counts. The reviewer can approve or dismiss each suggestion. The graph shows the provenance of every edge.

```mermaid
flowchart LR
    C[work_item_comments] -->|organization_id, item_number| W[work_items]
    N[notes with no declared foreign keys]
```

## User Stories

1. As a reviewer, I want to open the relationship graph after connecting with my PostgreSQL credentials, so that I can explore the same schema I see in the table view.
2. As a reviewer, I want to search for a relation by its qualified name, so that I can find the correct table when schemas reuse names.
3. As a reviewer, I want to open a table and see its incoming and outgoing foreign keys, so that I can trace where records are referenced.
4. As a reviewer, I want a schema-wide overview, so that I can see disconnected groups and standalone tables.
5. As a reviewer, I want to inspect the ordered column pairs on a composite foreign key, so that I can reproduce the join correctly.
6. As a reviewer, I want to see the endpoint of a foreign key that crosses schemas, so that filtering does not make a connected table appear isolated.
7. As a reviewer, I want to inspect self-references and multiple links between the same tables, so that I can distinguish joins with different meanings.
8. As a keyboard or screen reader user, I want the same relationship details in a navigable table, so that I can verify the graph without relying on its layout.
9. As a reviewer, I want to request join suggestions for one selected table, so that I can investigate a missing foreign key without scanning the entire database.
10. As a reviewer, I want to see sample size, match rate, and skipped checks, so that I know how much evidence supports a suggestion.
11. As a reviewer, I want to approve or dismiss a suggestion and see that decision in the graph, so that a possible join cannot be mistaken for a database constraint.
12. As a reviewer, I want the JSON export to preserve relationship provenance, so that I can tell which connections came from PostgreSQL and which came from review.

## Implementation Decisions

### Release 1 — Declared relationships

- Derive the graph from the same snapshot already used by the **Relations** and **Foreign keys** views. A node is identified by schema and relation name. An edge is identified by the qualified source table and constraint name. It points from the referencing table to the referenced table, with source and target columns paired in constraint order.
- Open in a focused view of the selected relation and its immediate neighbors. Show every relation in the chosen schema in the overview and make the full list searchable. Show off-scope endpoints as labeled references. Use the entire snapshot to decide whether a table has any declared foreign keys in either direction.
- Show the constraint name, qualified endpoints, column pairs, and validation status when an edge is selected. Directed cycles, self-references, parallel edges, and tables with no links are valid. A schema with zero foreign keys still has browsable nodes.
- Keep the existing foreign-key rows and JSON contract. Build the graph from those records. Keep the relationship table as the keyboard-accessible way to inspect edges, and use text labels for direction and status.

### Release 2 — Evidence-backed suggestions

- Start with on-demand suggestions for one selected source table. Consider single-column candidates with a plausible name match, compatible types, and a target primary key or unconditional unique key. Check candidates only within the selected database and permitted schema scope. Keep compound foreign-key support in the declared graph.
- Start with a budget of 10 candidate joins, 250 source rows per check, two seconds per database statement, and ten seconds total for the checks after connecting. Report any candidates left unchecked when the budget runs out. Sample source rows before computing distinct key overlap. For each candidate, PostgreSQL returns the number of distinct non-null source keys checked and matched. Display both counts with the match rate. Flag fewer than 20 distinct keys as a small sample. A check with no eligible values, missing read access, or a timeout gets an explicit status.
- Treat valid candidates as **Suggested** until consciously approved. Keep **Declared**, **Suggested**, and **Approved** visually distinct. Matching labels, a high match rate, or coincidentally overlapping sequential IDs cannot promote a candidate on their own. Record approvals for the active snapshot and clear them when a new snapshot is loaded.
- Keep all sample values in PostgreSQL. Export candidate endpoints, counts, and review status in an optional suggestions section. Preserve the declared foreign keys as catalog records. Use the supplied database role and the existing read-only connection flow.

### Follow-up — Check more join candidates

- Show **Check more candidates** when PostgreSQL finds additional candidates for the selected source table and schema scope. Each click resumes in a stable order and checks up to ten more candidates. Tell the reviewer when they have reached the end.
- Keep the existing per-request limits. Distinguish candidates waiting for the next batch from checks skipped or timed out due to the time budget. Allow the reviewer to retry a failed batch or its incomplete checks.
- Append results to the current snapshot without duplicating candidate pairs or losing existing evidence, approvals, or dismissals. Scope resume state to the database, source table, and schema filter. Clear it on a fresh analysis.
- Verify with at least 11 eligible candidates for one table. Check that the first request runs at most ten, the next batch reaches the remaining candidate, and the export includes both batches and their review decisions. Exercise a timed-out check and a filter change.

## Testing Decisions

- Verify the feature through the existing schema API and the browser flow against the disposable PostgreSQL fixture. Compare visible nodes, edge details, the relationship table, and the export with the fixture definition.
- Extend the existing PostgreSQL fixture with cross-schema references, a self-reference, and duplicate relation names across schemas. The fixture already has a standalone table, a single-column foreign key, and a composite foreign key. Assert that every displayed edge matches the catalog and that both column pairs in a composite key stay in order.
- In a browser, verify that a standalone table can be selected, incoming-only tables have connections, cross-schema filters show the expected endpoint, and the graph and text table agree. Test a schema with no foreign keys and both keyboard and mouse navigation. Exercise the focused view with a snapshot comparable in size to the staging database.
- For suggestions, seed a real undeclared relationship and a pair of unrelated tables with overlapping IDs. Verify that eligible candidates show evidence, overlapping IDs alone do not earn approval, and incomplete checks report a status. Cover null-only samples, insufficient distinct values, a partial unique index, a denied read, and a timeout.
- Verify that approving a suggestion updates the graph and optional export while the database catalog stays unchanged. Verify that loading a fresh snapshot clears prior review decisions.

## Out of Scope

Automatic database migrations, adding constraints to PostgreSQL, automatic discovery of composite undeclared joins, cross-database inference, persistent shared approvals, and automatic use of suggestions by text-to-SQL are separate projects. Defer LLM-based suggestions until catalog names and PostgreSQL evidence have proved insufficient. If a model is later useful, give it schema metadata and aggregate evidence.

## Further Notes

Release 1 gives the assessment a verifiable visualization of the relationships it already extracts. Release 2 is justified when a reviewer can point to joins that matter for their work and are missing from the declared graph.
