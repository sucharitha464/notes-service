import os

from flask import Flask

from .db import close_db, init_db
from .errors import register_error_handlers


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.environ.get("NOTES_DB", "notes.db"),
        JSON_SORT_KEYS=False,
    )
    if config:
        app.config.update(config)

    init_db(app.config["DATABASE"])
    app.teardown_appcontext(close_db)
    register_error_handlers(app)

    from .routes import notes, teams, users

    app.register_blueprint(users.bp)
    app.register_blueprint(teams.bp)
    app.register_blueprint(notes.bp)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app
