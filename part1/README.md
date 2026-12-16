# PostgreSQL Schema Explorer

## Start the explorer

Install Python **3.12–3.14** with `venv` support and Node.js **22.12 or newer** with npm. Use a PostgreSQL **14 or newer** server you can reach, or start the sample database below. Flask and psycopg handle API requests. Vite builds the React frontend, and the Python process serves the build and API on the same local address.

From the repository root, run `make setup` once and then `make explorer`. To set up and run just the explorer directly, use these commands and leave the process running.

```sh
cd part1
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
npm run build
.venv/bin/python -m backend.server
```

Open [Schema Explorer](http://127.0.0.1:4173), paste a PostgreSQL connection URL, and select **Analyze schema**. Use a read-only role. The supplied staging URL initially opens `postgres`. Select **tuliplaw** in the database picker to explore the populated database.

### Try the sample database

With Docker running and Docker Compose v2 installed, run `make fixture` from the repository root. The PostgreSQL 16 fixture loads sample data automatically and listens on local port `55432`. The direct command from `part1` is below.

```sh
docker compose -f test/compose.yaml up -d --wait
```

Paste this fixture URL into the explorer.

```text
postgres://explorer:explorer_fixture_password@127.0.0.1:55432/schema_explorer_test
```

Select `catalog_fixture.projects` to find the `organization_id` foreign key and the `active_projects_by_organization` index. Under **Interfaces**, select **Sample JSON interfaces** to see the structure of `projects.metadata`. Download the JSON and choose the same file under **Compare** to see zero changes.

To see an empty-table candidate, select the `isolated_fixture` schema, open **Table cleanup**, and choose **Scan tables**.

To try the patient example, focus `patient_fixture.patients` in **Relationship graph** and select **Check rows and cardinality**. Demographics and preferences allow at most one row per patient. Notes happen to have one row in the fixture and can have more. `patient_providers` links patients to providers, and `patient_summary` joins the one-to-one details and counts encounters while keeping one row per patient.

### Local settings

Run `make env` from the repository root to create `.env` from [.env.example](../.env.example). Set these values in the root `.env` and restart the explorer. An existing `part1/.env` overrides the root file. Shell variables take precedence over both files.

| Variable | When to set it |
| --- | --- |
| `PORT` | Use another local port if `4173` is occupied. Open the URL printed at startup. |
| `PGSSLROOTCERT` | Give the path to a PEM certificate bundle if your remote PostgreSQL server uses a private CA. |
| `AI_GATEWAY_API_KEY` | Enable text-to-SQL drafting, the AI guide, and AI cleanup proposals with a Vercel AI Gateway key. |
| `AI_GATEWAY_MODEL` | Override the default `openai/gpt-4.1-mini`. Choose a Gateway model that supports structured output. |
| `EXPLORER_REUSE_CONNECTIONS` | Set to `1` to reuse authenticated connections for repeated catalog-only reads. |

The explorer listens on loopback and keeps the connection URL in memory for the active tab. It verifies TLS on remote connections and uses the AWS certificate bundle for RDS unless `PGSSLROOTCERT` is set. If the connection fails, check that the server is reachable and that the URL includes a username and database name. If the database is empty, check the database picker.

## Explore a snapshot

- Browse tables, views, columns, foreign keys, indexes, enums, sequences, routines, triggers, and row security policies. **Download JSON** exports the selected database. **Compare** lists changes against an earlier export.
- **Schema review** reports enum types with matching labels or no recorded dependents, enum labels that differ only by case or spacing, matching ordinary B-tree indexes, and invalid indexes. The JSON export includes the findings and suggested actions. Check application queries and business meanings before planning a migration.
- **Table cleanup** scans the selected schema or all schemas in read-only batches. It proposes removal for standalone tables with zero rows and no declared foreign keys or recorded external dependents. Tables the connection cannot verify are counted separately. It also flags tables in the same schema with matching column names, types, and nullability as possible merges. With AI Gateway configured, **Ask AI for a proposal** sends candidate metadata and returns a recommendation and review checklist. Check application usage and business meaning before planning any change.
- **Interfaces** samples JSON and JSONB shapes on demand. Select a schema or choose a relation first to sample that selection. Each sample reads up to 25 rows per eligible relation and skips values over 16 KiB. Downloading or saving a snapshot requests full-database sampling and records its time and coverage. Declared application interfaces require the application’s source code.
- **Relations** shows up to 12 matches per page. **Relationship graph** shows incoming and outgoing foreign keys, including ordered column pairs and validation status. Use **Schema overview** and its search to explore schemas beyond the 500-node and 1,000-edge drawing limits.
- **Check rows and cardinality** in the focused graph counts up to 250 rows visible to the connected role for the selected table and its direct neighbors. It distinguishes foreign keys with an enforced unique source key from keys that allow repeated children. **Also references** shows where a child connects to another parent. The check returns aggregate counts and key definitions.
- **Compare snapshots** can save a capture in the current browser for the combination of database host, port, database, and role. Use **Refresh schema** to get a new capture, then select an earlier saved snapshot or upload an export. Diffs show recorded view dependencies, enum columns, and referencing foreign keys when available. Saved snapshots include catalog metadata and stay in that browser.
- **Suggest joins** checks plausible single-column joins using up to 250 source rows per candidate. Approvals and dismissals are kept in the browser for the connected host, database, and role while the reviewed columns and target unique index definitions still match. The export includes the review under `suggestedRelationships`.

### Text to SQL

SQL drafts can use approved joins between tables in the selected context. The draft shows the approved joins it cites. Editing the SQL clears those draft citations.

Set `AI_GATEWAY_API_KEY` as shown above and restart the explorer. The Python backend sends the question and relevant table, column, foreign-key, and enum metadata to AI Gateway. In large catalogs, mention a table or column name to help the explorer select relevant tables and their join neighbors. If a name is ambiguous, qualify it with the schema. Review or edit the draft before running it. The explorer executes it in a read-only transaction with a 10-second statement timeout and a 100-row preview. [Create an AI Gateway API key](https://vercel.com/docs/ai-gateway/getting-started#create-an-api-key)

```dotenv
AI_GATEWAY_API_KEY=your_vercel_ai_gateway_key
```

## Run the tests

Run these commands from `part1` after installing the Python and npm dependencies. Unit tests use Python's `unittest` and Node's test runner.

```sh
npm test
```

Start the sample database for the integration and browser tests. Both suites start their own explorer process.

```sh
docker compose -f test/compose.yaml up -d --wait
npm run test:integration
```

With the current sample fixture running, use `npm run eval:text-to-sql` to verify catalog context and reference query results for eleven questions. Add `-- --live` to send those questions and the sample catalog to AI Gateway and compare the results of its drafts. Live runs require the API key and use model credits.

The browser suite also needs `agent-browser` on your `PATH` and a Chrome installation. [agent-browser installation](https://agent-browser.dev/installation)

```sh
npm install --global agent-browser
agent-browser install
npm run test:browser
```

If Chrome is already installed, you can point `AGENT_BROWSER_EXECUTABLE_PATH` at its executable when running the browser tests. [Use an existing Chrome installation](https://agent-browser.dev/installation#custom-browser)

The integration suite checks extraction, read-only query limits, and join evidence against PostgreSQL. The browser suite covers relationship diagrams, edge details, and review export, including a 560-relation schema.

The explorer can reuse a structural capture of the same connection for 45 seconds. **Refresh schema** requests a fresh capture. The server allows eight concurrent PostgreSQL reads and up to four for one host and port. Saturated clients receive a retry hint. SQL previews contain up to 100 rows within a 512 KiB response budget.

Optional connection reuse retains up to eight idle catalog connections across identities. It closes idle connections after 10 seconds and retires each connection after 30 seconds. SQL previews and interface sampling use fresh sessions. Benchmark a running fixture with `.venv/bin/python -m test.connection_bench`. Set `EXPLORER_BENCHMARK_URL` for another reachable database or `EXPLORER_BENCHMARK_ONE_WAY_MS` to add transport delay to the loopback fixture.

Stop the explorer with **Ctrl+C**. To remove the disposable fixture, run the following command. PostgreSQL fixture data is recreated on the next start.

```sh
docker compose -f test/compose.yaml down
```

## Code layout

| Location | Responsibility |
| --- | --- |
| `frontend/app.jsx` | Connection flow, shared snapshot state, navigation, and JSON export and comparison |
| `frontend/catalog-panels.jsx` and `frontend/foreign-key-panel.jsx` | Relation, foreign-key, object, interface, and review panels |
| `frontend/query-panel.jsx` | SQL drafting, execution, and result display |
| `frontend/relationship-graph.jsx` | Relationship diagram and join-suggestion review |
| `backend/catalog/` | Catalog queries, JSON shape inference, schema review, and join evidence |
| `backend/query/` and `backend/gateway.py` | Read-only query execution, SQL drafting, and catalog explanations |
| `backend/server.py` | HTTP routes, local request checks, and serving the React build |
| `test/` | Unit, integration, and browser tests and the sample PostgreSQL fixture |

See the [design notes](docs/design.md) and [relationship graph spec](.scratch/relationship-graph/spec.md) for more detail.
