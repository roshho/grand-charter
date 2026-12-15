# Grand Charter Part 2 — Performant Filesystem

Status: ready-for-agent

[Latest Part 2 change specification](performant-filesystem/spec.md)

## Problem Statement

A team needs one place to upload, organize, edit, find, and download files. Team members need different access to the same folder tree. An administrator also needs to share a specific document or folder with a guest while keeping its parent folders private. The evaluator needs to run the app locally and verify that it stays responsive during large transfers and searches.

## Solution

Build a browser file manager backed by a local web service and durable storage. Team members sign in and get a folder tree, search, previews, editing, and transfers based on their access. An administrator manages individual permissions in a table and can issue revocable, read-only guest links for specific items. The take-home runs in desktop Chrome with Django, PostgreSQL, and Collabora started through Docker Compose.

## User Stories

1. As an evaluator, I want to start the application with Docker Compose, so that I can run the take-home locally.
2. As an evaluator, I want seeded administrator, writer, and reader accounts, so that I can exercise the access rules immediately.
3. As a team member, I want to sign in and out, so that the app applies my permissions when people share a machine.
4. As a team member, I want to browse readable folders and files, so that I can navigate the workspace without seeing restricted items.
5. As a team member, I want a Shared with me view for items inside private folders, so that I can reach a directly shared item without seeing its ancestors.
6. As a writer, I want to create and rename folders, so that I can organize the workspace.
7. As a writer, I want to drop files and folders together or use a picker, so that I can upload from my computer either way.
8. As a writer, I want uploads to preserve nested folders, including empty folders, so that a directory keeps its structure.
9. As a writer, I want to queue a large batch and see progress per item, so that I can tell what has finished while uploads continue.
10. As a writer, I want failed or interrupted uploads to show Retry, so that I can resend a file from the beginning.
11. As a writer, I want an upload to offer Skip or Keep both when the destination already has that name, so that I can decide whether to add a second copy.
12. As a writer, I want Keep both to choose a unique name such as `report (1).docx`, so that I can distinguish the two files.
13. As a writer, I want a same-name folder conflict to apply to the whole incoming folder, so that Keep both preserves both trees.
14. As a writer, I want to move files and folders between locations where I have permission, so that I can reorganize the tree.
15. As a writer, I want to resolve move conflicts with Skip or Keep both, so that a move preserves existing items at the destination.
16. As a team member, I want a moved item to inherit permissions from its destination, so that access stays consistent with its new location.
17. As a team member, I want direct shares and denials to stay with an item when it moves, so that deliberate exceptions continue to apply.
18. As a writer, I want a confirmation before deletion, so that I can review a permanent action.
19. As a reader, I want to preview images, PDFs, and plain text in the browser, so that I can inspect them before downloading.
20. As a writer, I want to edit plain-text files such as TXT, Markdown, CSV, and JSON in the browser, so that I can save small changes to the same file.
21. As a writer, I want to edit DOC and DOCX files in the browser and save them in their original format, so that a legacy Word file stays usable as a DOC.
22. As a reader, I want to download a file in its original format, so that I can open and use it locally.
23. As a reader, I want to download a folder containing readable files as a ZIP, so that I can retrieve its permitted contents in one transfer.
24. As a reader, I want large multi-file selections to download as one ZIP, so that I can retrieve them without managing many individual downloads.
25. As a reader, I want to see when a tracked download fails and retry it, so that I can recover from an interrupted transfer.
26. As a reader, I want to search by filename across the workspace, so that I can find files regardless of format.
27. As a reader, I want keyword search inside DOC, DOCX, common text files, and selectable PDF text, so that I can find relevant files whose names give no clue.
28. As a reader, I want to combine a search with file type and size filters, so that I can narrow the results.
29. As a reader, I want a readable content match to include a short snippet, so that I can see why the result matched.
30. As a team member, I want search, previews, edits, and downloads to follow the same access rules as browsing, so that private content stays private.
31. As an administrator, I want a permissions table for each file and folder, so that I can see users' access and change it in one place.
32. As an administrator, I want to grant Read or Write to a folder, so that the same access applies to children by default.
33. As an administrator, I want to deny access or change the access level on a particular descendant, so that I can make exceptions inside a shared folder.
34. As an administrator, I want to share one file with a named account even when its parent is private, so that the recipient can see just the intended item.
35. As an administrator, I want to create a read-only guest link for a file or folder, so that an outside recipient can open it without creating an account.
36. As an administrator, I want to exclude particular items from a folder's guest link, so that I can share the folder while keeping those items private.
37. As an administrator, I want to revoke a guest link, so that I can stop future access through it.
38. As a guest, I want a file link to open just that file, so that I can preview or download it without learning where it lives.
39. As a guest, I want a folder link to start at the shared folder, so that I can browse and download readable contents without seeing its parent or siblings.
40. As an evaluator, I want uploaded files, accounts, permissions, and pending indexing jobs to survive a restart, so that I can verify persistence.
41. As an evaluator, I want to exercise large folders, large files, and overlapping transfers with generated fixtures, so that I can assess efficiency without private data.

## Implementation Decisions

- Run one team workspace locally, with desktop Chrome as the acceptance browser. Design for one active user at a time and several overlapping transfers from that user. Use Django for the web app and sign-in, PostgreSQL for accounts, hierarchy, permissions, search, and jobs, and persistent local storage for file bytes. Docker Compose starts the app, database, background worker, and Collabora.
- Implement folder management, access rules, and transfer coordination in the app. Use general-purpose libraries for HTTP, database access, document extraction, and ZIP generation. Use Collabora for document editing.
- Give each item a stable identity and store its parent and display name in PostgreSQL. Store file bytes under generated storage keys. Renames and moves change hierarchy metadata and preserve file identity, contents, and explicit access rules.
- Support No access, Read, and Write per named user. Write includes Read and permits creation, editing, renaming, moves, and deletion where the operation's access checks pass. A folder grant flows to descendants. The closest explicit rule determines effective access, including explicit denials. An administrator manages grants and sees whether a rule is explicit or inherited in the permissions table.
- A directly shared item can be opened from Shared with me even when the recipient cannot browse its parent. Give the recipient the item's display name and permitted contents. Omit restricted ancestors from breadcrumbs, search, and download metadata.
- Require Write on the item, source folder, and destination folder for a move. Preserve explicit shares, denials, and guest links. Recalculate inherited access from the new location. A user with access only through the old folder loses it after the move. A writer with effective access in the destination can still open the item there. Disallow moving a folder inside itself or a descendant.
- Authorize reads and mutations on the server. Apply the same effective rules to navigator entries, search matches and snippets, previews, editor launch and save, direct downloads, and archive contents. Scope guest authorization to the specific link and its exclusions.
- Let the administrator issue and revoke read-only, unguessable guest links. A file link exposes a single item. A folder link is rooted at the selected folder and covers current and future descendants, with exclusions for individual files and subfolders. Show when a destination has an active guest link before a move that would make the item readable through it. For the take-home, demonstrate guest links against the local app in an incognito window.
- Detect conflicts by destination name regardless of content. Offer Skip or Keep both for files and whole folders on upload or move, with the next available numbered name for Keep both. Preserve the extension for files and the full tree for folders. An editor save updates the existing file. Deletion requires confirmation and Write on the items being deleted and the parent being changed.
- Queue uploads with bounded concurrency and show progress and final status per transfer. Stream incoming bytes to temporary storage and publish a file after the upload is complete. Record indexing work durably with the committed file. Retry interrupted transfers from the beginning and recover pending indexing after a service restart. Identify upload retries so a lost completion response cannot create an extra copy.
- Generate ZIP archives on demand for any selected folder with readable files underneath, a selection of six or more files, or a multi-file selection over 100 MiB in total. Preserve readable relative paths and stream the output with bounded memory. Download a single file in its original format and transfer smaller file selections individually.
- In desktop Chrome, track downloads through the save operation and mark the transfer Complete after the write closes successfully. Report transfer or write errors as Failed with Retry. Record save-picker dismissal as cancellation. When the save API is unavailable, hand off to the browser and show Sent to browser.
- Preview images, PDFs, and plain text in the browser. Save edits to common UTF-8 text formats in place. Use local Collabora for DOC and DOCX. Preserve the original extension and format, authorize editor callbacks, and publish edits atomically. Reindex after a successful save.
- Search all readable filenames and extracted text from DOC, DOCX, common text formats, and selectable PDF text. Use PostgreSQL full-text indexing for content and combine search with type and byte-size filters. Make filenames searchable after upload and content searchable after the worker finishes. Keep an uploaded file available if extraction fails and surface the indexing status.

## Testing Decisions

- Use the running app's HTTP interface as the main test seam, with browser acceptance tests for drag-and-drop, transfer status, previews, editing, and guest navigation. Verify what users can see, open, or change and what persists after a restart. The repository currently has no Part 2 implementation or existing test suite.
- Exercise permissions with an administrator, a writer, a reader, a directly shared recipient, and an anonymous guest. Test inheritance, explicit denials, direct shares inside private folders, moves that change inherited access, exclusions, revocation, and consistent denial across search and file operations.
- Check that a move preserves direct permissions, changes inherited permissions, and prevents an old-folder-only reader from opening the moved item. Test skip and keep-both for file and folder conflicts and verify that deletion requires confirmation.
- Cover folder upload with nested and empty folders, interrupted uploads and downloads followed by retry, and restart recovery after a completed upload with pending indexing. Test archive decisions at five and six files and at exactly and above 100 MiB. Verify that archive contents match what the requester can read.
- Round-trip TXT, DOC, and DOCX edits. Save and reopen a legacy DOC with representative formatting, verify its original format, and check that the new text replaces the old search results. Use PDFs with selectable text and scans to verify which words become searchable.
- Start with a 1,000-file folder upload, a 10,000-item search corpus, and a 500 MiB file. Exercise concurrent transfers from one account and record elapsed time, peak memory, and responsive browsing and search during transfers. These are provisional stress cases because the brief gives no sizes or performance thresholds.

## Out of Scope

- Part 1 database schema extraction and text-to-SQL.
- Public deployment for the take-home, multi-tenant workspaces, and real-time coauthoring.
- Desktop sync, mounted drives, and resumable byte-range transfers.
- OCR for scanned PDFs, semantic search, and question answering over file contents.
- Trash and restore, automatic folder merges, and archive formats beyond ZIP.

## Further Notes

- Local hosting and live folder guest links with admin-set exclusions are the defaults for the two guest-link decisions left open in the discussion. A guest on another machine needs a reachable deployment of the same app.
- The Part 2 brief permits frameworks and disallows premade file-management libraries. This spec uses libraries for supporting capabilities while the app owns the file-manager behavior.
- Collabora documents editing support for both DOC and DOCX and provides an ARM64 image. Local container startup and the DOC save round-trip remain acceptance checks. [Supported editing formats](https://github.com/CollaboraOnline/online.mirror/blob/main/discovery.xml), [Collabora container images](https://hub.docker.com/r/collabora/code/tags)
