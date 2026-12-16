# Workspace benchmarks

Run the workload from `part2/performant-filesystem` with the Compose stack running. The script uses the seeded demo accounts and Python’s standard library.

```sh
python3 scripts/stress.py --small
python3 scripts/stress.py
python3 scripts/stress.py --multi-user --index-timeout 480
```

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

The filename trigram index remains deferred. PostgreSQL skipped the candidate index in the combined filename and content query. Combining candidates with `UNION ALL` reduced one selective filename query from 65 ms to 17 ms and increased a broad filename query from 116 ms to 6.6 seconds. A version with separate subqueries showed mixed results. Filename matching still uses a case-insensitive substring search, and document text uses the existing PostgreSQL full-text index.

`--multi-user` uses the `writer` and `admin` accounts for simultaneous uploads and the `reader` account for downloads, browsing, and search. To compare indexer counts, run that workload in separate fresh Compose projects with `docker compose up -d --scale indexer=1` and `--scale indexer=2`. Record time to finish the indexing backlog and browse and search latency during transfers.

Both multi-user runs uploaded the 1,000-file folder and 10,000-document corpus. The transfer phase overlapped two 500 MiB uploads with a 32 MiB reader download. The reader then downloaded both 500 MiB files and verified their byte counts. The workload client ran inside the web container, so the peak includes the client and filesystem cache.

| Local workload measurement | One indexer | Two indexers |
| --- | ---: | ---: |
| Corpus upload | 427 s | 483 s |
| Indexing backlog after corpus upload | 240 s | 0.7 s |
| Total workload | 735 s | 527 s |
| Median browse during transfers | 1,185 ms | 647 ms |
| Median search during transfers | 523 ms | 218 ms |
| Peak web container memory | 1.33 GiB | 1.33 GiB |

Compose defaults to one indexer for light local use. Use two for batch document imports when time to searchable content matters. Each indexer peaked at about 53 MiB in these runs. With both indexers active, an edited document became searchable by its new text and remained subject to its current access rules.
