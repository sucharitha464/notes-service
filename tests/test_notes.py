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


# --- list: filters, search, pagination -----------------------------------

def ids(resp):
    assert resp.status_code == 200, resp.get_json()
    return [n["id"] for n in resp.get_json()["items"]]


def test_list_filters(alice, team):
    private = create(alice, title="mine")
    shared = create(alice, title="ours", team_id=team, tags=["Roadmap"])
    assert ids(alice.get("/notes")) == [shared["id"], private["id"]]
    assert ids(alice.get(f"/notes?team_id={team}")) == [shared["id"]]
    assert ids(alice.get("/notes?private=true")) == [private["id"]]
    assert ids(alice.get("/notes?tag=ROADMAP")) == [shared["id"]]


def test_filter_by_team_you_are_not_in(team, mallory):
    assert mallory.get(f"/notes?team_id={team}").status_code == 404


def test_full_text_search(alice, bob, team):
    a = create(alice, title="Quarterly planning", body="budget review")
    b = create(alice, title="Standup", body="Discussed the BUDGET", team_id=team)
    create(alice, title="Lunch", body="tacos")
    assert ids(alice.get("/notes?q=budget")) == [b["id"], a["id"]]
    assert ids(alice.get("/notes?q=plan")) == [a["id"]]            # prefix match
    assert ids(alice.get("/notes?q=budget review")) == [a["id"]]   # all terms must match
    assert ids(bob.get("/notes?q=budget")) == [b["id"]]            # search respects visibility


def test_search_reflects_updates_and_deletes(alice):
    note = create(alice, title="alpha")
    alice.patch(f"/notes/{note['id']}", json={"version": 1, "title": "beta"})
    assert ids(alice.get("/notes?q=alpha")) == []
    assert ids(alice.get("/notes?q=beta")) == [note["id"]]
    alice.delete(f"/notes/{note['id']}")
    assert ids(alice.get("/notes?q=beta")) == []


@pytest.mark.parametrize("q", ['"', "AND", "a OR", "title:x", "NEAR(", "*", "'; DROP TABLE notes;--"])
def test_search_input_cannot_break_query(alice, q):
    create(alice, title="safe")
    assert alice.get("/notes", query_string={"q": q}).status_code == 200


def test_cursor_pagination(alice):
    created = [create(alice, title=f"n{i}")["id"] for i in range(5)]
    expected = list(reversed(created))
    seen, cursor = [], None
    while True:
        qs = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        body = alice.get("/notes", query_string=qs).get_json()
        seen += [n["id"] for n in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == expected


def test_pagination_stable_when_notes_added(alice):
    for i in range(3):
        create(alice, title=f"n{i}")
    first = alice.get("/notes?limit=2").get_json()
    create(alice, title="new")  # inserted between page fetches
    second = alice.get("/notes", query_string={"limit": 2, "cursor": first["next_cursor"]}).get_json()
    all_ids = [n["id"] for n in first["items"] + second["items"]]
    assert len(all_ids) == len(set(all_ids)) == 3


def test_bad_list_params(alice):
    assert alice.get("/notes?limit=0").status_code == 422
    assert alice.get("/notes?limit=1000").status_code == 422
    assert alice.get("/notes?cursor=garbage!!").status_code == 400
    assert alice.get("/notes?bogus=1").status_code == 422
