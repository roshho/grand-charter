# Grand Charter

This repository contains two independent apps with a shared setup at the root.

## Local setup

Install Make, Node.js 22.12 or newer with npm, and Python 3.12–3.14 with `venv` support. Debian and Ubuntu package that support as `python3-venv` for their default Python. Install Docker with Compose v2.20 or newer to run the sample PostgreSQL database or the full file workspace.

Run these commands from the repository root.

```sh
make setup
make test
```

`make setup` creates `.env` from [.env.example](.env.example) on the first run. Edit `.env` to enable text-to-SQL with `AI_GATEWAY_API_KEY` or override local defaults. The explorer accepts its PostgreSQL connection URL in the browser.

| App | Start from the root | Local address | Guide |
| --- | --- | --- | --- |
| Part 1 · PostgreSQL Schema Explorer | `make explorer` | `http://127.0.0.1:4173` | [Database connection and sample fixture](part1/README.md) |
| Part 2 · File workspace | `make workspace` | `http://localhost:8000` | [Demo accounts and workspace setup](part2/performant-filesystem/README.md) |

Run `make fixture` to start the explorer's sample PostgreSQL database. Run `make workspace-local` for a SQLite workspace without Docker and `make indexer-local` in a second terminal for content indexing. `make help` lists all targets.

Part 1 uses a Python Flask and psycopg backend that serves a React frontend built by Vite. Part 2 uses Django and has its own Python requirements and Docker image in `part2/performant-filesystem/`. The root `compose.yaml` provides the entry point for the workspace's Docker stack.

See the [scalability spec](docs/scalability-spec.md) for the changes and verification across both apps.

## Assessment instructions

### Part 1 — SQL Database Schema Extraction

Given a sql database connection with populated data, write an application to extract the full schema, relationships, enums, indexes, and interfaces (objects that are used in code but not necessarily defined by schema).
Use the read-only connection URL supplied with the assessment.

We will provide credentials to a read-only clone of our staging DB. Would be good to also have a frontend for users to add their credentials, explore the extracted database and interfaces, and download the schema as JSON.

Include Text to SQL query functions, and any other automations you deem relevant

### Part 2 — Performant Filesystem

Use whatever frameworks/language you want. The only thing is to not use any premade libraries for file management.

Build a hosted file system (think Google Drive, Microsoft Sharepoint etc.). Users should be able to upload files, folders, drag and drop folders and files, move files in and out of each other. Viewing/downloading files would be good too.

Users should be able to search and query through the files.

This will be assessed on code quality, efficiency, usability, and stress tests.
