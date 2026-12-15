# Grand Charter file workspace

Run from this directory with Docker Compose, then open [the workspace](http://localhost:8000) in desktop Chrome.

```sh
docker compose up -d --build --wait
```

The local evaluator accounts all use the password `demo-password`.

| Account | Access |
| --- | --- |
| `admin` | Workspace administration, named permissions, and guest links |
| `writer` | Read and Write in Drafts and Signed |
| `reader` | Read in Drafts and Signed |

Sign in as the writer and open Drafts to upload files and folders from your computer. To move an existing workspace item, drag its row onto a writable folder, breadcrumb, or workspace folder shortcut such as Signed. Moves require Write access to the item and both folders. Use **Manage** to rename, delete, or choose another writable move destination. Open a file to preview it or edit a supported text or Word document. Select items to download them together, and use **Search** to look for names or indexed contents with optional file type and size filters.

Sign in as the administrator to change a file or folder's permissions or create a guest link. Try a guest link in an incognito window. A link works for anyone who has it and can reach this local server, subject to its scope and exclusions.

Plain-text editing and extracted searchable text each have a 2 MiB limit. Files with larger content remain available for filename search and download.

## Inspect the demo PostgreSQL database

On first startup, Docker Compose applies migrations and creates the three evaluator accounts and the Drafts, Signed, and Private folders. The repository contains the seed code. Your live database, uploaded files, and any accounts you add stay in local Docker volumes.

From this directory, open the running database in `psql`:

```sh
docker compose exec db psql -U filesystem -d filesystem
```

For a browser viewer, run Adminer in a separate terminal while the Compose stack is running:

```sh
docker run --rm --network performant-filesystem_default \
  -p 127.0.0.1:8081:8080 adminer:standalone
```

Open [Adminer](http://localhost:8081), select **PostgreSQL**, enter `db` as the server, and use `filesystem` as both the username and database. Use the `POSTGRES_PASSWORD` under `services.db.environment` in [compose.yaml](compose.yaml). Press **Ctrl+C** in the Adminer terminal to stop the viewer.

Browse `workspace_item` for files and folders, `workspace_accessrule` for explicit read, write, and deny rules, and `auth_user` for account names. Refresh after making changes in the workspace to see the latest data.

## Upload limits and move history

Uploads default to **8 GiB per file** and **24 GiB of shared staging reservations**. Set `FILESYSTEM_MAX_UPLOAD_BYTES` and `FILESYSTEM_STAGING_BUDGET_BYTES` in bytes before starting Compose to fit the available disk. The smaller limit caps each file. An oversized selection is rejected before transfer. Busy staging space and a full disk return retryable errors. The next upload reclaims any staging file whose upload process exited. Keep disk space available for previously published files as well as incoming transfers.

A 5 GiB upload and download under the new limits produced a matching SHA-256 checksum. The upload took 72 seconds, and the Gunicorn processes peaked at about 65 MiB each. This transfer check ran in a disposable container with SQLite metadata. The concurrent workload and the acceptance suite used PostgreSQL.

Operators can read successful moves as JSON lines with `docker compose exec -T web python manage.py list_moves`. Each entry contains the actor, item, source and destination folder IDs, and time.

## Tests and workload

```sh
docker compose exec web python manage.py test
python3 scripts/stress.py --small
python3 scripts/stress.py
python3 scripts/stress.py --multi-user --index-timeout 480
```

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

To inspect storage that can be reclaimed, stop the web app and indexer and run `docker compose run --rm --no-deps web python manage.py prune_storage`. Pass `--apply` to remove the reported unreferenced files while both processes are stopped.

## Back up and verify a restore

Run these commands from this directory. Stop the app, editor, and indexer so the PostgreSQL dump and the file volume represent the same point in time. The archive includes uploaded bytes and the application signing key. Keep both backup files together in a private location.

```sh
backup_dir="$(mktemp -d "$HOME/filesystem-backup.XXXXXX")" &&
docker compose stop web indexer collabora &&
(
  set -e
  umask 077
  docker compose exec -T db pg_dump -U filesystem -Fc filesystem > "$backup_dir/metadata.dump"
  docker compose run --rm --no-deps -T --entrypoint tar web -C /data -czf - . > "$backup_dir/files.tar.gz"
) &&
docker compose up -d --wait
```

Use a fresh Compose project to verify the backup. This override assigns the restore app a free local port. Restore the database and file archive before starting the web app or the indexer.

```sh
restore_project="filesystem-restore-$(date +%s)"
restore_config="$(mktemp)"
cat > "$restore_config" <<'YAML'
services:
  web:
    ports: !override ["127.0.0.1::8000"]
YAML
restore_compose() {
  docker compose -p "$restore_project" -f compose.yaml -f "$restore_config" "$@"
}
restore_compose up -d --wait db &&
  restore_compose exec -T db pg_restore --exit-on-error -U filesystem -d filesystem < "$backup_dir/metadata.dump" &&
  restore_compose run --rm --no-deps -T --entrypoint tar web -C /data -xzf - < "$backup_dir/files.tar.gz" &&
  restore_compose up -d --wait db web indexer &&
  restore_compose port web 8000
```

Open the printed local address in Chrome. Sign in, verify inherited access and direct shares, download a known file and compare its SHA-256 checksum, and confirm that a pending document becomes searchable. [PostgreSQL dump and restore](https://www.postgresql.org/docs/17/app-pgrestore.html) · [Compose port override](https://docs.docker.com/reference/compose-file/merge/#replace-value)

## Design

[Architecture](architecture.md) · [Original Part 2 spec](../.scratch/spec.md) · [Latest proposed changes](../.scratch/performant-filesystem/spec.md) · [Implementation tickets](../.scratch/performant-filesystem/issues/)
