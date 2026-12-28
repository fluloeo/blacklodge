# Architecture

```text
Browser ─────┐
             ├─ https ─ Proxy ─┬─ Sign-in    app/server.py
AI agent ────┘                 │     ↑ who is it?
   MCP                         └─ API        FastAPI
                                     ├─ PostgreSQL + pgvector ─┐
                                     ├─ Files ─────────────────┤
                                     └─ Notion                 │
                                                               │
                                  Worker ──────────────────────┘
                                     └─ arXiv
```

## Parts

| Folder | What it is |
|---|---|
| `nextstack/api.py` | Puts the API together. The modules beside it hold one subject each: tasks, library, search, teams, Notion |
| `nextstack/mcp.py`, `nextstack/mcp_tools/` | The MCP server. Its tools call the same routes as the page, so they obey the same rules |
| `nextstack/worker.py`, `nextstack/index_handlers.py` | Background work: PDFs from arXiv, reading of abstracts, similarity of papers |
| `nextstack/migrations/`, `nextstack/*_access.sql` | Tables, functions and rights in PostgreSQL |
| `nextstack/web/` | The interface. |
| `app/` | The sign-in: a small server of its own with accounts, passkeys and sessions in SQLite. Beside it lie the files that it shares with the pages: `static/`, `fonts/` |
| `docker/`, `compose.yaml` | Containers |

## Decisions

**Teams are kept apart by the database.** Every request sets the person and the team for its transaction, and row-level security policies do the rest. The tables belong to `blacklodge_owner`; the API works as `blacklodge_api` and the worker as `blacklodge_worker`, which own nothing. Changes that need more rights are functions in the database that check the role of the person. The API does not start under a role that could pass by the policies.

**Nothing is overwritten silently.** Tasks, stages, documents and settings have a revision. A change names the revision it was made from. When somebody has been faster, the answer is 409 and the page shows both versions. In Notion, which has no revisions, the text from before the edit is compared with what is there now.

**The queue is in PostgreSQL.** A job is added in the same transaction as the change that needs it. A worker takes it for a limited time and has to extend it. When a worker dies, the job is taken again, five times at most. The result is saved together with the mark that the job is done.

**Files are named by their content.** A PDF is stored under its SHA-256, is written aside first and appears only when it is complete. Files that nothing refers to are deleted later.

**The search model runs here.** The abstract is found on the first three pages of the PDF and becomes one vector of 384 numbers. Papers with a cosine similarity of 0.53 or more are connected on the map. The model runs in a process of its own and gives its memory back at once. It understands English; a request in another language is answered by words alone.

**Notion is a guest.** A team connects its own workspaces, and their tokens are sealed with AES-GCM. Pages are kept as copies on the disk, so they open at once and are read again in the background. What each column of a table means is a setting of the site; the table in Notion does not change.

**One API process.** The queue of Notion edits lives in its memory. That is enough for small teams; do not start a second copy.
