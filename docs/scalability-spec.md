# Scalability implementation spec

The database explorer currently repeats catalog introspection across requests and renders every discovered relation. The filesystem serializes writes through the workspace root and loads whole folders or counts all search matches to display a page. Each change below targets one of these costs.

| Part | Change | Acceptance check |
| --- | --- | --- |
| 1 | Cache catalog-only discovery for 45 seconds. Coalesce concurrent requests for the same connection, cap retained data, and support explicit refresh. Keep JSON sampling and query results outside the cache. | Twenty concurrent equivalent requests run one loader. Connection isolation, expiry, refresh, failure recovery, and size-based eviction are tested. PostgreSQL verifies that refresh discovers schema changes. |
| 1 | Bound PostgreSQL read concurrency across the app and per server. Queue briefly, return a retryable response under load, and cap the SQL preview payload at 512 KiB. | Overload returns HTTP 503 with a retry hint. An available server can proceed while another is saturated. The preview caps whole rows and accounts for multibyte text. |
| 1 | Page the relation list and bound graph rendering. Keep filtering, focusing, and export available over the discovered schema. | The browser renders at most 100 relation rows and 500 graph nodes at once. Relations beyond those limits are navigable. |
| 2 | Allow writes to independent folders to overlap. Serialize writes to the same destination and keep workspace-wide coordination for topology and permission changes. | A real PostgreSQL concurrency test holds one folder lock while a second destination accepts a write. Conflicting writes and workspace mutations wait. Upload retries, authorization, and version history pass their regression suites. |
| 2 | Use signed cursors for folder and search pages, including backward navigation. Add a folder ordering index and resolve inherited folder access once per listing statement. Retain existing API modes for current callers. | An interactive folder page fetches up to 101 rows to show 100. Search fetches up to 51 to show 50. Cursor queries skip exact counts, and tests cover ties, query changes, and permissions changing between pages. |
| Both | Run reproducible tests and record measured results. | Run the PostgreSQL and browser suites, record request/work counts and observed timing where relevant, and report test environment constraints. |

## Part 1 request flow

```mermaid
flowchart LR
    Browser["Schema explorer"] --> Catalog["Catalog-only request"]
    Catalog --> Cache["45-second cache and request coalescing"]
    Cache -->|Miss or refresh| Limit["PostgreSQL read admission"]
    Browser --> Checks["JSON sampling, join evidence, and SQL preview"]
    Checks --> Limit
    Limit --> Database[("Source PostgreSQL")]
    Cache --> Snapshot["Full catalog snapshot"]
    Snapshot --> Views["Paged relations and bounded graph"]
    Snapshot --> Export["JSON export with on-demand samples"]
```

Catalog cache entries are process-local, scoped to the exact connection, and capped at 16 entries and 32 MiB of serialized JSON. **Refresh schema** uses a fresh capture. The read queue allows 32 waiting transactions for up to two seconds. Overload responds with HTTP 503 and `Retry-After`. The SQL preview byte limit applies to its JSON response.

## Part 2 request flow

```mermaid
flowchart LR
    Browser["File workspace"] --> Pages["Folder and search requests"]
    Pages --> Cursor["Signed cursor and current access"]
    Cursor --> Database[("PostgreSQL metadata and search index")]
    Browser --> Upload["Upload or edit"]
    Upload --> Blobs[("Immutable file storage")]
    Upload --> Publish["Workspace key-share and destination lock"]
    Publish --> Database
    Database --> Queue["Durable indexing jobs"]
    Queue --> Workers["Adaptive indexing workers"]
    Workers --> Blobs
    Workers --> Database
    Browser --> Changes["Move, rename, delete, or change access"]
    Changes --> WorkspaceLock["Exclusive workspace row lock"]
    WorkspaceLock --> Database
```

Existing folder API requests still return the complete list, and numeric search pages still return a total. Consumers can start a cursor traversal with `?cursor=`. The new folder index is created concurrently on PostgreSQL by migration `0007_folder_cursor_index`. Web replicas use the same Django signing key to read one another's cursor links.

## Verified results

- **Part 1** passed 9 Node unit tests, 6 PostgreSQL integration checks, 8 browser checks, and 11 offline SQL evaluation cases. The cache test sent 20 overlapping requests for one connection and executed one loader. On an actual database, refresh discovered DDL hidden by an earlier capture. A burst of five simultaneous reads to one PostgreSQL server returned four results and one retryable response. The browser could find and focus relations beyond the 500-node overview of the 560-relation fixture.
- **Part 2** passed 62 Django tests against PostgreSQL 17.12. PostgreSQL confirmed that a destination lock allows independent writes and blocks writes to the same destination as well as workspace mutation. Cursor tests exercised both directions, sorting ties, changed filters, revoked grants, and the absence of an exact count. Both cursor tests also passed on SQLite.
- The native multi-user HTTP workload uploaded 1,000 nested files and indexed 10,000 searchable documents. It overlapped two 500 MiB uploads with a 32 MiB reader download and verified both 500 MiB downloads. The workload ran against a disposable PostgreSQL database with two Gunicorn processes, four threads each, and the adaptive indexer.

The isolated follow-up measured the final pagination code on the same synthetic corpus. Each endpoint and mode used 12 requests from the reader account.

| First page | Legacy median | Cursor median | Legacy response | Cursor response |
| --- | ---: | ---: | ---: | ---: |
| Folder | 207.35 ms | 13.61 ms | 2,260,189 bytes / 10,000 entries | 22,983 bytes / 100 entries |
| Search | 143.71 ms | 89.48 ms | 19,890 bytes / 50 matches | 20,050 bytes / 50 matches |

A separate `EXPLAIN ANALYZE` for the same 100 rows at offset 9,000 visited 9,100 entries with offset pagination and 100 entries with a keyset range condition on `item_folder_page_idx`. One warm run measured 9.726 ms and 0.199 ms of database execution respectively. Search still evaluates the match set and visibility for the current filters. These measurements describe the mock workload.

## Reproduce

With the Part 1 PostgreSQL fixture running, run the following commands from `part1`. The browser suite requires Chrome and `agent-browser`.

```sh
npm test
npm run test:integration
npm run test:browser
node test/text-to-sql.eval.js
```

With Postgres and the workspace services running, run the tests and page benchmark from `part2/performant-filesystem`.

```sh
python manage.py test --noinput
python scripts/stress.py --multi-user --compare-pages
```

The Docker Compose configuration validated. Native PostgreSQL 16.16 and 17.12 supplied the test databases because the development account could not access the Docker socket.

## Cloud and search follow-up

| Change | Implementation and acceptance |
| --- | --- |
| Targeted schema exploration | Sample one relation or schema in **Interfaces**. Exports retain full-database sampling. The PostgreSQL and browser suites cover both flows. |
| Database connection reuse | Opt-in reuse for catalog-only transactions. Tests verify a reused session, clean transaction settings, fresh query sessions, and discard on failure. |
| Distributed indexers | Run independent lease-based workers with a shared PostgreSQL slot ceiling. KEDA uses a query over queue age and backlog that exposes a replica count. Tests cover slot reuse after disconnect and the scaler query. |
| Scoped filename search | Search a folder tree or the workspace in combined, prefix, or substring mode. Resolve inherited access once per distinct matching parent and honor direct file rules. Test denied files, sibling folders, and existing pagination. |
| Background ZIPs | Queue a durable per-member export, prepare it in a separate process, and verify access and current revisions before delivery. Tests cover repeated requests, abandoned claims, expiry, and changed permissions. |
| Storage measurements | Per-process counters expose cache hits, misses, bypasses, object requests, redirects, and known response bytes. The authenticated endpoint and optional cumulative logs support testing across replicas. |

### Connection reuse

The original Node benchmark ran 15 transactions per mode on the PostgreSQL 16.16 fixture. It compared the same scalar read through the normal transaction wrapper. The current Python benchmark runs with `.venv/bin/python -m test.connection_bench` from `part1`.

| Mock network | Fresh connection median | Reused connection median |
| --- | ---: | ---: |
| Loopback | 3.41 ms | 0.70 ms |
| 8 ms injected delay in each direction | 68.06 ms | 66.35 ms |

Each fresh run used 15 backend sessions. Each reuse run used one. The delayed run models transport latency and omits external TLS and credential-provider costs. Connection reuse remains opt-in.

### Scoped search

The following medians are from 12 native HTTP requests per mode, as the reader, in the 10,000-file mock folder. Both queries use cursor pagination.

| Match set | Combined search | Filename prefix |
| --- | ---: | ---: |
| One matching file | 23.76 ms | 14.71 ms |
| 10,000 matching files | 53.30 ms | 58.22 ms |

PostgreSQL used the partial filename prefix index in both filename plans. The folder scope walks folders and tests each candidate file's parent ID. A separate PostgreSQL experiment tested substring matching with a temporary trigram index. The selective query took 5.11 ms without the index and 1.83 ms with it. The broad query took 37.71 ms and 38.14 ms respectively. The trigram script remains opt-in because the benefit depends on term selectivity and the corpus.

### Worker and storage verification

Two independent PostgreSQL worker processes indexed 24 text objects on the mock object store. A separate archive worker generated a signed ZIP containing the same 24 originals. A permission change blocked issuance of a new download URL. The cloud manifests and scale query were checked locally. Cluster deployment requires an image, runtime secrets, and a KEDA installation.

The follow-up passed 70 Django tests on PostgreSQL and the SQLite cursor and archive checks. Chrome also exercised the member download button through the background path for a 250-file folder and received a ZIP response.

In a separate loopback test with one Gunicorn web thread, both archive paths produced a 151,041,964-byte ZIP. Six concurrent folder requests had a median of 3,199 ms while the web thread generated and streamed the ZIP, and 39 ms while the separate worker built it. The request that queued the archive took 8.69 ms. The background measurement covers archive preparation, and the single-thread configuration isolates web-thread contention.
