import pytest


@pytest.fixture
def team(alice, bob):
    team_id = alice.post("/teams", json={"name": "core"}).get_json()["id"]
    alice.post(f"/teams/{team_id}/members", json={"user_id": bob.id})
    return team_id


def create(user, **fields):
    resp = user.post("/notes", json={"title": "t", **fields})
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()


# --- create / read --------------------------------------------------------

def test_create_private_note(alice):
    resp = alice.post("/notes", json={"title": "Ideas", "body": "ship it", "tags": ["Work", "work", " todo "]})
    assert resp.status_code == 201
    note = resp.get_json()
    assert resp.headers["Location"] == f"/notes/{note['id']}"
    assert note["team_id"] is None
    assert note["version"] == 1
    assert note["tags"] == ["todo", "work"]  # normalized, de-duplicated, sorted
    assert alice.get(f"/notes/{note['id']}").get_json() == note


def test_create_validation(alice):
    assert alice.post("/notes", json={}).status_code == 422
    assert alice.post("/notes", json={"title": "   "}).status_code == 422
    assert alice.post("/notes", json={"title": "x", "tags": [""]}).status_code == 422
    assert alice.post("/notes", data="not json", content_type="text/plain").status_code == 422


def test_cannot_create_note_in_team_you_are_not_in(team, mallory):
    assert mallory.post("/notes", json={"title": "x", "team_id": team}).status_code == 404


# --- visibility -----------------------------------------------------------

def test_private_notes_are_private(alice, bob):
    note = create(alice, title="secret")
    assert bob.get(f"/notes/{note['id']}").status_code == 404
    assert bob.get("/notes").get_json()["items"] == []


def test_team_notes_visible_to_members_only(alice, bob, mallory, team):
    note = create(alice, title="plan", team_id=team)
    assert bob.get(f"/notes/{note['id']}").status_code == 200
    assert mallory.get(f"/notes/{note['id']}").status_code == 404
    assert mallory.patch(f"/notes/{note['id']}", json={"version": 1, "title": "x"}).status_code == 404
    assert mallory.delete(f"/notes/{note['id']}").status_code == 404


def test_leaving_team_revokes_access(alice, bob, team):
    note = create(alice, team_id=team)
    bob.delete(f"/teams/{team}/members/{bob.id}")
    assert bob.get(f"/notes/{note['id']}").status_code == 404


# --- update + optimistic concurrency -------------------------------------

def test_teammate_can_edit(alice, bob, team):
    note = create(alice, title="plan", body="v1", team_id=team)
    resp = bob.patch(f"/notes/{note['id']}", json={"version": 1, "body": "v2", "tags": ["q3"]})
    assert resp.status_code == 200
    updated = resp.get_json()
    assert updated["body"] == "v2" and updated["title"] == "plan"
    assert updated["version"] == 2
    assert updated["updated_by"] == bob.id and updated["created_by"] == alice.id
    assert updated["tags"] == ["q3"]


def test_stale_version_is_rejected(alice, bob, team):
    note = create(alice, body="original", team_id=team)
    # Both load version 1. Alice saves first.
    assert alice.patch(f"/notes/{note['id']}", json={"version": 1, "body": "alice"}).status_code == 200
    # Bob's save is based on stale data: rejected, and he gets the current state to merge.
    resp = bob.patch(f"/notes/{note['id']}", json={"version": 1, "body": "bob"})
    assert resp.status_code == 409
    current = resp.get_json()["error"]["details"]["current"]
    assert current["body"] == "alice" and current["version"] == 2
    # Nothing was lost.
    assert alice.get(f"/notes/{note['id']}").get_json()["body"] == "alice"


def test_failed_update_does_not_touch_tags(alice):
    note = create(alice, tags=["keep"])
    alice.patch(f"/notes/{note['id']}", json={"version": 1, "title": "new"})
    resp = alice.patch(f"/notes/{note['id']}", json={"version": 1, "tags": ["lost"]})
    assert resp.status_code == 409
    assert alice.get(f"/notes/{note['id']}").get_json()["tags"] == ["keep"]


def test_update_requires_version_and_rejects_nulls(alice):
    note = create(alice)
    assert alice.patch(f"/notes/{note['id']}", json={"title": "x"}).status_code == 422
    assert alice.patch(f"/notes/{note['id']}", json={"version": 1, "title": None}).status_code == 422
    assert alice.patch(f"/notes/{note['id']}", json={"version": 1, "team_id": 5}).status_code == 422


def test_version_only_patch_bumps_version(alice):
    note = create(alice)
    resp = alice.patch(f"/notes/{note['id']}", json={"version": 1})
    assert resp.status_code == 200 and resp.get_json()["version"] == 2


# --- delete ---------------------------------------------------------------

def test_only_author_can_delete(alice, bob, team):
    note = create(alice, team_id=team)
    assert bob.delete(f"/notes/{note['id']}").status_code == 403
    assert alice.delete(f"/notes/{note['id']}").status_code == 204
    assert alice.get(f"/notes/{note['id']}").status_code == 404
