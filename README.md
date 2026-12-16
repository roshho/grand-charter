# Grand Charter

Each part runs independently. Start with the setup guide for the app you want to run.

| App | Local address | Setup |
| --- | --- | --- |
| Part 1 · PostgreSQL Schema Explorer | `http://127.0.0.1:4173` | [Connect a database or start the sample fixture](part1/README.md) |
| Part 2 · File workspace | `http://localhost:8000` | [Start the workspace and sign in with a demo account](part2/performant-filesystem/README.md) |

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
