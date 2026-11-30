from flask import Blueprint, g, request

from ..auth import new_token, require_auth
from ..db import transaction, utcnow
from ..schemas import CreateUser

bp = Blueprint("users", __name__)


@bp.post("/users")
def create_user():
    """Open registration. Returns the API token exactly once.

    In production this would be replaced by SSO / an admin-only invite flow;
    see README "Tradeoffs".
    """
    data = CreateUser.model_validate(request.get_json(silent=True) or {})
    token, token_hash = new_token()
    now = utcnow()
    with transaction() as db:
        cur = db.execute(
            "INSERT INTO users (name, token_hash, created_at) VALUES (?, ?, ?)",
            (data.name, token_hash, now),
        )
    return {"id": cur.lastrowid, "name": data.name, "created_at": now, "token": token}, 201


@bp.get("/me")
@require_auth
def me():
    return g.user
