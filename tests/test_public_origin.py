from collections import deque

import pytest
from fastapi.testclient import TestClient

from backend import auth, main

PUBLIC_ORIGIN = "https://studio.example"
CREDENTIALS = {"username": "beta-user", "password": "test-only-beta-password"}


@pytest.fixture(autouse=True)
def isolated_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("LISTING_HISTORY_DB", str(tmp_path / "history.sqlite3"))
    monkeypatch.delenv("STUDIO_PASSWORD", raising=False)
    monkeypatch.delenv("STUDIO_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setattr(auth, "sessions", {})
    monkeypatch.setattr(auth, "attempts", deque())


def test_configured_https_origin_register_and_login_behind_proxy(monkeypatch):
    monkeypatch.setenv("STUDIO_PUBLIC_ORIGIN", PUBLIC_ORIGIN)
    with TestClient(main.app, base_url="http://internal.test") as client:
        for route in ("register", "login"):
            response = client.post(
                f"/api/auth/{route}", json=CREDENTIALS, headers={"Origin": PUBLIC_ORIGIN}
            )
            assert response.status_code == 204
            cookie = response.headers["set-cookie"].lower()
            assert "; secure" in cookie
            assert "; httponly" in cookie
            assert "; samesite=strict" in cookie


def test_public_origin_requires_configured_value(monkeypatch):
    monkeypatch.setenv("STUDIO_PUBLIC_ORIGIN", PUBLIC_ORIGIN)
    with TestClient(main.app) as client:
        response = client.post("/api/auth/register", json=CREDENTIALS)
        assert response.status_code == 403
        assert auth.sessions == {}


def test_public_origin_rejects_other_origin(monkeypatch):
    monkeypatch.setenv("STUDIO_PUBLIC_ORIGIN", PUBLIC_ORIGIN)
    with TestClient(main.app) as client:
        response = client.post(
            "/api/auth/register", json=CREDENTIALS, headers={"Origin": "https://other.example"}
        )
        assert response.status_code == 403
        assert auth.sessions == {}


def test_local_auth_keeps_existing_http_behavior():
    with TestClient(main.app) as client:
        response = client.post(
            "/api/auth/register", json=CREDENTIALS, headers={"Origin": "http://testserver"}
        )
        assert response.status_code == 204
        assert "; secure" not in response.headers["set-cookie"].lower()
        assert client.get("/api/auth/session").json()["authenticated"]
        assert client.post("/api/auth/logout").status_code == 204
        assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 204


@pytest.mark.parametrize("value", ["http://studio.example", "https://studio.example/path"])
def test_public_origin_requires_https_origin_without_path(monkeypatch, value):
    monkeypatch.setenv("STUDIO_PUBLIC_ORIGIN", value)
    with pytest.raises(RuntimeError, match="STUDIO_PUBLIC_ORIGIN"):
        auth.configured_public_origin()
