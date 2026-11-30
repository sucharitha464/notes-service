# Notes Service

A REST backend for a note-taking service shared by several small teams. Users can keep private notes or share notes with a team. Every member of a team can read and edit that team's notes, and concurrent edits are detected rather than silently lost.

**Stack:** Python 3.11+ · Flask · Pydantic v2 · SQLite (stdlib `sqlite3`, FTS5) · pytest

## Running it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

flask --app app run            # http://127.0.0.1:5000, DB file: ./notes.db
NOTES_DB=/tmp/dev.db flask --app app run   # choose a different DB file

python -m pytest -q            # 36 tests, each with its own fresh database
```

The schema is applied automatically on startup. There's nothing to migrate and no external services to run.

## Quick tour

```bash
# Create two users. Each response includes a bearer token, shown only once.
ALICE=$(curl -s -X POST localhost:5000/users -H 'Content-Type: application/json' -d '{"name":"alice"}' | python -c 'import sys,json;print(json.load(sys.stdin)["token"])')
BOB_JSON=$(curl -s -X POST localhost:5000/users -H 'Content-Type: application/json' -d '{"name":"bob"}')
BOB_ID=$(echo "$BOB_JSON" | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')
BOB=$(echo "$BOB_JSON" | python -c 'import sys,json;print(json.load(sys.stdin)["token"])')

# Alice creates a team and adds Bob
curl -s -X POST localhost:5000/teams -H "Authorization: Bearer $ALICE" -H 'Content-Type: application/json' -d '{"name":"platform"}'
curl -s -X POST localhost:5000/teams/1/members -H "Authorization: Bearer $ALICE" -H 'Content-Type: application/json' -d "{\"user_id\": $BOB_ID}"

# Alice writes a team note; Bob edits it and passes the version he read
curl -s -X POST localhost:5000/notes -H "Authorization: Bearer $ALICE" -H 'Content-Type: application/json' \
     -d '{"title":"Q3 plan","body":"draft","tags":["roadmap"],"team_id":1}'
curl -s -X PATCH localhost:5000/notes/1 -H "Authorization: Bearer $BOB" -H 'Content-Type: application/json' \
     -d '{"version":1,"body":"revised"}'

# Alice saves using the stale version 1, so the service returns 409 with the current note
curl -s -X PATCH localhost:5000/notes/1 -H "Authorization: Bearer $ALICE" -H 'Content-Type: application/json' \
     -d '{"version":1,"body":"mine"}'

# Search
curl -s "localhost:5000/notes?q=plan&tag=roadmap" -H "Authorization: Bearer $ALICE"
```

## API

Every endpoint except `POST /users` and `/health` requires `Authorization: Bearer <token>`.

| Method | Path | Description |
|---|---|---|
| `POST` | `/users` | Create a user. Returns `{id, name, token}`. The token is shown only once. |
| `GET` | `/me` | The authenticated user. |
| `POST` | `/teams` | Create a team. The creator becomes a member. |
| `GET` | `/teams` | Teams I belong to. |
| `GET` | `/teams/{id}` | Team details (members only). |
| `GET` | `/teams/{id}/members` | List members. |
| `POST` | `/teams/{id}/members` | Add a member: `{user_id}`. |
| `DELETE` | `/teams/{id}/members/{user_id}` | Remove a member or leave the team. The last member can't leave. |
| `POST` | `/notes` | Create: `{title, body?, tags?, team_id?}`. Omitting `team_id` makes the note private. |
| `GET` | `/notes` | List visible notes, newest first. Filters: `team_id`, `private=true`, `tag`, `q`, `limit` (1–100, default 20), `cursor`. |
| `GET` | `/notes/{id}` | Get a note. |
| `PATCH` | `/notes/{id}` | Partial update: `{version, title?, body?, tags?}`. Returns `409` if `version` is stale. |
| `DELETE` | `/notes/{id}` | Delete (author only). |

A note looks like this:

```json
{ "id": 1, "team_id": 1, "title": "Q3 plan", "body": "revised", "version": 2,
  "created_by": 1, "updated_by": 2, "created_at": "2026-11-30T20:15:01.123Z",
  "updated_at": "2026-11-30T20:16:44.502Z", "tags": ["roadmap"] }
```

List responses are `{"items": [...], "next_cursor": "..." | null}`. Every error uses this shape:

```json
{ "error": { "code": "validation_error", "message": "...", "details": [...] } }
```

Status codes: `401` for a bad or missing token, `403` when you can see a note but aren't allowed to delete it, `404` for anything missing or not visible to you, `409` for a version conflict or a membership conflict, and `422` for validation errors.

## Design choices I spent the most time on

### 1. Optimistic concurrency, so edits aren't silently lost

The service exists to share notes inside teams, so two people editing the same note is the expected case. With plain last-write-wins, one person's work disappears without anyone knowing.

Each note has a `version`. `PATCH` requires the version the client last read. The check and the write happen in one statement, `UPDATE ... WHERE id = ? AND version = ?`. If no row matches, someone else saved first. The client gets a `409` whose `details.current` holds the latest note, so it can merge or show a diff without making another request.

- **Why not pessimistic locks?** Locks need lease timeouts and cleanup when a client disappears mid-edit. They also block people for the whole time they're typing. Conflicts on small teams are rare, so detecting them is cheaper than preventing them.
- **Why not CRDTs or operational transforms?** Real-time collaborative editing is a frontend-heavy feature with a very different scope. Versioning gets correctness now, and a merge layer could be added on top later.
- **Why `version` in the body instead of `ETag`/`If-Match`?** It's explicit, easy to see in the request, and easy for any client to send. `If-Match` is the more HTTP-native option and would be a small addition (see below).
- `version` is required, not optional. If it were optional, clients would skip it and you'd be back to last-write-wins.

### 2. One access-control rule, used everywhere, that never reveals what you can't see

The sharing model is deliberately simple. A note is either **private** (`team_id` is null, so only its author can see it) or belongs to **exactly one team** (every member can read and edit it). Deleting is limited to the author, because it's the one action that can't be undone.

The visibility rule lives as one SQL predicate in `app/access.py`. `GET /notes/{id}`, `PATCH`, `DELETE`, list, and search all use it. Because there's only one definition, a single-note lookup and a list query can't disagree, and access is checked in the database instead of by filtering in Python after loading rows.

If you can't see a note or team, you get `404`, not `403`, so nobody can probe ids to discover other teams' data. `403` is used only when you can already see the resource (deleting a teammate's note).

- **Considered and rejected:** per-note ACLs (sharing with individual users or several teams). They're more flexible, but they make every query, and the mental model, more complicated. For "several small teams," team-level sharing covers the common case.
- Leaving a team revokes access right away, because access comes from current membership and isn't copied onto notes.

### 3. SQLite with raw SQL, FTS5 search, and keyset pagination

- **SQLite:** a reviewer can clone and run it with no Docker or database server. With WAL mode, readers don't block the writer, which is plenty for a few small teams. Writes use `BEGIN IMMEDIATE`, so any read-then-write sequence is serialized. Moving to Postgres later would mostly mean changing the connection layer and the FTS syntax.
- **Raw SQL instead of an ORM:** the important logic (the visibility predicate, the compare-and-swap update) is meant to be read and reviewed. In plain SQL, a reviewer can see exactly what runs.
- **Search:** an FTS5 index over title and body, kept in sync by triggers so application code can't forget to update it. User input is tokenized and each term is quoted, so a query like `"`, `AND`, or `title:x` can't inject FTS syntax or cause a 500. That case is covered by parametrized tests. Terms are prefix-matched, and all terms must match.
- **Pagination:** keyset on `id` with opaque base64 cursors, not `OFFSET`. Pages don't skip or repeat rows when notes are inserted mid-scroll, and performance doesn't degrade on deep pages. The cursor is opaque so the sort key can change later without breaking clients.
- **Tags** live in their own table, normalized (trimmed, lowercased, de-duplicated), so filtering by tag is an indexed lookup.

## Tradeoffs and known limitations

- **Open registration.** `POST /users` needs no authentication, which keeps the service easy to try out. In production, users would come from SSO or an admin invite flow.
- **No team roles.** Any member can add or remove members. That's reasonable for small trusted teams, but it isn't enough for larger ones.
- **A note's team is fixed after creation.** There's no moving notes between teams or turning a private note into a team note. Moving would need authorization on both sides, and I left it out.
- **Search results are ordered newest first, not by relevance.** Ranking by relevance would make keyset pagination more complicated, and for small teams recency is usually what people want.
- **Hard deletes.** There's no trash or undo.
- **Single process, single file.** The service doesn't scale horizontally as-is.

## If I had more time

**Add**
- `ETag` on `GET` and `If-Match` on `PATCH`, as a standard alternative to the body `version`.
- Note revision history, which also makes conflict resolution friendlier: show what changed since your version.
- Soft delete with a trash view, and restore.
- Team roles (owner and member) and invite-based membership. Token rotation and revocation.
- Sort options (`updated_at`), relevance-ranked search mode, and search snippets or highlighting.
- An OpenAPI spec, generated from the Pydantic models, plus request logging, rate limiting, and a Dockerfile.

**Change**
- Move to Postgres with proper migrations (Alembic) once there's more than one instance or real write concurrency.
- Separate a thin service layer from the route handlers. At this size the handlers are short enough that the extra layer would mostly add indirection.

**Stop doing**
- Issuing long-lived opaque tokens from an open endpoint. Delegate identity to an IdP and validate its tokens.

## Project layout

```
app/
  __init__.py      app factory and blueprint registration
  schema.sql       tables, indexes, FTS5 index and sync triggers
  db.py            per-request connection, transactions
  auth.py          bearer tokens (stored hashed)
  access.py        the authorization rules, all in one place
  schemas.py       Pydantic request models (unknown fields rejected)
  errors.py        error types and the JSON error envelope
  routes/          users, teams, notes
tests/             pytest suite: auth, teams, notes, concurrency, search, pagination
```
