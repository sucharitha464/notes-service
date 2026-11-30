def test_health(client):
    assert client.get("/health").get_json() == {"status": "ok"}


def test_create_user_returns_token_once(client):
    resp = client.post("/users", json={"name": "alice"})
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["name"] == "alice" and body["token"]

    me = client.get("/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.status_code == 200
    assert me.get_json() == {"id": body["id"], "name": "alice"}


def test_create_user_validation(client):
    resp = client.post("/users", json={"name": ""})
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "validation_error"

    resp = client.post("/users", json={"name": "x", "admin": True})
    assert resp.status_code == 422  # unknown fields rejected


def test_missing_and_invalid_token(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_unknown_route_uses_error_shape(client):
    resp = client.get("/nope")
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "not_found"
