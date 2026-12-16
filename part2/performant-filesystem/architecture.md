# Performant filesystem architecture

This design implements [the Part 2 spec](../.scratch/spec.md). The filesystem runs a Django web service and an indexing supervisor from the same codebase. PostgreSQL owns the folder tree, permissions, current file versions, and pending work. A Docker volume or a private S3-compatible bucket holds file bytes. Collabora is a separate local service for Word editing.

## Usage

A writer drops a folder into Drafts. The app sends the folder structure once, asks about name conflicts, and queues a transfer for each accepted file. Empty folders appear too. Each completed file can be opened and found by name while its contents wait to be indexed.

An administrator shares `Drafts/Agreement.doc` directly with a client. The guest link opens the document without revealing Drafts. If a writer moves Agreement to Signed, its new folder determines inherited access. The direct share still refers to Agreement's original item ID.

```text
browse(viewer, location) → FolderPage
search(member, words, type, sizeRange) → SearchPage
prepareUploads(member, folderId, entries, conflictChoices, batchKey)
    → UploadPlan | NameConflicts
upload(member, uploadId, bytes) → Completed | Skipped | NameConflict
move(member, itemId, destinationId, conflictChoice, guestExposureAccepted)
    → Moved | Skipped | NameConflict | GuestExposureConfirmation
planDownload(viewer, selection) → OriginalFiles | Zip
download(viewer, plan) → ByteStream
saveText(member, fileId, expectedRevision, text) → Saved | StaleRevision
openWordEditor(member, fileId) → EditorLaunch
```

These are application contracts. HTTP adapters translate them into requests and responses. The caller supplies stable item IDs for existing items and relative names for newly uploaded entries.

## Types and storage

| Concept | Representation and invariant |
| --- | --- |
| Workspace | One fixed root folder. Its database row coordinates tree and access changes with file and folder publication. |
| Item | A stable ID, name, and parent folder ID. A Folder contains items. A File points to one current Content revision. Enforce unique sibling names across files and folders. |
| Content | File ID, revision, opaque disk key, byte count, and format. Bytes for a published revision are immutable. A save publishes a new revision under the same file ID. |
| Viewer | A signed-in member or an anonymous guest backed by a specific active link. Write commands accept a member. Admin-only commands manage access and guest links. |
| Access rule | One explicit Write, Read, or Deny per member and item. An absent row inherits. With no rule in the chain, access is denied. Write includes Read. Administrators have workspace-wide access for management. |
| Guest link | Stable target item, token digest, and revocation state. A folder link can exclude items by ID. A raw token is shared with the guest. |
| Upload plan | The accepted batch is keyed by member and batch key. Each file entry has a stable upload ID and destination folder ID. Its final outcome records the original commit or skip for retry. |
| Index job | One durable job per searchable file revision. A job can be pending, leased, ready, or failed. Only the current revision can supply search text. |
| Browser transfer | Queued, in progress, complete, failed, or cancelled. A browser-managed download can also be sent to browser. Selection of local files and progress belong to the browser tab. |

Use database foreign keys and uniqueness constraints for identity and sibling names. Check folder-only parents and cycles in the catalog command under the workspace lock. Validate a name as one path segment at the HTTP boundary. For uploads, validate the complete relative path before constructing any folders. Disk paths come from generated storage keys.

## Module map and ownership

```mermaid
flowchart LR
    Chrome --> Web[Django pages and HTTP views]
    Collabora --> WOPI[WOPI adapter]
    Web --> Catalog
    Web --> Transfers
    Web --> Search[Search queries]
    Web --> Editor[Editor sessions]
    WOPI --> Editor
    Transfers --> Catalog
    Transfers --> Bytes[File storage]
    Editor --> Catalog
    Editor --> Bytes
    Catalog --> Access[Access policy]
    Transfers --> Access
    Search --> Access
    Access --> PG[(PostgreSQL)]
    Catalog --> PG
    Search --> PG
    Supervisor[Adaptive indexer supervisor] --> Worker[Index worker processes]
    Supervisor --> PG
    Worker --> PG
    Worker --> Bytes
    Bytes --> Disk[(Local file volume)]
```

| Module | Responsibility |
| --- | --- |
| Catalog | Owns the hierarchy, conflict names, moves, deletion, and publication of file revisions. Applies access checks inside its mutations and commits the matching indexing job with each searchable revision. |
| Access policy | Owns effective Read and Write, named grants, guest scope, and the authorized tree queries. Callers use the same policy for a single item or a set of candidates. |
| Transfers | Owns upload planning and idempotency, plus download selection and ZIP manifests. Uses catalog commands to publish contents. |
| File storage | Stages, installs, and opens bytes by generated disk key. It has no knowledge of item trees or users. |
| Search and index worker | Search joins authorized item and content rows. The worker extracts and publishes text for one revision. Both use the same PostgreSQL tables as the Django app. |
| Editor sessions | Owns expiring per-file editing sessions and revision checks. Plain-text saves and Collabora saves publish through the catalog. |
| HTTP and WOPI | Decode requests, authenticate callers, and map domain results to responses. They supply validated inputs and use the same access checks as the rest of the app. |

Django renders the folder, search, sharing, and admin pages. Browser JavaScript handles folder drag and drop, the transfer queue, local save pickers, and inline editing. The indexing supervisor runs separate worker processes against the durable PostgreSQL queue.

## Access and moves

For a named member, use the first explicit grant or denial found by walking from the item toward the root. One recursive PostgreSQL query accepts a set of candidate items and resolves their access together. A single-item check uses the same query with one candidate. A closer explicit grant can reopen access below a denial. Navigation starts only from readable folders or a direct share. [PostgreSQL recursive queries](https://www.postgresql.org/docs/current/queries-with.html)

Shared with me provides an entry point for a directly readable item under a private parent. Build the displayed path from the accessible entry point. Search snippets, result counts, and file names are returned only for authorized items. A selected shared file can be downloaded directly. A folder archive traverses its readable branches, so it does not reveal a private intermediate folder to reach a directly shared descendant.

A guest link grants read access within its own scope. A file link has a single target. A folder link covers the target and current descendants, pruning each excluded subtree. Check revocation and scope on every request, including preview bytes and downloads. Scope follows stable item IDs and the current tree. A signed-in member who opens a guest URL uses the link's read-only view.

A move uses one transaction. Lock the workspace row, then check effective Write on the item and on both parents. Resolve a name conflict by skipping or choosing the next free numbered name. Check for cycles and for newly reachable guest links before changing the parent. A confirmation covers the fact that the move will expose the item through guest links at its destination. Recheck authorization and guest scope when the confirmed request arrives. Keep grants, guest links, and exclusions keyed to their items. A person with access only through the old path loses it at commit.

PostgreSQL publication takes a key-share lock on the workspace row, then a no-key-update lock on its destination folder or file. Independent destinations can publish concurrently. Moves, renames, deletes, and permission changes take an exclusive row lock on the workspace. [PostgreSQL row lock modes](https://www.postgresql.org/docs/17/explicit-locking.html#LOCKING-ROWS)

Folder pages read the inherited access once for the parent and apply direct overrides as each child is considered. The folder ordering index covers parent, kind, name, and ID. Search and folder cursors use the sort fields and item ID, bind to the member and current filters, and reevaluate access on each request.

Folder deletion checks Write on the affected items and the parent being changed. Apply the deletion in one transaction after confirmation. A permission failure exposes no names from unreadable descendants.

## Upload, publication, and retry

1. The browser sends a manifest of files and directories, including empty folders. The server checks destination Write and returns conflicts before creating the affected entries. Once decisions are supplied, persist the accepted plan and create selected folders together. Skip or Keep both on a folder applies to the full incoming tree.
2. Start with three simultaneous uploads per browser tab. Each request streams one file to a staging file on the same volume as final storage. Check access before receiving bytes and again before publication. Bind each upload ID to the member and the folder chosen in the accepted plan.
3. After the complete body is staged, enter a short transaction. Confirm the destination still exists, recheck Write, and resolve any name collision that appeared during transfer. Install the staged bytes under a new immutable key. Commit the file row, upload outcome, and indexing job together. A lost completion response can be retried with the same upload ID and returns the prior outcome.
4. A truncated body or failed publication leaves the previous file state intact. A late name conflict returns a specific result so the browser can ask for Skip or Keep both. Retrying a failed transfer starts at byte zero. A completed folder plan can contain some failed file transfers and their retry actions.

Flush staged bytes and install the blob with an atomic rename on the same volume. Flush the directory change before committing the pointer. A crash between installation and commit can leave an unreferenced blob. Reclaim abandoned, superseded, and deleted bytes with a maintenance task while web and worker processes are stopped. This gives in-flight transfers and edits a stable view of any revision they opened.

In object-storage mode, large browser uploads send checksum-signed parts directly to the bucket. The accepted upload entry holds the bucket upload ID. When a user reselects a file after reloading the same tab, the browser checks the part digests against storage or its saved receipts and sends the missing parts. The server verifies part lengths and completes the object outside the workspace lock. It rechecks Write and resolves naming conflicts inside the publication transaction. A retry can publish an object whose completion response was interrupted. New and historical blobs share the same storage reader. [S3 multipart upload](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpuoverview.html)

## Download and preview

Build the download plan from authorized items. Use ZIP for a selected folder with readable files below it, six or more files, or a multi-file selection over 100 MiB. Send one original stream for a single file and separate original streams for smaller selections. For a ZIP, remove repeated selections and assign unique relative entry names when selected roots collide. Resolve the permitted manifest and its immutable revisions before streaming. Reauthorize and rebuild the manifest at transfer start. If the new plan changes the expected output type, return a refresh result before sending bytes so the browser can request a fresh save destination. Permission changes govern the next request.

Resolve the plan before the Chrome download button is clicked. Open the save picker inside that user gesture for one output, or use a directory picker for several outputs and choose available local names. Stream each response into its destination writer. Check fixed byte lengths when available and mark the transfer complete after the writer closes. An error aborts the write and leaves Retry available. Picker dismissal is Cancelled. A native download fallback shows Sent to browser. [Chrome File System Access](https://developer.chrome.com/docs/capabilities/web-apis/file-system-access)

Use a synchronous streaming iterator for file and ZIP responses under WSGI. Keep archive generation bounded in memory and size request capacity for simultaneous transfers plus page and search requests. Stream failures must fail the response so Chrome can display an error. For previews, apply the same Read check and serve only supported detected formats inline. Escape text and search excerpts, and serve other user content as attachments. [Django streaming responses](https://docs.djangoproject.com/en/6.0/ref/request-response/#streaminghttpresponse-objects)

Original-file downloads and inline preview bytes support single HTTP byte ranges. The app rechecks access for every range and sends a revision-based ETag. A client can use that ETag with `If-Range` so a file update yields a full response from the new revision. Generated ZIP archives stream as full responses. [HTTP range requests](https://www.rfc-editor.org/rfc/rfc9110.html#section-14)

Cache small immutable blobs after repeat reads, behind the preview or download permission check. The bounded cache is local to each web process. It sits beside the storage reader, so deployments can keep the same authorization flow when changing the backing store. Transfer and indexing workers can stream large files directly from storage.

## Search and indexing

Catalog publication makes the filename searchable immediately. The search query combines a case-insensitive filename match and PostgreSQL full-text matches for the current revision. Apply the same named-member access query before producing pages, counts, and excerpts. Combine keyword search with type and byte-size filters. Use a GIN index over extracted text and measure filename queries against the 10,000-item fixture. [PostgreSQL full-text indexes](https://www.postgresql.org/docs/current/textsearch-indexes.html)

Keyword results put exact filename matches first, followed by filename fragments and then content-only matches. Names and IDs break ties across pages.

The worker claims a job with a short transaction and a recoverable lease. It reuses its database connection while draining the queue and releases it before sleeping with no work or after a disconnect. Extract text outside the transaction. Read UTF-8 text, extract text from DOCX and selectable PDF pages, and use a local DOC reader such as Antiword for binary Word files. Bound parsing time, output, and memory. Commit the extracted text only if the item still points at the job's revision. Search stops using the old revision as soon as a save commits. Extraction failure leaves the filename available and reports the indexing failure. Expired claims can be retried after restart. [PostgreSQL queue locking](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE), [Debian Antiword package](https://packages.debian.org/stable/antiword)

One supervisor per PostgreSQL database monitors the queue and starts additional workers within configured bounds. It retains capacity until the queue has been idle long enough, then signals extra workers to finish their current jobs and exit. The administrator can select a fixed count or return to automatic scaling while the service runs. The dashboard combines the supervisor heartbeat with each worker's current lease and reports queue age, indexing latency, and failed jobs.

## Editing

Each publication records the file revision, editor, timestamp, and immutable blob reference in the same transaction as the current pointer and indexing job. The migration records the latest version for existing files. Members with current Write access can download older revisions or restore one. A restore verifies the current revision and publishes a new revision using the retained bytes. Earlier versions survive until the file is deleted, and offline cleanup checks all retained references.

For a text save, compare the submitted revision with the current one and check Write inside the publishing transaction. A stale save returns a conflict. The browser keeps the unsaved text.

For DOC or DOCX, launch Collabora with a short-lived credential bound to the user, file, and editor session. Serve CheckFileInfo, GetFile, and PutFile through the WOPI adapter. Check permissions at launch, document retrieval, and save. The adapter translates the pinned Collabora release's save and revision protocol into the same content publication command. Test two successive saves and a stale callback. Preserve the original file ID and format. Reindex after a successful save. [Collabora WOPI integration](https://sdk.collaboraonline.com/24.04/CO-SDK-manual.pdf#page=48)

## Alternatives

| Design | Consequence for Part 2 |
| --- | --- |
| Parent IDs, derived access, and immutable file bytes | A move changes one parent and recalculates inherited access on the next request. Storage paths stay stable. This is the chosen design. |
| A physical directory tree mirrored in PostgreSQL | A move changes both a disk path and metadata. Retries and recovery need to reconcile the two trees. Active editor sessions also need a path-to-ID lookup. |
| Materialized effective access for each user and item | Lists become direct joins. A folder move or grant change rewrites access rows for its affected descendants and users, with a risk of stale authorization until the rewrite finishes. |

Use the durable PostgreSQL queue for extraction. Extracting in the upload request would delay completion and make parsing failures part of the upload contract. A separate queue service would add another deployment dependency and a second commit boundary for publishing a file and scheduling its work.

## Checks before calling the design proven

- Use HTTP acceptance tests to verify that browse, shared entries, search, preview, download, archive, and save agree about access. Move a directly shared file into a guest-linked folder. Confirm the original direct share survives, an old-folder-only reader loses access, and exclusions still hide the right subtree.
- Interrupt an upload before commit and drop a response after commit. Check that retry creates one file and one indexing job. Interrupt a download and check that Chrome reports failure. Restart the worker after it claims a job and check that the current file revision is eventually searchable.
- Exercise the 1,000-file folder, 10,000-item corpus, and 500 MiB transfer from the spec. Measure memory, request availability, and query time with overlapping transfers. If the single workspace lock or recursive access query dominates the measured workload, revisit that specific boundary.
- Test Collabora from the local Compose network with both DOCX and a binary DOC fixture. Verify the saved DOC opens as DOC and the text can be indexed. Vendor documentation establishes format support. Actual save fidelity and the local WOPI launch flow remain untested. [Collabora format discovery](https://github.com/CollaboraOnline/online.mirror/blob/main/discovery.xml)
