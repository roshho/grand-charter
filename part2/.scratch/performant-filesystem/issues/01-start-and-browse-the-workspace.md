# 01 — Start and browse the workspace

**What to build:** An evaluator starts the local app, signs in with a seeded account, and browses the folders that account can read. A writer can create a folder and see it immediately.

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] Docker Compose starts Django and PostgreSQL locally. Running the seed setup again preserves existing accounts and workspace items.
- [ ] Seed an administrator, writer, and reader and a folder tree that demonstrates the difference between their access levels.
- [ ] Members can sign in and out. Workspace data requires an authenticated member with access to the requested item.
- [ ] The catalog gives each item a stable ID. Browsing uses inherited access and explicit rules, and a writer can create a folder under a writable parent.
- [ ] Verify in Chrome and over HTTP that a reader can browse permitted folders, a writer can create one, and direct requests cannot open restricted folders.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
