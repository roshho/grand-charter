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

Uploads default to **8 GiB per file** and **24 GiB of shared staging reservations**. Set `FILESYSTEM_MAX_UPLOAD_BYTES` and `FILESYSTEM_STAGING_BUDGET_BYTES` in bytes before starting Compose to fit the available disk. The smaller limit caps each file. An oversized selection is rejected before transfer. Busy staging space and a full disk return retryable errors. The next upload reclaims any staging file whose upload process exited. Keep disk space available for previously published files as well as incoming transfers.

Operators can read successful moves as JSON lines with `docker compose exec -T web python manage.py list_moves`. Each entry contains the actor, item, source and destination folder IDs, and time.

## Reclaim unused storage

To inspect storage that can be reclaimed, stop the web app and indexer and run `docker compose run --rm --no-deps web python manage.py prune_storage`. Pass `--apply` to remove the reported unreferenced files while both processes are stopped. The command preserves bytes referenced by the current file and by version history. Deleting a file removes its history, making unreferenced bytes eligible for the next cleanup.

## Configure hot file reads

Each web worker caches small file bytes after a second recent access. Authorization still runs before each preview or download. The cache uses immutable blob keys, so a new upload or edit reads the new bytes without an invalidation call. Restoring an older version may reuse its bytes with a fresh revision validator.

Set `FILESYSTEM_FILE_CACHE_BYTES` to change the default **32 MiB per process** and `FILESYSTEM_FILE_CACHE_MAX_FILE_BYTES` to change the default **512 KiB per file**. Set the total to zero to disable the cache. Budget memory per web process. Larger files stream from storage. Each replica warms independently, so measure storage reads and cache effectiveness on the deployed backing store.

## Adjust indexing capacity

Sign in as an administrator and open **Indexing**. The live page shows queue depth, the oldest waiting job, p95 time from queue entry to searchable for the last 50 completed revisions, and the worker processes. Retry a failed job from this page after addressing its reported cause. The retry applies to the current revision.

Choose **Automatic scaling** or a fixed count and apply it. The setting takes effect on the supervisor's next poll. A departing worker finishes its current job. The Compose indexer service hosts one supervisor, which grows and shrinks its child processes inside the running container.

| Environment variable | Default | Purpose |
| --- | ---: | --- |
| `INDEXER_MIN_WORKERS` | 1 | Warm capacity when there is no backlog |
| `INDEXER_MAX_WORKERS` | 4 | Upper bound on worker processes |
| `INDEXER_IDLE_SECONDS` | 15 | How long the queue must stay idle before automatic scale-down |

Set these bounds before starting the Compose indexer. An independently run workspace configured with PostgreSQL can start the same supervisor with `python manage.py run_indexers`. For the SQLite quick start, use `python manage.py index_files`.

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
