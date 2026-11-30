"""Teams and membership.

Small, trusted teams: any member may add or remove members. There are no
team roles yet (see README "If I had more time").
"""
from flask import Blueprint, request

from ..access import require_member
from ..auth import current_user_id, require_auth
from ..db import get_db, transaction, utcnow
from ..errors import Conflict, NotFound
from ..schemas import AddMember, CreateTeam

bp = Blueprint("teams", __name__)


def _team_dict(row) -> dict:
    return {k: row[k] for k in ("id", "name", "created_by", "created_at")}


@bp.post("/teams")
@require_auth
def create_team():
    data = CreateTeam.model_validate(request.get_json(silent=True) or {})
    uid, now = current_user_id(), utcnow()
    with transaction() as db:
        cur = db.execute(
            "INSERT INTO teams (name, created_by, created_at) VALUES (?, ?, ?)",
            (data.name, uid, now),
        )
        db.execute(
            "INSERT INTO memberships (team_id, user_id, joined_at) VALUES (?, ?, ?)",
            (cur.lastrowid, uid, now),
        )
    return {"id": cur.lastrowid, "name": data.name, "created_by": uid, "created_at": now}, 201


@bp.get("/teams")
@require_auth
def list_my_teams():
    rows = get_db().execute(
        """SELECT t.* FROM teams t JOIN memberships m ON m.team_id = t.id
           WHERE m.user_id = ? ORDER BY t.id""",
        (current_user_id(),),
    ).fetchall()
    return {"items": [_team_dict(r) for r in rows]}


@bp.get("/teams/<int:team_id>")
@require_auth
def get_team(team_id: int):
    require_member(current_user_id(), team_id)
    row = get_db().execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
    return _team_dict(row)


@bp.get("/teams/<int:team_id>/members")
@require_auth
def list_members(team_id: int):
    require_member(current_user_id(), team_id)
    rows = get_db().execute(
        """SELECT u.id, u.name, m.joined_at FROM memberships m JOIN users u ON u.id = m.user_id
           WHERE m.team_id = ? ORDER BY m.joined_at, u.id""",
        (team_id,),
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


@bp.post("/teams/<int:team_id>/members")
@require_auth
def add_member(team_id: int):
    require_member(current_user_id(), team_id)
    data = AddMember.model_validate(request.get_json(silent=True) or {})
    with transaction() as db:
        if db.execute("SELECT 1 FROM users WHERE id = ?", (data.user_id,)).fetchone() is None:
            raise NotFound("User not found")
        cur = db.execute(
            "INSERT OR IGNORE INTO memberships (team_id, user_id, joined_at) VALUES (?, ?, ?)",
            (team_id, data.user_id, utcnow()),
        )
        if cur.rowcount == 0:
            raise Conflict("User is already a member of this team")
    return {"team_id": team_id, "user_id": data.user_id}, 201


@bp.delete("/teams/<int:team_id>/members/<int:user_id>")
@require_auth
def remove_member(team_id: int, user_id: int):
    """Members can remove others or leave. A team always keeps at least one
    member so its notes never become orphaned and unreachable."""
    require_member(current_user_id(), team_id)
    with transaction() as db:
        count = db.execute(
            "SELECT COUNT(*) FROM memberships WHERE team_id = ?", (team_id,)
        ).fetchone()[0]
        cur = db.execute(
            "DELETE FROM memberships WHERE team_id = ? AND user_id = ?", (team_id, user_id)
        )
        if cur.rowcount == 0:
            raise NotFound("User is not a member of this team")
        if count == 1:
            raise Conflict("Cannot remove the last member of a team")  # rolls back
    return "", 204
