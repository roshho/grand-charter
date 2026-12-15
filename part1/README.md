# PostgreSQL Schema Explorer

Requires Node.js 22.9 or newer and access to a PostgreSQL 14+ server.

- `frontend/` contains the browser interface and snapshot comparison.
- `backend/catalog/` contains schema extraction and JSON interface inference.
- `backend/query/` contains English-to-SQL translation and read-only query execution.
- `test/` contains the unit, integration, and browser tests and a disposable PostgreSQL fixture.

See [Part 1 design](docs/design.md) for the current flow, user access, and enum handling. The [relationship graph spec](.scratch/relationship-graph/spec.md) covers the graph and proposed join suggestions.

Run these commands from the `grand-charter` directory.

```sh
cd part1
npm ci
npm start
```

Open [Schema Explorer](http://127.0.0.1:4173), paste the staging connection URL, and select **Analyze schema**. The supplied URL opens `postgres`. Select **tuliplaw** in the database picker to view the populated database on the same server.

- Browse tables, views, columns, foreign keys, indexes, enums, sequences, routines, triggers, and row security policies. **Download JSON** exports a snapshot of the selected database. **Compare** accepts an earlier export and lists added, removed, and changed objects.
- **Schema review** reports enum types with matching labels or no recorded dependents, enum labels that differ only by case or spacing, matching ordinary B-tree indexes, and invalid indexes. The JSON snapshot includes the findings and suggested actions. Check application queries and business meanings before planning a migration. A reference table is worth reviewing when users need to manage the list of choices themselves.
- **Interfaces** shows structural types observed in JSON and JSONB fields. Sampling reads up to 25 rows per eligible relation and ignores values larger than 16 KiB. The export includes coverage gaps and property shapes. Scalar sample values stay out of the export. Declared application interfaces require the application's source code.
- **Relationship graph** shows incoming and outgoing foreign keys for a selected relation, including standalone tables. Switch to **Schema overview** to browse all relations in scope. Select an edge in the diagram or the relationship table to inspect its ordered column pairs and validation status.
- **Suggest joins** checks plausible single-column joins for the focused table. PostgreSQL returns match counts from up to 250 source rows per candidate. Review the counts before approving or dismissing a suggestion. **Download JSON** includes the current review under `suggestedRelationships` when available. The review lasts until you analyze a fresh snapshot.

### Text to SQL

Add your Vercel AI Gateway key to `part1/.env` and restart `npm start`. [Create an AI Gateway API key](https://vercel.com/docs/ai-gateway/getting-started#create-an-api-key)

```dotenv
AI_GATEWAY_API_KEY=your_vercel_ai_gateway_key
```

The Vercel AI SDK sends the question and selected catalog context through AI Gateway. The default model is `openai/gpt-4.1-mini`. To change it, set `AI_GATEWAY_MODEL` to a Gateway model ID that supports structured output. Review or edit the draft before running it. The query runs in a read-only transaction with a 10-second statement timeout and a 100-row preview.

The server listens on loopback and keeps connection credentials in memory for the active tab. Remote connections verify TLS. AWS RDS uses the AWS certificate bundle, and other private CAs can be configured with `PGSSLROOTCERT`. Use a read-only PostgreSQL role for exploration.

## Verify the explorer

Run these commands from `part1`.

```sh
npm test
docker compose -f test/compose.yaml up -d --wait
npm run test:integration
npm run test:browser
```

The unit tests cover interface inference, snapshot comparison, schema review, and the mocked model response. The integration tests use the real HTTP server and a local PostgreSQL 16 fixture to check extraction, read-only query limits, and join evidence under restricted reads and timeouts. The browser tests require `agent-browser` and Chrome. They check the diagram, edge details, and review export, including a 460-relation schema.

To check the interface in a browser, keep the fixture running, start the app with `npm start`, and connect using `postgres://explorer:explorer_fixture_password@127.0.0.1:55432/schema_explorer_test`. Select the `projects` table under `catalog_fixture`. It should show the `organization_id` foreign key and `active_projects_by_organization` index. **Interfaces** should show `projects.metadata`. Download the JSON and upload it under **Compare** to see zero changes.

Stop the disposable database when you finish.

```sh
docker compose -f test/compose.yaml down
```
