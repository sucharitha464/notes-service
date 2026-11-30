"""Request validation models. Unknown fields are rejected so typos fail loudly."""
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_TAGS = 20


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateUser(Strict):
    name: str = Field(min_length=1, max_length=100)


class CreateTeam(Strict):
    name: str = Field(min_length=1, max_length=100)


class AddMember(Strict):
    user_id: int


def _normalize_tags(tags: list[str] | None) -> list[str] | None:
    """Tags are case-insensitive labels: trim, lowercase, de-duplicate, keep order."""
    if tags is None:
        return None
    seen: dict[str, None] = {}
    for t in tags:
        t = t.strip().lower()
        if not t:
            raise ValueError("tags must be non-empty strings")
        if len(t) > 50:
            raise ValueError("tags must be at most 50 characters")
        seen.setdefault(t, None)
    if len(seen) > MAX_TAGS:
        raise ValueError(f"at most {MAX_TAGS} tags per note")
    return list(seen)


class CreateNote(Strict):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=100_000)
    tags: list[str] = Field(default_factory=list)
    team_id: int | None = None  # None => private note

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, v):
        return _normalize_tags(v)


class UpdateNote(Strict):
    """Partial update. `version` is required: the client must say which
    version it is editing, so concurrent edits are detected instead of lost."""

    version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=100_000)
    tags: list[str] | None = None

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, v):
        return _normalize_tags(v)

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        # Omitted means "leave unchanged"; an explicit null is a client bug.
        for field in ("title", "body", "tags"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"'{field}' cannot be null; omit it to leave it unchanged")
        return self


class ListNotesQuery(Strict):
    team_id: int | None = None
    private: bool | None = None  # true => only my private notes
    tag: str | None = None
    q: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = None
