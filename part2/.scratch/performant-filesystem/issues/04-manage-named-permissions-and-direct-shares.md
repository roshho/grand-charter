# 04 — Manage named permissions and direct shares

**What to build:** An administrator sets named access on a shared folder and makes an exception for one file. The recipient can open a direct share without browsing the file's parent.

**Blocked by:** 01 Start and browse the workspace

**Status:** ready-for-agent

- [ ] The admin table distinguishes explicit access from inherited access. Administrators can set Read, Write, or Deny and clear a rule to restore inheritance.
- [ ] Verify a folder grant flows to its descendants, the nearest explicit rule wins, and a deeper direct grant can reopen access below a denial.
- [ ] Shared with me shows directly readable items with private parents. Item details and paths omit hidden ancestors.
- [ ] Non-administrators cannot change named permissions, including through direct HTTP requests.
- [ ] Exercise the same seeded member through folder browsing, Shared with me, and direct item requests to verify consistent access.

[Part 2 spec](../../spec.md) · [Architecture](../../../performant-filesystem/architecture.md)
