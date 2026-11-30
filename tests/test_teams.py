def make_team(user, name="core"):
    resp = user.post("/teams", json={"name": name})
    assert resp.status_code == 201
    return resp.get_json()["id"]


def test_creator_is_member(alice):
    team_id = make_team(alice)
    teams = alice.get("/teams").get_json()["items"]
    assert [t["id"] for t in teams] == [team_id]
    members = alice.get(f"/teams/{team_id}/members").get_json()["items"]
    assert [m["name"] for m in members] == ["alice"]


def test_add_member_and_duplicate(alice, bob):
    team_id = make_team(alice)
    assert alice.post(f"/teams/{team_id}/members", json={"user_id": bob.id}).status_code == 201
    assert alice.post(f"/teams/{team_id}/members", json={"user_id": bob.id}).status_code == 409
    assert [t["id"] for t in bob.get("/teams").get_json()["items"]] == [team_id]


def test_add_unknown_user(alice):
    team_id = make_team(alice)
    assert alice.post(f"/teams/{team_id}/members", json={"user_id": 999}).status_code == 404


def test_non_member_cannot_see_or_modify_team(alice, mallory):
    team_id = make_team(alice)
    assert mallory.get(f"/teams/{team_id}").status_code == 404
    assert mallory.get(f"/teams/{team_id}/members").status_code == 404
    resp = mallory.post(f"/teams/{team_id}/members", json={"user_id": mallory.id})
    assert resp.status_code == 404  # can't add yourself to someone else's team


def test_remove_member_and_last_member_guard(alice, bob):
    team_id = make_team(alice)
    alice.post(f"/teams/{team_id}/members", json={"user_id": bob.id})
    assert bob.delete(f"/teams/{team_id}/members/{bob.id}").status_code == 204  # leave
    assert bob.get(f"/teams/{team_id}").status_code == 404
    resp = alice.delete(f"/teams/{team_id}/members/{alice.id}")
    assert resp.status_code == 409
    assert alice.get(f"/teams/{team_id}").status_code == 200  # still a member
