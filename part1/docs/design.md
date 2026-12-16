# Part 1 design

## Where the tools belong

| Location | Responsibility |
| --- | --- |
| `frontend/app.js` | Browser session state, navigation, JSON download, and snapshot comparison |
| `frontend/catalog-panels.js` and `frontend/relationship-graph.js` | Catalog rendering and relationship review |
| `frontend/query-panel.js` | SQL drafting and query results |
| `backend/catalog/` | PostgreSQL catalog extraction, JSON shape inference, and schema cleanup review. Relationship discovery and evidence belong here. |
| `backend/query/` | English-to-SQL translation and query execution. Query plan validation and compilation belong here when the shared access flow is added. |
| `backend/postgres.js` | PostgreSQL connection settings, TLS, and the shared read-only transaction |
| `backend/server.js` | HTTP entry point and request handling |
| `test/` | Unit tests, integration tests, and the disposable PostgreSQL fixture |

Add `backend/access/` when accounts and datasource permissions are introduced. A `tools/` folder would make sense for adapters if a CLI or tool server needs to expose these functions. The adapters can call the catalog and query modules directly.

## Current interaction

```mermaid
sequenceDiagram
    actor User as Local user
    participant UI as Browser
    participant App as Loopback server
    participant PG as PostgreSQL
    participant Model as Vercel AI Gateway
    User->>UI: Paste PostgreSQL URL and analyze
    UI->>App: POST /api/schema with connection URL
    App->>PG: Read catalogs using supplied role
    PG-->>App: Catalog metadata
    App-->>UI: Schema snapshot
    opt User samples interfaces or exports a complete capture
        UI->>App: POST /api/interfaces
        App->>PG: Locate JSON columns and run bounded sample queries
        App-->>UI: Observed shapes and sampling coverage
    end
    Note over User,UI: Browse, export, and compare snapshots in the browser
    opt Reviewer requests join suggestions
        UI->>App: POST /api/join-suggestions for a selected table
        App->>PG: Check eligible joins with bounded samples
        PG-->>App: Aggregate match counts
        App-->>UI: Evidence and check statuses
        Note over User,UI: Save join decisions for this datasource and role
    end
    User->>UI: Ask an English question
    UI->>App: POST /api/generate with question, selected schema, and approved joins
    App->>Model: Request structured SQL draft and explanation
    Model-->>App: Structured SQL draft
    App-->>UI: Draft and explanation
    User->>UI: Review or edit the draft and click Run
    UI->>App: POST /api/query with the URL and SQL
    App->>PG: Run a read-only transaction and fetch a bounded preview
    PG-->>App: Query rows
    App-->>UI: Result preview
```

The current app is single-user and listens on loopback. The supplied PostgreSQL role determines database access. The application has no account, workspace membership, or per-user policy. The browser supplies the model's catalog context and can submit edited SQL. Execution uses a read-only transaction, a 10-second statement timeout, and a 100-row preview. PostgreSQL object privileges and row policies govern which data a database role can read. [Transaction access modes](https://www.postgresql.org/docs/16/sql-set-transaction.html) · [PostgreSQL privileges](https://www.postgresql.org/docs/16/ddl-priv.html)

## Infer and review implicit relationships

The current graph includes declared foreign keys and on-demand checks of plausible single-column joins. The browser saves review decisions per datasource and role and includes them in its JSON export. It checks the reviewed column types and target unique index definitions against each fresh catalog before reusing an approval. See the [relationship graph spec](../.scratch/relationship-graph/spec.md) for the acceptance tests.

1. Start with the declared foreign keys. Preserve schema-qualified names and the order of columns in composite keys.
2. Propose candidate joins from compatible column types, naming conventions such as `project_id`, and an unconditional unique target key.
3. Check up to ten candidates using at most 250 source rows per candidate. PostgreSQL returns the distinct non-null keys checked and matched. The graph marks small samples, denied reads, timeouts, and checks left incomplete.
4. Label edges **Declared**, **Suggested**, or **Approved**. A reviewer decides whether to approve or dismiss each suggestion after inspecting its evidence.

Future additions include ORM evidence if source code is available, evidence for undeclared composite keys, cardinality and join-path previews, and schema drift reporting for persisted reviews.

## Shared user access and restricted SQL

```mermaid
flowchart TD
    U[User] --> S[Sign in with the organization identity provider]
    S --> A[Server checks workspace membership and datasource permissions]
    A --> C[Read approved catalog scope]
    C --> M[Model proposes a structured query plan]
    M --> V[Server validates plan and compiles parameterized SQL]
    V --> P[User reviews draft and confirms execution]
    P --> R[Server rechecks user permissions and catalog version]
    R --> DB[Execute with scoped PostgreSQL role]
    DB --> UI[Return bounded result to user]
```

| Workspace permission | Allowed actions |
| --- | --- |
| Viewer | Browse approved schema metadata and export that same scope. |
| Analyst | View metadata, generate drafts, and run bounded previews on assigned datasets. |
| Administrator | Manage memberships and approved datasources, review inferred joins, and revoke access. Grant data permissions separately. |

Keep datasource credentials server-side. The browser selects a datasource ID, and the server maps it to an approved connection and catalog scope. Check membership on schema, draft, and execution requests. Filter snapshots before sending them, since the browser can retain all metadata it receives. Use a PostgreSQL role with grants scoped to the approved data. For shared tables, enforce and test row-level policies under the actual execution role. Use a role without table ownership or `BYPASSRLS`. Record the user, datasource, and outcome in an audit log. [PostgreSQL privileges](https://www.postgresql.org/docs/16/ddl-priv.html) · [Row security policies](https://www.postgresql.org/docs/16/ddl-rowsecurity.html)

Have the model return an operation, relation and column IDs, filters, join IDs, and requested ordering. Start with selection, count, grouping, and approved joins. Build the context from the server's authorized catalog for that user. Validate every identifier, operator, filter value, and join against that catalog. Compile the validated plan to parameterized SQL with server-selected identifiers. Present the compiled SQL for review. On Run, execute the server-stored plan associated with the current user, datasource, and catalog version. Keep the existing read-only transaction and row cap, and add a response byte limit and a per-user execution budget for shared use. [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

## Handle values outside a dropdown

The explorer currently displays PostgreSQL enum labels under **Types & objects**. A future filter or classification dropdown needs to handle two cases.

- **PostgreSQL enum filters.** Build choices from the live enum labels and validate the selected value on the server. For a `draft`, `active`, and `complete` enum, a request for *closed* should ask which approved status the user means. A reviewed alias can map a business term to an existing label. Refresh the catalog and invalidate the draft if the enum changes before execution. [PostgreSQL enums](https://www.postgresql.org/docs/16/datatype-enum.html)
- **App or model categories.** Return an explicit outcome such as `ready`, `needs_clarification`, or `unsupported`, with the original text available for a clarification message. Use stable category IDs for saved values. If the application accepts proposed categories, keep the proposal pending until an admin approves a mapping or changes the taxonomy. Handle provider refusals and incomplete responses as distinct outcomes. [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

For the *closed* example, the server can return a clarification with the canonical options from the authorized catalog.

```json
{
  "status": "needs_clarification",
  "field": "project_status",
  "requested": "closed",
  "choices": ["draft", "active", "complete"]
}
```

## Verification to add with the next features

| Feature | Fixture case and expected result |
| --- | --- |
| Implicit composite joins | Verify each ordered key tuple against a unique target. Keep partial matches unconfirmed. |
| User permissions | A viewer cannot run a query. An analyst cannot access another workspace's datasource or rows. Revoked access blocks execution of an earlier draft. |
| Query planning | Disallowed relations, columns, operators, and ambiguous or unapproved joins produce a clear validation error before a DB query. Slow plans and oversized results stop at enforced limits. |
| Enum handling | Unknown labels request clarification. An approved alias resolves to a canonical value. A stale label invalidates a draft. Refused or incomplete model responses leave the Run action disabled. |

For shared deployment, establish datasource and user permissions before exposing query execution. Add the restricted query plan and enum handling once the catalog scope is in place.
