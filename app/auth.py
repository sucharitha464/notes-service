"""Bearer-token authentication.

Tokens are random, shown to the user once at creation, and stored only as a
SHA-256 hash. A fast hash is fine here (unlike passwords) because the tokens
are 256-bit random values, so brute-forcing the hash is not feasible.
"""
import hashlib
import secrets
from functools import wraps

from flask import g, request

from .db import get_db
from .errors import Unauthorized


def new_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def require_auth(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise Unauthorized("Missing or malformed Authorization header (expected 'Bearer <token>')")
        row = get_db().execute(
            "SELECT id, name FROM users WHERE token_hash = ?", (hash_token(token.strip()),)
        ).fetchone()
        if row is None:
            raise Unauthorized("Invalid token")
        g.user = {"id": row["id"], "name": row["name"]}
        return view(*args, **kwargs)

    return wrapper


def current_user_id() -> int:
    return g.user["id"]
