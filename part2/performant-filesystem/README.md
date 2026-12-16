# Grand Charter file workspace

## Start with Docker Compose

Install Docker with the Compose v2.20 or newer plugin and start the Docker daemon. The default setup uses local ports **8000** for the workspace and **9980** for the Collabora editor.

Run this from the repository root.

```sh
make workspace
docker compose ps
```

Optional upload, staging, and cache settings go in the root `.env`. Run `make env` to create it from the template.

Open [the workspace](http://localhost:8000) in desktop Chrome. The web service applies migrations and seeds the demo accounts and the **Drafts**, **Signed**, and **Private** folders. The indexer processes uploads in the background.

All three local demo accounts use the password **`demo-password`**.

| Account | Access |
| --- | --- |
| `admin` | Workspace administration, named permissions, and guest links |
| `writer` | Read and Write in Drafts and Signed |
| `reader` | Read in Drafts and Signed |

### Verify the demo

1. Sign in as `writer`, open **Drafts**, and upload a small text file with a distinctive phrase. Open the file to preview it, then use **Search** to find it by name and, after indexing, by its contents.
2. Drag the item onto **Signed** or move it from **Manage**. Moves require Write access to the item, its current folder, and the destination. Download the file from Signed to verify the move.
3. Sign in as `admin` to manage permissions or create a guest link. Open the guest link in an incognito window to check its scope. Select **Edit** on a `.doc` or `.docx` file’s preview to open it in Collabora.

You can also drop a folder from your computer, select several items for download, and preview supported images, PDFs, and text files. Plain-text editing and extracted searchable text each have a 2 MiB limit. Larger files remain available for filename search and download.

### Check startup or stop the stack

If the workspace fails to start, check the service status and logs. For Word editor startup issues, check `collabora`. For files that appear by name but never by content, check `indexer`.

```sh
docker compose ps
docker compose logs --tail=100 db web indexer collabora
```

From the repository root, stop the stack with the command below. PostgreSQL metadata and uploaded files persist in the named Docker volumes.

```sh
docker compose down
```

## Develop locally without Docker

Use Python **3.12–3.14** with `venv` support on Linux or macOS. The Docker image uses Python 3.14. This quick start uses SQLite and supports running the workspace and its indexer. Use the Compose stack for PostgreSQL full-text search and a running Collabora editor. Legacy `.doc` text extraction uses `antiword` or `catdoc`, both installed in the Docker image. [Django 6.0 Python compatibility](https://docs.djangoproject.com/en/6.0/releases/6.0/#python-compatibility)

From the repository root, run `make setup` once and then `make workspace-local`. Run `make indexer-local` in another terminal to test content search. To run the setup and startup commands directly, use `part2/performant-filesystem` as your working directory.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
DJANGO_DEBUG=1 python manage.py runserver 127.0.0.1:8000
```

Open [the local workspace](http://127.0.0.1:8000) and use the demo accounts above. SQLite metadata and uploaded files live under `.data/`. Start the indexer in another terminal in the same directory when testing content search.

```sh
. .venv/bin/activate
python manage.py index_files
```

To use a local PostgreSQL server instead, create a database and a role that owns it. Set `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` before running the migrations, seeding, and starting both processes. Give the role permission to create a database if you plan to run Django’s test suite against PostgreSQL.

## Run the tests

From `part2/performant-filesystem`, run the Django suite against PostgreSQL and then run the small HTTP workload against the running Compose stack.

```sh
docker compose exec -T web python manage.py test
python3 scripts/stress.py --small
```

The stress script requires Python 3 on the host and uses the running indexer. It creates a uniquely named folder and reports upload, download, browse, and search timings. See the [full workloads and recorded results](docs/benchmarks.md).

Folder pages show up to 100 entries and search pages show up to 50 matches. API clients can request the same paging behavior with `?cursor=` and follow the returned `next_cursor` or `previous_cursor`. Include the original search filters on follow-up requests. Cursor links expire after 24 hours. Use one `DJANGO_SECRET_KEY` across web replicas so links work on any replica.

Use **Search this folder** to include descendants within a selected folder. Choose **Start of filename** for prefix matching or **Anywhere in filename** for substring matching. The API accepts `folder=<uuid>`, `mode=name`, and `mode=name_contains`. Large member ZIP downloads show a preparation status while the archive worker builds the file. [Worker and archive setup](docs/operations.md)

## Code layout

| Location | Responsibility |
| --- | --- |
| `filesystem/` | Django settings, WSGI entry point, and project routes |
| `workspace/urls.py` | Workspace routes and feature URL modules |
| `workspace/views.py`, `catalog.py`, `uploads.py` | Member pages and API, item mutations, and batch uploads |
| `workspace/access.py`, `guest_access.py`, `sharing.py` | Named permissions, guest-link scope, and guest pages |
| `workspace/downloads.py`, `storage.py` | Download planning, ZIP streaming, and blob storage |
| `workspace/search.py`, `editing.py`, `wopi.py` | Search and indexing, previews, and document editing |
| `workspace/templates/`, `workspace/static/`, `workspace/tests/` | UI templates and assets, and the Django test suite |

See [workspace operations](docs/operations.md) for database inspection, upload limits, move history, cleanup, and backup and restore. See [architecture](architecture.md), the [original Part 2 spec](../.scratch/spec.md), and the [implementation tickets](../.scratch/performant-filesystem/issues/) for design details.
