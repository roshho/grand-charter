# Grand Charter workflows and technical decisions

Part 1 reads an existing PostgreSQL database and helps you understand its structure and data. Part 2 is a file workspace. It uses PostgreSQL to track the folder tree, access rules, and jobs, and stores the actual files separately. The decisions below describe the implementation on `main`. Each **Next change** describes an improvement to the component itself.

## Recorded timing improvements

These comparisons use local PostgreSQL fixtures and synthetic files. Each percentage is the reduction in elapsed time within its benchmark.

### Part 1 · Schema Explorer timings

| Measurement | Fresh connection | Reused connection | Time reduction |
| --- | ---: | ---: | ---: |
| Catalog read transaction on loopback, median | 3.41 ms | 0.70 ms | 79.5% |
| Same read with 8 ms of artificial delay in each direction, median | 68.06 ms | 66.35 ms | 2.5% |

The connection benchmark used 15 transactions per mode and ran the same scalar read each time. In a separate test, the catalog cache served 20 overlapping requests with one catalog capture. [Connection reuse benchmark](docs/scalability-spec.md#connection-reuse) · [Catalog cache test](docs/scalability-spec.md#verified-results)

### Part 2 · File workspace timings

| Measurement | Baseline | With change | Time reduction | Source |
| --- | ---: | ---: | ---: | --- |
| First folder response for 10,000 entries, median. Full list to a 100-entry cursor page. | 207.35 ms | 13.61 ms | 93.4% | [Pagination](docs/scalability-spec.md#verified-results) |
| Load 100 entries after entry 9,000. Offset to cursor, one warm database run. | 9.726 ms | 0.199 ms | 98.0% | [Pagination](docs/scalability-spec.md#verified-results) |
| First 50 search results, median. Exact count to cursor with a next-page check. | 143.71 ms | 89.48 ms | 37.7% | [Pagination](docs/scalability-spec.md#verified-results) |
| Reader search returning 50 results. Permission and breadcrumb lookups batched. | ~862 ms | 261 ms | ~69.7% | [Permission batching](part2/performant-filesystem/docs/benchmarks.md#recorded-results) |
| Indexing wait after uploading 10,000 text documents. One worker reuses its connection. | 89.6 s | 1.2 s | 98.7% | [Indexer connection reuse](part2/performant-filesystem/docs/benchmarks.md#indexer-connection-reuse) |
| Full upload, transfer, and indexing workload with the same one-worker change. | 182.0 s | 92.3 s | 49.3% | [Indexer connection reuse](part2/performant-filesystem/docs/benchmarks.md#indexer-connection-reuse) |
| Time until all 120 Word and PDF files were searchable. One fixed worker to automatic scaling. | 14.58 s | 6.39 s | 56.2% | [Mixed Word/PDF indexing](part2/performant-filesystem/docs/benchmarks.md#mixed-wordpdf-indexing) |
| Queue-to-searchable p95 for the last 50 completions in that run. | 12.95 s | 4.57 s | 64.7% | [Mixed Word/PDF indexing](part2/performant-filesystem/docs/benchmarks.md#mixed-wordpdf-indexing) |
| Folder browsing during a 144 MiB ZIP build, median of six requests. ZIP preparation moved off the single web thread. | 3,199 ms | 39 ms | 98.8% | [Background ZIP benchmark](docs/scalability-spec.md#worker-and-storage-verification) |

## Part 1 · PostgreSQL Schema Explorer

The workflow starts with a read-only database connection. The explorer captures the database structure, then you can follow relationships, sample JSON fields, compare a saved capture, or draft a SQL query. Use `make explorer` to start it and `make fixture` to start the sample database. [Explorer quick start](part1/README.md)

### Schema exploration and query flow

```mermaid
---
config:
  flowchart:
    nodeSpacing: 24
    rankSpacing: 24
    padding: 8
---
flowchart TD
    accTitle: PostgreSQL Schema Explorer workflow
    accDescr: A cached structural catalog feeds browsing, optional evidence and JSON sampling, snapshot comparison, and SQL drafting. Running a draft requires a separate read-only request.

    connect["Connect or refresh schema"] --> cache["45-second catalog cache<br/>Share overlapping requests for the same connection"]
    cache -->|Cache hit| snapshot["Structural snapshot<br/>Relations, keys, indexes, types, and other objects"]
    cache -->|Cache miss or refresh| admission["Admit PostgreSQL read<br/>Eight overall, four per host and port"]
    admission -->|Slot available| read["Read system catalogs in one SQL statement<br/>Read-only transaction"]
    admission -->|Queue full or wait expires| retry["Return a retry hint"]
    read --> snapshot

    snapshot --> browse["Browse relations, declared foreign keys,<br/>and schema review findings"]
    browse -->|On request| evidence["Check row counts, uniqueness, or join overlap<br/>with bounded PostgreSQL reads"]
    evidence --> reviews["Review inferred joins in the browser"]

    snapshot -->|Interfaces| sample["Sample JSON for the chosen table or schema<br/>Up to 25 rows per eligible relation"]
    sample --> shapes["Show observed fields, types, and coverage"]
    snapshot -->|Save or export| full["Request database-wide JSON sampling"]
    full --> history["Save in the browser or download JSON"]
    history --> diff["Compare object changes and known dependencies"]

    snapshot -->|Ask a question| context["Select relevant tables, keys, and enum labels<br/>Up to 16 relations and 64 KiB"]
    reviews -->|Applicable approved joins| context
    context --> gateway["AI Gateway drafts SQL or asks for clarification"]
    gateway -->|SQL draft| confirm["Review or edit the SQL"]
    confirm -->|Run| preview["Read-only PostgreSQL preview<br/>10 seconds, 100 rows, and 512 KiB"]
```

### Database connections and work limits

**Decision and advantage.** The explorer uses the supplied PostgreSQL role. For remote connections, it encrypts traffic with TLS and verifies the server's certificate. A catalog read runs in a read-only transaction with a consistent view of the database. That lets the explorer read related definitions together even if someone changes the schema during the capture. The server limits active reads to eight overall and four per host and port, so one busy source database cannot take all eight slots. It waits up to two seconds for a slot when there is queue space, then tells the caller to retry if capacity is still full. [Connection handling](part1/backend/postgres.js) · [Read limits](part1/backend/read-limit.js)

**Decision and advantage.** Reusing an authenticated session is optional and applies to catalog-only reads. The server rolls back the completed read before it keeps the connection. That saves connection setup time while avoiding carryover of transaction settings. The local median fell from 3.41 ms to 0.70 ms. With 8 ms of artificial delay each way, the median moved from 68.06 ms to 66.35 ms. The improvement in that slower scenario was small, so reuse remains opt-in. [Connection reuse benchmark](docs/scalability-spec.md#connection-reuse)

**Next change.** Give long-running optional reads, such as JSON sampling and join checks, their own concurrency allowance within the existing limits. Keep capacity available for short catalog requests and database switches. Separate allowances also make it easier to see which operations fill the queue.

### Catalog extraction and caching

**Decision and advantage.** PostgreSQL has built-in tables, called system catalogs, that record how the database is put together. One SQL statement assembles the structural snapshot, including tables, views, columns, indexes, foreign keys, enum labels, triggers, and routines. An enum is a fixed list of allowed values. Batching the definitions avoids a database round trip for each table. The snapshot retains details such as whether a foreign key has been validated or which columns an index covers. A separate query lists databases the connected role can open. [Catalog extraction SQL](part1/backend/catalog/schema.sql) · [Catalog request](part1/backend/catalog/extract.js)

**Decision and advantage.** The server caches the structural snapshot for 45 seconds per connection URL. Overlapping requests for the same URL share one capture. In the recorded test, 20 overlapping requests triggered one capture. The cache holds up to 16 entries and 32 MiB. **Refresh schema** requests a fresh capture when you know the database changed. The relation list displays 100 matches at a time. The graph draws up to 500 nodes and 1,000 edges, while search can still find a relation outside that drawing. [Catalog cache](part1/backend/catalog/cache.js) · [Scalability results](docs/scalability-spec.md#verified-results)

**Next change.** Add an optional schema scope to catalog extraction itself. Today a schema filter can narrow what the browser shows after it receives the catalog. A scoped capture would let PostgreSQL return details for the schema you opened and the foreign-key endpoints it needs to reference. A database-wide export could still request the full capture.

### AI schema guide

**Decision and advantage.** With an AI Gateway key configured, the guide sends table and column definitions and declared keys for a database, a schema, or a focused table and its neighbors. The browser supplies up to 20 relations and reports how many it covered. The model describes what the tables appear to store, how they connect, and which business assumptions are worth checking. This gives someone new to the database an entry point before they know which SQL question to ask. [Guide scope](part1/frontend/ai-guide.js) · [Explanation request](part1/backend/catalog/explain.js)

**Next change.** Require each relationship claim to cite a catalog key ID, then check that the ID belongs to the supplied scope. Keep suggested business meanings in a separate field. You could trace a relationship claim to its exact column pairs and see which parts of the explanation came from the model's interpretation.

### Declared relationships, join suggestions, and row counts

**Decision and advantage.** A foreign key is a rule PostgreSQL enforces, such as requiring a project's `organization_id` to refer to an existing organization. The graph keeps the column pairs in order, including when the rule uses multiple columns. Foreign-key details identify the target's primary key, unique constraint, or unique index when available. **Check rows and cardinality** counts up to 250 visible rows per checked table and inspects uniqueness rules. A uniqueness rule can guarantee at most one child per referenced key. Seeing one child in a row sample gives you an observation about that sample. [Foreign-key details](part1/frontend/foreign-keys.js) · [Relationship profiling](part1/backend/catalog/relationship-profile.js)

**Decision and advantage.** When a database lacks a foreign key, **Suggest joins** uses names, compatible types, and a unique target column to find plausible matches. It checks up to ten candidates with up to 250 source rows each. The browser records approval or dismissal for the database and role, and reuses a decision while the relevant columns and target index still match. This gives SQL drafting a reviewed way to combine tables while keeping the database-declared relationships visible as a separate source of evidence. [Join evidence and approval design](part1/docs/design.md#infer-and-review-implicit-relationships)

**Next change.** Add suggestions for joins that need more than one column, such as matching a customer ID together with its organization ID. Check the full pair for uniqueness and evaluate both columns together. When application models are available, include their declared links as another source of evidence. Record which source supports each suggestion.

### JSON interface sampling

**Decision and advantage.** A JSON column can hold nested fields whose names and types vary across rows. The explorer displays the structural catalog first. On request, PostgreSQL finds JSON columns within the selected table or schema, and the explorer samples up to 25 rows per eligible relation with a 16 KiB limit per value. Results show fields and types observed in the sample, including fields that appear only in some rows. Once the eight-second sampling budget elapses, the explorer marks remaining eligible relations as skipped. Database-wide sampling is available with an export. [Interface sampling](part1/backend/catalog/extract.js) · [Shape inference](part1/backend/catalog/shapes.js)

**Next change.** Include observation counts in the exported shape. For example, show that `metadata.source` appeared in 3 of 20 JSON objects. Preserve separate statuses for denied access, timeout, and a sample containing no eligible values. These details would make it easier to tell how much evidence a suggested interface has. A source-code interface can be compared with the observed shape when that definition is available.

### Schema review and snapshot comparison

**Decision and advantage.** Schema review uses catalog evidence to flag similar enum labels, enums with no recorded dependents, invalid indexes, and matching ordinary B-tree indexes. A B-tree stores values in order so PostgreSQL can find a value or range without reading the whole table. The review proposes actions and lets you record a decision alongside each finding for export. Identical enum labels may represent distinct business states, and a matching index still deserves a dependency and usage check. [Schema review rules](part1/backend/catalog/review.js)

**Decision and advantage.** You can save a snapshot in the browser for the connected host, port, database, and role, or download the snapshot as versioned JSON. The comparison matches objects by identity and reports additions, removals, and changes. Recorded dependencies help identify affected views, enum columns, and foreign keys. Keeping the capture as data makes it possible to compare two points in time without a live query against the older database. [Snapshot storage](part1/frontend/snapshot-history.js) · [Snapshot comparison](part1/frontend/snapshot-diff.js)

**Next change.** Produce a change list for specific columns, constraints, and indexes, with the old and new values, and include that list in the export. For an index review, attach usage counts and the time since PostgreSQL reset those counts when the source database exposes them. That gives the person planning a migration more context for each finding.

### Text-to-SQL drafting and execution

**Decision and advantage.** The question, selected schema, and relevant catalog details go to the model. For larger catalogs the explorer looks for table and column names in the question and includes connected tables, applicable approved joins, and enum labels used by the selected columns. The browser caps the context at 16 relations and 64 KiB. The model returns a draft and explanation, and the prompt asks it to request clarification when several tables, join paths, or enum labels fit. Eleven offline fixture cases check context selection and reference query results, including composite keys and enum arrays. The live evaluation mode checks the model's drafts against the same fixtures. [Context selection](part1/frontend/query-context.js) · [SQL drafting](part1/backend/query/translate.js) · [Evaluation instructions](part1/README.md#run-the-tests)

**Decision and advantage.** Running the draft is a separate action. PostgreSQL executes the preview using the supplied role, in a read-only transaction, with a 10-second statement timeout. The response contains up to 100 rows and 512 KiB. The row and byte limits work together because a few rows can still contain large values. [Query preview](part1/backend/query/execute.js)

**Next change.** Have the model propose a structured plan with table names, columns, filters, counts, and join choices. Validate those choices against the captured catalog, then have the server assemble the SQL from known identifiers and pass filter values separately. This makes the draft easier to check before execution and allows it to flag ambiguous requests, such as a choice between billing and shipping addresses. This change also works for the current local explorer. [Query-plan design](part1/docs/design.md#shared-user-access-and-restricted-sql)

## Part 2 · File workspace

The workflow starts with a folder or file upload. A completed transfer publishes a file revision and makes its name searchable. Background workers extract its text. The same file can then be moved, shared, previewed, downloaded, or edited while its stable ID keeps those operations attached to it. Use `make workspace` to start the full local stack. [Workspace quick start](part2/performant-filesystem/README.md)

### File publication, search, and download flow

```mermaid
---
config:
  flowchart:
    nodeSpacing: 24
    rankSpacing: 24
    padding: 8
---
flowchart TD
    accTitle: File workspace workflow
    accDescr: Uploads publish revisions and queue text indexing. Browsing and search check access on each page. File responses and large ZIP jobs have separate delivery paths.

    subgraph publish["Upload and index a revision"]
        direction TB
        manifest["Browser sends file and folder manifest"] --> plan["Check destination access and resolve name conflicts"]
        plan -->|Local storage| stage["Stream bytes to temporary storage"]
        plan -->|Optional object storage| parts["Upload verified parts<br/>Resume by sending missing parts"]
        stage --> commit["Recheck write access and publish<br/>Revision and index job commit together"]
        parts --> commit
        commit --> current["Current revision and immutable file bytes<br/>Filename is immediately searchable"]
        commit -->|Indexable file| queue["Durable PostgreSQL job queue"]
        queue --> workers["Workers claim jobs with recoverable leases<br/>Local supervisor scales from one to four by default"]
        workers --> extract["Extract text outside the transaction"]
        extract -->|Revision still current| indexed["Save extracted text for GIN-indexed search"]
        extract -->|Extraction fails| failed["Report failure for retry<br/>Filename remains searchable"]
    end

    subgraph find["Browse and search"]
        direction TB
        browse["Open a folder or search by name or contents"] --> candidates["Look up candidates<br/>Scoped search walks descendant folders"]
        candidates --> visible["Resolve inherited access and direct grants"]
        visible --> page["Return one page with a signed cursor"]
    end

    subgraph transfer["Preview and download"]
        direction TB
        open["Open a preview or request a download"] --> authorize["Check access and select current revisions"]
        authorize -->|Original file or preview| bytes["Stream file bytes or the requested range<br/>Use the cache for repeat reads of small files"]
        authorize -->|Streaming ZIP| stream["Build and stream the ZIP in chunks"]
        authorize -->|Eligible large member ZIP| archive["Queue or reuse an active archive job"]
        archive --> build["Separate worker prepares the ZIP"]
        build --> deliver["Recheck access and revisions before delivery"]
    end

    publish -->|Folder metadata and search index| find
    publish -->|Published revisions| transfer
```

### Folder tree, names, and concurrent writes

**Decision and advantage.** Each item has a stable ID and a parent folder ID. A move changes the parent ID. The app checks for a cycle by walking up from the destination, so the cycle check depends on the destination depth even when the moved folder holds thousands of files. Direct shares stay attached to the same item. The file bytes keep the same storage key. Successful moves record the actor, source, destination, and time. [Access and move design](part2/performant-filesystem/architecture.md#access-and-moves)

**Decision and advantage.** PostgreSQL locks make conflicting updates take turns. Two uploads to different folders can publish at the same time. Updates to the same destination take turns, and tree or permission changes coordinate with all writes through the workspace lock. This lets independent uploads progress while retaining consistent names and access during a move or share change. [Write coordination](part2/performant-filesystem/workspace/catalog.py) · [Concurrency results](docs/scalability-spec.md#verified-results)

**Next change.** Resolve **Keep both** names in batches while holding the destination lock. Read existing numbered names together and use them to pick free names for the incoming files. This avoids a database lookup for every attempted suffix. Keep the final conflict check at publication because another transfer can finish first.

### Member permissions and guest access

**Decision and advantage.** A named member gets the nearest explicit grant or denial on an item or its ancestors. A file can be shared directly even when its parent is private. In that case the displayed folder path stops before the private part. Guest links grant read access within their own scope, and a folder link can exclude subfolders. Access follows the current tree and is checked when the app serves a file or returns search results. [Access and moves](part2/performant-filesystem/architecture.md#access-and-moves)

**Decision and advantage.** The database resolves search access once per distinct matching parent when files inherit their access, and applies any direct file rule first. It also builds visible folder paths in a batch. One 50-result reader search went from 254 database queries to five. The local HTTP diagnostic went from about 862 ms to 261 ms. [Access query](part2/performant-filesystem/workspace/access.py) · [Permission batching benchmark](part2/performant-filesystem/docs/benchmarks.md#recorded-results)

**Next change.** Batch authorization for the source, destination, and affected items in mutations that currently check them one at a time. Give the caller a decision for the whole operation while keeping the private names of denied items out of the response. Continue to calculate access from the current tree so a move or grant change takes effect immediately.

### Folder and search pagination

**Decision and advantage.** A cursor is a signed bookmark containing the item's sort values and ID at the edge of a page. The ID breaks ties between equal names. PostgreSQL can jump to that point using a folder ordering index. Search fetches up to 51 matches to show 50 and tell whether there is another page, skipping an exact count. The cursor is tied to the member or guest link and the current filters. The app checks access again on each page. **Show in folder** uses the selected item's sort key to open a page that contains the file, even deep in a folder. On the 10,000-file corpus the first folder response went from a median of 207.35 ms for the complete list to 13.61 ms for 100 entries. For a page 9,000 entries into the same folder, PostgreSQL visited 100 index entries with a cursor and 9,100 with an offset. The median for 50 search results fell from 143.71 ms to 89.48 ms when using a cursor without an exact total. [Pagination code](part2/performant-filesystem/workspace/pagination.py) · [Guest pagination](part2/performant-filesystem/workspace/sharing.py) · [Pagination results](docs/scalability-spec.md#verified-results)

**Next change.** Add a stable result list for bulk operations that need to visit every selected item. Save the matching IDs in order for a short period, then recheck access as the operation reads each group. This prevents a rename from shifting an item across the current bookmark midway through the operation. Saving result lists costs storage, so use it for bulk work that needs this guarantee.

### Upload staging and resumable transfers

**Decision and advantage.** The browser sends a manifest first so the app can check the destination, preserve empty directories, and resolve name conflicts. Each browser tab runs up to three uploads at a time. In local storage mode each file streams in chunks to temporary storage. A file can use up to 8 GiB by default, and simultaneous staged uploads draw from a shared 24 GiB reservation budget. The app checks permissions again at publication and commits the completed upload, current revision, and indexing job together. A retry with the same completed upload ID returns its recorded outcome. This prevents a dropped response from turning into a duplicate file. [Upload and retry design](part2/performant-filesystem/architecture.md#upload-publication-and-retry) · [Upload limits](part2/performant-filesystem/docs/operations.md#upload-limits-and-move-history)

**Decision and advantage.** With a private object store configured, a large upload can send checksum-verified parts directly to the bucket. Once the app knows which parts arrived, a retry only has to send missing parts. Large transfers bypass local staging in this mode, and the app checks the completed object before it publishes the file. [Multipart upload code](part2/performant-filesystem/workspace/multipart.py)

**Next change.** Add part receipts and an expiration time for uploads staged on local disk, using the same upload ID throughout. A failed local transfer could resume from its last verified part. Release the reserved disk space when an abandoned upload expires.

### File storage, caching, and cleanup

**Decision and advantage.** PostgreSQL points to file bytes held on a local volume or in a private object bucket. New bytes receive a new key, so someone reading an older revision can finish while a new revision is published. Each web process caches repeatedly read small files after authorization, with defaults of 32 MiB total and 512 KiB per file. A new revision has a new key, so looking it up fetches the correct bytes without having to clear the old cache entry. [Storage architecture](part2/performant-filesystem/architecture.md#types-and-storage) · [Hot file cache settings](part2/performant-filesystem/docs/operations.md#configure-hot-file-reads)

A cache hit lets the web process serve the bytes without opening the file on disk or in the bucket. The admin metrics endpoint reports cache hits, misses, bypasses, and advertised bytes for successful file responses from the web process that handled the request. [Storage metrics](part2/performant-filesystem/docs/operations.md#configure-hot-file-reads)

**Next change.** Track when a storage object becomes eligible for cleanup. Give it a grace period for in-progress transfers, then recheck references from current files, retained revisions, pending uploads, and archives before removing it. This would allow safe scheduled cleanup while the workspace is running. The current cleanup command requires services to stop before it applies deletions. [Cleanup implementation](part2/performant-filesystem/workspace/management/commands/prune_storage.py)

### Backup and recovery

**Decision and advantage.** The local backup procedure captures the PostgreSQL database and the file volume as a matched pair. It pauses workspace writes while capturing them. This matters because the database records the exact storage key for every file revision. A database dump can recreate those references, and the paired file archive supplies the bytes they point to. [Backup and restore procedure](part2/performant-filesystem/docs/operations.md#back-up-and-verify-a-restore)

**Next change.** Give each backup a manifest with the database snapshot ID and the list of required file keys and checksums. Keep those file versions for the lifetime of the backup. Have a recovery command read the manifest and report any missing or mismatched bytes before bringing the workspace up.

### Editing and version history

**Decision and advantage.** Plain-text saves and Word saves through Collabora use the same publication rules. A save supplies the revision it started from. If someone has saved since then, the older edit gets a conflict instead of silently replacing the newer version. The app records the editor, timestamp, revision, and storage key with each save. Restoring an older version creates a new current revision using the saved bytes. This preserves the edit history and gives indexing one current revision to publish. [Editing and version design](part2/performant-filesystem/architecture.md#editing)

**Next change.** Add a configurable history retention policy with a way to keep particular revisions. Retain current and explicitly kept revisions. When an older revision ages out, the storage cleanup process can reclaim its bytes once all references are gone. This sets a predictable cost for frequently edited large documents.

### Filename and document search

**Decision and advantage.** **Filename and contents** searches both filename fragments and document words indexed with PostgreSQL GIN. The search ranks exact filenames first, other filename matches second, and content-only matches third. **Start of filename** uses an ordered B-tree index to find names with a given prefix. **Anywhere in filename** also finds a fragment in the middle, such as `invoice` in `paid-invoice.pdf`. When scoped to a folder, the query walks descendant folders and tests each candidate file's parent ID. That saves the work of traversing every file in the subtree. File type, size, and access also narrow the results. On the 10,000-file mock corpus, the prefix mode took 14.71 ms for one match versus 23.76 ms for combined search. With 10,000 matches it took 58.22 ms versus 53.30 ms. [Search implementation](part2/performant-filesystem/workspace/search.py) · [Scoped search measurements](docs/scalability-spec.md#scoped-search)

PostgreSQL can index trigrams, which are groups of three consecutive characters, to look up fragments in the middle of a name. A rare fragment produces a short list of possible files. A broad term can still produce thousands of candidates that need access checks and ranking.

| Trigram experiment | Recorded result | Decision |
| --- | --- | --- |
| Add the index to the original combined filename and content query. | PostgreSQL skipped the candidate index. | Leave it off by default. |
| Look up filename and content matches separately, then append both lists with `UNION ALL`. | A rare filename query improved from 65 ms to 17 ms. A broad query slowed from 116 ms to 6.6 seconds. Another rewrite with separate subqueries gave mixed results. | Keep the existing combined query. The cost for broad searches was too high in this workload. |
| Use the index for filename-only substring search. | The rare query improved from 5.11 ms to 1.83 ms. The broad query went from 37.71 ms to 38.14 ms. | Keep an opt-in script for workspaces that frequently search for rare filename fragments. |

[Original trigram experiments](part2/performant-filesystem/docs/benchmarks.md#recorded-results) · [Filename-only results](docs/scalability-spec.md#scoped-search) · [Optional index script](part2/performant-filesystem/deploy/filename-trigram.sql)

**Next change.** Have the filename and document indexes each return matching file IDs, then combine them into one row per file with its best rank. Apply folder, type, and size filters as early as each lookup allows. Resolve permissions before building the page, and generate document excerpts only for the permitted files on that page. This targets the work that remains after an index finds candidates, especially when a broad term matches thousands of names.

### Document extraction and the indexing queue

**Decision and advantage.** Upload and edit requests record a durable job for the file revision. A worker claims the job for a limited time and extracts text outside the database transaction. If the worker stops, another worker can reclaim the expired job. The worker publishes text only if the revision is still current. A file stays searchable by name even when text extraction fails. This lets uploads finish without waiting for Word or PDF parsing. [Indexing workflow](part2/performant-filesystem/architecture.md#search-and-indexing)

**Decision and advantage.** The worker reuses its PostgreSQL connection while the queue has work. In one 10,000-text-file workload, the wait after upload was 89.6 s with one original worker, 0.7 s with two original workers, and 1.2 s with one worker reusing its connection. Removing repeated connection setup let one worker keep up with that text workload. The supervisor can grow from one to four workers under load and shrink again when idle. In a separate 120-file Word and PDF workload, automatic scaling reduced time to searchable from 14.58 s to 6.39 s. [Indexing benchmarks](part2/performant-filesystem/docs/benchmarks.md#indexer-connection-reuse) · [Worker controls](part2/performant-filesystem/docs/operations.md#adjust-indexing-capacity)

The admin **Indexing** page reports queue depth, oldest waiting job, p95 time to searchable for the last 50 completions, and worker status. An administrator can switch between automatic and fixed capacity while the supervisor runs, or retry a failed job for the current revision. [Indexing dashboard](part2/performant-filesystem/docs/operations.md#adjust-indexing-capacity)

**Next change.** Automatically retry temporary problems such as an interrupted storage read, with longer delays between attempts and a fixed attempt limit. Record permanent problems, such as an unreadable document, as failed with a specific reason. This would clear transient failures while preventing one bad document from repeatedly consuming a worker.

### Previews, downloads, and ZIP jobs

**Decision and advantage.** Preview and original download responses read from a specific file revision. Byte-range support lets a client request part of a file, such as pages of a large PDF it is opening. The response includes a revision validator so a client can resume a partial read and receive a whole response if the file has changed. [Preview and download design](part2/performant-filesystem/architecture.md#download-and-preview)

**Decision and advantage.** ZIP downloads stream bytes in chunks. For eligible member ZIPs with at least 250 files or over 100 MiB, Compose uses a separate worker even with local storage. Repeated requests by the same member for the same selection share an active job. Before delivering the ZIP, the app checks that the member can still read the selection and that its revisions match. In a single-web-thread experiment, the median of six concurrent folder requests went from 3,199 ms during ZIP streaming to 39 ms during background preparation. [Archive queue](part2/performant-filesystem/workspace/archives.py) · [Archive benchmark](docs/scalability-spec.md#worker-and-storage-verification)

**Next change.** Give archive workers a shared temporary disk budget. Once the worker knows the authorized archive size, reserve space for the build and release it on completion, failure, or lease expiry. This extends the same disk-capacity idea used for uploads to concurrent large ZIPs.
