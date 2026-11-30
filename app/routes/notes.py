import base64
import binascii

from flask import Blueprint, request

from ..access import VISIBLE_NOTES_SQL, require_author, require_member
from ..auth import current_user_id, require_auth
from ..db import get_db, transaction, utcnow
from ..errors import ApiError, Conflict, NotFound
from ..schemas import CreateNote, ListNotesQuery, UpdateNote

bp = Blueprint("notes", __name__)

NOTE_COLUMNS = (
    "id", "team_id", "title", "body", "version",
    "created_by", "updated_by", "created_at", "updated_at",
)


def _load_tags(db, note_ids: list[int]) -> dict[int, list[str]]:
    if not note_ids:
        return {}
    placeholders = ",".join("?" * len(note_ids))
    rows = db.execute(
        f"SELECT note_id, tag FROM note_tags WHERE note_id IN ({placeholders}) ORDER BY tag",
        note_ids,
    ).fetchall()
    tags: dict[int, list[str]] = {i: [] for i in note_ids}
    for r in rows:
        tags[r["note_id"]].append(r["tag"])
    return tags


def _serialize(rows) -> list[dict]:
    db = get_db()
    tags = _load_tags(db, [r["id"] for r in rows])
    return [{**{k: r[k] for k in NOTE_COLUMNS}, "tags": tags[r["id"]]} for r in rows]


def _get_visible_note(db, note_id: int, uid: int):
    row = db.execute(
        f"SELECT n.* FROM notes n WHERE n.id = :id AND ({VISIBLE_NOTES_SQL})",
        {"id": note_id, "uid": uid},
    ).fetchone()
    if row is None:
        raise NotFound("Note not found")
    return row


def _replace_tags(db, note_id: int, tags: list[str]) -> None:
    db.execute("DELETE FROM note_tags WHERE note_id = ?", (note_id,))
    db.executemany(
        "INSERT INTO note_tags (note_id, tag) VALUES (?, ?)", [(note_id, t) for t in tags]
    )


@bp.post("/notes")
@require_auth
def create_note():
    data = CreateNote.model_validate(request.get_json(silent=True) or {})
    uid, now = current_user_id(), utcnow()
    if data.team_id is not None:
        require_member(uid, data.team_id)
    with transaction() as db:
        cur = db.execute(
            """INSERT INTO notes (team_id, title, body, created_by, updated_by, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (data.team_id, data.title, data.body, uid, uid, now, now),
        )
        _replace_tags(db, cur.lastrowid, data.tags)
        row = db.execute("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _serialize([row])[0], 201, {"Location": f"/notes/{row['id']}"}


def _encode_cursor(note_id: int) -> str:
    return base64.urlsafe_b64encode(f"id:{note_id}".encode()).decode()


def _decode_cursor(cursor: str) -> int:
    """Cursors are opaque to clients so the pagination key can change later."""
    try:
        kind, _, value = base64.urlsafe_b64decode(cursor.encode()).decode().partition(":")
        if kind != "id":
            raise ValueError
        return int(value)
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise ApiError("Invalid cursor") from None


def _fts_query(text: str) -> str | None:
    """Turn free text into a safe FTS5 query: every word must match, as a
    prefix. Quoting each term means user input can't inject FTS syntax
    (AND/OR/NEAR, stray quotes, column filters) or cause a syntax error."""
    terms = [t.replace('"', '""') for t in text.split()]
    return " ".join(f'"{t}"*' for t in terms) or None


@bp.get("/notes")
@require_auth
def list_notes():
    """List visible notes, newest first, with optional filters.

    Query params: team_id, private=true, tag, q (full-text), limit, cursor.
    Pagination is keyset-based on id, so pages stay stable while notes are
    being added (no skipped or duplicated rows, unlike OFFSET).
    """
    query = ListNotesQuery.model_validate(request.args.to_dict())
    uid = current_user_id()
    where = [f"({VISIBLE_NOTES_SQL})"]
    params: dict = {"uid": uid, "limit": query.limit + 1}

    if query.team_id is not None:
        require_member(uid, query.team_id)
        where.append("n.team_id = :team_id")
        params["team_id"] = query.team_id
    if query.private:
        where.append("n.team_id IS NULL")
    if query.tag:
        where.append("EXISTS (SELECT 1 FROM note_tags t WHERE t.note_id = n.id AND t.tag = :tag)")
        params["tag"] = query.tag.strip().lower()
    if query.q and (fts := _fts_query(query.q)):
        where.append("n.id IN (SELECT rowid FROM notes_fts WHERE notes_fts MATCH :fts)")
        params["fts"] = fts
    if query.cursor:
        where.append("n.id < :after")
        params["after"] = _decode_cursor(query.cursor)

    rows = get_db().execute(
        f"SELECT n.* FROM notes n WHERE {' AND '.join(where)} ORDER BY n.id DESC LIMIT :limit",
        params,
    ).fetchall()

    has_more = len(rows) > query.limit
    rows = rows[: query.limit]
    return {
        "items": _serialize(rows),
        "next_cursor": _encode_cursor(rows[-1]["id"]) if has_more else None,
    }


@bp.get("/notes/<int:note_id>")
@require_auth
def get_note(note_id: int):
    row = _get_visible_note(get_db(), note_id, current_user_id())
    return _serialize([row])[0]


@bp.patch("/notes/<int:note_id>")
@require_auth
def update_note(note_id: int):
    """Partial update guarded by optimistic concurrency.

    The UPDATE only matches if the stored version equals the client's
    version, so check-and-write is a single atomic statement. A mismatch
    means someone else saved first: return 409 with the current note so the
    client can merge and retry rather than silently clobbering their work.
    """
    data = UpdateNote.model_validate(request.get_json(silent=True) or {})
    uid = current_user_id()
    changes = data.model_dump(exclude_unset=True, exclude={"version", "tags"})

    with transaction() as db:
        current = _get_visible_note(db, note_id, uid)
        sets = ", ".join(f"{col} = :{col}" for col in changes)
        sql = (
            "UPDATE notes SET "
            + (sets + ", " if sets else "")
            + "version = version + 1, updated_by = :uid, updated_at = :now "
            "WHERE id = :id AND version = :version"
        )
        params = {**changes, "uid": uid, "now": utcnow(), "id": note_id, "version": data.version}
        cur = db.execute(sql, params)
        if cur.rowcount == 0:
            raise Conflict(
                "Note was modified by someone else; reload and retry",
                {"current": _serialize([current])[0]},
            )
        if data.tags is not None:
            _replace_tags(db, note_id, data.tags)
        row = db.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    return _serialize([row])[0]


@bp.delete("/notes/<int:note_id>")
@require_auth
def delete_note(note_id: int):
    uid = current_user_id()
    with transaction() as db:
        note = _get_visible_note(db, note_id, uid)
        require_author(uid, note)
        db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    return "", 204
