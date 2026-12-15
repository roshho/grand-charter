# Grand Charter Part 2 — Latest proposed changes

Status: ready-for-agent

This is the latest Part 2 change specification. The [original Part 2 spec](../spec.md) describes the initial scope. Tickets 14–23 record the completed follow-up work and benchmark decisions. The next search experiment is described below.

## Next search experiment

- Combine several indexes in one PostgreSQL search query. Use separate indexable branches for filename fragments and document keywords, then combine and deduplicate their matching file IDs. Keep the existing full-text GIN index and evaluate a matching trigram index for filename fragments. Evaluate indexes for type and size filters where the query plan shows substantial work.
- Preserve workspace-wide search, current-revision matching, named permissions, filters, result order, snippets, and pagination. Match and authorize candidates before pagination. Batch the ancestor lookup for the returned page.
- Use PostgreSQL query plans and end-to-end timings to compare the current query with the multi-index plan. Match result IDs, counts, and excerpts for both administrators and readers. Cover selective fragments, common terms, very short terms, filters, and direct shares under private folders. Require a useful improvement across representative cases before adopting the new query shape.
- Document summaries and permission-filtered retrieval for natural-language questions remain later work. An answer-generation feature would use a model to answer from approved passages with source links.

## Problem Statement

The team can upload and organize files, manage access, and search the workspace. Large reader searches still spend time repeatedly checking access and building folder breadcrumbs. A large folder move changes a single parent pointer. Its cycle check visits the source subtree. Large uploads stream to disk with bounded memory, and concurrent transfers can exhaust staging space. The team needs to know which changes improve the take-home workload and how to verify recovery when storage, transfers, or indexing fail.

## Solution

Prioritize batching search breadcrumb and permission lookups and enforcing upload limits. Check folder move cycles by walking up from the destination and record successful moves in an audit trail. Use the existing workload to decide whether a filename trigram index or a second indexing process improves performance. Extend acceptance coverage to multiple active users, disk exhaustion, and recovery from a backup of both Docker volumes.

## User Stories

1. As a reader, I want common filename searches to return promptly on a large workspace, so that I can find files while other people upload.
2. As a reader, I want to keep finding filenames by partial text and case-insensitive matching, so that the search accepts the fragments I remember.
3. As a reader, I want filename and content matches to appear in the same search, so that I can find a document by its title or the terms inside it.
4. As a reader, I want type and size filters to work on all matches, so that I can narrow a broad search.
5. As a directly shared recipient, I want search results and breadcrumbs to show only locations I can read, so that a private parent stays private.
6. As a reader with inherited access, I want search to reflect a move or a changed grant on my next request, so that I see only items I can currently open.
7. As a writer, I want to move a folder with many descendants promptly, so that reorganizing a large tree takes little time.
8. As a writer, I want the app to reject a move into the same folder or a descendant, so that the tree stays navigable.
9. As an administrator, I want completed moves to record the actor, item, source, destination, and time, so that I can explain how an item changed location.
10. As a directly shared recipient, I want the same link and explicit access after a move, so that I can continue opening the item.
11. As a writer, I want an upload that exceeds the file size limit to fail before the browser sends its bytes, so that I know why it cannot proceed.
12. As a writer, I want the app to tell me when temporary upload capacity is busy, so that I can retry when space frees up.
13. As a writer, I want failed uploads to stay retryable when the disk fills mid-transfer, so that I can finish a batch after capacity returns.
14. As a writer, I want successful items in a partial batch to stay available, so that I only need to retry failed items.
15. As a writer, I want repeating a completed upload to return its original result, so that a lost completion response cannot create another copy or consume staging space again.
16. As an operator, I want upload limits to be configurable, so that they fit the space available on the host.
17. As an operator, I want interrupted transfers and restarted workers to release abandoned staging reservations, so that new uploads can use the recovered capacity.
18. As a reader, I want supported documents to become searchable by content promptly after an upload, so that I can use a freshly uploaded batch.
19. As an evaluator, I want comparable runs with one and two indexing processes, so that I can tell whether the extra process is worth its cost.
20. As an evaluator, I want to browse and search during simultaneous transfers by several accounts, so that I can check whether the current web capacity is sufficient.
21. As an operator, I want to restore file bytes and database state from the same backup point, so that filenames, permissions, and search still correspond to the stored files.

## Implementation Decisions

- Batch breadcrumb construction and effective-access lookups for each search results page. Preserve filename and content matching, filters, snippets, and pagination. Resolve access against the current tree and hide unreadable ancestors from displayed paths. Keep authorization request-scoped so changes to access or location apply on the next request.
- After batching, compare query plans and timings for representative filename searches. Add a PostgreSQL trigram index if it measurably improves the workload. It must match the expression used for case-insensitive substring search. Check the combined query that searches filenames and indexed content, including short and common terms. Keep the existing full-text index for extracted content.
- When moving a folder, take the existing workspace lock and walk up the destination's ancestors to detect a cycle. Keep the checks for Write on the item and both folders, sibling conflicts, and guest-link exposure. Update the moved item's parent and preserve its ID, content, and explicit access rules. Resolve inherited access from the new location.
- Record each committed move in the same database transaction as the parent change. Store the actor, item ID, source and destination folder IDs, and time. A rejected, skipped, or no-op move produces no audit record. Keep the records available to authorized operators.
- Add a configurable per-file upload limit and a shared budget for active staging reservations. Check planned file sizes before transfer. At transfer start, enforce the budget across simultaneous web requests and distinguish an oversized file from temporary capacity exhaustion. Size the defaults against the host's storage and the documented workload.
- Stream accepted uploads to disk and publish only after all declared bytes arrive. Release staging reservations on completion and handled failures. Recover abandoned reservations after an interrupted process, while protecting active transfers. Handle an actual disk-full error even when the transfer passed admission. Keep published files and completed-upload receipts intact, and let users retry failed items from byte zero.
- Keep three upload slots per tab and use the current web worker settings as the baseline. Compare one and two indexing processes against the same PostgreSQL job queue, with each claim owned by one process and only the current file revision eligible for search. Change worker counts only if the local workload demonstrates a gain worth the added resource use.
- Document how to preserve and restore the file-bytes and PostgreSQL volumes at a consistent backup point. The database contains hierarchy, upload receipts, indexing state, users, and access rules. The file volume contains staging files, completed blobs, and the app signing key.

## Testing Decisions

- Use the existing HTTP acceptance seam against PostgreSQL. Use Chrome for visible upload progress, rejection, retry, and responsiveness. Keep tests focused on what the caller can observe. Use the existing upload, search, named-access, guest-sharing, and move tests as prior art.
- Repeat representative searches on the 10,000-document corpus. Compare case-insensitive filename fragments, selective content terms, broad terms, filters, and page boundaries for an administrator and a reader. Verify that a direct share remains searchable and that results omit unreadable ancestors and snippets from denied files. Record response time and query counts as benchmark diagnostics.
- Move a populated folder to a valid destination and attempt to move another folder into itself and into a descendant. Verify direct shares and inherited access after a successful move, and check the recorded audit entry. Use the existing HTTP move and guest-link tests for conflict and warning behavior.
- Exercise file sizes immediately below, at, and above a configured limit. Run overlapping transfers that together exceed the staging budget. Simulate low disk space and process interruption in a disposable environment. Verify clear errors, no published partial file, capacity recovery, and a successful retry. Repeat a committed upload to verify the existing idempotent response.
- Repeat the existing 1,000-file folder, 10,000-document corpus, and 500 MiB overlap workload. Compare queue drain time and foreground responsiveness with one and two indexing processes. Run overlapping uploads and downloads from different accounts and record server memory, transfer outcomes, and browse and search latency. Include a large-file check with an appropriate configured limit and disk budget.
- Restore a matched backup of both volumes into a disposable Compose project. Verify sign-in, inherited and direct access, search, and the checksum of a downloaded file. Confirm that a pending indexing job can complete after restore.

## Out of Scope

- Document summaries, embeddings, retrieval-augmented generation, and natural-language document questions are deferred. Summaries would help people scan search results. A later question-answering feature would need permission-filtered retrieval and links to source passages.
- Automatic worker scaling, multi-host storage, public hosting, resumable byte-range uploads, and live Word co-editing remain outside this iteration.
- A new audit dashboard, account-management interface, or automated backup service.

## Further Notes

- The batched 50-result reader search dropped from 254 to 5 database queries on the local 10,000-document corpus. Candidate matching, effective access, and pagination are still part of the search query. Batching removes repeated breadcrumb and access work for the returned page.
- The folder move checks the destination's ancestors for cycles and updates the moved item's metadata.
- On the recorded 10,000-document multi-user runs, the indexing backlog after upload took 240 seconds with one worker and 0.7 seconds with two. The current default is one indexer.
- A single 5 GiB upload and download succeeded over HTTP with a matching checksum in a disposable SQLite-backed container. Gunicorn workers peaked at about 65 MiB each. The PostgreSQL acceptance suite covered file access and retry, and separate local exercises verified disk exhaustion, overlapping large transfers, and backup restore.
- The running local demo includes an editor with Write on Drafts and Read on Signed, a reviewer with Read on Signed, and a client with a direct Read grant on a synthetic brief under Private. These accounts were provisioned in the existing demo database.
