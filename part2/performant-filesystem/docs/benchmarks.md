# Workspace benchmarks

On Linux with systemd, run the benchmark in a disposable local stack. Run `make setup` from the repository root first and install the PostgreSQL server binaries and `curl`. The launcher uses `pg_config --bindir` to locate PostgreSQL. Set `PG_BIN` to the server's `bin` directory if needed. Run these commands from `part2/performant-filesystem`.

```sh
bash scripts/run-local-stress.sh
bash scripts/run-local-stress.sh --multi-user --compare-pages
```

With no arguments the launcher runs the small workload. The web server uses an available loopback port. PostgreSQL, the web server, the indexer, and the workload share a systemd scope with a 1.5 GiB soft limit and a 2.5 GiB hard limit. The launcher keeps uploads, the database, and logs on disk under `$HOME/.t3/scratch`, then stops the services and removes the run directory on exit. Save the JSON from standard output if you need to keep the results.

To benchmark against an existing Compose stack, run the workload directly. The script uses the seeded demo accounts and Python’s standard library.

```sh
python3 scripts/stress.py --small
python3 scripts/stress.py
python3 scripts/stress.py --multi-user --index-timeout 480
python3 scripts/stress.py --multi-user --compare-pages
```

`--compare-pages` measures the first legacy and cursor pages over the same authorized corpus after the transfers. It verifies their shared results and reports latency, rows returned, and HTTP response bytes. It also compares scoped, selective and broad prefixes in combined and filename-only search. See the [scalability spec](../../../docs/scalability-spec.md) for results and the deep-page index plan.

## Recorded results

A 5 GiB upload and download under the new limits produced a matching SHA-256 checksum. The upload took 72 seconds, and the Gunicorn processes peaked at about 65 MiB each. This transfer check ran in a disposable container with SQLite metadata. The concurrent workload and the acceptance suite used PostgreSQL.

The full workload uploads a 1,000-file folder, indexes 10,000 documents, and transfers a 500 MiB file while it checks browsing and search. Each run creates a uniquely named fixture folder and prints timings as JSON. Use `docker stats` during the run to track container memory. After a restart, the PostgreSQL and file volumes retain workspace data and pending indexing work.

The recorded ARM64 macOS 26.5.2 Compose run took **391.5 seconds** using the seeded administrator and three upload workers. The nested upload took 19.3 seconds, the corpus upload took 248.9 seconds, and the indexer finished the remaining queue in 117.8 seconds. A 32 MiB download overlapped the 500 MiB upload, and the subsequent 500 MiB download matched the expected size.

| HTTP measurement | Median | Maximum |
| --- | ---: | ---: |
| Browse during overlapping transfers | 295 ms | 462 ms |
| Search during overlapping transfers | 140 ms | 333 ms |

Container memory peaks were 798 MiB for web, 72 MiB for the indexer, and 131 MiB for PostgreSQL, including filesystem cache.

A separate reader check found all 10,000 documents through a direct share in 329 ms. Results omitted the private parent path. After batching the permission and breadcrumb lookups, a reader's 50-result search on that corpus dropped from 254 PostgreSQL queries to 5. One HTTP diagnostic measured about 862 ms before batching and 261 ms after.

The original combined search experiment left the trigram index disabled. PostgreSQL skipped the candidate index in the combined filename and content query. Combining candidates with `UNION ALL` reduced one selective filename query from 65 ms to 17 ms and increased a broad filename query from 116 ms to 6.6 seconds. A version with separate subqueries showed mixed results. Document text uses the PostgreSQL full-text index. The newer standalone filename modes support an indexed prefix and an optional trigram index for substring matching.

`--multi-user` uses the `writer` and `admin` accounts for simultaneous uploads and the `reader` account for downloads, browsing, and search. To compare fixed indexer counts with the current supervisor, select a fixed count on the **Indexing** page in each fresh Compose project. Record time to finish the indexing backlog and browse and search latency during transfers.

Both multi-user runs uploaded the 1,000-file folder and 10,000-document corpus. The transfer phase overlapped two 500 MiB uploads with a 32 MiB reader download. The reader then downloaded both 500 MiB files and verified their byte counts. The workload client ran inside the web container, so the peak includes the client and filesystem cache.

| Local workload measurement | One indexer | Two indexers |
| --- | ---: | ---: |
| Corpus upload | 427 s | 483 s |
| Indexing backlog after corpus upload | 240 s | 0.7 s |
| Total workload | 735 s | 527 s |
| Median browse during transfers | 1,185 ms | 647 ms |
| Median search during transfers | 523 ms | 218 ms |
| Peak web container memory | 1.33 GiB | 1.33 GiB |

Each indexer peaked at about 53 MiB in these fixed-count runs. With both indexers active, an edited document became searchable by its new text and remained subject to its current access rules.

## Indexer connection reuse

Three fresh runs on x86-64 Linux used PostgreSQL 17.12, two Gunicorn web processes with four threads each, and file storage on tmpfs. Each ran the full multi-user workload with 1,000 folder files, 10,000 searchable text documents, and two overlapping 500 MiB uploads. The original worker opened a PostgreSQL connection for each job. The updated worker reuses the connection while the queue has work.

| Measurement | One original worker | Two original workers | One worker reusing its connection |
| --- | ---: | ---: | ---: |
| Corpus upload | 82.3 s | 95.1 s | 80.4 s |
| Search indexing wait after corpus upload | 89.6 s | 0.7 s | 1.2 s |
| Total workload | 182.0 s | 107.1 s | 92.3 s |
| Median search during transfers | 172 ms | 164 ms | 164 ms |

One updated worker kept up with this text corpus. The transfer phase yielded only four to six search samples per run. Use a longer, representative Word and PDF workload on the deployment storage before sizing more workers.

## Mixed Word/PDF indexing

Run this command from `part2/performant-filesystem` with the Python requirements installed and an isolated workspace running its PostgreSQL indexer pool:

```sh
python -m scripts.indexing_stress --pairs 60
```

It uploads 60 DOCX and 60 PDF files in one batch using three client upload slots. It verifies the searchable count, samples the worker pool during the import, and waits for the configured idle capacity. Select a fixed count or automatic scaling from **Indexing** before each run. Use a fresh workspace for each comparison so the queue and latency samples all belong to that run.

One fixed and one automatic run on the same Linux host used fresh PostgreSQL 17.12 databases, file storage on tmpfs, and two Gunicorn processes with four threads each. Both indexed all 120 generated documents. The automatic pool started with one worker, reached four during the import, and returned to one after its idle delay.

| Measurement | Fixed at one | Automatic |
| --- | ---: | ---: |
| Upload duration | 1.09 s | 1.62 s |
| Wait after the last upload | 13.49 s | 4.77 s |
| All files searchable | 14.58 s | 6.39 s |
| Queue-to-searchable p95, last 50 completions | 12.95 s | 4.57 s |
| Peak workers | 1 | 4 |
| Workers after idle | 1 | 1 |

The live check also changed the fixed target from one to two and back, replaced a killed worker, and resumed automatic mode without restarting the supervisor. These results cover a local burst of small synthetic documents.
