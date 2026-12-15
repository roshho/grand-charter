# 05 — Review and export suggested joins

**What to build:** A reviewer can approve or dismiss a suggested join, see the decision in the current graph, and download the review with the schema snapshot.

**Blocked by:** [04 — Check evidence for suggested joins](04-check-evidence-for-suggested-joins.md)

**Status:** done

- [x] The reviewer can inspect the evidence before approving or dismissing each suggestion. The graph clearly labels **Declared**, **Suggested**, and **Approved** edges. Dismissed edges leave the active graph, with their decision available for export.
- [x] Review decisions apply only to the active snapshot and clear when a fresh snapshot is loaded.
- [x] JSON export includes candidate endpoints, evidence counts, and decision status in a separate suggestions section. Existing declared foreign-key records retain their catalog definitions.
- [x] Approval and dismissal change the local review record only. The PostgreSQL catalog stays unchanged.
- [x] Verify in the browser that each decision changes the graph, appears in exported JSON, and clears on refresh. Compare the database catalog before and after the review.

[Relationship graph spec](../spec.md)
