# Workspace operations

Run the commands in this guide from `part2/performant-filesystem`.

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

Open [Adminer](http://localhost:8081), select **PostgreSQL**, enter `db` as the server, and use `filesystem` as both the username and database. Use the `POSTGRES_PASSWORD` under `services.db.environment` in [compose.yaml](../compose.yaml). Press **Ctrl+C** in the Adminer terminal to stop the viewer.

Browse `workspace_item` for files and folders, `workspace_accessrule` for explicit read, write, and deny rules, and `auth_user` for account names. Refresh after making changes in the workspace to see the latest data.

## Upload limits and move history

Uploads default to **8 GiB per file** and **24 GiB of shared staging reservations**. Set `FILESYSTEM_MAX_UPLOAD_BYTES` and `FILESYSTEM_STAGING_BUDGET_BYTES` in bytes before starting Compose to fit the available disk. The smaller limit caps each staged file. Direct multipart uploads use the per-file limit without reserving local disk space. An oversized selection is rejected before transfer. Busy staging space and a full disk return retryable errors. The next upload reclaims any staging file whose upload process exited.

Operators can read successful moves as JSON lines with `docker compose exec -T web python manage.py list_moves`. Each entry contains the actor, item, source and destination folder IDs, and time.

## Use shared object storage

Set `FILESYSTEM_S3_BUCKET` and give both the web service and indexer credentials for a private bucket. Use the runtime's AWS credentials or the standard AWS environment variables. The app needs object reads and writes, multipart listing and abort, and bucket listing for recovery and optional cleanup. Keep the file volume for existing disk-backed files and local staging.

| Setting | Default | Purpose |
| --- | --- | --- |
| `FILESYSTEM_S3_PREFIX` | `grand-charter/blobs` | Dedicated object prefix for this workspace |
| `FILESYSTEM_S3_ENDPOINT_URL` | AWS endpoint | Optional S3-compatible endpoint reachable by Django |
| `FILESYSTEM_S3_PUBLIC_ENDPOINT_URL` | Server endpoint | Optional endpoint reachable by the browser |
| `FILESYSTEM_S3_MULTIPART_MIN_BYTES` | 64 MiB | Size at which uploads go directly to the bucket |
| `FILESYSTEM_S3_DIRECT_DOWNLOADS` | Off | Enable 60-second signed URLs for authorized original-file downloads |

Allow the workspace origin to send `PUT`, `GET`, and `HEAD` using bucket CORS. Allow the `x-amz-checksum-sha256` request header and expose `ETag` for resuming. Configure a bucket lifecycle rule to abort incomplete uploads after the time users have to retry. Previously issued signed download URLs are usable until they expire. Guest downloads, previews, archives, and requests with byte ranges still pass through application authorization. [S3 CORS settings](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ManageCorsUsing.html) · [S3 presigned URLs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html)

## Reclaim unused storage

To inspect storage that can be reclaimed, stop the web app, indexers, and archiver and run `docker compose run --rm --no-deps web python manage.py prune_storage`. Pass `--apply` to remove the reported unreferenced files while the services are stopped. The command preserves bytes referenced by current files, version history, and generated archives. Deleting a file removes its history, making unreferenced bytes eligible for the next cleanup.

Include `--objects` to inspect the configured bucket prefix as well. The command preserves objects still referenced by a pending upload. For backups, retain or snapshot the bucket alongside PostgreSQL so saved revisions can still resolve their immutable blob keys.

## Configure hot file reads

Each web worker caches small file bytes after a second recent access. Authorization still runs before each preview or download. The cache uses immutable blob keys, so a new upload or edit reads the new bytes without an invalidation call. Restoring an older version may reuse its bytes with a fresh revision validator.

Set `FILESYSTEM_FILE_CACHE_BYTES` to change the default **32 MiB per process** and `FILESYSTEM_FILE_CACHE_MAX_FILE_BYTES` to change the default **512 KiB per file**. Set the total to zero to disable the cache. Budget memory per web process. Larger files stream from storage. Each replica warms independently, so measure storage reads and cache effectiveness on the deployed backing store.

Administrators can read the handling process's counters at `/api/storage/metrics/`. Set `FILESYSTEM_STORAGE_METRICS_LOG_SECONDS=60` to emit cumulative JSON snapshots in each active process. Aggregate deltas by host, PID, and process start time. Compute the hit rate as hits divided by hits plus misses. Bypasses, object GET and HEAD calls, and direct redirects have separate counters. `web_file_response_bytes` counts advertised bytes in successful file responses, including ranges. Aborted transfers and streaming ZIPs require access logs for actual bytes sent.

## Adjust indexing capacity

Sign in as an administrator and open **Indexing**. The live page shows queue depth, the oldest waiting job, p95 time from queue entry to searchable for the last 50 completed revisions, and the worker processes. Retry a failed job from this page after addressing its reported cause. The retry applies to the current revision.

Choose **Automatic scaling** or a fixed count and apply it. The setting takes effect on the supervisor's next poll. A departing worker finishes its current job. The Compose indexer service hosts one supervisor, which grows and shrinks its child processes inside the running container.

| Environment variable | Default | Purpose |
| --- | ---: | --- |
| `INDEXER_MIN_WORKERS` | 1 | Warm capacity when there is no backlog |
| `INDEXER_MAX_WORKERS` | 4 | Upper bound on worker processes |
| `INDEXER_IDLE_SECONDS` | 15 | How long the queue must stay idle before automatic scale-down |

Set these bounds before starting the Compose indexer. An independently run workspace configured with PostgreSQL can start the same supervisor with `python manage.py run_indexers`. For the SQLite quick start, use `python manage.py index_files`.

### Scale indexers across hosts

Use one `python manage.py index_files --replica` process per replica. The workers use the existing queue and report their host, process ID, and lease activity on **Indexing**. Run the Compose supervisor or the distributed workers for a given database. Each replica takes one PostgreSQL advisory lock from the shared slot range defined by `INDEXER_MAX_WORKERS`. Configure the same limit across replicas. Use a direct or session-preserving PostgreSQL connection for these workers.

The [Kubernetes example](../deploy/indexers.yaml) runs one warm replica and allows four. Replace the image reference and supply `filesystem-runtime` with the database, shared signing key, and object storage configuration for the workspace. Store a read-only PostgreSQL DSN under `dsn` in `filesystem-indexer-scaler`. Apply the Django migrations before starting workers. Grant the scaler database role access to the `workspace_indexer_scale` view in the app schema. The view counts busy workers, allocates capacity for groups of four waiting jobs, and weighs each waiting job individually once the oldest waits 15 seconds. Adjust the KEDA maximum and `INDEXER_MAX_WORKERS` together. [KEDA PostgreSQL scaler](https://keda.sh/docs/2.21/scalers/postgresql/)

Workers on separate machines need shared access to file bytes. Use the private bucket or mount the same shared file volume for any existing disk-backed files. The example uses object storage with local scratch space.

### Build large ZIPs in the background

The Compose archiver processes member downloads of at least 250 files or over 100 MiB when the selection requires a ZIP. It prepares an archive separately from the web request. It expires generated files after one hour. When a member opens a completed download the web app verifies that the current file revisions and access still match. With a bucket configured the app redirects to a signed object URL valid for up to 60 seconds.

Set `FILESYSTEM_BACKGROUND_ARCHIVES=1` on the web app and run `python manage.py build_archives` to enable the same behavior outside Compose. The [Kubernetes archiver example](../deploy/archiver.yaml) uses the same runtime secret and an ephemeral staging volume. Size scratch space for the maximum allowed archive and ZIP overhead per concurrent build. `FILESYSTEM_ARCHIVE_MAX_BYTES` defaults to 8 GiB of source file bytes. Each build allows up to 20,000 files. Small selections and guest archives use the streaming download path.

## Tune filename search

The prefix mode uses the partial B-tree index installed by migration `0009_filename_prefix`. For installations with frequent selective substring searches, apply [the optional trigram SQL](../deploy/filename-trigram.sql) with `psql -f deploy/filename-trigram.sql` after selecting the workspace database and an authorized database role. The index is built concurrently. Substring search also runs without that index. Compare selective terms and broad matches on the deployment corpus before keeping the index. [PostgreSQL trigram index support](https://www.postgresql.org/docs/17/pgtrgm.html#PGTRGM-INDEX)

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
