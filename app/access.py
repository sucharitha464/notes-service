"""Authorization rules, kept in one place so they're easy to audit.

Policy:
- A private note (team_id IS NULL) is visible only to its author.
- A team note is visible to, and editable by, every member of that team.
- Only the author can delete a note.
- Anything you can't see is reported as 404, not 403, so ids of other
  teams' notes don't leak.
"""
from .db import get_db
from .errors import Forbidden, NotFound

# SQL fragment for "notes the user (bound as :uid) can see". Used by both
# single-note lookups and list queries so the two can never disagree.
VISIBLE_NOTES_SQL = """
    (n.team_id IS NULL AND n.created_by = :uid)
    OR n.team_id IN (SELECT team_id FROM memberships WHERE user_id = :uid)
"""


def is_member(user_id: int, team_id: int) -> bool:
    row = get_db().execute(
        "SELECT 1 FROM memberships WHERE team_id = ? AND user_id = ?", (team_id, user_id)
    ).fetchone()
    return row is not None


def require_member(user_id: int, team_id: int) -> None:
    if not is_member(user_id, team_id):
        raise NotFound("Team not found")


def require_author(user_id: int, note) -> None:
    if note["created_by"] != user_id:
        raise Forbidden("Only the note's author can delete it")
