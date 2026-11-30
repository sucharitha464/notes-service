import pytest

from app import create_app


@pytest.fixture
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "test.db"), "TESTING": True})


@pytest.fixture
def client(app):
    return app.test_client()


class ApiUser:
    """Small helper so tests read like API usage: alice.post('/notes', json=...)."""

    def __init__(self, client, name):
        resp = client.post("/users", json={"name": name})
        assert resp.status_code == 201, resp.get_json()
        body = resp.get_json()
        self.id = body["id"]
        self.name = name
        self._client = client
        self._headers = {"Authorization": f"Bearer {body['token']}"}

    def __getattr__(self, method):
        if method not in {"get", "post", "patch", "delete", "put"}:
            raise AttributeError(method)

        def call(path, **kwargs):
            return getattr(self._client, method)(path, headers=self._headers, **kwargs)

        return call


@pytest.fixture
def make_user(client):
    return lambda name="user": ApiUser(client, name)


@pytest.fixture
def alice(make_user):
    return make_user("alice")


@pytest.fixture
def bob(make_user):
    return make_user("bob")


@pytest.fixture
def mallory(make_user):
    return make_user("mallory")
